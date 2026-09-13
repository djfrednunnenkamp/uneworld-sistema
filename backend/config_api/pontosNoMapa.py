"""ONDE FICA CADA ESTADO, CADA PAÍS E CADA CONTINENTE.

A cidade tem coordenada no cadastro; estado, país e continente não têm nenhuma.
Isso bastou enquanto o mapa só mostrava cidade — e deixou de bastar quando a
lista de lugares ganhou a prévia no mapa (`PreviaDoLugarNoMapa`, no front): quem
passa o mouse num estado ou num país quer ver onde ele fica, igual.

Este módulo calcula esses pontos A PARTIR DAS CIDADES, uma vez, e grava. É a
única fonte que o catálogo tem — e é boa: um país é, para este fim, o lugar onde
estão as cidades dele.

O PONTO É A MÉDIA; O ZOOM VEM DO ESPALHAMENTO. Média para o centro, porque ela
aguenta o ponto solto melhor que o meio da caixa: o meio entre o Havaí e o Maine
cai no meio do continente, mas a caixa inteira obrigaria a um zoom que mostra
meio planeta.

E O ESPALHAMENTO É MEDIDO POR PERCENTIL, não pelo mínimo e máximo. A França tem
a Guiana Francesa; os Estados Unidos têm Alasca, Havaí e Guam. Pelo extremo, o
zoom de qualquer um dos dois seria "o mundo inteiro" — e a prévia não mostraria
nada. Cortando os dez por cento de cada ponta, sobra onde o país realmente está.
"""
from django.db.models import Avg, Count

from .models import ConfigCity, ConfigContinent, ConfigCountry, ConfigState

#: O zoom de cada tamanho de lugar, do maior espalhamento para o menor. O número
#: é o span em GRAUS entre os percentis; o segundo, o zoom do Leaflet.
ESCADA_DO_ZOOM = ((60, 2), (30, 3), (15, 4), (7, 5), (3, 6), (1.5, 7), (0.6, 8), (0, 9))

#: Quanto se corta de cada ponta antes de medir o espalhamento.
PONTA_DESCARTADA = 0.10


def _zoom(span):
    for limite, zoom in ESCADA_DO_ZOOM:
        if span > limite:
            return zoom
    return 9


def _percentil(valores, p):
    if not valores:
        return None
    i = min(len(valores) - 1, max(0, int(round(p * (len(valores) - 1)))))
    return sorted(valores)[i]


def _ponto(latitudes, longitudes):
    """Centro e zoom de um conjunto de pontos, ou `None` se não houver nenhum."""
    if not latitudes:
        return None
    lat = sum(latitudes) / len(latitudes)
    lon = sum(longitudes) / len(longitudes)
    span = max(
        (_percentil(latitudes, 1 - PONTA_DESCARTADA) - _percentil(latitudes, PONTA_DESCARTADA)),
        (_percentil(longitudes, 1 - PONTA_DESCARTADA) - _percentil(longitudes, PONTA_DESCARTADA)),
    )
    return round(lat, 5), round(lon, 5), _zoom(span)


def preencher_coordenadas(linhas, ao_vivo=None, lote=2000):
    """A COORDENADA DAS CIDADES QUE NÃO TÊM — e são as que mais importam.

    O catálogo tem 138 mil cidades sem coordenada nenhuma: são as ANTIGAS, as
    que entraram antes de o planeta ser importado. E elas não são um canto
    esquecido do cadastro — são Xangai, Pequim, Istambul, Cidade do México,
    Bombaim, Porto, Porto Velho, Porto Seguro. Exatamente as que aparecem nos
    roteiros.

    Sem coordenada, a prévia no mapa não abre para nenhuma delas — e, pior, o
    mapa da cidade anterior ficava na tela apontando para o lugar errado.

    A REGRA É A MESMA DA POPULAÇÃO (ver `populacaoDaFonte`): vale o nome
    PRINCIPAL e o nome ANTERIOR (a linha `fonte='renomeacao'`, que é o catálogo
    dizendo "isto aqui era Shanghai"), e só quando ele aponta para UM ÚNICO
    lugar naquele país. Nome que serve a dois lugares não diz de qual se trata,
    e pôr a cidade no lugar errado no mapa é pior que não pô-la.
    """
    from .models import ConfigPlaceName
    from .textsearch import normalize_text

    por_nome = {}
    for c in linhas:
        if len(c) < 15 or c[6] != 'P':
            continue
        sigla = (c[8] or '').upper()
        try:
            lugar = (round(float(c[4]), 5), round(float(c[5]), 5))
        except (TypeError, ValueError):
            continue
        for nome in (c[1], c[2]):
            por_nome.setdefault((sigla, normalize_text(nome)), set()).add(lugar)

    siglas = {i: (c or '').upper() for i, c in
              ConfigState.objects.values_list('id', 'country__code')}
    nome_anterior = dict(ConfigPlaceName.objects.filter(city__isnull=False, fonte='renomeacao')
                         .values_list('city_id', 'name_ascii'))

    conta = {'sem_coordenada': 0, 'preenchidas': 0}
    pendentes = []

    def gravar():
        if pendentes:
            ConfigCity.objects.bulk_update(pendentes, ['latitude', 'longitude'], batch_size=1000)
        pendentes.clear()

    for cidade in (ConfigCity.objects.filter(latitude__isnull=True)
                   .only('id', 'state_id', 'name_ascii').iterator(chunk_size=5000)):
        conta['sem_coordenada'] += 1
        sigla = siglas.get(cidade.state_id, '')
        for nome in (cidade.name_ascii, nome_anterior.get(cidade.id)):
            lugares = por_nome.get((sigla, nome), ()) if nome else ()
            if len(lugares) == 1:
                cidade.latitude, cidade.longitude = next(iter(lugares))
                pendentes.append(cidade)
                conta['preenchidas'] += 1
                break
        if len(pendentes) >= lote:
            gravar()
        if ao_vivo and conta['sem_coordenada'] % 20000 == 0:
            ao_vivo(conta['sem_coordenada'])
    gravar()
    return conta


