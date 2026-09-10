"""Cartão: descobrir se o contrato é pago no cartão e por qual adquirente.

Quem paga no cartão não paga o valor cheio para a operadora: a adquirente
desconta a taxa dela, e essa taxa depende de DOIS números — o contrato de
adquirência (o gateway) e em quantas vezes a venda foi parcelada. Por isso a
escolha é do financeiro, na conferência, e não do vendedor: é ali que se sabe
por onde a venda vai passar.

O contrato não guarda a bandeira do cartão (o cliente ainda nem passou o
cartão quando o contrato é conferido), então a taxa aparece como faixa: da
menor à maior entre as bandeiras que aquele gateway opera naquela parcela.

A tabela de taxas é CONGELADA no contrato quando o gateway é escolhido
(`congelar_taxas`). A tabela das Configurações muda toda vez que a operadora
renegocia a adquirência — sem a foto, a renegociação de hoje reescreveria o
líquido de todas as vendas antigas, e o Financeiro mostraria para um contrato
de meses atrás uma taxa que ele nunca teve. Contrato fechado ontem segue com a
taxa de ontem; o fechado hoje já usa a de hoje.
"""
from decimal import Decimal

# As formas de pagamento que abrem a escolha de gateway.
KINDS_DE_CARTAO = ('cartao_credito', 'cartao_debito')


def _metodos_de_cartao():
    """{nome minúsculo da forma de pagamento: kind} — só as de cartão."""
    from config_api.models import ConfigPaymentMethod
    return {m.name.strip().lower(): m.kind
            for m in ConfigPaymentMethod.objects.filter(kind__in=KINDS_DE_CARTAO)}


def dados_do_cartao(contract):
    """Bloco 'card' da conferência do financeiro. Devolve None quando o contrato
    não tem nenhuma parcela paga no cartão — aí não há o que escolher."""
    from config_api.models import PaymentGateway

    cartoes = _metodos_de_cartao()
    if not cartoes:
        return None

    linhas = [i for i in contract.installments.all()
              if (i.payment_method or '').strip().lower() in cartoes]
    if not linhas:
        return None

    nome_da_forma = (linhas[0].payment_method or '').strip()
    kind = cartoes[nome_da_forma.lower()]
    # Débito não parcela: a taxa dele mora na linha 0 da tabela.
    parcelas = 0 if kind == 'cartao_debito' else max(1, len(linhas))
    valor_brl = sum((i.value_brl or Decimal('0')) for i in linhas)

    opcoes = []
    for gw in PaymentGateway.objects.filter(is_active=True).prefetch_related('fees'):
        taxas = sorted(f.percent for f in gw.fees.all() if f.installments == parcelas)
        # Os prazos de repasse entram na escolha: além da taxa, o que separa uma
        # adquirente da outra é QUANDO o dinheiro cai (ver repasseDoCartao).
        opcao = {'id': gw.id, 'name': gw.name,
                 'fee_min': str(taxas[0]) if taxas else None,
                 'fee_max': str(taxas[-1]) if taxas else None,
                 'first_settlement_days': gw.first_settlement_days,
                 'settlement_interval_days': gw.settlement_interval_days,
                 'custo_brl': None}
        if taxas:
            # O custo mostrado é o do pior caso: a bandeira mais cara daquele
            # gateway. Subestimar a taxa na conferência é o erro que dói.
            opcao['custo_brl'] = str((valor_brl * taxas[-1] / 100).quantize(Decimal('0.01')))
        opcoes.append(opcao)

    return {
        'method_name': nome_da_forma,
        # A cobrança é gerada por venda, com o valor daquela venda: o link é
        # deste contrato, não do gateway.
        'payment_url': contract.payment_url or '',
        'kind': kind,
        'installments': parcelas,
        'value_brl': str(valor_brl),
        'gateway_id': contract.payment_gateway_id,
        'options': opcoes,
    }


def tabela_do_gateway(gateway):
    """{'12': {'Visa': '2.100', …}} — a tabela de taxas daquele gateway, hoje.

    Por número de parcelas e por bandeira, em texto (o JSONField não guarda
    Decimal, e float estragaria centavo)."""
    tabela = {}
    for fee in gateway.fees.select_related('brand').all():
        tabela.setdefault(str(fee.installments), {})[fee.brand.name] = str(fee.percent)
    return tabela


