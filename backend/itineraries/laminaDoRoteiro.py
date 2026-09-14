"""O QUE ESTÁ NO AR — lâminas e vídeos dos Anexos do roteiro.

Peças independentes, que se combinam (é o que deixa a agenda modular):

    FIXA + VIGÊNCIA (`ItineraryImage.is_fixed`, `live_from`, `live_until`) — o
        anexo fica no ar sozinho dentro da vigência (pontas opcionais e
        inclusivas; sem datas = sempre). `is_fixed` desligado = GUARDADO: só
        aparece pelas promoções.
    PROMOÇÃO (`ItineraryPromotion`) — nome, `starts_on`..`ends_on` (pontas
        opcionais; as duas vazias = até alguém tirar), os anexos dela (vários; o
        mesmo anexo pode estar em várias promoções) e o que ela esconde enquanto
        está no ar: todas as fixas de um tipo (`hides_laminas`, `hides_videos`)
        e/ou só as escolhidas (`hides_images`).

A regra de um dia, para cada tipo (lâmina ou vídeo):

    no ar = os desse tipo que estão em alguma promoção no ar
          + os fixos NA VIGÊNCIA desse tipo que nenhuma promoção no ar esconde.

Estar numa promoção no ar ganha de ser escondido por outra.

Receitas que a regra cobre sem caso especial:
  · só durante um evento          → vigência de X a Y (ou promoção sem esconder);
  · no ar e depois some           → vigência até Y;
  · entra numa data e fica        → vigência a partir de X;
  · troca temporária              → promoção + esconder todas as fixas;
  · pausar uma lâmina por um tempo→ promoção sem anexos escondendo só ela;
  · campanha que volta            → a mesma lâmina em outra promoção;
  · promoção que depois vira fixa → promoção + vigência a partir do dia seguinte.

Tudo fora do ar num dia = sem cartaz; a tela avisa, mas vale a escolha.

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


def ids_escondidos_pela_promocao(promo):
    "Os anexos que a promoção esconde um a um (`hides_image_ids` / `hides_images`)."
    if isinstance(promo, dict):
        return set(promo.get('hides_image_ids') or [])
    return {i.pk for i in promo.hides_images.all()}


def eh_fixo(anexo):
    valor = _campo(anexo, 'is_fixed')
    return True if valor is None else bool(valor)


def fixo_no_dia(anexo, hoje=None):
    "Fixo e dentro da própria vigência (`live_from`..`live_until`)?"
    if not eh_fixo(anexo):
        return False
    hoje = hoje or timezone.localdate()
    inicio, fim = _dia(_campo(anexo, 'live_from')), _dia(_campo(anexo, 'live_until'))
    return (inicio is None or inicio <= hoje) and (fim is None or fim >= hoje)


def _ordem(a):
    return (_campo(a, 'order') or 0, _campo(a, 'id') or 0)


def no_ar(anexos, promocoes=(), kind='blocking', hoje=None):
    "Os anexos do tipo `kind` no ar no dia, na ordem da lista."
    hoje = hoje or timezone.localdate()
    ativas = [p for p in (promocoes or []) if promocao_no_ar(p, hoje)]
    em_promocao = set().union(*(ids_da_promocao(p) for p in ativas)) if ativas else set()
    escondidos = set().union(*(ids_escondidos_pela_promocao(p) for p in ativas)) if ativas else set()
    esconde_todos = kind in ESCONDE and any(bool(_campo(p, ESCONDE[kind])) for p in ativas)
    lista = sorted((a for a in (anexos or []) if (_campo(a, 'kind') or kind) == kind), key=_ordem)
    return [a for a in lista if _campo(a, 'id') in em_promocao
            or (fixo_no_dia(a, hoje) and not esconde_todos and _campo(a, 'id') not in escondidos)]


def lamina_que_vale(laminas, promocoes=(), hoje=None):
    """A PRIMEIRA lâmina no ar — ou None. (O que a agência vê é a lista de `no_ar`.)"""
    lista = no_ar(laminas, promocoes, 'blocking', hoje)
    return lista[0] if lista else None


def ids_no_ar(itinerary, kind='blocking', hoje=None):
    "Atalho para um roteiro do banco."
    anexos = list(itinerary.images.filter(kind__in=('blocking', 'video'), day__isnull=True, map_point__isnull=True))
    promocoes = list(itinerary.promotions.prefetch_related('images', 'hides_images'))
    return [a.id for a in no_ar(anexos, promocoes, kind, hoje)]
