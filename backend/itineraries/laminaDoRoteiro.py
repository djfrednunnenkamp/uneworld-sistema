"""O QUE ESTÁ NO AR — lâminas e vídeos dos Anexos do roteiro.

Duas peças, independentes uma da outra (é o que deixa a agenda modular):

    FIXA (`ItineraryImage.is_fixed`) — o anexo fica no ar sempre. Desligada, ele
        fica GUARDADO e só aparece pelas promoções.
    PROMOÇÃO (`ItineraryPromotion`) — nome, `starts_on`..`ends_on` (pontas
        opcionais e inclusivas; as duas vazias = no ar até alguém tirar), os
        anexos dela (vários, e o mesmo anexo pode estar em várias promoções) e o
        que ela esconde enquanto está no ar: `hides_laminas`, `hides_videos`.

A regra de um dia, para cada tipo (lâmina ou vídeo):

    no ar = os desse tipo que estão em alguma promoção no ar
          + os FIXOS desse tipo — a menos que alguma promoção no ar (com anexos)
            peça para escondê-los.

Exemplos que a regra cobre sem caso especial:
  · promoção com duas lâminas escondendo as fixas → a fixa some e volta no fim;
  · promoção que só SOMA → esconder desligado;
  · reutilizar a lâmina da Black Friday no Natal → ela está nas duas;
  · lâmina que depois vira fixa → liga `is_fixed`;
  · promoção de vídeo que esconde as lâminas fixas → pode.

Não há "primeira da lista por segurança": se tudo está guardado e nada está
em promoção, não há cartaz — foi o que a pessoa escolheu, e a tela avisa.

A regra mora aqui, num lugar só, porque a galeria da operadora e a tela do
roteiro precisam responder a mesma coisa. O espelho no front é
`Uni_Front/src/utils/laminaQueVale.js`; a galeria faz a mesma conta em SQL
(`GalleryImageViewSet._operadora_restrict`).
"""
from django.utils import timezone

ESCONDE = {'blocking': 'hides_laminas', 'video': 'hides_videos'}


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


def _campo(obj, nome):
    return obj.get(nome) if isinstance(obj, dict) else getattr(obj, nome, None)


def promocao_no_ar(promo, hoje=None):
    "O dia está dentro da promoção? (pontas inclusivas; ponta vazia = sem limite)"
    hoje = hoje or timezone.localdate()
    inicio, fim = _dia(_campo(promo, 'starts_on')), _dia(_campo(promo, 'ends_on'))
    return (inicio is None or inicio <= hoje) and (fim is None or fim >= hoje)


def ids_da_promocao(promo):
    "Os anexos da promoção — de um dict serializado (`image_ids`) ou do model."
    if isinstance(promo, dict):
        return set(promo.get('image_ids') or [])
    return {i.pk for i in promo.images.all()}


def eh_fixo(anexo):
    valor = _campo(anexo, 'is_fixed')
    return True if valor is None else bool(valor)


def _ordem(a):
    return (_campo(a, 'order') or 0, _campo(a, 'id') or 0)


def no_ar(anexos, promocoes=(), kind='blocking', hoje=None):
    "Os anexos do tipo `kind` no ar no dia, na ordem da lista."
    hoje = hoje or timezone.localdate()
    ativas = [p for p in (promocoes or []) if promocao_no_ar(p, hoje) and ids_da_promocao(p)]
    em_promocao = set().union(*(ids_da_promocao(p) for p in ativas)) if ativas else set()
    esconde_fixos = any(bool(_campo(p, ESCONDE[kind])) for p in ativas) if kind in ESCONDE else False
    lista = sorted((a for a in (anexos or []) if (_campo(a, 'kind') or kind) == kind), key=_ordem)
    return [a for a in lista if _campo(a, 'id') in em_promocao or (eh_fixo(a) and not esconde_fixos)]


def lamina_que_vale(laminas, promocoes=(), hoje=None):
    """A PRIMEIRA lâmina no ar — ou None. (O que a agência vê é a lista de `no_ar`.)"""
    lista = no_ar(laminas, promocoes, 'blocking', hoje)
    return lista[0] if lista else None


def ids_no_ar(itinerary, kind='blocking', hoje=None):
    "Atalho para um roteiro do banco."
    anexos = list(itinerary.images.filter(kind__in=('blocking', 'video'), day__isnull=True, map_point__isnull=True))
    promocoes = list(itinerary.promotions.prefetch_related('images'))
    return [a.id for a in no_ar(anexos, promocoes, kind, hoje)]
