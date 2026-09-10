"""QUAL LÂMINA DO ROTEIRO VALE HOJE.

O roteiro pode ter várias lâminas, e a PADRÃO é a primeira da lista (menor
`order`). Uma promoção — "saída com 20% até 22/09" — não muda o roteiro: muda só
o cartaz, e por um tempo. Antes disso existir, promover era arrastar a lâmina
nova para o topo e, no fim da campanha, lembrar de arrastar a antiga de volta;
quem esquecesse deixava a promoção vencida no ar.

Agora a lâmina promocional carrega a data em que a campanha acaba
(`ItineraryImage.promo_until`, o dia inclusive). Enquanto ela vale, é ELA que
aparece — a padrão fica escondida. Passado o dia, ela sai de cena sozinha e a
padrão volta, sem ninguém mexer em nada.

Havendo mais de uma promoção válida ao mesmo tempo, vale a que TERMINA PRIMEIRO:
é a campanha que está fechando, e quando ela acabar a seguinte assume sozinha —
uma fila de promoções que anda no calendário.

A regra mora aqui, num lugar só, porque a galeria da operadora, o site e a tela
do roteiro precisam responder a mesma coisa. O espelho no front é
`Uni_Front/src/utils/laminaQueVale.js`.
"""
from django.utils import timezone


def _dia(valor):
    "Aceita date, datetime ou 'AAAA-MM-DD'."
    if valor is None or valor == '':
        return None
    if hasattr(valor, 'date') and not isinstance(valor, str):
        return valor.date() if hasattr(valor, 'hour') else valor
    if isinstance(valor, str):
        from datetime import date
        try:
            return date.fromisoformat(valor[:10])
        except ValueError:
            return None
    return valor


def promocao_no_prazo(lamina, hoje=None):
    "A promoção desta lâmina ainda vale hoje? (o próprio dia conta)"
    ate = _dia(lamina.get('promo_until') if isinstance(lamina, dict) else getattr(lamina, 'promo_until', None))
    if ate is None:
        return False
    return ate >= (hoje or timezone.localdate())


def _ordem(lamina):
    v = lamina.get('order') if isinstance(lamina, dict) else getattr(lamina, 'order', 0)
    return v or 0


def _id(lamina):
    return lamina.get('id') if isinstance(lamina, dict) else getattr(lamina, 'id', 0)


def lamina_que_vale(laminas, hoje=None):
    """A lâmina que o mundo de fora vê hoje — ou None se o roteiro não tem nenhuma.

    Promoção no prazo ganha da padrão; entre promoções, a que termina primeiro.
    Sem promoção válida, a padrão (menor `order`)."""
    lista = [l for l in (laminas or [])]
    if not lista:
        return None
    hoje = hoje or timezone.localdate()
    promos = [l for l in lista if promocao_no_prazo(l, hoje)]
    if promos:
        return sorted(promos, key=lambda l: (_dia(l.get('promo_until') if isinstance(l, dict) else l.promo_until), _ordem(l), _id(l)))[0]
    return sorted(lista, key=lambda l: (_ordem(l), _id(l)))[0]


def id_da_lamina_que_vale(itinerary, hoje=None):
    "Atalho para um roteiro do banco."
    escolhida = lamina_que_vale(list(itinerary.images.filter(kind='blocking')), hoje)
    return escolhida.id if escolhida is not None else None
