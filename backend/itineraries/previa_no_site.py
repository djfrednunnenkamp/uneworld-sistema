"""PRÉVIA DO ROTEIRO NO SITE (29/09/2026).

"A gente clica no botão e abre uma página separada mostrando exatamente como vai
aparecer no site o roteiro." O site é estático — só vê o roteiro publicado, no
build. A prévia é uma página do próprio site (`/previa/`) que monta o roteiro no
navegador, com o MESMO código da página de verdade, a partir dos dados VIVOS
(inclusive o que ainda não foi publicado).

Duas pontas:

  · `gerar_link` — quem está logado na intranet pede o link. Ele leva um token
    ASSINADO (django.core.signing) com o roteiro e o usuário, válido por 2 horas.
  · `dados_da_previa` — a página do site troca o token pelos dados. É uma porta
    pública (sem sessão; ver `core/cors_do_site.py`), então quem vale é o token:
    sem ele, vencido ou adulterado, não sai nada.

Os dados saem das MESMAS views que o site consulta no build (detalhe, hotéis,
saídas, voos, documentos, barcos e terrestre), chamadas por dentro em nome de
quem gerou o link — com as permissões e filtros dele. A única diferença é que o
detalhe vai SEM a foto publicada (`published_data`): é ela que o site usa no
lugar dos dados vivos, e a prévia existe justamente para mostrar o que ainda não
foi publicado.
"""
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core import signing
from rest_framework.test import APIRequestFactory, force_authenticate

SAL = 'previa-do-roteiro-no-site'
VALIDADE_S = 2 * 60 * 60


def gerar_link(itinerary_id, user):
    token = signing.dumps({'i': int(itinerary_id), 'u': user.pk}, salt=SAL, compress=True)
    base = getattr(settings, 'SITE_PREVIEW_URL', '').rstrip('/')
    return {'url': f'{base}/previa/?t={token}', 'token': token, 'expira_em_s': VALIDADE_S}


class LinkInvalido(Exception):
    pass


def _ler_token(token):
    try:
        dados = signing.loads(token or '', salt=SAL, max_age=VALIDADE_S)
    except signing.SignatureExpired as e:
        raise LinkInvalido('Este link de prévia venceu. Gere outro na intranet.') from e
    except signing.BadSignature as e:
        raise LinkInvalido('Link de prévia inválido.') from e
    user = get_user_model().objects.filter(pk=dados.get('u'), is_active=True).first()
    if user is None:
        raise LinkInvalido('Link de prévia inválido.')
    return int(dados['i']), user


# O que a chamada interna herda da requisição de verdade. Sem isto o
# APIRequestFactory usa o host `testserver`, que o `ALLOWED_HOSTS` de produção
# recusa (DisallowedHost → 400), e os endereços absolutos sairiam errados.
_HERDADOS = ('HTTP_HOST', 'HTTP_X_FORWARDED_HOST', 'HTTP_X_FORWARDED_PROTO', 'HTTP_X_FORWARDED_PORT',
             'SERVER_NAME', 'SERVER_PORT', 'wsgi.url_scheme')


def _chamar(view, user, params=None, origem=None, **kwargs):
    extra = {k: origem.META[k] for k in _HERDADOS if origem is not None and k in origem.META}
    req = APIRequestFactory().get('/', params or {}, **extra)
    force_authenticate(req, user=user)
    resp = view(req, **kwargs)
    if resp.status_code >= 400:
        return None
    dados = resp.data
    # Algumas listas vêm paginadas; o site espera a lista pura.
    if isinstance(dados, dict) and 'results' in dados:
        dados = dados['results']
    return dados


def dados_da_previa(token, origem=None):
    """O pacote que o site precisa para montar o roteiro — o mesmo formato que o
    `carregarCru` do site monta no build."""
    from config_api.views import ExchangeRateViewSet
    from sitecontent.views import site_content
    from . import views as v

    itinerary_id, user = _ler_token(token)

    detalhe = _chamar(v.ItineraryViewSet.as_view({'get': 'retrieve'}), user, origem=origem, pk=itinerary_id)
    if detalhe is None:
        raise LinkInvalido('Roteiro não encontrado.')
    detalhe = dict(detalhe)
    detalhe.pop('published_data', None)

    lista = lambda vs, params: _chamar(vs.as_view({'get': 'list'}), user, params, origem) or []  # noqa: E731
    por_roteiro = {'itinerary': str(itinerary_id)}
    saidas = lista(v.ItineraryDepartureViewSet, por_roteiro)
    terrestres = lista(v.ItineraryTerrestreDepartureViewSet, por_roteiro)
    return {
        'detalhe': detalhe,
        'hoteis': lista(v.ItineraryHotelViewSet, por_roteiro),
        'saidas': saidas,
        'voosPorSaida': {s['id']: lista(v.ItineraryFlightViewSet, {'departure': str(s['id'])}) for s in saidas},
        'documentos': lista(v.ItineraryDocumentViewSet, por_roteiro),
        'barcos': lista(v.ItineraryBoatViewSet, por_roteiro),
        'terrestres': terrestres,
        'pernasPorSaida': {t['id']: lista(v.ItineraryTerrestreLegViewSet, {'departure': str(t['id'])}) for t in terrestres},
        # O que a página do roteiro lê de fora do roteiro: a cotação do dia e o
        # estilo de mapa padrão do site.
        'cambio': lista(ExchangeRateViewSet, {}),
        'site': _chamar(site_content, user, origem=origem) or {},
    }
