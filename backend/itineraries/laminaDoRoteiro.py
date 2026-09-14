"""QUAL LÂMINA DO ROTEIRO VALE HOJE.

O roteiro pode ter várias lâminas, e a PADRÃO é a primeira da lista (menor
`order`). Uma promoção — "saída com 20%, do dia 2 ao dia 4" — não muda o
roteiro: muda só o cartaz, e por um tempo.

A promoção tem JANELA, com as duas pontas opcionais:

    de 02/10 até 04/10 → o intervalo exato (dá para deixar o calendário de
                         campanhas montado com semanas de antecedência);
    só "até 22/09"     → começa a valer agora e termina naquele dia;
    só "a partir de 02/10" → começa naquele dia e vale até alguém tirar.

Os dois dias contam por inteiro: uma promoção "até 22/09" ainda está no ar no
dia 22.

QUANDO DUAS PROMOÇÕES VALEM NO MESMO DIA, ganha a que estiver MAIS ACIMA na
lista (menor `order`) — a mesma coisa que decide a padrão. É uma regra só para
aprender: a lista manda, e uma promoção dentro da janela passa na frente da
padrão. Quem quiser trocar a ordem de prioridade arrasta o card, que é o gesto
que ele já usa para escolher a padrão.

A regra mora aqui, num lugar só, porque a galeria da operadora, o site e a tela
do roteiro precisam responder a mesma coisa. O espelho no front é
`Uni_Front/src/utils/laminaQueVale.js`.
"""
from django.utils import timezone


def _dia(valor):
    "Aceita date, datetime ou 'AAAA-MM-DD'."
    if valor is None or valor == '':
        return None
    if isinstance(valor, str):
        from datetime import date
        try:
            return date.fromisoformat(valor[:10])
        except ValueError:
            return None
    if hasattr(valor, 'hour'):          # datetime
        return valor.date()
    return valor


def _campo(lamina, nome):
    return lamina.get(nome) if isinstance(lamina, dict) else getattr(lamina, nome, None)


def janela_da_promocao(lamina):
    "(início, fim) da promoção — cada ponta pode ser None (sem limite daquele lado)."
    return _dia(_campo(lamina, 'promo_from')), _dia(_campo(lamina, 'promo_until'))


def tem_promocao(lamina):
    "A lâmina foi marcada como promocional (tem pelo menos uma ponta)?"
    inicio, fim = janela_da_promocao(lamina)
    return inicio is not None or fim is not None


def promocao_no_prazo(lamina, hoje=None):
    "Hoje está DENTRO da janela? (os dois dias das pontas contam)"
    inicio, fim = janela_da_promocao(lamina)
    if inicio is None and fim is None:
        return False
    hoje = hoje or timezone.localdate()
    if inicio is not None and hoje < inicio:
        return False
    if fim is not None and hoje > fim:
        return False
    return True


def _ordem(lamina):
    return _campo(lamina, 'order') or 0


def _id(lamina):
    return _campo(lamina, 'id') or 0


def lamina_que_vale(laminas, hoje=None):
    """A lâmina que o mundo de fora vê hoje — ou None se o roteiro não tem nenhuma.

    Promoção dentro da janela ganha da padrão; entre promoções válidas, a que
    está mais acima na lista. Sem promoção valendo, a padrão (menor `order`)."""
    lista = [l for l in (laminas or [])]
    if not lista:
        return None
    hoje = hoje or timezone.localdate()
    ordenar = lambda l: (_ordem(l), _id(l))          # noqa: E731 — a lista é quem manda
    promos = [l for l in lista if promocao_no_prazo(l, hoje)]
    return sorted(promos or lista, key=ordenar)[0]


def id_da_lamina_que_vale(itinerary, hoje=None):
    "Atalho para um roteiro do banco."
    escolhida = lamina_que_vale(list(itinerary.images.filter(kind='blocking')), hoje)
    return escolhida.id if escolhida is not None else None
