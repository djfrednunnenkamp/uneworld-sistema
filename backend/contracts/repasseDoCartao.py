"""Quando cada parcela do cartão vira dinheiro na conta.

Numa venda no boleto a agência escolhe as datas: "1º vencimento em 30 dias, a
cada 30". No CARTÃO não existe essa escolha — a compra é efetivada no dia, e
quem paga é a adquirente, que repassa a 1ª parcela cerca de 30 dias depois e as
seguintes de 30 em 30. Pedir essa data ao vendedor, como o contrato pedia, é
pedir um palpite: ele digitava qualquer coisa e o Financeiro passava a mostrar
o recebível num dia que não é o dia em que o dinheiro entra.

Então a data do cartão é CALCULADA, e o prazo mora onde ele de fato varia: no
gateway (`PaymentGateway.first_settlement_days` / `settlement_interval_days`),
porque cada contrato de adquirência repassa no seu ritmo.

O gateway, porém, só é escolhido depois, na conferência do financeiro. Até lá
as datas saem pelo PADRÃO (30/30) — e no instante em que alguém escolhe a
adquirente, elas são reescritas com o prazo dela (`aplicar_repasse`). Por isso o
cálculo é uma função pura, com a base explícita: a mesma conta serve para a
tela do contrato, para a conferência e para os testes.
"""
from datetime import timedelta

from django.utils import timezone

# O que vale quando ainda não há gateway escolhido — e o que a tela mostra
# enquanto o financeiro não decide por onde a venda passa.
PADRAO_PRIMEIRO_REPASSE = 30
PADRAO_INTERVALO = 30


def dias_do_repasse(gateway=None):
    """(dias até o 1º repasse, intervalo entre os seguintes). Sem gateway, o padrão."""
    if gateway is None:
        return PADRAO_PRIMEIRO_REPASSE, PADRAO_INTERVALO
    primeiro = getattr(gateway, 'first_settlement_days', None)
    intervalo = getattr(gateway, 'settlement_interval_days', None)
    return (
        PADRAO_PRIMEIRO_REPASSE if primeiro is None else int(primeiro),
        PADRAO_INTERVALO if intervalo is None else int(intervalo),
    )


def datas_do_repasse(base, quantas, gateway=None):
    """As datas das `quantas` parcelas, contadas a partir de `base` (dia da compra).

    A 1ª cai em `base + primeiro`; as demais, de `intervalo` em `intervalo`.
    Intervalo 0 é aceito de propósito (adquirente que repassa tudo junto)."""
    if not base or quantas <= 0:
        return []
    primeiro, intervalo = dias_do_repasse(gateway)
    return [base + timedelta(days=primeiro + i * intervalo) for i in range(quantas)]


def _ehCartao(kind):
    return str(kind or '').startswith('cartao')


def parcelas_no_cartao(contract, formas_de_cartao):
    """As linhas do contrato pagas no cartão, na ordem em que serão cobradas.

    `formas_de_cartao` é o conjunto de nomes (minúsculos) das formas cujo TIPO é
    cartão — quem manda é o tipo cadastrado, nunca o nome, que cada operadora
    escreve como quer ("Crédito Visa")."""
    linhas = [i for i in contract.installments.all()
              if (i.payment_method or '').strip().lower() in formas_de_cartao]
    return sorted(linhas, key=lambda i: (i.order or 0, i.id or 0))


def base_do_repasse(contract):
    """O dia em que a compra é efetivada — é dele que os prazos contam.

    E ela é o DIA EM QUE O FINANCEIRO LIBEROU: o cliente só paga depois desse
    ok, então é aí que a venda chega à adquirente. A data da contratação (quando
    o vendedor montou o contrato) pode estar semanas atrás, e usá-la antecipava
    todos os recebíveis.

    Os contratos liberados antes de este campo existir não têm a marca — para
    eles vale a data da contratação, que é o que sempre valeu. Nunca "hoje":
    recalcular meses depois moveria recebíveis que já estão na conta de alguém."""
    liberado = getattr(contract, 'finance_approved_at', None)
    if liberado:
        return timezone.localtime(liberado).date() if timezone.is_aware(liberado) else liberado.date()
    if getattr(contract, 'contract_date', None):
        return contract.contract_date
    criado = getattr(contract, 'created_at', None)
    return criado.date() if criado else None


def formas_de_cartao():
    """Nomes (minúsculos) das formas cujo TIPO é cartão. Quem manda é o tipo
    cadastrado, nunca o nome — cada operadora escreve o dela como quer."""
    from config_api.models import ConfigPaymentMethod
    return {m.name.strip().lower() for m in ConfigPaymentMethod.objects.all() if _ehCartao(m.kind)}


def aplicar_repasse(contract, gateway=None):
    """Reescreve a data das parcelas de cartão do contrato pelo prazo do gateway.

    Devolve quantas linhas mudaram. As parcelas que NÃO são de cartão não são
    tocadas: nelas a data é escolhida pela agência e continua sendo dela."""
    formas = formas_de_cartao()
    if not formas:
        return 0
    linhas = parcelas_no_cartao(contract, formas)
    if not linhas:
        return 0
    base = base_do_repasse(contract)
    datas = datas_do_repasse(base, len(linhas), gateway)
    if not datas:
        return 0
    mudou = 0
    for linha, data in zip(linhas, datas):
        if linha.due_date != data:
            linha.due_date = data
            linha.save(update_fields=['due_date'])
            mudou += 1
    return mudou