def congelar_taxas(contract, gateway):
    """A foto da tabela de taxas que passa a valer para ESTE contrato.

    Chamada quando o financeiro escolhe (ou troca) o gateway — é o momento em
    que a taxa passa a existir para a venda. Trocar o gateway depois refaz a
    foto de propósito: é uma decisão nova, tomada com a tabela de agora.
    """
    from django.utils import timezone
    if not gateway:
        return None
    return {
        'gateway_id': gateway.id,
        'gateway_name': gateway.name,
        'frozen_at': timezone.now().isoformat(),
        'fees': tabela_do_gateway(gateway),
    }


def _pct_do_snapshot(snapshot, parcelas):
    """A taxa congelada para esse número de parcelas: a bandeira mais cara.

    None quando a foto não cobre esse plano — o contrato foi reparcelado depois
    de congelado, e aí quem responde é a tabela de hoje (o chamador decide)."""
    fees = (snapshot or {}).get('fees') or {}
    do_plano = fees.get(str(parcelas)) or {}
    valores = []
    for bruto in do_plano.values():
        try:
            valores.append(Decimal(str(bruto)))
        except (ArithmeticError, ValueError, TypeError):
            continue
    return max(valores) if valores else None


def taxas_dos_contratos(contract_ids):
    """{contract_id: {'gateway', 'installments', 'pct'}} para os contratos pagos
    no cartão — a taxa que a adquirente desconta de cada parcela deles.

    O que entra em caixa não é o que o cliente paga: a adquirente fica com a
    taxa. Quem faz o fluxo de caixa precisa ver o líquido, não o bruto.

    A taxa é do CONTRATO, não da parcela: a adquirente cobra pelo plano (12x
    custa tanto), e desconta isso de cada repasse. Como a bandeira só se sabe
    quando o cliente passa o cartão, usamos a mais cara daquele gateway naquele
    plano — errar para menos no caixa é o erro que dói.
    """
    from collections import defaultdict

    from config_api.models import GatewayFee
    from .models import Contract, ContractInstallment

    ids = list(contract_ids)
    if not ids:
        return {}
    cartoes = _metodos_de_cartao()
    if not cartoes:
        return {}

    # Quantas parcelas de cartão cada contrato tem — o plano contratado.
    plano = defaultdict(int)
    for cid, metodo in ContractInstallment.objects.filter(contract_id__in=ids).values_list(
            'contract_id', 'payment_method'):
        if (metodo or '').strip().lower() in cartoes:
            plano[cid] += 1

    contratos = {c.id: c for c in Contract.objects.filter(id__in=plano.keys())
                 .select_related('payment_gateway')}

    # Uma consulta só para todas as combinações (gateway, nº de parcelas).
    pares = set()
    for cid, n in plano.items():
        c = contratos.get(cid)
        if c and c.payment_gateway_id:
            pares.add((c.payment_gateway_id, n))
    maior = {}
    if pares:
        for gid, parcelas, pct in GatewayFee.objects.filter(
                gateway_id__in={p[0] for p in pares},
                installments__in={p[1] for p in pares}).values_list(
                'gateway_id', 'installments', 'percent'):
            chave = (gid, parcelas)
            if pct > maior.get(chave, Decimal('-1')):
                maior[chave] = pct

    saida = {}
    for cid, n in plano.items():
        c = contratos.get(cid)
        if not c:
            continue
        gw = c.payment_gateway
        # A foto tirada quando o gateway foi escolhido MANDA. Só quando ela não
        # existe (contrato anterior a este campo) ou não cobre este número de
        # parcelas (o contrato foi reparcelado depois) é que vale a tabela de
        # hoje — que é o melhor palpite disponível, não a taxa daquele dia.
        congelada = _pct_do_snapshot(c.card_fee_snapshot, n)
        saida[cid] = {
            'gateway': (c.card_fee_snapshot or {}).get('gateway_name') or (gw.name if gw else None),
            'installments': n,
            'pct': congelada if congelada is not None else (maior.get((c.payment_gateway_id, n)) if gw else None),
            'congelada': congelada is not None,
            'frozen_at': (c.card_fee_snapshot or {}).get('frozen_at'),
        }
    return saida


def e_cartao(payment_method):
    """A forma de pagamento daquela parcela é cartão?"""
    return (payment_method or '').strip().lower() in _metodos_de_cartao()