def calcular(ao_vivo=None):
    """Calcula e grava os pontos dos três níveis. Devolve o que mudou."""
    conta = {'estados': 0, 'paises': 0, 'continentes': 0}

    # ── ESTADOS: das cidades, com uma consulta só por estado agregado ────────
    #
    # A média sai do banco; o espalhamento precisa dos valores, e puxar 3,4
    # milhões de coordenadas para a memória seria um giga de RAM num servidor
    # que está atendendo gente. Então o zoom do estado vem da caixa dele (um
    # estado não tem território solto do outro lado do mundo), e só país e
    # continente — que têm — usam percentil.
    from django.db.models import Max, Min
    porEstado = (ConfigCity.objects.filter(latitude__isnull=False)
                 .values('state_id')
                 .annotate(lat=Avg('latitude'), lon=Avg('longitude'),
                           latMin=Min('latitude'), latMax=Max('latitude'),
                           lonMin=Min('longitude'), lonMax=Max('longitude'),
                           n=Count('id')))
    estados, dePais = [], {}
    for linha in porEstado.iterator(chunk_size=2000):
        span = max(linha['latMax'] - linha['latMin'], linha['lonMax'] - linha['lonMin'])
        estados.append(ConfigState(id=linha['state_id'], latitude=round(linha['lat'], 5),
                                   longitude=round(linha['lon'], 5), zoom=_zoom(span)))
    if estados:
        ConfigState.objects.bulk_update(estados, ['latitude', 'longitude', 'zoom'], batch_size=1000)
        conta['estados'] = len(estados)
    if ao_vivo:
        ao_vivo('estados', conta['estados'])

    # ── PAÍSES: dos pontos dos estados ───────────────────────────────────────
    for country_id, lat, lon in (ConfigState.objects.filter(latitude__isnull=False)
                                 .values_list('country_id', 'latitude', 'longitude')):
        dePais.setdefault(country_id, ([], []))
        dePais[country_id][0].append(lat)
        dePais[country_id][1].append(lon)
    paises, deContinente = [], {}
    for country_id, (lats, lons) in dePais.items():
        ponto = _ponto(lats, lons)
        if ponto:
            paises.append(ConfigCountry(id=country_id, latitude=ponto[0],
                                        longitude=ponto[1], zoom=ponto[2]))
    if paises:
        ConfigCountry.objects.bulk_update(paises, ['latitude', 'longitude', 'zoom'], batch_size=500)
        conta['paises'] = len(paises)
    if ao_vivo:
        ao_vivo('países', conta['paises'])

    # ── CONTINENTES: dos pontos dos países ───────────────────────────────────
    for continent_id, lat, lon in (ConfigCountry.objects
                                   .filter(latitude__isnull=False, continent__isnull=False)
                                   .values_list('continent_id', 'latitude', 'longitude')):
        deContinente.setdefault(continent_id, ([], []))
        deContinente[continent_id][0].append(lat)
        deContinente[continent_id][1].append(lon)
    continentes = []
    for continent_id, (lats, lons) in deContinente.items():
        ponto = _ponto(lats, lons)
        if ponto:
            continentes.append(ConfigContinent(id=continent_id, latitude=ponto[0],
                                               longitude=ponto[1], zoom=ponto[2]))
    if continentes:
        ConfigContinent.objects.bulk_update(continentes, ['latitude', 'longitude', 'zoom'])
        conta['continentes'] = len(continentes)
    if ao_vivo:
        ao_vivo('continentes', conta['continentes'])
    return conta


def faltam():
    """Quantos estados ainda não têm ponto — o sinal barato que decide se roda."""
    return (ConfigState.objects.filter(latitude__isnull=True)
            .filter(cities__latitude__isnull=False).distinct().count())
