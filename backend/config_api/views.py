import csv
import io
import re
import requests
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.db.models import Q, Count
from django.http import StreamingHttpResponse, HttpResponse, Http404
from django.shortcuts import get_object_or_404
from rest_framework import viewsets, status
from rest_framework.decorators import action, api_view, permission_classes, parser_classes
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import IsAuthenticated, IsAdminUser, AllowAny
from rest_framework.response import Response
from rest_framework import serializers
from rest_framework.parsers import MultiPartParser, FormParser, JSONParser
from .models import (ConfigProfession, ConfigSpecialNeed, ConfigAllergy, ConfigLanguage, ConfigCountry, ConfigState,
                     ConfigCopyPreset,
                     ConfigCity, ConfigVaccine, ConfigGender, ConfigProfCard,
                     CustomDocType, CustomDocField, CustomDocFieldOption,
                     ConfigAccommodation, ConfigShipCabin, Airport, Airline,
                     BusMap, BusMapRow, BusMapMedia, SystemSettings, PermissionProfile, ContractClause, TermsAndConditions,
                     InsuranceSteps,
                     OperatingCompany, ConfigPaymentMethod, ConfigPaymentPlan, ConfigExchangeRate,
                     ConfigPricingSkeleton, ConfigPricingSkeletonItem,
                     ConfigItineraryCategory, ConfigContinent,
                     ConfigMaritimeCompany, ConfigCurrency, ConfigCostCategory, ConfigBank, ConfigBankAccountType,
                     AIPrompt,
                     ConfigFlightSegment, ConfigFlightClass,
                     ConfigInclusion, ConfigSpecialDate, ConfigBoatSector,
                     ConfigHotel, ConfigHotelCategory, ConfigHotelMedia, ConfigBoat, ConfigBoatMedia,
                     ConfigTerrestreCompany, DocumentTemplateConfig, ConfigJobRole, ConfigTeam,
                     ReservationSettings, PaymentSettings, AIConnector,
                     CardBrand, PaymentGateway, GatewayFee,
    ConfigTrainingCategory, ConfigSpeaker,
)
from config_api.nomesDeLugar import ids_com_nome_exato, ids_que_casam
from users_api.permissions import IsSuperUser, RequirePermission
from core.soft_delete import SoftDeleteViewSetMixin
# Busca de catálogo sem acento e com várias palavras (ver core/search.py).
from core.search import busca_de_catalogo
from dashboard.jobs import run_job


def _settings_perm(perm_base, extra_write=None, action_perms=None):
    """Factory de get_permissions para ViewSets de configurações com permissões granulares.

    action_perms: {nome_da_action: sufixo} — exige '{perm_base}_{sufixo}' para essa action
    específica, em vez do '_edit' genérico (ex: 'import_default' -> 'import_web')."""
    write_set = frozenset(['create', 'update', 'partial_update'] + (extra_write or []))
    action_perms = action_perms or {}

    def get_permissions(self):
        if self.action in action_perms:
            return [RequirePermission('manage_settings', f'{perm_base}_{action_perms[self.action]}')()]
        if self.action == 'destroy':
            return [RequirePermission('manage_settings', perm_base, f'{perm_base}_delete')()]
        if self.action in write_set:
            return [RequirePermission('manage_settings', perm_base, f'{perm_base}_edit')()]
        return [IsAuthenticated()]

    return get_permissions


# ── Exportação/Importação global de Países → Estados → Cidades ────────────

@api_view(['POST'])
@permission_classes([IsAuthenticated])
def geo_analyze(request):
    """
    Analisa linhas do CSV sem gravar nada.
    Input:  { rows: [{continente, pais, estado, cidade}, ...] }
    Output: { rows: [{...row, status: 'new'|'exists'|'error', msg?}, ...] }
    """
    rows = request.data.get('rows', [])
    if not rows:
        return Response({'rows': []})

    # Carrega sets de existentes para comparação rápida
    existing_countries = set(ConfigCountry.objects.values_list('name', flat=True))

    # Para estados: {(country_name, state_name)}
    existing_states = set(
        ConfigState.objects.select_related('country')
        .values_list('country__name', 'name')
    )

    # Para cidades: {(state__country__name, state__name, city__name)}
    existing_cities = set(
        ConfigCity.objects.select_related('state__country')
        .values_list('state__country__name', 'state__name', 'name')
    )

    result = []
    for row in rows:
        pais   = (row.get('pais')   or '').strip()
        estado = (row.get('estado') or '').strip()
        cidade = (row.get('cidade') or '').strip()

        if not pais:
            result.append({**row, 'status': 'error', 'msg': 'País em branco'})
            continue

        if cidade:
            if not estado:
                result.append({**row, 'status': 'error', 'msg': 'Cidade sem estado'})
            elif (pais, estado, cidade) in existing_cities:
                result.append({**row, 'status': 'exists'})
            else:
                result.append({**row, 'status': 'new'})
        elif estado:
            if (pais, estado) in existing_states:
                result.append({**row, 'status': 'exists'})
            else:
                result.append({**row, 'status': 'new'})
        else:
            if pais in existing_countries:
                result.append({**row, 'status': 'exists'})
            else:
                result.append({**row, 'status': 'new'})

    return Response({'rows': result})


def _bulk_delete_ids(model, ids, chunk=1000):
    """Apaga por id em lotes (evita IN gigante) e soma só os do próprio model
    (ignora contagem de cascatas, que já são tratadas na ordem de exclusão)."""
    total = 0
    label = model._meta.label
    for i in range(0, len(ids), chunk):
        _, per_model = model.objects.filter(pk__in=ids[i:i + chunk]).delete()
        total += per_model.get(label, 0)
    return total


def _bulk_upsert_geo(rows, mode='merge'):
    """Importa continentes→países→estados→cidades em POUCOS queries.

    Substitui o get_or_create linha-a-linha (2 queries/linha) por bulk_create/
    bulk_update em lote dentro de UMA transação — não trava o event-loop do Daphne.

    rows: iterável de dicts com chaves continente/pais/estado/cidade.
    mode: 'merge'   → adiciona os que faltam, mantém os existentes
          'replace' → adiciona os que faltam + apaga do banco o que NÃO está no CSV
          'delete'  → apaga do banco o que está no CSV
    Retorna (counts, deleted). ATENÇÃO: bulk_create pula o save(), então name_ascii
    da cidade é computado aqui à mão.
    """
    from .textsearch import normalize_text

    counts  = {'countries': 0, 'states': 0, 'cities': 0, 'rows': 0}
    deleted = {'countries': 0, 'states': 0, 'cities': 0}

    csv_countries = set()          # {pais}
    csv_states    = set()          # {(pais, estado)}
    csv_cities    = set()          # {(pais, estado, cidade)}
    country_continent = {}         # pais -> primeiro continente não-vazio visto

    for row in rows:
        counts['rows'] += 1
        continente = (row.get('continente') or '').strip()
        pais   = (row.get('pais')   or '').strip()
        estado = (row.get('estado') or '').strip()
        cidade = (row.get('cidade') or '').strip()
        if not pais:
            continue
        csv_countries.add(pais)
        if continente and pais not in country_continent:
            country_continent[pais] = continente
        if estado:
            csv_states.add((pais, estado))
        if estado and cidade:
            csv_cities.add((pais, estado, cidade))

    with transaction.atomic():
        if mode == 'delete':
            _geo_delete_from_csv(csv_states, csv_cities, deleted)
            return counts, deleted

        # ── Continentes ─────────────────────────────────────────
        continent_names = {c for c in country_continent.values() if c}
        continent_map = {c.name: c for c in ConfigContinent.objects.filter(name__in=continent_names)}
        missing = continent_names - set(continent_map)
        if missing:
            ConfigContinent.objects.bulk_create([ConfigContinent(name=n) for n in missing])
            continent_map = {c.name: c for c in ConfigContinent.objects.filter(name__in=continent_names)}

        # ── Países (name é unique) ──────────────────────────────
        country_map = {c.name: c for c in ConfigCountry.objects.filter(name__in=csv_countries)}
        missing_countries = csv_countries - set(country_map)
        if missing_countries:
            ConfigCountry.objects.bulk_create([
                ConfigCountry(name=name, continent=continent_map.get(country_continent.get(name, '')))
                for name in missing_countries
            ])
            counts['countries'] = len(missing_countries)
            for c in ConfigCountry.objects.filter(name__in=missing_countries):
                country_map[c.name] = c
        # Preenche continente em países que já existiam mas estavam sem
        to_update = []
        for name, obj in country_map.items():
            cont = continent_map.get(country_continent.get(name, ''))
            if cont and not obj.continent_id:
                obj.continent = cont
                to_update.append(obj)
        if to_update:
            ConfigCountry.objects.bulk_update(to_update, ['continent'])

        # ── Estados (unique_together country+name) ──────────────
        country_ids = {country_map[p].id for (p, _s) in csv_states if p in country_map}
        existing_states = {(st.country_id, st.name)
                           for st in ConfigState.objects.filter(country_id__in=country_ids)}
        to_create, seen = [], set()
        for (pais, estado) in csv_states:
            country = country_map.get(pais)
            if not country:
                continue
            key = (country.id, estado)
            if key in existing_states or key in seen:
                continue
            seen.add(key)
            to_create.append(ConfigState(country=country, name=estado))
        if to_create:
            ConfigState.objects.bulk_create(to_create)
            counts['states'] = len(to_create)
        state_map = {(st.country_id, st.name): st
                     for st in ConfigState.objects.filter(country_id__in=country_ids)}

        # ── Cidades (unique_together state+name; name_ascii à mão) ──
        state_ids = set()
        for (pais, estado, _c) in csv_cities:
            country = country_map.get(pais)
            st = state_map.get((country.id, estado)) if country else None
            if st:
                state_ids.add(st.id)
        existing_cities = set(
            ConfigCity.objects.filter(state_id__in=state_ids).values_list('state_id', 'name'))
        to_create, seen = [], set()
        for (pais, estado, cidade) in csv_cities:
            country = country_map.get(pais)
            st = state_map.get((country.id, estado)) if country else None
            if not st:
                continue
            key = (st.id, cidade)
            if key in existing_cities or key in seen:
                continue
            seen.add(key)
            to_create.append(ConfigCity(state=st, name=cidade, name_ascii=normalize_text(cidade)))
        if to_create:
            ConfigCity.objects.bulk_create(to_create)
            counts['cities'] = len(to_create)

        if mode == 'replace':
            _geo_prune_replace(csv_countries, csv_states, csv_cities, deleted)

    return counts, deleted


def _geo_delete_from_csv(csv_states, csv_cities, deleted):
    """mode=delete: apaga do banco só o que está no CSV (cidades e estados sem cidade)."""
    city_ids = list(
        ConfigCity.objects
        .filter(state__country__name__in={p for p, _s, _c in csv_cities})
        .values_list('id', 'state__country__name', 'state__name', 'name'))
    del_ids = [cid for (cid, cn, sn, ciname) in city_ids if (cn, sn, ciname) in csv_cities]
    deleted['cities'] += _bulk_delete_ids(ConfigCity, del_ids)

    only_states = csv_states - {(p, s) for p, s, _ in csv_cities}
    st_rows = ConfigState.objects.filter(
        country__name__in={p for p, _s in only_states}).values_list('id', 'country__name', 'name')
    del_st = [sid for (sid, cn, sn) in st_rows if (cn, sn) in only_states]
    deleted['states'] += _bulk_delete_ids(ConfigState, del_st)


def _geo_prune_replace(csv_countries, csv_states, csv_cities, deleted):
    """mode=replace: apaga o que NÃO está no CSV, em lote (cidades → estados → países).
    A ordem garante que cascatas não recontem (uma cidade fora do CSV já foi apagada
    antes do estado/país que a continha)."""
    del_city = [cid for (cid, cn, sn, ciname) in
                ConfigCity.objects.values_list('id', 'state__country__name', 'state__name', 'name')
                if (cn, sn, ciname) not in csv_cities]
    deleted['cities'] += _bulk_delete_ids(ConfigCity, del_city)

    del_state = [sid for (sid, cn, sn) in
                 ConfigState.objects.values_list('id', 'country__name', 'name')
                 if (cn, sn) not in csv_states]
    deleted['states'] += _bulk_delete_ids(ConfigState, del_state)

    del_country = [cid for (cid, name) in ConfigCountry.objects.values_list('id', 'name')
                   if name not in csv_countries]
    deleted['countries'] += _bulk_delete_ids(ConfigCountry, del_country)


def _log_importacao_geo(counts, deleted=None, origem='CSV', mode='merge'):
    """Importar países/estados/cidades grava em lote (bulk_create/bulk_update), e
    lote não dispara signal: 300 cidades novas não deixavam rastro nenhum. Uma
    linha de log por importação, com os números — logar 300 eventos seria pior
    que não logar, porque afogaria o resto do dia."""
    from audit.tracking import log_event
    mudou = {k: v for k, v in (counts or {}).items() if k != 'rows' and v}
    apagados = {k: v for k, v in (deleted or {}).items() if v}
    if not mudou and not apagados:
        return
    rotulos = {'countries': 'Países', 'states': 'Estados', 'cities': 'Cidades', 'continents': 'Continentes'}
    changes = {rotulos.get(k, k): {'antes': '—', 'depois': f'{v} criado(s)'} for k, v in mudou.items()}
    changes.update({rotulos.get(k, k) + ' apagados': {'antes': f'{v}', 'depois': '0'} for k, v in apagados.items()})
    changes['Origem'] = f'{origem} (modo: {mode})'
    log_event('import', model_name='ConfigCountry', model_label='Países, estados e cidades',
              object_id='', object_repr='Importação de geografia', changes=changes)


@api_view(['POST'])
@permission_classes([RequirePermission('manage_settings', 'settings_countries', 'settings_countries_edit')])
def geo_import_action(request):
    """
    Executa a importação com um modo específico.
    mode=merge   → adiciona novos, mantém existentes
    mode=replace → adiciona novos + apaga do banco o que NÃO está no CSV
    mode=delete  → apaga do banco tudo que está no CSV
    Input: { mode, rows: [{pais, estado, cidade}, ...] }
    """
    mode = request.data.get('mode', 'merge')
    rows = request.data.get('rows', [])
    counts, deleted = _bulk_upsert_geo(rows, mode=mode)
    _log_importacao_geo(counts, deleted, origem='Importação da tela', mode=mode)
    return Response({'created': counts, 'deleted': deleted})


@api_view(['GET'])
@permission_classes([RequirePermission('manage_settings', 'settings_csv_export', 'settings_countries_export')])
def geo_export(request):
    """
    Exporta todos os continentes, países, estados e cidades em um único CSV:
    continente,pais,estado,cidade
    """
    def rows():
        yield 'continente,pais,estado,cidade\n'
        for country in ConfigCountry.objects.select_related('continent').prefetch_related('states__cities').order_by('name'):
            continente = country.continent.name if country.continent_id else ''
            states = list(country.states.all())
            if not states:
                yield f'"{_esc(continente)}","{_esc(country.name)}",,\n'
                continue
            for state in states:
                cities = list(state.cities.all())
                if not cities:
                    yield f'"{_esc(continente)}","{_esc(country.name)}","{_esc(state.name)}",\n'
                    continue
                for city in cities:
                    yield f'"{_esc(continente)}","{_esc(country.name)}","{_esc(state.name)}","{_esc(city.name)}"\n'

    response = StreamingHttpResponse(rows(), content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = 'attachment; filename="paises_estados_cidades.csv"'
    return response


def _esc(s):
    return (s or '').replace('"', '""')


# Region (inglês, vem da API mledoze/countries) → nome do continente em português.
REGION_TO_CONTINENT = {
    'Africa': 'África', 'Americas': 'Américas', 'Asia': 'Ásia',
    'Europe': 'Europa', 'Oceania': 'Oceania', 'Antarctic': 'Antártida',
}


def _get_continent(name):
    name = (name or '').strip()
    if not name:
        return None
    obj, _ = ConfigContinent.objects.get_or_create(name=name)
    return obj


@api_view(['POST'])
@permission_classes([RequirePermission('manage_settings', 'settings_countries', 'settings_countries_edit')])
def geo_import(request):
    """
    Importa CSV com colunas: continente,pais,estado,cidade
    Cria continentes/países/estados/cidades que não existem ainda.
    """
    f = request.FILES.get('file')
    if not f:
        return Response({'error': 'Arquivo não enviado.'}, status=400)

    content   = f.read().decode('utf-8-sig')
    reader    = csv.DictReader(io.StringIO(content))

    # aceita variações de cabeçalho
    fieldnames = [n.lower().strip() for n in (reader.fieldnames or [])]
    col_continent = next((n for n in reader.fieldnames or [] if n.lower().strip() in ('continente', 'continent')), None)
    col_country = next((n for n in reader.fieldnames or [] if n.lower().strip() in ('pais', 'país', 'country')), None)
    col_state   = next((n for n in reader.fieldnames or [] if n.lower().strip() in ('estado', 'state')), None)
    col_city    = next((n for n in reader.fieldnames or [] if n.lower().strip() in ('cidade', 'city')), None)

    if not col_country:
        return Response({'error': 'Coluna "pais" não encontrada.'}, status=400)

    # Normaliza para as chaves do helper (continente/pais/estado/cidade) e delega
    # ao bulk-upsert em lote — nada de get_or_create por linha (travava o Daphne).
    rows = ({
        'continente': (row.get(col_continent) or '') if col_continent else '',
        'pais':       (row.get(col_country)   or ''),
        'estado':     (row.get(col_state)     or '') if col_state else '',
        'cidade':     (row.get(col_city)      or '') if col_city  else '',
    } for row in reader)
    counts, _deleted = _bulk_upsert_geo(rows, mode='merge')
    _log_importacao_geo(counts, origem='Arquivo CSV')

    return Response({
        'rows':      counts['rows'],
        'countries': counts['countries'],
        'states':    counts['states'],
        'cities':    counts['cities'],
    })


class ProfessionSerializer(serializers.ModelSerializer):
    class Meta:
        model = ConfigProfession
        fields = ['id', 'name']

class LanguageSerializer(serializers.ModelSerializer):
    class Meta:
        model = ConfigLanguage
        fields = ['id', 'name']

class StateSerializer(serializers.ModelSerializer):
    city_count   = serializers.SerializerMethodField()
    country_name = serializers.CharField(source='country.name', read_only=True)
    # O ID do país vem junto: quem escolhe um estado num formulário precisa
    # preencher o país sozinho a partir dele, sem uma segunda consulta (é o que
    # o seletor de lugar do fornecedor faz).
    country      = serializers.IntegerField(source='country_id', read_only=True)
    class Meta:
        model  = ConfigState
        # `latitude`/`longitude`/`zoom`: o ponto no mapa, calculado das cidades
        # (`config_api/pontosNoMapa.py`). É o que abre a prévia ao passar o
        # mouse na lista, no front.
        fields = ['id', 'name', 'code', 'city_count', 'country', 'country_name',
                  'latitude', 'longitude', 'zoom']
    def get_city_count(self, obj):
        c = getattr(obj, 'city_count_a', None)   # annotate no viewset evita N+1
        return c if c is not None else obj.cities.count()

class CountrySerializer(serializers.ModelSerializer):
    state_count    = serializers.SerializerMethodField()
    continent_name = serializers.CharField(source='continent.name', read_only=True, default=None)
    class Meta:
        model = ConfigCountry
        fields = ['id', 'name', 'code', 'continent', 'continent_name', 'state_count',
                  'latitude', 'longitude', 'zoom']
    def get_state_count(self, obj):
        c = getattr(obj, 'state_count_a', None)   # annotate no viewset evita N+1
        return c if c is not None else obj.states.count()


class ProfessionViewSet(viewsets.ModelViewSet):
    queryset = ConfigProfession.objects.all()
    serializer_class = ProfessionSerializer
    pagination_class = None
    get_permissions = _settings_perm('settings_professions', action_perms={'import_default': 'import_web'})

    @action(detail=False, methods=['post'], url_path='import')
    def import_default(self, request):
        URL_CSV  = 'https://raw.githubusercontent.com/okfn-brasil/datasets-br-cbo/master/data/lista_canonicos.csv'
        URL_JSON = 'https://raw.githubusercontent.com/lucassmacedo/cbo-brasil/master/json/CBO2002%20-%20Ocupacao.json'

        def task(progress):
            progress(0, 1)
            names = set()
            try:
                r = requests.get(URL_CSV, timeout=20)
                if r.ok:
                    for line in r.text.split('\n')[1:]:
                        line = line.strip()
                        if not line:
                            continue
                        comma = line.index(',') if ',' in line else -1
                        name = line[comma + 1:].replace('\r', '').strip()
                        if name:
                            names.add(name)
            except Exception:
                pass
            try:
                r = requests.get(URL_JSON, timeout=20)
                if r.ok:
                    for item in r.json():
                        if item.get('name'):
                            names.add(item['name'].strip())
            except Exception:
                pass
            if not names:
                raise RuntimeError('Não foi possível importar. Verifique sua conexão.')
            sorted_names = sorted(names)
            total = len(sorted_names)
            before = ConfigProfession.objects.count()
            CHUNK = 200
            for i in range(0, total, CHUNK):
                chunk = sorted_names[i:i + CHUNK]
                ConfigProfession.objects.bulk_create(
                    [ConfigProfession(name=n) for n in chunk], ignore_conflicts=True)
                progress(min(i + CHUNK, total), total)
            after = ConfigProfession.objects.count()
            return {'total': after, 'created': after - before}

        job_id = run_job('professions', 'Profissões', task)
        return Response({'job_id': job_id}, status=status.HTTP_202_ACCEPTED)


class LanguageViewSet(viewsets.ModelViewSet):
    queryset = ConfigLanguage.objects.all()
    serializer_class = LanguageSerializer
    pagination_class = None
    get_permissions = _settings_perm('settings_languages', action_perms={'import_default': 'import_web'})

    @action(detail=False, methods=['post'], url_path='import')
    def import_default(self, request):
        DEFAULT = [
            'Afrikaans','Albanês','Alemão','Amárico','Árabe','Aramaico','Armênio',
            'Azerbaijano','Basco','Bengalês','Bielorrusso','Birmanês','Bósnio',
            'Búlgaro','Catalão','Cazaque','Chinês (Cantonês)','Chinês (Mandarim)',
            'Cingalês','Coreano','Croata','Curdo','Dinamarquês','Eslovaco','Esloveno',
            'Espanhol','Estoniano','Filipino','Finlandês','Francês','Galego',
            'Georgiano','Grego','Gujarati','Hausa','Hebraico','Hindi','Holandês',
            'Húngaro','Igbo','Indonésio','Inglês','Islandês','Italiano','Japonês',
            'Javanês','Khmer','Laociano','Letão','Lituano','Macedônio','Malaio',
            'Malaiala','Maltês','Maori','Marata','Mongol','Nepalês','Norueguês',
            'Persa','Polonês','Português','Português (Portugal)','Romeno','Russo',
            'Sérvio','Somali','Sueco','Suaíli','Tagalo','Tailandês','Tâmil',
            'Tcheco','Télugu','Turco','Ucraniano','Urdu','Uzbeque','Vietnamita',
            'Xhosa','Iorubá','Zulu',
        ]
        def task(progress):
            created = 0
            total = len(DEFAULT)
            for i, n in enumerate(DEFAULT, 1):
                if ConfigLanguage.objects.get_or_create(name=n)[1]:
                    created += 1
                progress(i, total)
            return {'total': ConfigLanguage.objects.count(), 'created': created}

        job_id = run_job('languages', 'Idiomas', task)
        return Response({'job_id': job_id}, status=status.HTTP_202_ACCEPTED)


class CountryViewSet(viewsets.ModelViewSet):
    # `select_related` do CONTINENTE junto com o `annotate` das contagens: o
    # serializer mostra `continent.name`, e sem isto cada país pedia o
    # continente dele numa consulta própria — 249 consultas para desenhar a
    # lista de países, uma por linha (medido em 03/10/2026).
    queryset = (ConfigCountry.objects.select_related('continent')
                .annotate(state_count_a=Count('states')))
    serializer_class = CountrySerializer
    pagination_class = None
    get_permissions = _settings_perm('settings_countries')

    # As AÇÕES DE IMPORTAR DA INTERNET saíram daqui (país, estado, cidade, a
    # cascata e o catálogo do GeoNames). Elas existiam para botões de uso ÚNICO
    # — encher o catálogo de lugares na primeira vez —, e esse trabalho passou a
    # acontecer sozinho quando o sistema sobe: ver
    # `manage.py preparar_catalogo_de_lugares`, chamado pelo `entrypoint.sh`.
    # Os comandos continuam existindo para quem quiser rodar à mão.




# ── Tipos de Documento ────────────────────────────────────────────────────

class DocFieldOptionSerializer(serializers.ModelSerializer):
    class Meta:
        model = CustomDocFieldOption
        fields = ['id', 'value', 'order']

class DocFieldSerializer(serializers.ModelSerializer):
    options = DocFieldOptionSerializer(many=True, read_only=True)
    class Meta:
        model = CustomDocField
        fields = ['id', 'key', 'label', 'field_type', 'subtype', 'required', 'order', 'options',
                  'charset', 'allow_spaces', 'text_case', 'max_length', 'pattern']

class DocTypeSerializer(serializers.ModelSerializer):
    fields = DocFieldSerializer(many=True, read_only=True)
    class Meta:
        model = CustomDocType
        fields = ['id', 'key', 'label', 'icon', 'color', 'order', 'is_active', 'two_sided', 'fields']


class DocTypeViewSet(viewsets.ModelViewSet):
    queryset = CustomDocType.objects.prefetch_related('fields__options').all()
    serializer_class = DocTypeSerializer
    pagination_class = None
    get_permissions = _settings_perm('settings_doc_types', ['seed'])

    @action(detail=False, methods=['post'], url_path='seed')
    def seed(self, request):
        """Popula com os tipos de documento padrão do sistema."""
        DEFAULTS = [
            {'key':'passport',   'label':'Passaporte',                'icon':'🛂','color':'#2e6db4','order':1,
             'fields':[
               {'key':'doc_number','label':'Número do passaporte','field_type':'text','required':True,'order':1},
               {'key':'issued_date','label':'Data de emissão','field_type':'date','required':True,'order':2},
               {'key':'expiry_date','label':'Validade','field_type':'date','required':True,'order':3},
               {'key':'issued_by','label':'País emissor','field_type':'country','required':True,'order':4},
             ]},
            {'key':'rg',         'label':'Carteira de Identidade (RG)','icon':'🪪','color':'#7c3aed','order':2,
             'fields':[
               {'key':'doc_number','label':'Número do RG','field_type':'text','required':True,'order':1},
               {'key':'issued_date','label':'Data de expedição','field_type':'date','required':True,'order':2},
               {'key':'expiry_date','label':'Validade','field_type':'date','required':False,'order':3},
             ]},
            {'key':'cnh',        'label':'Carteira de Motorista (CNH)','icon':'🚗','color':'#059669','order':3,
             'fields':[
               {'key':'doc_number','label':'Número da CNH','field_type':'text','required':True,'order':1},
               {'key':'issued_date','label':'Data de emissão','field_type':'date','required':True,'order':2},
               {'key':'expiry_date','label':'Validade','field_type':'date','required':True,'order':3},
             ]},
            {'key':'visa',       'label':'Visto',                     'icon':'✈️','color':'#0891b2','order':4,
             'fields':[
               {'key':'doc_number','label':'Número do visto','field_type':'text','required':True,'order':1},
               {'key':'issued_date','label':'Data de emissão','field_type':'date','required':True,'order':2},
               {'key':'expiry_date','label':'Validade','field_type':'date','required':True,'order':3},
               {'key':'issued_by','label':'País emissor','field_type':'country','required':True,'order':4},
             ]},
            {'key':'birth_cert', 'label':'Certidão de Nascimento',    'icon':'📄','color':'#b45309','order':5,
             'fields':[
               {'key':'doc_number','label':'Número do documento','field_type':'text','required':True,'order':1},
               {'key':'issued_date','label':'Data de emissão','field_type':'date','required':True,'order':2},
               {'key':'issued_by','label':'Cartório / Órgão','field_type':'text','required':True,'order':3},
             ]},
            {'key':'residence',  'label':'Comprovante de Residência', 'icon':'🏠','color':'#92400e','order':6,
             'fields':[
               {'key':'issued_date','label':'Data do comprovante','field_type':'date','required':True,'order':1},
               {'key':'issued_by','label':'Emissor','field_type':'text','required':True,'order':2},
             ]},
            {'key':'vaccine',    'label':'Vacina',                    'icon':'💉','color':'#0f766e','order':7,
             'fields':[
               {'key':'doc_number','label':'Nome da vacina','field_type':'text','required':True,'order':1},
               {'key':'issued_date','label':'Data da vacinação','field_type':'date','required':False,'order':2},
               {'key':'expiry_date','label':'Data de validade','field_type':'date','required':False,'order':3},
             ]},
            {'key':'prof_card',  'label':'Carteira Profissional',     'icon':'🪪','color':'#7c3aed','order':8,
             'fields':[
               {'key':'doc_number',  'label':'Nome da carteira','field_type':'prof_card','required':True, 'order':1},
               {'key':'issued_by',   'label':'Número / Registro','field_type':'text',    'required':True, 'order':2},
               {'key':'issued_date', 'label':'Data de emissão',  'field_type':'date',    'required':False,'order':3},
               {'key':'expiry_date', 'label':'Data de validade', 'field_type':'date',    'required':False,'order':4},
             ]},
            {'key':'other',      'label':'Outro documento',           'icon':'📎','color':'#475569','order':99,
             'fields':[
               {'key':'doc_number','label':'Número do documento','field_type':'text','required':False,'order':1},
               {'key':'issued_date','label':'Data de emissão','field_type':'date','required':False,'order':2},
               {'key':'expiry_date','label':'Validade','field_type':'date','required':False,'order':3},
             ]},
        ]
        created_types = 0
        for dt in DEFAULTS:
            fields_data = dt.pop('fields', [])
            obj, created = CustomDocType.objects.get_or_create(key=dt['key'], defaults=dt)
            if created:
                created_types += 1
            for fd in fields_data:
                CustomDocField.objects.get_or_create(doc_type=obj, key=fd['key'], defaults=fd)
        return Response({'created_types': created_types, 'total': CustomDocType.objects.count()})


class DocFieldViewSet(viewsets.ModelViewSet):
    serializer_class = DocFieldSerializer
    pagination_class = None

    def get_queryset(self):
        doc_type_id = self.request.query_params.get('doc_type_id')
        qs = CustomDocField.objects.prefetch_related('options').all()
        if doc_type_id:
            qs = qs.filter(doc_type_id=doc_type_id)
        return qs

    def get_permissions(self):
        if self.action == 'destroy':
            return [RequirePermission('manage_settings', 'settings_doc_types', 'settings_doc_types_delete')()]
        return [RequirePermission('manage_settings', 'settings_doc_types', 'settings_doc_types_edit')()]

    def perform_create(self, serializer):
        doc_type = get_object_or_404(CustomDocType, pk=self.request.data.get('doc_type_id'))
        serializer.save(doc_type=doc_type)


class DocFieldOptionViewSet(viewsets.ModelViewSet):
    serializer_class = DocFieldOptionSerializer
    pagination_class = None

    def get_queryset(self):
        field_id = self.request.query_params.get('field_id')
        qs = CustomDocFieldOption.objects.all()
        if field_id:
            qs = qs.filter(field_id=field_id)
        return qs

    def get_permissions(self):
        if self.action == 'destroy':
            return [RequirePermission('manage_settings', 'settings_doc_types', 'settings_doc_types_delete')()]
        return [RequirePermission('manage_settings', 'settings_doc_types', 'settings_doc_types_edit')()]

    def perform_create(self, serializer):
        field = get_object_or_404(CustomDocField, pk=self.request.data.get('field_id'))
        serializer.save(field=field)


class ProfCardSerializer(serializers.ModelSerializer):
    class Meta:
        model = ConfigProfCard
        fields = ['id', 'name']


class ProfCardViewSet(viewsets.ModelViewSet):
    queryset = ConfigProfCard.objects.all()
    serializer_class = ProfCardSerializer
    pagination_class = None
    get_permissions = _settings_perm('settings_prof_cards', action_perms={'import_default': 'import_web'})

    @action(detail=False, methods=['post'], url_path='import')
    def import_default(self, request):
        DEFAULT = [
            'CAU — Conselho de Arquitetura e Urbanismo',
            'CFM — Conselho Federal de Medicina',
            'CFO — Conselho Federal de Odontologia',
            'CFP — Conselho Federal de Psicologia',
            'COFECI — Conselho Federal de Corretores de Imóveis',
            'CONFEF — Conselho Federal de Educação Física',
            'COREN — Conselho Regional de Enfermagem',
            'CRBIO — Conselho Regional de Biologia',
            'CRBM — Conselho Regional de Biomedicina',
            'CRC — Conselho Regional de Contabilidade',
            'CRECI — Conselho Regional de Corretores de Imóveis',
            'CREF — Conselho Regional de Educação Física',
            'CREFITO — Conselho Regional de Fisioterapia e Terapia Ocupacional',
            'CREFONO — Conselho Regional de Fonoaudiologia',
            'CREA — Conselho Regional de Engenharia e Agronomia',
            'CRF — Conselho Regional de Farmácia',
            'CRM — Conselho Regional de Medicina',
            'CRN — Conselho Regional de Nutricionistas',
            'CRO — Conselho Regional de Odontologia',
            'CRP — Conselho Regional de Psicologia',
            'CTPS — Carteira de Trabalho e Previdência Social',
            'OAB — Ordem dos Advogados do Brasil',
            'Registro de Classe (geral)',
        ]
        def task(progress):
            created = 0
            total = len(DEFAULT)
            for i, n in enumerate(DEFAULT, 1):
                if ConfigProfCard.objects.get_or_create(name=n)[1]:
                    created += 1
                progress(i, total)
            return {'total': ConfigProfCard.objects.count(), 'created': created}

        job_id = run_job('prof_cards', 'Carteiras', task)
        return Response({'job_id': job_id}, status=status.HTTP_202_ACCEPTED)


class GenderSerializer(serializers.ModelSerializer):
    class Meta:
        model = ConfigGender
        fields = ['id', 'name']


class GenderViewSet(viewsets.ModelViewSet):
    queryset = ConfigGender.objects.all()
    serializer_class = GenderSerializer
    pagination_class = None
    get_permissions = _settings_perm('settings_genders')


class SpecialNeedSerializer(serializers.ModelSerializer):
    class Meta:
        model = ConfigSpecialNeed
        fields = ['id', 'name']


class SpecialNeedViewSet(viewsets.ModelViewSet):
    queryset = ConfigSpecialNeed.objects.all()
    serializer_class = SpecialNeedSerializer
    pagination_class = None
    get_permissions = _settings_perm('settings_special_needs')


class AllergySerializer(serializers.ModelSerializer):
    class Meta:
        model = ConfigAllergy
        fields = ['id', 'name']


class AllergyViewSet(viewsets.ModelViewSet):
    queryset = ConfigAllergy.objects.all()
    serializer_class = AllergySerializer
    pagination_class = None
    get_permissions = _settings_perm('settings_allergies')


class CopyPresetSerializer(serializers.ModelSerializer):
    class Meta:
        model = ConfigCopyPreset
        fields = ['id', 'name', 'fields', 'totals', 'format', 'order']

    # As chaves vêm do catálogo do FRONT e mudam com a tela. O servidor limpa
    # (tipo, tamanho, repetidas) mas não confere contra lista nenhuma: recusar
    # uma chave que sumiu faria um deploy do front esvaziar os presets — o
    # pop-up ignora o que não conhece, que é o comportamento certo.
    MAX_CHAVES = 120

    def _chaves(self, valor):
        if not isinstance(valor, list):
            raise serializers.ValidationError('Formato inválido.')
        limpas = []
        for x in valor:
            if isinstance(x, str) and 0 < len(x) <= 60 and x not in limpas:
                limpas.append(x)
        return limpas[:self.MAX_CHAVES]

    def validate_fields(self, value):
        return self._chaves(value)

    def validate_totals(self, value):
        return self._chaves(value)

    def validate(self, attrs):
        """Preset que não copia nada não é preferência, é lixo — e na barra do
        pop-up ele seria um botão que não faz nada."""
        campos = attrs.get('fields', getattr(self.instance, 'fields', None) or [])
        totais = attrs.get('totals', getattr(self.instance, 'totals', None) or [])
        if not campos and not totais:
            raise serializers.ValidationError(
                {'fields': 'Escolha ao menos um campo ou um total para o preset copiar.'})
        return attrs


class CopyPresetViewSet(viewsets.ModelViewSet):
    """Os presets de cópia da OPERADORA (ver o model). Leitura para qualquer
    usuário autenticado: quem copia a lista precisa vê-los, e eles não contêm
    dado de ninguém — são só nomes de campo."""
    queryset = ConfigCopyPreset.objects.all()
    serializer_class = CopyPresetSerializer
    pagination_class = None
    get_permissions = _settings_perm('settings_copy_presets')


class ItineraryCategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = ConfigItineraryCategory
        fields = ['id', 'name']


class ItineraryCategoryViewSet(viewsets.ReadOnlyModelViewSet):
    """DUAS opções, e só: Internacional e Nacional (migração 0163).

    Era cadastro livre, e virou o que todo cadastro livre vira — "Lucho",
    "luchofffff", nomes de teste ao lado dos dois valores que a operação usa. A
    categoria responde uma pergunta de duas respostas (a viagem sai do país ou
    não), então saiu de Configurações e a lista aqui é só de LEITURA: o
    formulário do roteiro continua escolhendo entre as duas, e ninguém inventa
    uma terceira por API depois que a tela sumiu.

    Ler continua liberado para quem pode ver roteiro (é uma lista de duas
    palavras); o que não existe mais é criar, editar e apagar.
    """
    queryset = ConfigItineraryCategory.objects.all()
    serializer_class = ItineraryCategorySerializer
    pagination_class = None


# ── Listas do Roteiro: Companhias Marítimas, Moedas ──

class MaritimeCompanySerializer(serializers.ModelSerializer):
    class Meta:
        model = ConfigMaritimeCompany
        fields = ['id', 'name', 'website']


class MaritimeCompanyViewSet(viewsets.ModelViewSet):
    queryset = ConfigMaritimeCompany.objects.all()
    serializer_class = MaritimeCompanySerializer
    pagination_class = None
    get_permissions = _settings_perm('settings_maritime_companies')


class CurrencySerializer(serializers.ModelSerializer):
    # Declarado explícito para NÃO herdar o RegexValidator do model (que roda antes
    # de validate_code e barraria minúsculas) — aqui normalizo p/ maiúsculas primeiro.
    code = serializers.CharField(max_length=3)

    class Meta:
        model = ConfigCurrency
        fields = ['id', 'code', 'name', 'symbol']

    def validate_code(self, v):
        v = (v or '').strip().upper()
        if len(v) != 3 or not v.isalpha():
            raise serializers.ValidationError('Use o código ISO-4217 com 3 letras (ex.: USD).')
        qs = ConfigCurrency.objects.filter(code=v)
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError('Já existe uma moeda com este código.')
        return v


class CurrencyViewSet(viewsets.ModelViewSet):
    queryset = ConfigCurrency.objects.all()
    serializer_class = CurrencySerializer
    pagination_class = None
    get_permissions = _settings_perm('settings_currencies')


class AIPromptSerializer(serializers.ModelSerializer):
    updated_by_name = serializers.SerializerMethodField()

    def get_updated_by_name(self, obj):
        u = obj.updated_by
        if not u:
            return ''
        return f'{u.first_name} {u.last_name}'.strip() or u.username

    class Meta:
        model = AIPrompt
        fields = ['id', 'key', 'text', 'updated_at', 'updated_by_name']
        read_only_fields = ['updated_at']


class AIPromptViewSet(viewsets.ModelViewSet):
    """Os prompts de IA com o texto EDITADO (Configurações › Prompts de IA).

    Quem lê é qualquer pessoa logada — o prompt é montado na tela de quem usa a
    IA, e sem poder ler o texto editado ela cairia no padrão sem saber. Escrever
    exige a permissão da seção. Gravar com uma chave que já existe ATUALIZA a
    linha: a tela manda "este prompt tem este texto", não se importa se é a
    primeira vez."""
    queryset = AIPrompt.objects.all()
    serializer_class = AIPromptSerializer
    pagination_class = None
    lookup_field = 'key'
    lookup_value_regex = '[a-z0-9_]+'
    get_permissions = _settings_perm('settings_ai_prompts')

    def create(self, request, *args, **kwargs):
        chave = str(request.data.get('key') or '').strip()
        existente = AIPrompt.objects.filter(key=chave).first()
        if existente:
            ser = self.get_serializer(existente, data=request.data, partial=True)
            ser.is_valid(raise_exception=True)
            ser.save(updated_by=request.user)
            return Response(ser.data)
        return super().create(request, *args, **kwargs)

    def perform_create(self, serializer):
        serializer.save(updated_by=self.request.user)

    def perform_update(self, serializer):
        serializer.save(updated_by=self.request.user)


class BankSerializer(serializers.ModelSerializer):
    class Meta:
        model = ConfigBank
        fields = ['id', 'name']


class BankViewSet(viewsets.ModelViewSet):
    """Bancos (Configurações › Bancos) — a lista do campo Banco nas contas da agência."""
    queryset = ConfigBank.objects.all()
    serializer_class = BankSerializer
    pagination_class = None
    get_permissions = _settings_perm('settings_banks')


class BankAccountTypeSerializer(serializers.ModelSerializer):
    class Meta:
        model = ConfigBankAccountType
        fields = ['id', 'name']


class BankAccountTypeViewSet(viewsets.ModelViewSet):
    """Tipos de conta bancária (Configurações › Tipos de conta bancária)."""
    queryset = ConfigBankAccountType.objects.all()
    serializer_class = BankAccountTypeSerializer
    pagination_class = None
    get_permissions = _settings_perm('settings_bank_account_types')


class CostCategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = ConfigCostCategory
        fields = ['id', 'name']


class JobRoleSerializer(serializers.ModelSerializer):
    class Meta:
        model = ConfigJobRole
        # `por_regiao` marca os cargos que existem POR ESTADO (o promotor, por
        # exemplo). É essa marca que faz o cadastro do usuário pedir os estados
        # da pessoa — ver users_api e core/estados.py.
        fields = ['id', 'name', 'por_regiao']


class JobRoleViewSet(viewsets.ModelViewSet):
    """Cargos (CEO, Gerência, Vendas…) escolhidos no perfil do usuário."""
    serializer_class = JobRoleSerializer
    pagination_class = None
    get_permissions = _settings_perm('settings_job_roles')

    def get_queryset(self):
        qs = ConfigJobRole.objects.all()
        q = self.request.query_params.get('q', '').strip()
        return qs.filter(name__icontains=q) if q else qs


class TeamSerializer(serializers.ModelSerializer):
    class Meta:
        model = ConfigTeam
        fields = ['id', 'name', 'order']


class TeamViewSet(viewsets.ModelViewSet):
    """Grupos (Time de FIT, Comercial, Cruzeiros…) escolhidos no perfil do
    usuário. É o que separa as pessoas na página pública de contato do site —
    ver o docstring de `ConfigTeam`."""
    serializer_class = TeamSerializer
    pagination_class = None
    get_permissions = _settings_perm('settings_teams')

    def get_queryset(self):
        qs = ConfigTeam.objects.all()
        q = self.request.query_params.get('q', '').strip()
        return qs.filter(name__icontains=q) if q else qs


class CostCategoryViewSet(viewsets.ModelViewSet):
    serializer_class = CostCategorySerializer
    pagination_class = None
    get_permissions = _settings_perm('settings_cost_categories')

    def get_queryset(self):
        qs = ConfigCostCategory.objects.all()
        q = self.request.query_params.get('q', '').strip()
        return qs.filter(name__icontains=q) if q else qs


class TrainingCategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = ConfigTrainingCategory
        fields = ['id', 'name']


class TrainingCategoryViewSet(viewsets.ModelViewSet):
    """As categorias que o cadastro de treinamento oferece no campo de seleção.

    LER é de quem está logado, como em toda lista de Configurações que alimenta
    um formulário: quem cadastra um treinamento precisa ver a lista para
    escolher, e pode não ter permissão nenhuma de Configurações. ESCREVER é de
    Configurações (`settings_training_categories`).
    """
    serializer_class = TrainingCategorySerializer
    pagination_class = None
    get_permissions = _settings_perm('settings_training_categories')

    def get_queryset(self):
        qs = ConfigTrainingCategory.objects.all()
        q = self.request.query_params.get('q', '').strip()
        return qs.filter(name__icontains=q) if q else qs


class SpeakerSerializer(serializers.ModelSerializer):
    class Meta:
        model = ConfigSpeaker
        fields = ['id', 'name']


class SpeakerViewSet(viewsets.ModelViewSet):
    """Os palestrantes que o cadastro de treinamento oferece.

    ESCREVER AQUI TAMBÉM É DE QUEM CADASTRA TREINAMENTO, e essa é a diferença
    para as outras listas de Configurações. O pedido do Fred foi explícito:
    *"tem que ter um botãozinho adicionar palestrante… ele já vai lá pras
    configurações e automaticamente é selecionado"*. Quem está montando o
    treinamento descobre ali, procurando e não achando, que a pessoa ainda não
    existe — mandá-la a Configurações (onde pode nem ter permissão) para digitar
    um nome é o tipo de volta que faz alguém desistir e escrever livre de novo.

    Continua valendo a régua de Configurações para quem cuida da lista lá
    (`settings_speakers`): o que se acrescenta aqui é a permissão de
    treinamento, e só para CRIAR — editar e apagar seguem sendo de lá, porque
    mexem no que já está escolhido em outros treinamentos.
    """
    serializer_class = SpeakerSerializer
    pagination_class = None

    def get_queryset(self):
        qs = ConfigSpeaker.objects.all()
        q = self.request.query_params.get('q', '').strip()
        return qs.filter(name__icontains=q) if q else qs

    def get_permissions(self):
        """O mesmo desenho de `_settings_perm`, com UMA porta a mais no criar.

        Editar e apagar continuam sendo de Configurações: eles mexem no nome que
        outros treinamentos já escolheram. Criar é a exceção pedida — e criar um
        palestrante a mais não estraga nada de ninguém.
        """
        if self.action == 'create':
            return [RequirePermission('manage_settings', 'settings_speakers',
                                      'settings_speakers_edit',
                                      'trainings_create', 'trainings_edit')()]
        if self.action == 'destroy':
            return [RequirePermission('manage_settings', 'settings_speakers',
                                      'settings_speakers_delete')()]
        if self.action in ('update', 'partial_update'):
            return [RequirePermission('manage_settings', 'settings_speakers',
                                      'settings_speakers_edit')()]
        return [IsAuthenticated()]


class FlightSegmentSerializer(serializers.ModelSerializer):
    class Meta:
        model = ConfigFlightSegment
        fields = ['id', 'name']


class FlightSegmentViewSet(viewsets.ModelViewSet):
    serializer_class = FlightSegmentSerializer
    pagination_class = None
    get_permissions = _settings_perm('settings_flight_segments')

    def get_queryset(self):
        qs = ConfigFlightSegment.objects.all()
        q = self.request.query_params.get('q', '').strip()
        return qs.filter(name__icontains=q) if q else qs


class FlightClassSerializer(serializers.ModelSerializer):
    name = serializers.CharField(max_length=80)   # sem UniqueValidator herdado

    class Meta:
        model = ConfigFlightClass
        fields = ['id', 'name', 'is_default', 'itinerary']
        validators = []   # unicidade por escopo (itinerary, name) — ver abaixo

    def validate(self, attrs):
        name = attrs.get('name', getattr(self.instance, 'name', None))
        itin = attrs.get('itinerary', getattr(self.instance, 'itinerary', None))
        qs = ConfigFlightClass.objects.filter(name=name, itinerary=itin)
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError({'name': 'Já existe uma classe com esse nome aqui.'})
        return attrs


# Tipos personalizados por roteiro (acomodação/cabine/classe) são API imediata:
# mexer num que pertence a um roteiro publicado acende "Público · pendente".
def _touch_itin_unpublished(itinerary):
    if itinerary and itinerary.is_published and not itinerary.has_unpublished_changes:
        itinerary.has_unpublished_changes = True
        itinerary.save(update_fields=['has_unpublished_changes'])


class _ScopedTypeMixin:
    """perform_create/update/destroy que acendem 'pendente' no roteiro do tipo."""
    def perform_create(self, serializer):
        obj = serializer.save()
        _touch_itin_unpublished(getattr(obj, 'itinerary', None))

    def perform_update(self, serializer):
        obj = serializer.save()
        _touch_itin_unpublished(getattr(obj, 'itinerary', None))

    def perform_destroy(self, instance):
        it = getattr(instance, 'itinerary', None)
        instance.delete()
        _touch_itin_unpublished(it)


class FlightClassViewSet(_ScopedTypeMixin, viewsets.ModelViewSet):
    serializer_class = FlightClassSerializer
    pagination_class = None
    get_permissions = _settings_perm('settings_flight_classes')

    def _so_uma_padrao(self, obj):
        """A estrelinha é de uma classe só, dentro do escopo dela: marcar uma
        apaga a das outras. Guardar duas padrões seria pedir para o custo aéreo
        escolher sozinho qual das duas usar."""
        if not obj.is_default:
            return
        (ConfigFlightClass.objects
         .filter(itinerary=obj.itinerary, is_default=True)
         .exclude(pk=obj.pk)
         .update(is_default=False))

    def perform_create(self, serializer):
        self._so_uma_padrao(serializer.save())

    def perform_update(self, serializer):
        self._so_uma_padrao(serializer.save())

    def get_queryset(self):
        qs = ConfigFlightClass.objects.all()
        q = self.request.query_params.get('q', '').strip()
        if q:
            qs = qs.filter(name__icontains=q)
        return _scoped_config_qs(qs, self)


class InclusionSerializer(serializers.ModelSerializer):
    class Meta:
        model = ConfigInclusion
        fields = ['id', 'name']


class InclusionViewSet(viewsets.ModelViewSet):
    serializer_class = InclusionSerializer
    pagination_class = None
    get_permissions = _settings_perm('settings_inclusions')

    def get_queryset(self):
        qs = ConfigInclusion.objects.all()
        q = self.request.query_params.get('q', '').strip()
        return qs.filter(name__icontains=q) if q else qs


class SpecialDateSerializer(serializers.ModelSerializer):
    class Meta:
        model = ConfigSpecialDate
        fields = ['id', 'name']


class SpecialDateViewSet(viewsets.ModelViewSet):
    serializer_class = SpecialDateSerializer
    pagination_class = None
    get_permissions = _settings_perm('settings_special_dates')

    def get_queryset(self):
        qs = ConfigSpecialDate.objects.all()
        q = self.request.query_params.get('q', '').strip()
        return qs.filter(name__icontains=q) if q else qs


class HotelCategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = ConfigHotelCategory
        fields = ['id', 'name']


class HotelCategoryViewSet(viewsets.ModelViewSet):
    """Categorias de hotel — geridas no próprio pop-up de hotéis."""
    serializer_class = HotelCategorySerializer
    pagination_class = None
    get_permissions = _settings_perm('settings_hotels')

    def get_queryset(self):
        qs = ConfigHotelCategory.objects.all()
        q = self.request.query_params.get('q', '').strip()
        return qs.filter(name__icontains=q) if q else qs


class HotelCitySerializer(serializers.ModelSerializer):
    """Cidade enxuta para exibir junto do hotel (nome, estado, país)."""
    state_name   = serializers.CharField(source='state.name', read_only=True, default=None)
    country_name = serializers.CharField(source='state.country.name', read_only=True, default=None)

    class Meta:
        model = ConfigCity
        fields = ['id', 'name', 'state_name', 'country_name']


class HotelMediaSerializer(serializers.ModelSerializer):
    url = serializers.SerializerMethodField()

    class Meta:
        model = ConfigHotelMedia
        fields = ['id', 'hotel', 'file', 'url', 'kind', 'order']
        extra_kwargs = {'file': {'write_only': True}}
        read_only_fields = ['kind']

    def get_url(self, obj):
        try:
            return obj.file.url
        except ValueError:
            return None


class HotelSerializer(serializers.ModelSerializer):
    city_data       = HotelCitySerializer(source='city', read_only=True)
    categories_data = HotelCategorySerializer(source='categories', many=True, read_only=True)
    media           = HotelMediaSerializer(many=True, read_only=True)

    class Meta:
        model = ConfigHotel
        fields = ['id', 'name', 'city', 'city_data',
                  'categories', 'categories_data',
                  'website', 'phone', 'description', 'is_global', 'media']


class HotelViewSet(viewsets.ModelViewSet):
    """Catálogo global de hotéis (Configurações)."""
    serializer_class = HotelSerializer
    pagination_class = None
    get_permissions = _settings_perm('settings_hotels')

    def get_queryset(self):
        qs = (ConfigHotel.objects
              .select_related('city__state__country')
              .prefetch_related('categories', 'media'))
        if self.action != 'list':
            return qs
        qs = qs.filter(is_global=True)   # catálogo/busca: só hotéis globais
        q = self.request.query_params.get('q', '').strip()
        if q:
            qs = qs.filter(name__icontains=q)
        cities = self.request.query_params.get('cities', '').strip()
        if cities:
            ids = [int(c) for c in cities.split(',') if c.strip().isdigit()]
            if ids:
                qs = qs.filter(city_id__in=ids)
        return qs

    def perform_update(self, serializer):
        """Ao salvar o hotel no catálogo, reaplica nome/cidade/telefone aos
        hotéis de roteiro vinculados (vínculo vivo ligado)."""
        hotel = serializer.save()
        c = hotel.city
        label = ', '.join([p for p in [c.name if c else None,
                                       c.state.name if c and c.state else None,
                                       c.state.country.name if c and c.state and c.state.country else None] if p])
        from itineraries.models import ItineraryHotel
        from audit.tracking import log_field_propagation
        new_vals = {'name': hotel.name, 'city': label, 'phone': hotel.phone, 'website': hotel.website}
        linked = list(ItineraryHotel.objects.filter(config_hotel=hotel, config_hotel_linked=True))
        ItineraryHotel.objects.filter(pk__in=[h.pk for h in linked]).update(**new_vals)
        # O update em massa burla o signal — loga a propagação do vínculo vivo linha a
        # linha (aparece no log de cada roteiro afetado, com o diff dos campos).
        log_field_propagation(linked, new_vals, model_name='ItineraryHotel', model_label='Hotel do roteiro')


class HotelMediaViewSet(viewsets.ModelViewSet):
    """Imagens/vídeos de um hotel (upload multipart)."""
    serializer_class = HotelMediaSerializer
    pagination_class = None
    parser_classes = [MultiPartParser, FormParser, JSONParser]
    get_permissions = _settings_perm('settings_hotels', extra_write=['reorder', 'restore'])

    def get_queryset(self):
        qs = ConfigHotelMedia.objects.all()
        hotel = self.request.query_params.get('hotel')
        if hotel:
            qs = qs.filter(hotel_id=hotel)
        # Na LISTAGEM, esconde as excluídas (soft-delete); detail/restore acessa todas.
        if self.action == 'list':
            qs = qs.filter(is_deleted=False)
        return qs

    # Soft-delete: excluir só marca (o arquivo/registro ficam) — assim o roteiro
    # pode RESTAURAR pelo id ao reverter, e o diff limpa de verdade.
    def destroy(self, request, *args, **kwargs):
        obj = self.get_object()
        if not obj.is_deleted:
            obj.is_deleted = True
            obj.save(update_fields=['is_deleted'])
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=True, methods=['post'])
    def restore(self, request, pk=None):
        """Restaura uma mídia excluída (soft-delete) — mantém o mesmo id."""
        obj = self.get_object()
        if obj.is_deleted:
            obj.is_deleted = False
            obj.save(update_fields=['is_deleted'])
        return Response(HotelMediaSerializer(obj, context=self.get_serializer_context()).data)

    def perform_create(self, serializer):
        from passengers.validators import validate_media_file
        from django.core.exceptions import ValidationError as DjangoValidationError
        from rest_framework.exceptions import ValidationError as DRFValidationError
        f = self.request.FILES.get('file')
        if not f:
            raise DRFValidationError({'file': ['Envie um arquivo de imagem ou vídeo.']})
        try:
            # Imagem volta convertida em WebP (core.images); vídeo segue no fluxo próprio.
            kind_str, processed = validate_media_file(f)
        except DjangoValidationError as e:
            raise DRFValidationError({'file': e.messages})
        kind = ConfigHotelMedia.VIDEO if kind_str == 'video' else ConfigHotelMedia.IMAGE
        serializer.save(kind=kind, file=processed)

    @action(detail=False, methods=['post'], url_path='reorder')
    def reorder(self, request):
        from audit.tracking import log_event
        ids = request.data.get('ids', [])
        for i, mid in enumerate(ids):
            ConfigHotelMedia.objects.filter(id=mid).update(order=i)
        hotel_id = ConfigHotelMedia.objects.filter(id__in=ids).values_list('hotel_id', flat=True).first() if ids else None
        if hotel_id:
            log_event('update', model_name='ConfigHotel', model_label='Hotel (catálogo)',
                      object_id=hotel_id, object_repr=f'Hotel #{hotel_id}',
                      changes={'Mídias': {'antes': '—', 'depois': 'reordenadas'}})
        return Response({'ok': True})


class BoatMediaSerializer(serializers.ModelSerializer):
    url = serializers.SerializerMethodField()

    class Meta:
        model = ConfigBoatMedia
        fields = ['id', 'boat', 'file', 'url', 'kind', 'order']
        extra_kwargs = {'file': {'write_only': True}}
        read_only_fields = ['kind']

    def get_url(self, obj):
        try:
            return obj.file.url
        except ValueError:
            return None


class BoatSerializer(serializers.ModelSerializer):
    media = BoatMediaSerializer(many=True, read_only=True)

    class Meta:
        model = ConfigBoat
        fields = ['id', 'kind', 'name', 'website', 'description', 'is_global', 'media',
                  'attractions', 'built_year', 'refurbished_year', 'capacity', 'decks']

    def validate_attractions(self, value):
        """Lista de textos limpos: sem vazio, sem repetido e sem item quilométrico.
        O que chega da tela é o que vai para o PDF — não dá para confiar."""
        if not isinstance(value, list):
            raise serializers.ValidationError('Formato inválido.')
        vistos, saida = set(), []
        for item in value[:60]:
            t = ' '.join(str(item or '').split())[:120]
            chave = t.casefold()
            if t and chave not in vistos:
                vistos.add(chave)
                saida.append(t)
        return saida


class BoatViewSet(viewsets.ModelViewSet):
    """Catálogo de navios e trens (Configurações). ?kind=navio|trem separa os dois."""
    serializer_class = BoatSerializer
    pagination_class = None
    get_permissions = _settings_perm('settings_boats')

    def get_queryset(self):
        qs = ConfigBoat.objects.prefetch_related('media')
        if self.action != 'list':
            return qs
        qs = qs.filter(is_global=True)   # catálogo/busca: só os globais
        # Sem `kind` a lista é de NAVIOS: é o que todo chamador antigo espera.
        qs = qs.filter(kind=self.request.query_params.get('kind') or 'navio')
        q = self.request.query_params.get('q', '').strip()
        return qs.filter(name__icontains=q) if q else qs

    def perform_update(self, serializer):
        """Ao salvar o barco no catálogo, reaplica o nome aos barcos de roteiro
        vinculados (vínculo vivo ligado)."""
        boat = serializer.save()
        from itineraries.models import ItineraryBoat
        from audit.tracking import log_field_propagation
        new_vals = {'name': boat.name, 'website': boat.website}
        linked = list(ItineraryBoat.objects.filter(config_boat=boat, config_boat_linked=True))
        ItineraryBoat.objects.filter(pk__in=[b.pk for b in linked]).update(**new_vals)
        log_field_propagation(linked, new_vals, model_name='ItineraryBoat', model_label='Barco do roteiro')


class BoatMediaViewSet(viewsets.ModelViewSet):
    """Imagens/vídeos de um barco (upload multipart)."""
    serializer_class = BoatMediaSerializer
    pagination_class = None
    parser_classes = [MultiPartParser, FormParser, JSONParser]
    get_permissions = _settings_perm('settings_boats', extra_write=['reorder', 'restore'])

    def get_queryset(self):
        qs = ConfigBoatMedia.objects.all()
        boat = self.request.query_params.get('boat')
        if boat:
            qs = qs.filter(boat_id=boat)
        # Na LISTAGEM, esconde as excluídas (soft-delete); detail/restore acessa todas.
        if self.action == 'list':
            qs = qs.filter(is_deleted=False)
        return qs

    # Soft-delete: excluir só marca — assim o roteiro pode RESTAURAR pelo id ao reverter.
    def destroy(self, request, *args, **kwargs):
        obj = self.get_object()
        if not obj.is_deleted:
            obj.is_deleted = True
            obj.save(update_fields=['is_deleted'])
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=True, methods=['post'])
    def restore(self, request, pk=None):
        """Restaura uma mídia excluída (soft-delete) — mantém o mesmo id."""
        obj = self.get_object()
        if obj.is_deleted:
            obj.is_deleted = False
            obj.save(update_fields=['is_deleted'])
        return Response(BoatMediaSerializer(obj, context=self.get_serializer_context()).data)

    def perform_create(self, serializer):
        from passengers.validators import validate_media_file
        from django.core.exceptions import ValidationError as DjangoValidationError
        from rest_framework.exceptions import ValidationError as DRFValidationError
        f = self.request.FILES.get('file')
        if not f:
            raise DRFValidationError({'file': ['Envie um arquivo de imagem ou vídeo.']})
        try:
            # Imagem volta convertida em WebP (core.images); vídeo segue no fluxo próprio.
            kind_str, processed = validate_media_file(f)
        except DjangoValidationError as e:
            raise DRFValidationError({'file': e.messages})
        kind = ConfigBoatMedia.VIDEO if kind_str == 'video' else ConfigBoatMedia.IMAGE
        serializer.save(kind=kind, file=processed)

    @action(detail=False, methods=['post'], url_path='reorder')
    def reorder(self, request):
        from audit.tracking import log_event
        ids = request.data.get('ids', [])
        for i, mid in enumerate(ids):
            ConfigBoatMedia.objects.filter(id=mid).update(order=i)
        boat_id = ConfigBoatMedia.objects.filter(id__in=ids).values_list('boat_id', flat=True).first() if ids else None
        if boat_id:
            log_event('update', model_name='ConfigBoat', model_label='Navio (catálogo)',
                      object_id=boat_id, object_repr=f'Navio #{boat_id}',
                      changes={'Mídias': {'antes': '—', 'depois': 'reordenadas'}})
        return Response({'ok': True})


class TerrestreCompanySerializer(serializers.ModelSerializer):
    class Meta:
        model = ConfigTerrestreCompany
        fields = ['id', 'name', 'is_favorite']


class TerrestreCompanyViewSet(viewsets.ModelViewSet):
    """Empresas terrestres (Configurações) — usadas nos trechos da aba Terrestre."""
    serializer_class = TerrestreCompanySerializer
    pagination_class = None
    get_permissions = _settings_perm('settings_terrestre_companies')

    def get_queryset(self):
        qs = ConfigTerrestreCompany.objects.all()
        if self.action != 'list':
            return qs
        q = self.request.query_params.get('q', '').strip()
        return qs.filter(name__icontains=q) if q else qs


class ContinentSerializer(serializers.ModelSerializer):
    class Meta:
        model = ConfigContinent
        fields = ['id', 'name', 'latitude', 'longitude', 'zoom']


class ContinentViewSet(viewsets.ModelViewSet):
    """Continentes são gerenciados dentro de Países & Estados — usa a mesma
    permissão de Países (settings_countries), sem permissão própria."""
    queryset = ConfigContinent.objects.all()
    serializer_class = ContinentSerializer
    pagination_class = None
    get_permissions = _settings_perm('settings_countries')


class PaymentMethodSerializer(serializers.ModelSerializer):
    class Meta:
        model = ConfigPaymentMethod
        fields = ['id', 'name', 'kind']


class PaymentMethodViewSet(viewsets.ModelViewSet):
    queryset = ConfigPaymentMethod.objects.all()
    serializer_class = PaymentMethodSerializer
    pagination_class = None
    get_permissions = _settings_perm('settings_payment_methods')


# ── Cartão: bandeiras, gateways e taxas ─────────────────────────────────────

def _texto_do_csv(request):
    """(texto, None) ou (None, Response de erro). As planilhas das adquirentes
    costumam vir em latin-1, não em UTF-8."""
    arquivo = request.FILES.get('file')
    if not arquivo:
        return None, Response({'error': 'Envie o arquivo CSV.'}, status=status.HTTP_400_BAD_REQUEST)
    bruto = arquivo.read()
    try:
        return bruto.decode('utf-8-sig'), None
    except UnicodeDecodeError:
        return bruto.decode('latin-1'), None


class CardBrandSerializer(serializers.ModelSerializer):
    class Meta:
        model  = CardBrand
        fields = ['id', 'name', 'is_active', 'order']


class CardBrandViewSet(viewsets.ModelViewSet):
    queryset = CardBrand.objects.all()
    serializer_class = CardBrandSerializer
    pagination_class = None
    get_permissions = _settings_perm('settings_payment_methods')


class GatewayFeeSerializer(serializers.ModelSerializer):
    brand_name = serializers.CharField(source='brand.name', read_only=True)

    class Meta:
        model  = GatewayFee
        fields = ['id', 'gateway', 'brand', 'brand_name', 'installments', 'percent']


def _log_troca_de_taxas(gw, antes, depois, origem='Tabela substituída'):
    """A tabela de taxas é trocada inteira (delete + bulk_create), e as duas coisas
    burlam o signal — a mudança que MAIS mexe em dinheiro ficava invisível no log.
    Um evento por troca, no gateway, dizendo de quantas para quantas linhas."""
    from audit.tracking import log_event
    log_event('update', model_name='PaymentGateway', model_label='Adquirente (gateway)',
              object_id=gw.pk, object_repr=gw.name,
              changes={'Tabela de taxas': {'antes': f'{antes} linha(s)', 'depois': f'{depois} linha(s)'},
                       'Origem': origem})


class PaymentGatewaySerializer(serializers.ModelSerializer):
    """O gateway já vem com as taxas: é a tabela inteira que interessa, e quem
    lê (a tela de configuração e o site) sempre quer as duas coisas juntas."""
    fees = GatewayFeeSerializer(many=True, read_only=True)
    fee_count = serializers.SerializerMethodField()

    def get_fee_count(self, obj):
        return obj.fees.count()

    class Meta:
        model  = PaymentGateway
        fields = ['id', 'name', 'is_active', 'notes', 'order', 'fees', 'fee_count',
                  'first_settlement_days', 'settlement_interval_days']


class PaymentGatewayViewSet(viewsets.ModelViewSet):
    queryset = PaymentGateway.objects.prefetch_related('fees__brand').all()
    serializer_class = PaymentGatewaySerializer
    pagination_class = None
    get_permissions = _settings_perm('settings_payment_methods')

    @action(detail=True, methods=['put'], url_path='fees')
    def set_fees(self, request, pk=None):
        """Troca a tabela inteira de um gateway.

        Substituir tudo (em vez de mexer linha a linha) é o que casa com a
        origem do dado: a adquirente manda a tabela nova por inteiro quando o
        contrato muda, e uma tabela meio velha meio nova não existe no mundo
        real. Corpo: [{'brand': <id|nome>, 'installments': n, 'percent': x}, …]"""
        gw = self.get_object()
        linhas = request.data if isinstance(request.data, list) else request.data.get('fees') or []
        objetos, erros = [], []
        for i, linha in enumerate(linhas, start=1):
            marca = linha.get('brand')
            brand = (CardBrand.objects.filter(pk=marca).first() if str(marca).isdigit()
                     else CardBrand.objects.filter(name__iexact=str(marca or '').strip()).first())
            if brand is None:
                erros.append(f'Linha {i}: bandeira "{marca}" não existe.')
                continue
            try:
                parcelas = int(linha.get('installments'))
                pct = Decimal(str(linha.get('percent')))
            except (TypeError, ValueError, InvalidOperation):
                erros.append(f'Linha {i}: parcelas/percentual inválidos.')
                continue
            objetos.append(GatewayFee(gateway=gw, brand=brand, installments=parcelas, percent=pct))
        if erros:
            return Response({'error': ' '.join(erros)}, status=status.HTTP_400_BAD_REQUEST)
        with transaction.atomic():
            antes = gw.fees.count()
            gw.fees.all().delete()
            GatewayFee.objects.bulk_create(objetos)
        _log_troca_de_taxas(gw, antes, len(objetos))
        return Response(PaymentGatewaySerializer(gw).data)

    @action(detail=True, methods=['post'], url_path='import-csv',
            parser_classes=[MultiPartParser, FormParser])
    def import_csv_deste(self, request, pk=None):
        """Importa a tabela de UM gateway — o arquivo que a adquirente mandou
        para este contrato.

        O nome dentro do arquivo não precisa bater com o nome daqui: quem
        escolheu o gateway foi o usuário, ao abrir esta tela. Com uma tabela só,
        ela é a tabela deste gateway, ponto. Com várias, aí sim é preciso saber
        qual — e o erro diz quais vieram, em vez de escolher por conta própria.
        """
        gw = self.get_object()
        texto, erro = _texto_do_csv(request)
        if erro:
            return erro

        from .card_fees import ler_tabela_de_taxas
        tabelas, avisos = ler_tabela_de_taxas(texto)
        if not tabelas:
            return Response({'error': 'Não encontrei nenhuma tabela de taxas neste arquivo.'},
                            status=status.HTTP_400_BAD_REQUEST)
        if len(tabelas) > 1:
            escolhida = next((t for t in tabelas
                              if t['name'].strip().lower() == gw.name.strip().lower()), None)
            if escolhida is None:
                nomes = ', '.join(f'"{t["name"]}"' for t in tabelas)
                return Response({'error': f'O arquivo tem {len(tabelas)} tabelas ({nomes}) e nenhuma '
                                          f'se chama "{gw.name}". Use o "Importar" da lista de gateways.'},
                                status=status.HTTP_400_BAD_REQUEST)
            tabelas = [escolhida]

        with transaction.atomic():
            antes = gw.fees.count()
            gw.fees.all().delete()
            linhas = []
            for f in tabelas[0]['fees']:
                brand, _ = CardBrand.objects.get_or_create(name=f['brand'], defaults={'order': 0})
                linhas.append(GatewayFee(gateway=gw, brand=brand,
                                         installments=f['installments'], percent=f['percent']))
            GatewayFee.objects.bulk_create(linhas)
        _log_troca_de_taxas(gw, antes, len(linhas), origem='Importação de CSV (este gateway)')
        return Response({'taxas': len(linhas), 'avisos': avisos,
                         'gateway': PaymentGatewaySerializer(gw).data})

    @action(detail=False, methods=['post'], url_path='import-csv',
            parser_classes=[MultiPartParser, FormParser])
    def import_csv(self, request):
        """Importa o CSV que as adquirentes mandam (ver config_api/card_fees.py).

        Cada tabela do arquivo vira um gateway e substitui a tabela dele —
        importar de novo o mesmo arquivo dá exatamente o mesmo resultado. As
        bandeiras que ainda não existem são criadas: obrigar a cadastrá-las
        antes seria pedir para digitar o que o arquivo já diz."""
        texto, erro = _texto_do_csv(request)
        if erro:
            return erro

        from .card_fees import ler_tabela_de_taxas
        tabelas, avisos = ler_tabela_de_taxas(texto)
        if not tabelas:
            return Response({'error': 'Não encontrei nenhuma tabela de taxas neste arquivo.'},
                            status=status.HTTP_400_BAD_REQUEST)

        criados, atualizados, total = 0, 0, 0
        with transaction.atomic():
            for ordem, t in enumerate(tabelas):
                gw, novo = PaymentGateway.objects.get_or_create(
                    name=t['name'], defaults={'order': ordem})
                criados += 1 if novo else 0
                atualizados += 0 if novo else 1
                antes = gw.fees.count()
                gw.fees.all().delete()
                linhas = []
                for f in t['fees']:
                    brand, _ = CardBrand.objects.get_or_create(
                        name=f['brand'], defaults={'order': 0})
                    linhas.append(GatewayFee(gateway=gw, brand=brand,
                                             installments=f['installments'], percent=f['percent']))
                GatewayFee.objects.bulk_create(linhas)
                _log_troca_de_taxas(gw, antes, len(linhas), origem='Importação de CSV (arquivo da adquirente)')
                total += len(linhas)
        return Response({
            'gateways_criados': criados, 'gateways_atualizados': atualizados,
            'taxas': total, 'avisos': avisos,
            'gateways': PaymentGatewaySerializer(
                PaymentGateway.objects.prefetch_related('fees__brand').all(), many=True).data,
        })


class PaymentPlanSerializer(serializers.ModelSerializer):
    class Meta:
        model = ConfigPaymentPlan
        fields = ['id', 'name', 'a_vista', 'a_vista_discount_mode', 'a_vista_discount_value',
                  'has_down_payment', 'down_payment_mode', 'down_payment_value',
                  'down_payment_method', 'down_payment_methods',
                  'installments_count', 'payment_method', 'payment_methods',
                  'interest_tiers', 'first_due_days', 'interval_days', 'is_favorite',
                  'product_kinds', 'product_origins']

    def _classificacao(self, valores, validos, campo):
        """Lista vazia = serve a qualquer roteiro (o padrão). Valor fora das
        opções do roteiro não entra: guardado, ele viraria um filtro que nunca
        casa e o modelo desapareceria dos roteiros sem explicação."""
        if valores in (None, ''):
            return []
        if not isinstance(valores, list):
            raise serializers.ValidationError('Envie uma lista.')
        limpos, ruins = [], []
        for v in valores:
            t = str(v or '').strip()
            if not t:
                continue
            (limpos if t in validos else ruins).append(t)
        if ruins:
            raise serializers.ValidationError('Valor desconhecido em %s: %s.' % (campo, ', '.join(ruins)))
        return sorted(set(limpos), key=lambda x: list(validos).index(x))

    def validate_product_kinds(self, v):
        from itineraries.models import Itinerary
        return self._classificacao(v, [c[0] for c in Itinerary.PRODUCT_KIND_CHOICES], 'Modalidade')

    def validate_product_origins(self, v):
        from itineraries.models import Itinerary
        return self._classificacao(v, [c[0] for c in Itinerary.PRODUCT_ORIGIN_CHOICES], 'Origem')

    def validate_payment_methods(self, v):
        return self._formas(v)

    def validate_down_payment_methods(self, v):
        return self._formas(v)

    @staticmethod
    def _formas(v):
        """Lista de nomes de forma de pagamento: texto, sem vazio nem repetido.
        O modelo normaliza de novo ao salvar; aqui é para não aceitar lixo
        (número, objeto, lista dentro de lista) vindo de fora."""
        if not isinstance(v, list):
            return []
        nomes, vistos = [], set()
        for item in v:
            nome = str(item).strip()[:100]
            if nome and nome.lower() not in vistos:
                vistos.add(nome.lower())
                nomes.append(nome)
        return nomes

    def validate_interest_tiers(self, v):
        """Higieniza as faixas de juros por nº de parcelas: {from:int, to:int|None, rate:0..1000}.
        `from` = mín. de parcelas; `to` = máx. (None/'' = sem limite); fora das faixas = sem juros."""
        if not isinstance(v, list):
            return []

        def _int_or_none(x):
            if x in (None, '', 'null'):
                return None
            try:
                return max(0, int(x))
            except (TypeError, ValueError):
                return None

        out = []
        for t in v[:20]:
            if not isinstance(t, dict):
                continue
            frm = _int_or_none(t.get('from'))
            to = _int_or_none(t.get('to'))
            try:
                rate = max(0.0, min(float(t.get('rate') or 0), 1000.0))
            except (TypeError, ValueError):
                rate = 0.0
            out.append({'from': frm if frm is not None else 0, 'to': to, 'rate': round(rate, 4)})
        return out


class PaymentPlanViewSet(viewsets.ModelViewSet):
    queryset = ConfigPaymentPlan.objects.all()
    serializer_class = PaymentPlanSerializer
    pagination_class = None
    # Mesma área/permissão das formas de pagamento (settings_payment_methods_*).
    get_permissions = _settings_perm('settings_payment_methods')

    def perform_update(self, serializer):
        """VÍNCULO VIVO: mudar o modelo aqui muda os roteiros que o seguem.

        Antes, a cópia no roteiro era uma foto para sempre: corrigir a entrada de
        um modelo obrigava a abrir roteiro por roteiro. Agora a correção desce
        sozinha, menos nos roteiros onde alguém editou aquela forma à mão --
        esses passaram a ter a versão deles (o mesmo vínculo do hotel do
        catálogo, ver core/modelosDePagamento.py).
        """
        plano = serializer.save()
        self._descer_nos_roteiros(plano)

    def _descer_nos_roteiros(self, plano):
        from itineraries.models import Itinerary
        from itineraries.views import _payment_plan_snapshot, _touch_unpublished
        from core.modelosDePagamento import aplicar_modelo, segue_o_modelo

        foto = _payment_plan_snapshot(plano)
        for it in Itinerary.objects.exclude(payment_plans=[]).exclude(payment_plans=None):
            novos, mudou = [], False
            for item in (it.payment_plans or []):
                if segue_o_modelo(item, plano.id):
                    atualizado = aplicar_modelo(item, foto)
                    mudou = mudou or atualizado != item
                    novos.append(atualizado)
                else:
                    novos.append(item)
            if not mudou:
                continue
            it.payment_plans = novos
            # O contrato ainda lê UM modelo (`payment_plan`): mantém o primeiro.
            it.payment_plan = novos[0] if novos else None
            it.save(update_fields=['payment_plans', 'payment_plan'])
            _touch_unpublished(it)


class PricingSkeletonItemSerializer(serializers.ModelSerializer):
    class Meta:
        model = ConfigPricingSkeletonItem
        fields = ['id', 'description', 'category', 'supplier', 'cost_type', 'currency',
                  'unit_value', 'quantity', 'basis', 'occupancy', 'nights', 'rateio_rule',
                  'is_fee', 'included_in_price', 'notes', 'is_active', 'order',
                  'accommodation_type', 'accommodation_capacity', 'ship_cabin', 'flight_class',
                  'optional_label', 'tax_kind', 'tax_value', 'tax_name', 'fee_capacities']

    def validate_description(self, v):
        """NADA é obrigatório numa linha de esqueleto — nem a descrição.

        No roteiro o custo já existe e precisa dizer de quem é a conta; no
        esqueleto ele é um LEMBRETE do que vai ser cotado, e quem escreve
        muitas vezes ainda não sabe nem o nome do hotel. Exigir aqui seria
        pedir a resposta antes da pergunta. A linha sem nada se descreve
        sozinha na hora de aplicar (ver `core/esqueletoDeValores.custo_da_linha`).
        """
        return (v or '').strip()


class PricingSkeletonSerializer(serializers.ModelSerializer):
    items = PricingSkeletonItemSerializer(many=True, required=False)

    class Meta:
        model = ConfigPricingSkeleton
        fields = ['id', 'name', 'categories', 'trip_types', 'product_kinds', 'product_origins',
                  'base_currency', 'base_pax', 'free_pax', 'free_mode',
                  'margin_mode', 'margin_percent', 'final_fee_percent',
                  'reserva_online_percent', 'pagamento_imediato_percent',
                  'reserva_operadora_percent', 'reservation_deadline_hours',
                  'notes', 'is_active', 'order', 'items']

    def validate_name(self, v):
        nome = (v or '').strip()
        if not nome:
            raise serializers.ValidationError('Dê um nome ao esqueleto.')
        return nome

    """Os três eixos recusam o que o roteiro não conhece: guardado, um valor
    inventado viraria um filtro que nunca casa, e o esqueleto sumiria da lista
    sem explicação nenhuma."""
    def validate_product_kinds(self, v):
        from itineraries.models import Itinerary
        return PaymentPlanSerializer._classificacao(
            self, v, [c[0] for c in Itinerary.PRODUCT_KIND_CHOICES], 'Modalidade')

    def validate_product_origins(self, v):
        from itineraries.models import Itinerary
        return PaymentPlanSerializer._classificacao(
            self, v, [c[0] for c in Itinerary.PRODUCT_ORIGIN_CHOICES], 'Origem')

    def validate_trip_types(self, v):
        from itineraries.models import Itinerary
        return PaymentPlanSerializer._classificacao(
            self, v, [c[0] for c in Itinerary.TYPE_CHOICES], 'Tipo')

    def validate_categories(self, v):
        nomes = list(ConfigItineraryCategory.objects.values_list('name', flat=True))
        return PaymentPlanSerializer._classificacao(self, v, nomes, 'Categoria')

    # As linhas viajam DENTRO do esqueleto: elas não existem sozinhas, e um
    # endpoint separado faria a tela salvar em dois passos que podem falhar pela
    # metade — esqueleto gravado, custos não.
    def _gravar_itens(self, esqueleto, itens):
        esqueleto.items.all().delete()
        ConfigPricingSkeletonItem.objects.bulk_create([
            ConfigPricingSkeletonItem(skeleton=esqueleto, **{**linha, 'order': linha.get('order', i)})
            for i, linha in enumerate(itens)])

    def create(self, validated):
        itens = validated.pop('items', None)
        esqueleto = super().create(validated)
        if itens is not None:
            self._gravar_itens(esqueleto, itens)
        return esqueleto

    def update(self, instance, validated):
        itens = validated.pop('items', None)
        esqueleto = super().update(instance, validated)
        if itens is not None:
            self._gravar_itens(esqueleto, itens)
        return esqueleto


class PricingSkeletonViewSet(viewsets.ModelViewSet):
    """Esqueletos de valores — ver core/esqueletoDeValores.py.

    Sem vínculo vivo, como todo cadastro que alimenta roteiro: o custo de um
    roteiro é o que foi cotado para aquela viagem, e mexer no preço de um
    roteiro já vendido por causa de um acerto de cadastro seria o contrário do
    que se espera. O esqueleto vale para os roteiros criados DAQUI PARA A FRENTE.
    """
    queryset = ConfigPricingSkeleton.objects.prefetch_related('items').all()
    serializer_class = PricingSkeletonSerializer
    pagination_class = None
    # Mesma área das Categorias de custo: é a parte de Configurações que trata
    # do custo do roteiro, e quem cuida de uma cuida da outra.
    get_permissions = _settings_perm('settings_cost_categories')

    @action(detail=False, methods=['post'])
    def reorder(self, request):
        """A ORDEM DA LISTA É O DESEMPATE, e por isso ela se arrasta.

        Quando dois esqueletos atendem o MESMO roteiro com a mesma
        especificidade — dois jeitos de montar um "Internacional · bloqueios ·
        UneWorld" —, a escolha automática pega o PRIMEIRO da lista
        (`core/esqueletoDeValores.py`). Sem poder mexer na ordem, esse desempate
        seria a ordem alfabética: o esqueleto preferido dependeria do nome que
        alguém deu a ele.
        """
        from audit.tracking import log_event
        ids = request.data.get('ids', [])
        for i, eid in enumerate(ids):
            ConfigPricingSkeleton.objects.filter(id=eid).update(order=i)
        if ids:
            log_event('update', model_name='ConfigPricingSkeleton', model_label='Esqueleto de valores',
                      object_id=ids[0], object_repr='Esqueletos de valores',
                      changes={'Ordem': {'antes': '—', 'depois': 'reordenada'}})
        return Response({'ok': True})

    @action(detail=True, methods=['post'])
    def duplicar(self, request, pk=None):
        """Uma cópia para mexer sem desmontar a que já funciona."""
        original = self.get_object()
        itens = list(original.items.all())
        original.pk = None
        original.name = f'{original.name} (cópia)'
        original.save()
        ConfigPricingSkeletonItem.objects.bulk_create([
            ConfigPricingSkeletonItem(
                skeleton=original,
                **{c.name: getattr(i, c.name) for c in ConfigPricingSkeletonItem._meta.fields
                   if c.name not in ('id', 'skeleton')})
            for i in itens])
        return Response(self.get_serializer(original).data, status=201)

class ExchangeRateSerializer(serializers.ModelSerializer):
    base_rate = serializers.DecimalField(max_digits=12, decimal_places=4, required=False, allow_null=True)

    class Meta:
        model = ConfigExchangeRate
        fields = ['id', 'from_currency', 'to_currency', 'base_rate', 'markup_percent',
                  'markup_percent_installment', 'rate', 'rate_installment',
                  'auto_update', 'is_favorite', 'source_url', 'script', 'update_time',
                  'last_auto_update', 'rounding_decimals', 'rounding_mode',
                  'rate_updated_at', 'rate_checked_at', 'updated_at']
        read_only_fields = ['rate', 'rate_installment', 'last_auto_update', 'rate_updated_at', 'rate_checked_at', 'updated_at']

    def validate(self, attrs):
        # Enforce server-side as permissões granulares do câmbio — não basta o
        # frontend desabilitar os campos. Quem não tem a permissão tem os campos
        # correspondentes descartados do payload, preservando o valor já salvo.
        from users_api.permissions import has_any_perm
        req = self.context.get('request')
        user = getattr(req, 'user', None)
        is_su = bool(user and user.is_superuser)
        has_advanced = is_su or bool(user and has_any_perm(
            user, 'manage_settings', 'settings_exchange_rates_advanced'))
        has_rounding = is_su or bool(user and has_any_perm(
            user, 'manage_settings', 'settings_exchange_rates_rounding'))

        # Script (execução de código no servidor) é exclusivo de superusuário.
        if 'script' in attrs and not is_su:
            attrs.pop('script')
        # Opções avançadas: auto-atualização e fonte externa (link/script/horário).
        if not has_advanced:
            for f in ('auto_update', 'source_url', 'script', 'update_time'):
                attrs.pop(f, None)
        # Arredondamento da taxa final.
        if not has_rounding:
            attrs.pop('rounding_decimals', None)
            attrs.pop('rounding_mode', None)
        return attrs

    def to_representation(self, instance):
        # A leitura da lista de câmbio é liberada para qualquer autenticado (a taxa
        # é usada em vários lugares), mas `script` (código Python do servidor) e
        # `source_url` (endpoints internos) não devem vazar para quem não administra
        # o câmbio. `script` só para superusuário; `source_url` só para quem tem
        # acesso de câmbio (view/edit) ou manage_settings.
        from users_api.permissions import has_any_perm
        data = super().to_representation(instance)
        req = self.context.get('request')
        user = getattr(req, 'user', None)
        if not (user and user.is_superuser):
            data.pop('script', None)
        if not (user and has_any_perm(user, 'manage_settings',
                                      'settings_exchange_rates_view', 'settings_exchange_rates_edit')):
            data.pop('source_url', None)
        return data

    def to_internal_value(self, data):
        # Compatibilidade: payloads que mandam só `rate` (importação/antigos) usam
        # esse valor como taxa de mercado (base_rate); a taxa efetiva é recalculada.
        if hasattr(data, 'get') and (data.get('base_rate') in (None, '')) and (data.get('rate') not in (None, '')):
            try:
                data = dict(data)
                data['base_rate'] = data['rate']
            except Exception:
                pass
        return super().to_internal_value(data)


class ExchangeRateViewSet(viewsets.ModelViewSet):
    queryset = ConfigExchangeRate.objects.all()
    serializer_class = ExchangeRateSerializer
    pagination_class = None
    # 'pull_internet' e 'default_time' (horário geral) fazem parte das opções
    # avançadas → exigem settings_exchange_rates_advanced, não o _edit básico.
    get_permissions = _settings_perm(
        'settings_exchange_rates',
        extra_write=['test_script'],
        action_perms={'pull_internet': 'advanced', 'default_time': 'advanced', 'run_now': 'update_now', 'update_one': 'update_now'},
    )

    def get_queryset(self):
        qs = super().get_queryset()
        if self.request.query_params.get('favorites') in ('1', 'true', 'True'):
            qs = qs.filter(is_favorite=True)
        return qs.order_by('-is_favorite', 'from_currency', 'to_currency')

    @action(detail=False, methods=['post'], url_path='pull-internet')
    def pull_internet(self, request):
        """Puxa as taxas de TODAS as moedas → BRL da internet, criando/atualizando
        os câmbios. Mantém o acréscimo (%) já configurado em cada um."""
        from .exchange_service import pull_all_from_internet
        try:
            # Script customizado só executa para superusuário (execução de código).
            created, updated = pull_all_from_internet(include_scripts=request.user.is_superuser)
        except Exception as e:
            return Response({'error': f'Não foi possível puxar da internet: {e}'},
                            status=status.HTTP_502_BAD_GATEWAY)
        return Response({'created': created, 'updated': updated})

    @action(detail=False, methods=['post'], url_path='run-now')
    def run_now(self, request):
        """Força a atualização automática AGORA — atualiza todas as moedas com
        auto-atualização ligada (script/link/API), sem esperar o horário.

        Script customizado = execução de código no servidor (privilégio sensível):
        só superusuário dispara scripts. Um não-superusuário atualiza apenas as
        moedas de fonte simples (link/API); as com script são puladas."""
        from .exchange_service import update_due
        try:
            n = update_due(force=True, include_scripts=request.user.is_superuser)
        except Exception as e:
            return Response({'error': f'Não foi possível atualizar agora: {e}'},
                            status=status.HTTP_502_BAD_GATEWAY)
        return Response({'updated': n})

    @action(detail=True, methods=['get'], url_path='history')
    def history(self, request, pk=None):
        """Histórico da taxa desta moeda (1 ponto/dia, ~10 anos) para o gráfico.
        Cada ponto: d (data YYYY-MM-DD), r (taxa efetiva), t (ISO da captura).
        Não entra na listagem para não pesar; é buscado só ao abrir o gráfico."""
        row = self.get_object()
        return Response({
            'from_currency': row.from_currency,
            'to_currency': row.to_currency,
            'history': row.rate_history or [],
        })

    @action(detail=True, methods=['post'], url_path='update-now')
    def update_one(self, request, pk=None):
        """Atualiza UMA moeda agora, pela fonte configurada nela (script, link
        próprio ou API global). Não mexe no acréscimo definido pelo usuário."""
        row = self.get_object()
        from .exchange_service import _rates_for, _apply_rates, fetch_brl_rates, _has_script
        # Script customizado roda código no servidor — só superusuário dispara.
        if _has_script(row) and not request.user.is_superuser:
            return Response({'error': 'Apenas superusuário pode atualizar uma moeda com script customizado.'},
                            status=status.HTTP_403_FORBIDDEN)
        try:
            need_global = not (row.script or '').strip() and not row.source_url
            global_rates = fetch_brl_rates() if need_global else {}
            data = _rates_for(row, global_rates)
            if not data:
                return Response({'error': 'Não foi possível obter a taxa desta moeda agora.'},
                                status=status.HTTP_502_BAD_GATEWAY)
            _apply_rates(row, data)
            row.save(update_fields=['base_rate', 'rate', 'rate_installment', 'rate_checked_at', 'updated_at'])
        except Exception as e:
            return Response({'error': f'Não foi possível atualizar: {e}'},
                            status=status.HTTP_502_BAD_GATEWAY)
        return Response(self.get_serializer(row).data)

    @action(detail=False, methods=['post'], url_path='test-script')
    def test_script(self, request):
        """Roda o script no sandbox e devolve a taxa calculada (ou o erro). Só
        superusuário — é execução de código no servidor."""
        if not request.user.is_superuser:
            return Response({'error': 'Apenas superusuário pode testar scripts.'}, status=403)
        from .exchange_runner import run_script
        ok, data, out = run_script(request.data.get('script') or '')
        if ok:
            market = data.get('market'); a = data.get('a_vista'); p = data.get('parcelado')
            primary = market if market is not None else a
            resp = {'rate': str(primary) if primary is not None else None, 'output': out}
            if market is not None:
                resp['rate_market'] = str(market)
            if a is not None:
                resp['rate_a_vista'] = str(a)
            if p is not None:
                resp['rate_parcelado'] = str(p)
            return Response(resp)
        return Response({'error': data, 'output': out})

    @action(detail=False, methods=['get', 'post'], url_path='default-time')
    def default_time(self, request):
        """Horário GERAL de atualização — usado pelas moedas sem horário próprio."""
        from .models import ConfigExchangeSettings
        obj = ConfigExchangeSettings.get()
        if request.method == 'POST':
            t = request.data.get('default_update_time')
            if t:
                # Valida o horário (HH:MM[:SS]) — um valor arbitrário estouraria no
                # save() do TimeField (ValueError) → 500. Rejeita com 400.
                from django.utils.dateparse import parse_time
                parsed = parse_time(t) if isinstance(t, str) else None
                if parsed is None:
                    return Response({'error': 'Horário inválido (use HH:MM).'}, status=400)
                obj.default_update_time = parsed
            else:
                obj.default_update_time = None
            obj.save(update_fields=['default_update_time', 'updated_at'])
        return Response({'default_update_time': obj.default_update_time})


class VaccineSerializer(serializers.ModelSerializer):
    class Meta:
        model = ConfigVaccine
        fields = ['id', 'name']


class VaccineViewSet(viewsets.ModelViewSet):
    queryset = ConfigVaccine.objects.all()
    serializer_class = VaccineSerializer
    pagination_class = None
    get_permissions = _settings_perm('settings_vaccines', action_perms={'import_default': 'import_web'})

    @action(detail=False, methods=['post'], url_path='import')
    def import_default(self, request):
        DEFAULT = [
            # Vacinas do calendário básico
            'BCG (Tuberculose)',
            'DTP (Difteria, Tétano e Coqueluche)',
            'dT (Dupla Adulto — Difteria e Tétano)',
            'dTpa (Tríplice Bacteriana Adulto)',
            'Hib (Haemophilus influenzae tipo b)',
            'Poliomielite (VIP/VOP)',
            'Rotavírus',
            'Pneumocócica 10-valente (PCV10)',
            'Pneumocócica 13-valente (PCV13)',
            'Pneumocócica 23-valente (PPSV23)',
            'Meningocócica C',
            'Meningocócica ACWY',
            'Meningocócica B',
            'Tríplice Viral (Sarampo, Caxumba e Rubéola)',
            'Varicela (Catapora)',
            'Hepatite A',
            'Hepatite B',
            'Hepatite A+B (Twinrix)',
            'HPV Bivalente (Cervarix)',
            'HPV Quadrivalente (Gardasil)',
            'HPV Nonavalente (Gardasil 9)',
            'Influenza (Gripe)',
            'Herpes Zóster (Zostavax)',
            'Herpes Zóster Recombinante (Shingrix)',
            # Vacinas de viagem / tropicais
            'Febre Amarela',
            'Febre Tifoide (oral Ty21a)',
            'Febre Tifoide (injetável Vi)',
            'Cólera / Diarreia do Viajante (Dukoral)',
            'Raiva (pré-exposição)',
            'Encefalite Japonesa (Ixiaro)',
            'Encefalite por Carrapato (FSME-Immun / Ticovac)',
            'Dengue (Dengvaxia)',
            'Dengue (Qdenga)',
            # COVID-19
            'COVID-19 Pfizer-BioNTech (Comirnaty)',
            'COVID-19 Moderna (Spikevax)',
            'COVID-19 AstraZeneca (Vaxzevria)',
            'COVID-19 Janssen (Ad26.COV2.S)',
            'COVID-19 Coronavac (Sinovac)',
            'COVID-19 Covaxin (Bharat Biotech)',
            'COVID-19 Novavax (Nuvaxovid)',
            # Outras
            'Antimeningocócica Polissacarídica',
            'Anti-rábica (pós-exposição)',
            'Varicela-Zóster Imunoglobulina',
            'Imunoglobulina Hepatite A',
            'Imunoglobulina Hepatite B',
        ]
        def task(progress):
            created = 0
            total = len(DEFAULT)
            for i, n in enumerate(DEFAULT, 1):
                if ConfigVaccine.objects.get_or_create(name=n)[1]:
                    created += 1
                progress(i, total)
            return {'total': ConfigVaccine.objects.count(), 'created': created}

        job_id = run_job('vaccines', 'Vacinas', task)
        return Response({'job_id': job_id}, status=status.HTTP_202_ACCEPTED)


class CitySerializer(serializers.ModelSerializer):
    state_name     = serializers.CharField(source='state.name', read_only=True, default=None)
    country_name   = serializers.CharField(source='state.country.name', read_only=True, default=None)
    continent_name = serializers.CharField(source='state.country.continent.name', read_only=True, default=None)
    # Os ids dos três níveis viajam juntos: escolhida a cidade, quem preenche
    # estado e país é a própria escolha — e não uma segunda consulta por nome,
    # que erraria em toda "Lisboa" que existe em dois países.
    state          = serializers.IntegerField(source='state_id', read_only=True)
    country        = serializers.IntegerField(source='state.country_id', read_only=True)
    continent      = serializers.IntegerField(source='state.country.continent_id', read_only=True)

    class Meta:
        model = ConfigCity
        # `aliases` sai junto: é o nome em português da cidade que o catálogo
        # guarda no nome internacional ("Rome" tem "roma", "Munich" tem
        # "munique"). Quem casa a cidade do lado do navegador — a importação com
        # IA — precisa dele para saber que "Viena" É "Vienna"; sem isso, a busca
        # (que é por pedaço) devolvia vilarejos de nome parecido e a escolha
        # ficava entre errar ou desistir.
        fields = ['id', 'name', 'aliases', 'state_name', 'country_name', 'continent_name',
                  'state', 'country', 'continent', 'latitude', 'longitude']


class PlaceNameSerializer(serializers.ModelSerializer):
    """UM NOME A MAIS de um país, estado ou cidade.

    A VALIDAÇÃO ESTÁ AQUI PORQUE O BANCO NÃO PODE SER A PRIMEIRA A RECUSAR.

    O que protege esta tabela são uma restrição de unicidade por lugar
    (`nome_unico_por_cidade` e as irmãs) e uma de "exatamente um dono"
    (`nome_de_lugar_tem_um_dono`). Nenhuma das duas é declarada em
    `unique_together`, então o DRF não monta validador para elas sozinho: o
    nome repetido descia até o banco e voltava como **erro 500**.

    E repetir nome é o erro mais comum de quem usa esta tela — mais ainda desde
    que o catálogo passou para português, porque o nome ANTIGO do lugar já está
    na lista ("Brussels" em Bruxelas), e é justamente o nome que a pessoa
    conhece e tenta escrever. A tela distingue os dois casos: 400 ela explica
    ("já está na lista"), 500 ela só diz que não deu.
    """
    class Meta:
        from .models import ConfigPlaceName
        model = ConfigPlaceName
        fields = ['id', 'name', 'idioma', 'fonte', 'country', 'state', 'city']
        read_only_fields = ['fonte']

    def validate(self, dados):
        from .models import ConfigPlaceName
        from .nomesDeLugar import serve_como_nome
        from .textsearch import normalize_text

        atual = self.instance
        donos = {c: dados.get(c, getattr(atual, c, None) if atual else None)
                 for c in ('country', 'state', 'city')}
        cheios = [c for c, v in donos.items() if v]
        if len(cheios) != 1:
            raise serializers.ValidationError(
                {'name': 'Diga de QUAL lugar é este nome — de um país, de um estado ou de '
                         'uma cidade, e de um só.'})
        campo = cheios[0]
        dono = donos[campo]
        # `serve_como_nome` é a mesma régua da importação: recusa o vazio, o
        # grande demais, o que não tem letra nenhuma e o que é igual ao nome
        # principal — este último porque a busca já o encontra, e a linha não
        # mudaria nada.
        limpo = serve_como_nome(dados.get('name'), getattr(dono, 'name', ''))
        if not limpo:
            raise serializers.ValidationError(
                {'name': f'"{dados.get("name")}" não serve como outro nome: ou está vazio, ou é '
                         f'longo demais, ou é igual ao nome principal do lugar.'})
        dados['name'] = limpo
        repetido = ConfigPlaceName.objects.filter(name_ascii=normalize_text(limpo),
                                                  **{campo: dono})
        if atual is not None:
            repetido = repetido.exclude(id=atual.id)
        if repetido.exists():
            raise serializers.ValidationError(
                {'name': f'"{limpo}" já está na lista deste lugar.'})
        return dados


class PlaceNameViewSet(viewsets.ModelViewSet):
    """OS OUTROS NOMES DO LUGAR, escritos à mão.

    A importação da internet cobre o que as fontes públicas sabem — e elas não
    sabem tudo: "EUA" não está em lista nenhuma, "Países Baixos" não veio na
    tradução do país que já se chama "Holanda". Esta porta é para escrever o
    que falta, um nome por linha.

    Ela só mexe na tabela de nomes. Não existe aqui caminho para renomear ou
    apagar um país, um estado ou uma cidade — é de propósito: são treze
    vínculos apontando para o catálogo, e um roteiro sem cidade é um estrago
    que ninguém vê na hora.
    """
    serializer_class = PlaceNameSerializer
    pagination_class = None
    get_permissions = _settings_perm('settings_countries')

    def get_queryset(self):
        from .models import ConfigPlaceName
        qs = ConfigPlaceName.objects.all()
        # Numa ação de UM registro (abrir, apagar), o id já diz qual é — filtrar
        # por lugar aqui faria o apagar responder 404 para uma linha que existe.
        if self.action not in ('list',):
            return qs
        for campo in ('country', 'state', 'city'):
            valor = self.request.query_params.get(campo)
            if valor and str(valor).isdigit():
                return qs.filter(**{campo: int(valor)}).order_by('name')
        # A lista SEM lugar na pergunta viria com 136 mil linhas — e nenhuma
        # tela quer isso; quem pergunta, pergunta de um lugar.
        return qs.none()

    def perform_create(self, serializer):
        """Escrito à mão entra como 'manual' — a origem importa para saber o que
        uma reimportação pode substituir e o que é decisão de alguém daqui."""
        serializer.save(fonte='manual')


@api_view(['GET'])
def geo_busca(request):
    """Busca de lugar em qualquer nível (país, estado ou cidade) — a mesma régua
    da porta pública do link do passageiro (`config_api/buscaDeLugar.py`)."""
    from .buscaDeLugar import NIVEIS, buscar_lugares
    niveis = tuple(n for n in (request.GET.get('niveis') or '').split(',') if n in NIVEIS) or NIVEIS
    return Response(buscar_lugares(request.GET.get('q') or '', niveis=niveis,
                                   limite=request.GET.get('limite') or 8,
                                   pais_fixo=(request.GET.get('pais') or '').strip() or None))


#: QUANTAS CIDADES A BUSCA DEVOLVE.
#:
#: Eram 200, e a tela mostra 30 (`CitySearchSelect`): as outras 170 eram
#: ordenadas, serializadas com estado, país e continente — e jogadas fora no
#: navegador. Sessenta dá folga para o ranking escolher e corta o trabalho por
#: quatro.
TETO_DA_BUSCA = 60

#: QUANTAS CIDADES DE UM ESTADO VÃO POR VEZ, na coluna de Países & Estados.
#:
#: Ela mandava o estado INTEIRO. Medido neste catálogo: São Paulo são 5.329
#: cidades e 1.036 kB; o Paraná, 7.549 e 1.479 kB — para uma coluna que mostra
#: quinze linhas de cada vez. E o navegador tinha de desenhar todas: clicar em
#: São Paulo travava a aba por MAIS DE UM MINUTO (medido: o próprio depurador
#: parava de responder).
TETO_DO_ESTADO = 100

#: E o teto de quem pede mais. Ninguém precisa de mil cidades numa resposta;
#: quem precisa de todas usa a exportação CSV, que é feita para isso.
TETO_PEDIDO_DO_ESTADO = 1000


def _id_do_pais_da_casa():
    """O id do país onde a operadora vive — hoje o Brasil, achado pelo CÓDIGO
    ISO (que não muda) e não pelo nome (que já foi traduzido uma vez).

    Vive aqui, com um nome que se procura, porque o dia em que houver operadora
    fora do Brasil é aqui que se troca por uma configuração — e não em cada
    tela que busca cidade.

    SEM CACHE, de propósito. Ele foi guardado por uma hora e isso criou um
    defeito de gente grande: o id ficava preso na memória do processo, e quando
    o catálogo era recriado (a importação de lugares apaga e regrava) a busca
    passava a preferir OUTRO país — o que tivesse herdado aquele id. A suíte
    inteira pegou o mesmo problema de um jeito mais barato: com o cache vivo
    entre testes, "cancun" abria em Changchun, porque o id guardado apontava
    para a China no banco daquele teste.

    O que se poupava era uma consulta por chave primária indexada, uma vez por
    busca sem contexto — nada perto de servir a cidade errada.
    """
    return ConfigCountry.objects.filter(code__iexact='BR').values_list('id', flat=True).first()


class CityViewSet(viewsets.ModelViewSet):
    serializer_class = CitySerializer
    pagination_class = None

    def _cidades_do_estado(self, base, state_id):
        """AS CIDADES DE UM ESTADO, AOS POUCOS E COM BUSCA NO SERVIDOR.

        É a coluna "Cidades" de Configurações › Países & Estados. Ela pedia o
        estado inteiro e desenhava tudo: com o planeta no catálogo, clicar em
        São Paulo (5.329 cidades, 1 MB) ou no Paraná (7.549, 1,5 MB) travava a
        aba por mais de um minuto. O servidor nunca foi o gargalo — 174 ms e 291
        ms, medidos —; o gargalo era mandar sete mil linhas para uma coluna que
        mostra quinze.

        `q` procura DENTRO do estado (o subconjunto é pequeno, então um
        `contains` simples resolve, ao contrário da busca geral de cidade, que
        vasculha 3,4 milhões e precisa das camadas de `buscaDeCidade`).
        `offset`/`limit` trazem a próxima leva quando a rolagem pede.

        A FATIA SÓ ACONTECE NA LISTAGEM — quem edita e quem apaga sai antes, no
        alto de `get_queryset`.
        """
        from django.db.models import Q

        from .textsearch import search_terms

        achados = base.filter(state_id=state_id)
        for termo in search_terms(self.request.query_params.get('q') or ''):
            achados = achados.filter(Q(name_ascii__contains=termo) | Q(aliases__contains=termo))
        def numero(nome, padrao, teto):
            bruto = (self.request.query_params.get(nome) or '').strip()
            valor = int(bruto) if bruto.isdigit() else padrao
            return max(0, min(valor, teto))

        inicio = numero('offset', 0, 10_000_000)
        quantos = numero('limit', TETO_DO_ESTADO, TETO_PEDIDO_DO_ESTADO) or TETO_DO_ESTADO
        return achados[inicio:inicio + quantos]

    def _lista_aberta(self, base, prefer_ids):
        """O QUE O CAMPO MOSTRA ANTES DE ALGUÉM DIGITAR (Fred, 24/09/2026:
        "quando eu clicar em cima, já tem que abrir o dropdown").

        Em ordem alfabética o campo abria em "Abadia de Goiás, Abadiânia,
        Abaeté…" — sessenta linhas que ninguém procura, e a sensação de que ele
        não respondeu. Pela POPULAÇÃO ele abre em São Paulo, Rio, Brasília: as
        que de fato se digita. É a mesma escolha de
        `buscaDeLugar::_sugestoes_iniciais`.

        Quem tem contexto (os destinos do roteiro) vê as maiores DELE; quem não
        tem, as do país da casa.
        """
        if prefer_ids:
            base = base.filter(state__country_id__in=prefer_ids)
        return base.order_by('-populacao', 'name')[:TETO_DA_BUSCA]

    def get_queryset(self):
        from django.db.models import Case, When, Value, IntegerField

        # EDITAR E APAGAR NÃO PASSAM PELAS LISTAGENS DAQUI.
        #
        # O `get_object` do DRF procura dentro do que este método devolve — e o
        # que ele devolve para uma listagem é FATIADO (as sessenta da busca, as
        # cem de um estado). Procurar dentro de uma fatia dá um 404 mentiroso:
        # editar ou apagar uma cidade que não estivesse entre as sessenta
        # primeiras do alfabeto respondia "não encontrado", e a tela de Países &
        # Estados só dizia "Erro ao salvar cidade". Medido: PATCH em São Paulo →
        # 404. (Em PostgreSQL é pior: filtrar um queryset fatiado é erro em
        # tempo de execução.)
        # `getattr` porque `action` só existe quando o pedido passou pelo
        # roteador: quem instancia o ViewSet direto (o campo de cidade, e os
        # testes que cobram as duas portas de busca) está pedindo a LISTAGEM.
        if getattr(self, 'action', 'list') != 'list':
            return ConfigCity.objects.select_related('state__country', 'state__country__continent')

        state_id = self.request.query_params.get('state_id')
        # `prefer`/`country_ids`: países a PRIORIZAR no ranking (não filtram — cidades
        # deles aparecem primeiro, mas outras cidades continuam pesquisáveis). Sem
        # busca, mostramos só as cidades dos países preferidos (contexto do roteiro).
        prefer = self.request.query_params.get('prefer') or self.request.query_params.get('country_ids')
        q = self.request.query_params.get('q')
        base = ConfigCity.objects.select_related('state__country', 'state__country__continent')
        if state_id:
            return self._cidades_do_estado(base, state_id)
        prefer_ids = [int(x) for x in (prefer or '').split(',') if x.strip().isdigit()]
        # SEM CONTEXTO, O PAÍS DA CASA VEM PRIMEIRO (Fred, 24/09/2026). Quem
        # digita "local de nascimento" num cadastro daqui quase sempre procura
        # uma cidade brasileira, e sem isso "Santos" trazia a de Cabo Verde
        # antes da do litoral paulista. Com busca isso vale só para o RANKING:
        # nenhuma cidade deixa de ser encontrada, só muda quem aparece antes;
        # SEM busca, é ele que decide o que a lista ABERTA mostra.
        #
        # A tela que TEM contexto (os destinos do roteiro, na aba Terrestre)
        # manda o `prefer` dela e continua mandando — ali o país da casa não
        # tem nada a ver com a pergunta.
        if not prefer_ids:
            do_brasil = _id_do_pais_da_casa()
            if do_brasil:
                prefer_ids = [do_brasil]

        if q:
            from django.db.models import Q

            from .buscaDeCidade import PISO_DA_SEGUNDA_CAMADA, ids_das_cidades
            from .textsearch import search_terms

            # Busca por PEDAÇOS. Quem procura escreve o que sabe, na ordem que
            # lembra: "Porto Portugal", "Porto, Portugal", "porto pt". Comparando
            # a frase inteira com o nome da cidade, nada disso achava Porto — só
            # "porto" sozinho achava. Cada pedaço é procurado por conta própria,
            # e ele pode ser a cidade, o estado ou o país.
            termos = search_terms(q)
            if not termos:
                # Texto sem palavra nenhuma ("...", "   -   ") é o mesmo que
                # campo vazio: vale a lista aberta, e não o alfabeto.
                return self._lista_aberta(base, prefer_ids)

            # QUEM ACHA É `buscaDeCidade`, EM CAMADAS. O filtro que morava aqui
            # era um LIKE '%texto%' sobre 3,4 milhões de cidades, mais o mesmo
            # LIKE nos apelidos, mais dois JOINs com LIKE (estado e país): 1,3
            # segundo por tecla, medido neste catálogo. Lá a mesma pergunta é
            # feita primeiro pelo ÍNDICE (o prefixo vira faixa), depois só nas
            # cidades grandes, e só então no catálogo inteiro; e o qualificador
            # ("portugal") vira uma lista de ids de estado, em vez de JOIN.
            ids = ids_das_cidades(termos, base, limite=TETO_DA_BUSCA)
            if not ids and len(termos) > 1:
                # Termo demais (um endereço colado inteiro, por exemplo) não pode
                # zerar a busca: nesse caso vale o primeiro pedaço, que é a cidade.
                ids = ids_das_cidades(termos[:1], base, limite=TETO_DA_BUSCA)
            qs = base.filter(id__in=ids)

            principal = termos[0]
            # As frases que o começo da busca pode formar, da maior para a menor:
            # "sao paulo brasil" → ['sao paulo brasil', 'sao paulo', 'sao']. Sem
            # isso, procurar "são paulo brasil" trazia São Bento do Sapucaí na
            # frente — casava 'sao' e 'paulo' em pedaços soltos do nome.
            frases = [' '.join(termos[:k]) for k in range(len(termos), 0, -1)]
            comeca = Q()
            for f in frases:
                comeca |= Q(name_ascii__startswith=f) | Q(aliases__startswith=f)

            order = []
            if prefer_ids:   # cidades dos países selecionados vêm primeiro
                qs = qs.annotate(_pref=Case(
                    When(state__country_id__in=prefer_ids, then=Value(0)),
                    default=Value(1), output_field=IntegerField()))
                order.append('_pref')
            # A cidade em si ganha de quem só casou pelo estado/país: procurando
            # "porto portugal", Porto vem antes de Lisboa/Portugal. Depois o
            # apelido em português (ex.: 'roma'→Roma/Itália), depois quem COMEÇA
            # com o termo, depois o nome.
            #
            # O RANKING AGORA CUSTA QUASE NADA: ele roda sobre as dezenas de
            # linhas que as camadas trouxeram, e não sobre tudo o que o LIKE
            # casava.
            exatos_por_nome = ids_com_nome_exato(q, 'cidade')
            ids_do_termo = ids_que_casam(principal, 'cidade')
            qs = qs.annotate(
                # UMA CIDADE QUE SE CHAMA ASSIM GANHA DO APELIDO QUE ALGUÉM DEU
                # A OUTRA — DESDE QUE SEJA UMA CIDADE QUE ALGUÉM CONHECE.
                #
                # São três níveis: 0) a cidade SE CHAMA o que se digitou E é
                # grande; 1) exato de qualquer jeito (nome próprio de vilarejo,
                # ou um OUTRO nome da cidade); 2) o resto.
                #
                # O nível 0 existe porque o GeoNames traz LIXO nos nomes
                # alternativos, e tratá-lo como equivalente ao nome principal
                # fazia a cidade errada abrir a lista: "cancun" abria em
                # CHANGCHUN (5,7 milhões de habitantes, com "Cancun" entre os
                # outros nomes) e Cancún (888 mil) vinha depois; "porto" abria em
                # BORDÉUS, que tem "porto" na mesma lista. Empatados, quem
                # decidia era a população — e a cidade grande de nome nenhum
                # parecido ganhava da certa.
                #
                # E O PISO NÃO É DETALHE: sem ele a regra atropela o caso
                # oposto, que também é real e está travado em
                # `tests_lugar_em_todo_lugar.py`. "Muñique" é um povoado
                # espanhol de TREZENTOS habitantes cujo nome, sem acento, é
                # exatamente "munique" — e ele não pode tirar Munique da frente
                # só por se chamar assim. O apelido de uma cidade de verdade
                # vale mais que o nome próprio de um lugarejo; o que ele não
                # pode é valer mais que o nome próprio de OUTRA cidade de
                # verdade. O piso é o mesmo de `buscaDeCidade`, e pelo mesmo
                # motivo: é o corte entre cidade e vilarejo.
                _exato=Case(When(Q(name_ascii__in=frases)
                                 & Q(populacao__gte=PISO_DA_SEGUNDA_CAMADA), then=Value(0)),
                            # 1) UMA CIDADE QUE ALGUÉM CONHECE, casando de
                            # qualquer jeito. Ela vem antes do nome exato de um
                            # lugar que ninguém conhece, e isso é o que conserta
                            # "port": havia sete vilarejos franceses chamados
                            # exatamente "Port" abrindo a lista, e o Porto —
                            # 252 mil habitantes, e o que a pessoa estava
                            # escrevendo — aparecia depois deles.
                            When(populacao__gte=PISO_DA_SEGUNDA_CAMADA, then=Value(1)),
                            # 2) o nome exato de um lugar pequeno. Continua na
                            # frente do resto: quem escreve o nome inteiro de um
                            # vilarejo quer o vilarejo.
                            *([When(id__in=exatos_por_nome, then=Value(2))] if exatos_por_nome else []),
                            When(Q(name_ascii__in=frases) | Q(aliases__in=frases), then=Value(2)),
                            default=Value(3), output_field=IntegerField()),
                # "A CIDADE EM SI" inclui quem casou por OUTRO NOME: Munich casa
                # "munique" pela tabela de nomes, e sem isto perdia para Muñique
                # — que casa no nome principal e tem 300 habitantes.
                _cidade=Case(*([When(id__in=ids_do_termo, then=Value(0))] if ids_do_termo else []),
                             When(Q(name_ascii__contains=principal) | Q(aliases__contains=principal),
                                  then=Value(0)),
                             default=Value(1), output_field=IntegerField()),
                _alias=Case(When(aliases__contains=principal, then=Value(0)),
                            default=Value(1), output_field=IntegerField()),
                _rank=Case(*([When(id__in=exatos_por_nome, then=Value(0))] if exatos_por_nome else []),
                           When(comeca, then=Value(0)),
                           default=Value(1), output_field=IntegerField()))
            # E o DESEMPATE é o tamanho do lugar, não o alfabeto: com o catálogo
            # do mundo, "paris" bate em oito Paris e a que se procura é a maior.
            order += ['_exato', '_cidade', '_alias', '_rank', '-populacao', 'name']
            return qs.order_by(*order)[:TETO_DA_BUSCA]

        # Sem busca: a lista que o campo abre (as maiores do contexto ou, sem
        # contexto, as do país da casa — `prefer_ids` já foi preenchido acima).
        return self._lista_aberta(base, prefer_ids)

    get_permissions = _settings_perm('settings_countries')

    def perform_create(self, serializer):
        state = get_object_or_404(ConfigState, pk=self.request.data.get('state_id'))
        serializer.save(state=state)

    @action(detail=True, methods=['post'], url_path='coordenada')
    def gravar_coordenada(self, request, pk=None):
        """Guarda ONDE a cidade fica, aprendido de quem já a procurou no mapa.

        O catálogo nasceu sem coordenada; quem monta um roteiro descobre a da
        cidade ao pôr o ponto no mapa. Guardar aqui faz o próximo roteiro (de
        qualquer pessoa) não depender mais do serviço de fora — que tem limite
        por segundo e some quando a CSP do servidor não o libera.

        Só PREENCHE o que está vazio: corrigir uma coordenada errada é mexer no
        catálogo, e isso é a tela de Configurações, com a permissão dela. Assim
        qualquer pessoa que monta roteiro pode alimentar o catálogo sem poder
        estragá-lo.
        """
        cidade = self.get_queryset().model.objects.filter(pk=pk).first()
        if not cidade:
            raise Http404
        if cidade.latitude is not None and cidade.longitude is not None:
            return Response(CitySerializer(cidade).data)
        try:
            lat = float(request.data.get('latitude'))
            lng = float(request.data.get('longitude'))
        except (TypeError, ValueError):
            return Response({'error': 'Coordenada inválida.'}, status=400)
        if not (-90 <= lat <= 90) or not (-180 <= lng <= 180):
            return Response({'error': 'Coordenada fora do mundo.'}, status=400)
        cidade.latitude, cidade.longitude = lat, lng
        cidade.save(update_fields=['latitude', 'longitude'])
        return Response(CitySerializer(cidade).data)



class StateViewSet(viewsets.ModelViewSet):
    serializer_class = StateSerializer
    pagination_class = None

    def get_queryset(self):
        country_id = self.request.query_params.get('country_id')
        if country_id:
            return (ConfigState.objects.filter(country_id=country_id)
                    .select_related('country').annotate(city_count_a=Count('cities')))
        if self.request.query_params.get('all'):
            return (ConfigState.objects.all().select_related('country')
                    .annotate(city_count_a=Count('cities')).order_by('country__name', 'name'))
        return ConfigState.objects.none()

    get_permissions = _settings_perm('settings_countries')

    def perform_create(self, serializer):
        country = get_object_or_404(ConfigCountry, pk=self.request.data.get('country_id'))
        serializer.save(country=country)



# ── Tipos de Acomodação ────────────────────────────────────────────────────

# Filtro de escopo (por-roteiro) na LISTAGEM de tipos de acomodação/cabine:
#   ?itinerary=<id> → SÓ os tipos exclusivos daquele roteiro (pop-up de gestão);
#   ?for=<id>       → tipos RESOLVIDOS do roteiro: os próprios se existirem, senão
#                     os globais (usado pelos seletores do roteiro — regra "substituir");
#   sem parâmetro   → só os GLOBAIS (Settings/vouchers).
# Só afeta a listagem — detalhe/edição/exclusão acessam qualquer linha por id.
def _scoped_config_qs(qs, view):
    if view.action != 'list':
        return qs
    it = view.request.query_params.get('itinerary')
    if it:
        return qs.filter(itinerary_id=it)
    forr = view.request.query_params.get('for')
    if forr:
        scoped = qs.filter(itinerary_id=forr)
        return scoped if scoped.exists() else qs.filter(itinerary__isnull=True)
    # Sem escopo nenhum: o modelo padrão. Nas cabines ele é por veículo — o
    # catálogo do trem não se mistura com o do navio.
    qs = qs.filter(itinerary__isnull=True)
    if hasattr(qs.model, 'kind'):
        qs = qs.filter(kind=view.request.query_params.get('kind') or 'navio')
    return qs


class AccommodationSerializer(serializers.ModelSerializer):
    # `name` declarado explícito p/ NÃO herdar o UniqueValidator que o DRF gera do
    # UniqueConstraint de campo único (ele ignora a condição `itinerary IS NULL` e
    # barraria criar um tipo do roteiro com nome que já existe no global).
    name = serializers.CharField(max_length=200)

    class Meta:
        model = ConfigAccommodation
        fields = ['id', 'name', 'capacity', 'is_couple', 'itinerary']
        validators = []   # unicidade por ESCOPO validada manualmente (validate)

    def validate(self, attrs):
        name = attrs.get('name', getattr(self.instance, 'name', None))
        itin = attrs.get('itinerary', getattr(self.instance, 'itinerary', None))
        qs = ConfigAccommodation.objects.filter(name=name, itinerary=itin)
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError({'name': 'Já existe um tipo com esse nome aqui.'})
        return attrs


class AccommodationViewSet(_ScopedTypeMixin, viewsets.ModelViewSet):
    serializer_class = AccommodationSerializer
    # Sem paginação, como os outros catálogos de Configurações: quem chama lê a
    # lista INTEIRA (é ela que vira a lista de ocupações do custo, do bloqueio e
    # do contrato). Paginado em 20, o corte era silencioso — a tela mostrava
    # menos tipos do que existem e ninguém sabia por quê.
    pagination_class = None
    get_permissions  = _settings_perm('settings_accommodations')

    def get_queryset(self):
        return _scoped_config_qs(ConfigAccommodation.objects.all(), self)


# ── Tipos de Cabine (navio) ────────────────────────────────────────────────

class ShipCabinSerializer(serializers.ModelSerializer):
    name = serializers.CharField(max_length=200)   # sem UniqueValidator herdado
    # DE ONDE a cabine veio, só para LER: a que nasceu de um setor do veículo
    # volta com "Trazer as cabines"; a que alguém pôs à mão, não — e a tela do
    # roteiro precisa dizer isso antes de deixar excluir. Escrever quem é o
    # setor de origem continua sendo coisa da cópia, nunca do formulário.
    source_sector = serializers.PrimaryKeyRelatedField(read_only=True)
    source_sector_name = serializers.CharField(source='source_sector.boat.name', read_only=True, default=None)

    class Meta:
        model = ConfigShipCabin
        fields = ['id', 'kind', 'category', 'name', 'capacity', 'is_couple', 'itinerary',
                  'source_sector', 'source_sector_name']
        validators = []   # unicidade por escopo (itinerary, category, name) — ver abaixo

    def validate(self, attrs):
        name = attrs.get('name', getattr(self.instance, 'name', None))
        cat  = attrs.get('category', getattr(self.instance, 'category', ''))
        itin = attrs.get('itinerary', getattr(self.instance, 'itinerary', None))
        # A unicidade é POR ESCOPO: o mesmo "Cabine Externa / Single" pode existir
        # no modelo padrão e em cada roteiro.
        tipo = attrs.get('kind', getattr(self.instance, 'kind', 'navio')) or 'navio'
        qs = ConfigShipCabin.objects.filter(name=name, category=cat or '', itinerary=itin, kind=tipo)
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError({'name': 'Já existe uma cabine com esse nome aqui.'})
        return attrs


class BoatSectorSerializer(serializers.ModelSerializer):
    boat_name       = serializers.CharField(source='boat.name', read_only=True)
    equivalent_name = serializers.CharField(source='equivalent.name', read_only=True)

    class Meta:
        model  = ConfigBoatSector
        fields = ['id', 'boat', 'boat_name', 'name', 'image', 'equivalent', 'equivalent_name']

    def validate(self, attrs):
        boat = attrs.get('boat', getattr(self.instance, 'boat', None))
        nome = (attrs.get('name', getattr(self.instance, 'name', '')) or '').strip()
        if not nome:
            raise serializers.ValidationError({'name': 'Escreva o nome do setor.'})
        qs = ConfigBoatSector.objects.filter(boat=boat, name__iexact=nome)
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError({'name': 'Este navio já tem um setor com esse nome.'})
        attrs['name'] = nome

        # A correspondência com o catálogo é de UMA para uma dentro do navio.
        equiv = attrs.get('equivalent', getattr(self.instance, 'equivalent', None))
        if equiv is not None:
            outra = ConfigBoatSector.objects.filter(boat=boat, equivalent=equiv)
            if self.instance:
                outra = outra.exclude(pk=self.instance.pk)
            if outra.exists():
                raise serializers.ValidationError(
                    {'equivalent': f'"{outra.first().name}" já corresponde a essa cabine neste navio.'})
        elif 'equivalent' not in attrs and not self.instance:
            # Cabine nova cujo nome já existe no catálogo nasce correspondida —
            # é o caso de quem partiu da lista padrão e não mudou nada.
            achada = ConfigShipCabin.objects.filter(itinerary__isnull=True, name__iexact=nome).first()
            if achada and not ConfigBoatSector.objects.filter(boat=boat, equivalent=achada).exists():
                attrs['equivalent'] = achada
        return attrs


class BoatSectorViewSet(viewsets.ModelViewSet):
    """Os setores de cabine de um navio (nome + foto + a cabine equivalente do
    catálogo). Filtra por ?boat=<id>; ?all=1 traz os de todos os navios, que é o
    que a tela de correlação precisa."""
    serializer_class = BoatSectorSerializer
    pagination_class = None
    parser_classes   = [MultiPartParser, FormParser, JSONParser]
    get_permissions  = _settings_perm('settings_boats')

    def get_queryset(self):
        qs = ConfigBoatSector.objects.select_related('boat', 'equivalent')
        if self.action == 'list':
            boat = self.request.query_params.get('boat')
            if boat:
                return qs.filter(boat_id=boat)
            if self.request.query_params.get('all'):
                tipo = self.request.query_params.get('kind') or 'navio'
                return qs.filter(boat__kind=tipo).order_by('boat__name', 'name')
            return qs.none()
        return qs


class ShipCabinViewSet(_ScopedTypeMixin, viewsets.ModelViewSet):
    serializer_class = ShipCabinSerializer
    # Idem: a lista do roteiro é lida inteira. Um roteiro com dois veículos passa
    # fácil de 20 linhas (cabine × ocupação), e a ordenação começa pelo `kind` —
    # então o corte em 20 escondia JUSTAMENTE as cabines de trem, que vêm
    # depois das de navio. Era isso que deixava o custo de trem sem cabine.
    pagination_class = None
    get_permissions  = _settings_perm('settings_ship_cabins')

    def get_queryset(self):
        return _scoped_config_qs(ConfigShipCabin.objects.all(), self)


# ── Cláusulas de contrato ───────────────────────────────────────────────────

class ContractClauseSerializer(serializers.ModelSerializer):
    class Meta:
        model  = ContractClause
        fields = ['id', 'name', 'content', 'is_default', 'created_at', 'updated_at']
        read_only_fields = ['created_at', 'updated_at']

    def validate_content(self, value):
        from core.sanitize import sanitize_html
        return sanitize_html(value)


class ContractClauseViewSet(viewsets.ModelViewSet):
    queryset         = ContractClause.objects.all()
    serializer_class = ContractClauseSerializer
    pagination_class = None
    get_permissions  = _settings_perm('settings_contract_clauses')

    def get_queryset(self):
        qs = ContractClause.objects.all()
        q = self.request.query_params.get('q', '').strip()
        if q:
            qs = qs.filter(Q(name__icontains=q))
        return qs


# ── Aeroportos ────────────────────────────────────────────────────────────

class AirportSerializer(serializers.ModelSerializer):
    class Meta:
        model  = Airport
        fields = ['id', 'name', 'iata_code', 'city', 'country', 'is_favorite']


class ConfigListPagination(PageNumberPagination):
    """Paginação para cadastros grandes (aeroportos, companhias aéreas, etc.).

    page_size_query_param permite que ações administrativas (export CSV,
    checagem de duplicidade na importação) peçam o conjunto completo via
    ?page_size=<alto>, sem afetar o carregamento normal da tela (rápido,
    50 itens por vez).
    """
    page_size = 50
    page_size_query_param = 'page_size'
    max_page_size = 10000


class AirportViewSet(viewsets.ModelViewSet):
    queryset         = Airport.objects.all()
    serializer_class = AirportSerializer
    pagination_class = ConfigListPagination
    get_permissions  = _settings_perm('settings_airports', action_perms={'seed': 'import_web'})

    def get_queryset(self):
        qs = Airport.objects.all()
        q = self.request.query_params.get('q', '').strip()
        if q:
            qs = busca_de_catalogo(qs, q, ('name', 'iata_code', 'city'))
        if self.request.query_params.get('favorites') in ('1', 'true', 'True'):
            qs = qs.filter(is_favorite=True)
        return qs.order_by('-is_favorite', 'name')

    @action(detail=False, methods=['get'], url_path='country-suggestions')
    def country_suggestions(self, request):
        """Países distintos com aeroportos cadastrados, filtrados por ?q=."""
        q = request.query_params.get('q', '').strip()
        qs = Airport.objects.exclude(country='')
        if q:
            qs = qs.filter(country__icontains=q)
        names = list(qs.values_list('country', flat=True).distinct().order_by('country')[:60])
        return Response(names)

    @action(detail=False, methods=['get'], url_path='city-suggestions')
    def city_suggestions(self, request):
        """Cidades distintas para um país, filtradas por ?q=. Requer ?country=."""
        country = request.query_params.get('country', '').strip()
        q       = request.query_params.get('q', '').strip()
        qs = Airport.objects.exclude(city='')
        if country:
            qs = qs.filter(country__iexact=country)
        if q:
            qs = qs.filter(city__icontains=q)
        cities = list(qs.values_list('city', flat=True).distinct().order_by('city')[:60])
        return Response(cities)

    @action(detail=False, methods=['post'])
    def seed(self, request):
        """Importa aeroportos mundiais do OurAirports em background, com progresso."""
        from config_api.management.commands.seed_airports import Command as SeedAirportsCommand

        def task(progress):
            created = SeedAirportsCommand().handle(clear=False, large_only=False, progress_callback=progress)
            return {'created': created}

        job_id = run_job('airports', 'Aeroportos (base mundial)', task)
        return Response({'job_id': job_id}, status=status.HTTP_202_ACCEPTED)


# ── Companhias Aéreas ────────────────────────────────────────────────────────

from .airline_logos import normalize_logo_bytes, normalized_kiwi_logo, save_airline_logo


# ── Conectores de IA (Configurações) ─────────────────────────────────────────

class AIConnectorSerializer(serializers.ModelSerializer):
    logo = serializers.SerializerMethodField()

    class Meta:
        model  = AIConnector
        fields = ['id', 'name', 'url', 'logo', 'is_favorite', 'is_active', 'order']

    def get_logo(self, obj):
        return obj.logo.url if obj.logo else None


class AIConnectorViewSet(viewsets.ModelViewSet):
    """Catálogo das IAs que a equipe usa (ChatGPT, Claude, Gemini…). Só guarda
    nome, link e logo — o sistema não conversa com nenhuma delas; os pop-ups de
    "… com IA" apenas oferecem o atalho para abrir o site."""
    queryset         = AIConnector.objects.all()
    serializer_class = AIConnectorSerializer
    pagination_class = ConfigListPagination
    get_permissions  = _settings_perm('settings_ai_connectors')

    def get_queryset(self):
        qs = AIConnector.objects.all()
        q = self.request.query_params.get('q', '').strip()
        if q:
            qs = qs.filter(Q(name__icontains=q) | Q(url__icontains=q))
        if self.request.query_params.get('active') in ('1', 'true', 'True'):
            qs = qs.filter(is_active=True)
        return qs

    @action(detail=True, methods=['post'], url_path='logo', parser_classes=[MultiPartParser, FormParser])
    def set_logo(self, request, pk=None):
        """Define/remove a logo. A imagem passa pelo pipeline central
        (core/images.py): conteúdo validado, metadados removidos e saída WebP."""
        obj = self.get_object()
        if str(request.data.get('clear', '')).lower() in ('1', 'true'):
            if obj.logo:
                obj.logo.delete(save=True)
            return Response(AIConnectorSerializer(obj, context=self.get_serializer_context()).data)
        f = request.FILES.get('logo') or request.FILES.get('file')
        if not f:
            return Response({'error': 'Envie a imagem.'}, status=status.HTTP_400_BAD_REQUEST)
        from core import images as imgsvc
        from django.core.exceptions import ValidationError as DjangoValidationError
        try:
            processed = imgsvc.process_image(f, preset='logo', max_dim=320)
        except DjangoValidationError as e:
            return Response({'error': (e.messages[0] if e.messages else 'Imagem inválida.')},
                            status=status.HTTP_400_BAD_REQUEST)
        # Substituição segura: grava a nova e só então descarta a antiga.
        antiga = obj.logo if obj.logo else None
        nome_antigo = antiga.name if antiga else ''
        obj.logo.save('logo.webp', processed.content, save=True)
        if nome_antigo and nome_antigo != obj.logo.name:
            try:
                antiga.storage.delete(nome_antigo)
            except Exception:
                logger.warning('Logo antiga %s não removida', nome_antigo, exc_info=True)
        return Response(AIConnectorSerializer(obj, context=self.get_serializer_context()).data)


class AirlineSerializer(serializers.ModelSerializer):
    logo = serializers.SerializerMethodField()

    class Meta:
        model  = Airline
        fields = ['id', 'name', 'iata_code', 'country', 'is_favorite', 'logo']

    def get_logo(self, obj):
        return obj.logo.url if obj.logo else None


class AirlineViewSet(viewsets.ModelViewSet):
    queryset         = Airline.objects.all()
    serializer_class = AirlineSerializer
    pagination_class = ConfigListPagination
    get_permissions  = _settings_perm('settings_airlines',
                                      action_perms={'seed': 'import_web', 'fetch_logo': 'import_web'})

    def get_queryset(self):
        qs = Airline.objects.all()
        q = self.request.query_params.get('q', '').strip()
        if q:
            qs = busca_de_catalogo(qs, q, ('name', 'iata_code'))
        if self.request.query_params.get('favorites') in ('1', 'true', 'True'):
            qs = qs.filter(is_favorite=True)
        return qs.order_by('-is_favorite', 'name')

    @action(detail=True, methods=['post'], url_path='logo', parser_classes=[MultiPartParser, FormParser])
    def set_logo(self, request, pk=None):
        """Define/remove a logo (upload manual, já recortada no front). Normaliza para 320×160."""
        airline = self.get_object()
        if str(request.data.get('clear', '')).lower() in ('1', 'true'):
            if airline.logo:
                airline.logo.delete(save=True)
            return Response(AirlineSerializer(airline, context=self.get_serializer_context()).data)
        f = request.FILES.get('logo')
        if not f:
            return Response({'error': 'Envie a imagem.'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            cf = normalize_logo_bytes(f.read())
        except ValueError:
            return Response({'error': 'Imagem inválida.'}, status=status.HTTP_400_BAD_REQUEST)
        save_airline_logo(airline, cf)
        return Response(AirlineSerializer(airline, context=self.get_serializer_context()).data)

    @action(detail=True, methods=['post'], url_path='fetch-logo')
    def fetch_logo(self, request, pk=None):
        """Baixa a logo da internet (Kiwi) pelo código IATA e normaliza para 320×160."""
        airline = self.get_object()
        if not (airline.iata_code or '').strip():
            return Response({'error': 'A companhia não tem código IATA.'}, status=status.HTTP_400_BAD_REQUEST)
        cf = normalized_kiwi_logo(airline.iata_code)
        if cf is None:
            return Response({'error': 'Logo não encontrada na internet para este código IATA.'}, status=status.HTTP_404_NOT_FOUND)
        save_airline_logo(airline, cf)
        return Response(AirlineSerializer(airline, context=self.get_serializer_context()).data)

    @action(detail=False, methods=['post'])
    def seed(self, request):
        """Importa companhias aéreas em background via OpenFlights, com progresso."""
        from config_api.management.commands.seed_airlines import Command as SeedAirlinesCommand

        def task(progress):
            created = SeedAirlinesCommand().handle(clear=False, progress_callback=progress)
            return {'created': created}

        job_id = run_job('airlines', 'Companhias Aéreas (base mundial)', task)
        return Response({'job_id': job_id}, status=status.HTTP_202_ACCEPTED)


# ── Mapas de Ônibus ────────────────────────────────────────────────────────

class BusMapRowSerializer(serializers.ModelSerializer):
    class Meta:
        model  = BusMapRow
        fields = ['id', 'deck', 'order', 'left_seats', 'right_seats', 'left_labels', 'right_labels']


class BusMapMediaSerializer(serializers.ModelSerializer):
    url = serializers.SerializerMethodField()

    class Meta:
        model  = BusMapMedia
        fields = ['id', 'bus_map', 'file', 'url', 'kind', 'order']
        extra_kwargs = {'file': {'write_only': True}}
        read_only_fields = ['kind']

    def get_url(self, obj):
        try:
            return obj.file.url
        except ValueError:
            return None


class BusMapSerializer(serializers.ModelSerializer):
    rows = BusMapRowSerializer(many=True, required=False)
    # As fotos só saem na leitura: quem envia é o endpoint de mídia (multipart),
    # como no navio.
    media = serializers.SerializerMethodField()

    class Meta:
        model  = BusMap
        fields = ['id', 'key', 'label', 'order', 'is_active', 'deck_count', 'rows',
                  'bus_class', 'website', 'description', 'attractions', 'is_global', 'media']

    def get_media(self, obj):
        itens = [m for m in obj.media.all() if not m.is_deleted]
        return BusMapMediaSerializer(itens, many=True, context=self.context).data

    def _save_rows(self, bus_map, rows_data):
        bus_map.rows.all().delete()
        BusMapRow.objects.bulk_create([
            BusMapRow(bus_map=bus_map, order=i, deck=row.get('deck', 1),
                      left_seats=row.get('left_seats', 0), right_seats=row.get('right_seats', 0),
                      left_labels=row.get('left_labels', []), right_labels=row.get('right_labels', []))
            for i, row in enumerate(rows_data)
        ])
        # delete()+bulk_create burlam o signal e o diff do BusMap não inclui as linhas
        # (relação reversa) → o redesenho do layout ficaria invisível. Loga um resumo.
        from audit.tracking import log_event
        log_event('update', model_name='BusMap', model_label='Mapa de ônibus',
                  object_id=bus_map.pk, object_repr=str(bus_map),
                  changes={'Layout de assentos': {'antes': '—', 'depois': f'{len(rows_data)} linha(s) redefinidas'}})

    def create(self, validated_data):
        rows_data = validated_data.pop('rows', [])
        bus_map = BusMap.objects.create(**validated_data)
        if rows_data:
            self._save_rows(bus_map, rows_data)
        return bus_map

    def update(self, instance, validated_data):
        rows_data = validated_data.pop('rows', None)
        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        instance.save()
        if rows_data is not None:
            self._save_rows(instance, rows_data)
        return instance


class BusMapMediaViewSet(viewsets.ModelViewSet):
    """Fotos/vídeos de um ônibus (upload multipart) — mesma receita do barco."""
    serializer_class = BusMapMediaSerializer
    pagination_class = None
    parser_classes = [MultiPartParser, FormParser, JSONParser]
    get_permissions = _settings_perm('settings_bus_maps', extra_write=['reorder', 'restore'])

    def get_queryset(self):
        qs = BusMapMedia.objects.all()
        bus_map = self.request.query_params.get('bus_map')
        if bus_map:
            qs = qs.filter(bus_map_id=bus_map)
        if self.action == 'list':
            qs = qs.filter(is_deleted=False)
        return qs

    # Soft-delete, como no barco: excluir só marca (dá para restaurar pelo id).
    def destroy(self, request, *args, **kwargs):
        obj = self.get_object()
        if not obj.is_deleted:
            obj.is_deleted = True
            obj.save(update_fields=['is_deleted'])
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=True, methods=['post'])
    def restore(self, request, pk=None):
        obj = self.get_object()
        if obj.is_deleted:
            obj.is_deleted = False
            obj.save(update_fields=['is_deleted'])
        return Response(BusMapMediaSerializer(obj, context=self.get_serializer_context()).data)

    def perform_create(self, serializer):
        from passengers.validators import validate_media_file
        from django.core.exceptions import ValidationError as DjangoValidationError
        from rest_framework.exceptions import ValidationError as DRFValidationError
        f = self.request.FILES.get('file')
        if not f:
            raise DRFValidationError({'file': ['Envie um arquivo de imagem ou vídeo.']})
        try:
            kind_str, processed = validate_media_file(f)
        except DjangoValidationError as e:
            raise DRFValidationError({'file': e.messages})
        kind = BusMapMedia.VIDEO if kind_str == 'video' else BusMapMedia.IMAGE
        serializer.save(kind=kind, file=processed)

    @action(detail=False, methods=['post'], url_path='reorder')
    def reorder(self, request):
        ids = request.data.get('ids', [])
        for i, mid in enumerate(ids):
            BusMapMedia.objects.filter(id=mid).update(order=i)
        return Response({'ok': True})


class BusMapViewSet(viewsets.ModelViewSet):
    queryset         = BusMap.objects.prefetch_related('rows', 'media').all()
    serializer_class = BusMapSerializer
    pagination_class = None
    get_permissions  = _settings_perm('settings_bus_maps')

    def get_queryset(self):
        """O catálogo mostra os ônibus de TODO MUNDO. Um ônibus criado dentro de
        um roteiro (`is_global=False`) fica só lá — quem quiser ver todos pede
        `?todos=1` (é o que a aba Rodoviário faz para achar o dela)."""
        qs = super().get_queryset()
        if self.action == 'list' and self.request.query_params.get('todos') != '1':
            qs = qs.filter(is_global=True)
        return qs


# ── Configurações globais do sistema ─────────────────────────────────────────

class SystemSettingsSerializer(serializers.ModelSerializer):
    # Quem sempre recebe os avisos das listas. Grava por id; devolve também os
    # dados (nome/e-mail) para a tela não precisar de uma segunda requisição.
    list_notification_users_data = serializers.SerializerMethodField()

    def get_list_notification_users_data(self, obj):
        saida = []
        for u in obj.list_notification_users.all():
            perms = getattr(u, 'permissions', None)
            saida.append({
                'id': u.id,
                'name': (u.get_full_name() or u.username),
                'email': u.email,
                # A tela mostra a foto do usuário na pílula — vai junto para não
                # precisar de uma segunda requisição só por causa do avatar.
                'avatar_url': (perms.avatar.url if perms and perms.avatar else None),
            })
        return saida

    class Meta:
        model  = SystemSettings
        fields = ['deadline_notification_emails', 'list_notification_users', 'list_notification_users_data',
                  'a_vista_discount_mode', 'a_vista_discount_value', 'a_vista_payment_method',
                  'passenger_address_required',
                  'text_font_family', 'text_font_size', 'text_align', 'text_line_height',
                  'text_color', 'text_highlight']

    def validate_text_font_size(self, v):
        # Corpo de texto fora disto não é escolha, é engano (e o editor fica
        # impossível de usar).
        return max(9, min(int(v or 15), 32))

    def validate_text_line_height(self, v):
        return max(100, min(int(v or 160), 300))

    # As duas cores só aceitam hexadecimal (ou vazio, que é "sem cor"): o valor
    # vai direto para uma variável de CSS, então texto solto aqui viraria estilo
    # quebrado na tela de todo mundo.
    def _cor(self, v):
        v = (v or '').strip()
        if not v:
            return ''
        if not re.fullmatch(r'#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})', v):
            raise serializers.ValidationError('Cor inválida — use hexadecimal, como #1f2937.')
        return v.lower()

    def validate_text_color(self, v):
        return self._cor(v)

    def validate_text_highlight(self, v):
        return self._cor(v)

@api_view(['GET', 'PATCH'])
@permission_classes([IsAuthenticated])
def system_settings(request):
    u = request.user
    is_admin = bool(u and (u.is_staff or u.is_superuser))
    obj = SystemSettings.get()
    if request.method == 'PATCH':
        if not is_admin:
            return Response({'detail': 'Sem permissão.'}, status=status.HTTP_403_FORBIDDEN)
        ser = SystemSettingsSerializer(obj, data=request.data, partial=True)
        ser.is_valid(raise_exception=True)
        ser.save()
        return Response(ser.data)
    # GET: admin vê tudo; os demais (ex.: agência montando um contrato) recebem só os
    # padrões de desconto à vista, que o formulário de contrato precisa ler.
    data = SystemSettingsSerializer(obj).data
    if not is_admin:
        # `passenger_address_required` entra aqui porque QUEM CADASTRA passageiro
        # precisa dela para saber se cobra o endereço — e cadastrar passageiro
        # não é privilégio de admin.
        # O padrão de formatação também vem para todo mundo: quem ESCREVE no
        # roteiro precisa ver o texto com a cara que ele vai ter, e isso não é
        # privilégio de admin (mudar o padrão, sim — o PATCH continua fechado).
        data = {k: data.get(k) for k in ('a_vista_discount_mode', 'a_vista_discount_value',
                                         'a_vista_payment_method', 'passenger_address_required',
                                         'text_font_family', 'text_font_size', 'text_align',
                                         'text_line_height', 'text_color', 'text_highlight')}
    return Response(data)


# ── Configurações de pagamento (arredondamento padrão dos roteiros) ─────────

class PaymentSettingsSerializer(serializers.ModelSerializer):
    class Meta:
        model  = PaymentSettings
        fields = ['down_payment_rounding', 'installment_rounding']


@api_view(['GET', 'PATCH'])
@permission_classes([IsAuthenticated])
def payment_settings(request):
    """O arredondamento PADRÃO dos roteiros. Todo mundo lê (o roteiro precisa
    dele para mostrar o que está herdando); só a operadora muda."""
    u = request.user
    obj = PaymentSettings.get()
    if request.method == 'PATCH':
        if not bool(u and (u.is_staff or u.is_superuser)):
            return Response({'detail': 'Sem permissão.'}, status=status.HTTP_403_FORBIDDEN)
        ser = PaymentSettingsSerializer(obj, data=request.data, partial=True)
        ser.is_valid(raise_exception=True)
        ser.save()
        return Response(ser.data)
    return Response(PaymentSettingsSerializer(obj).data)


# ── Padrões do CÁLCULO dos roteiros (aba Valores) ──────────────────────────







# ── Configurações de reserva (percentuais) ──────────────────────────────────

class ReservationSettingsSerializer(serializers.ModelSerializer):
    class Meta:
        model  = ReservationSettings
        fields = ['reserva_online_percent', 'pagamento_imediato_percent', 'reserva_operadora_percent', 'deadline_hours']

@api_view(['GET', 'PATCH'])
@permission_classes([IsAuthenticated])
def reservation_settings(request):
    u = request.user
    is_admin = bool(u and (u.is_staff or u.is_superuser))
    obj = ReservationSettings.get()
    if request.method == 'PATCH':
        # Só a operadora (admin) pode marcar/editar esses percentuais.
        if not is_admin:
            return Response({'detail': 'Sem permissão.'}, status=status.HTTP_403_FORBIDDEN)
        ser = ReservationSettingsSerializer(obj, data=request.data, partial=True)
        ser.is_valid(raise_exception=True)
        ser.save()
        return Response(ser.data)
    return Response(ReservationSettingsSerializer(obj).data)


# ── Logos configuráveis por lugar (branding) ────────────────────────────────
BRANDING_SLOTS = {
    'system':   'logo_system',    # legado (fallback geral / PDFs de lista)
    'sidebar':  'logo_sidebar',   # menu lateral
    'topbar':   'logo_topbar',    # barra branca do topo
    'login':    'logo_login',     # telas de login/recuperação
    'favicon':  'favicon',        # ícone do navegador
    'site':     'logo_site',      # vitrine pública
    'pdf':      'logo_pdf',       # PDF dos roteiros
    'contract': 'logo_contract',  # PDF dos contratos
    'voucher':  'logo_voucher',   # PDF dos vouchers
    'list':     'logo_list',      # PDF da lista de passageiros
    'share':    'logo_share',     # página do link público de documentos
    'email':    'logo_email',     # banner de assinatura de e-mail
}
# Campo da imagem ORIGINAL (não-destrutivo) de cada slot.
BRANDING_ORIGINAL_SLOTS = {slot: f'{field}_original' for slot, field in BRANDING_SLOTS.items()}


@api_view(['GET'])
@permission_classes([AllowAny])
def branding_logos(request):
    """URLs dos logos por lugar. PÚBLICO — usado até na tela de login e no favicon."""
    obj = SystemSettings.get()

    def url(f):
        if not f:
            return None
        try:
            return request.build_absolute_uri(f.url)
        except Exception:
            return f.url
    data = {slot: url(getattr(obj, field)) for slot, field in BRANDING_SLOTS.items()}
    # Não-destrutivo: URL da imagem original de cada slot + os dados de enquadramento.
    for slot, ofield in BRANDING_ORIGINAL_SLOTS.items():
        data[f'{slot}_original'] = url(getattr(obj, ofield, None))
    data['crops'] = obj.branding_crops or {}
    # Título da aba do navegador: valor cru p/ o campo + texto padrão quando vazio.
    data['title'] = obj.browser_title or ''
    data['title_fallback'] = 'Operadora'
    # Cores do tema (vazio = usa o padrão do CSS).
    data['color_primary'] = obj.color_primary or ''
    data['color_secondary'] = obj.color_secondary or ''
    return Response(data)


_HEX_RE = re.compile(r'^#[0-9a-fA-F]{6}$')


@api_view(['POST'])
def branding_colors_set(request):
    """Define as cores do tema. body: primary, secondary (hex #rrggbb; vazio = padrão)."""
    from users_api.permissions import has_any_perm
    if not has_any_perm(request.user, 'manage_settings', 'settings_operating_company_cores_edit'):
        return Response(status=status.HTTP_403_FORBIDDEN)

    def clean(v):
        v = (v or '').strip()
        if v and not _HEX_RE.match(v):
            return None, False
        return v, True

    primary, ok1 = clean(request.data.get('primary'))
    secondary, ok2 = clean(request.data.get('secondary'))
    if not ok1 or not ok2:
        return Response({'error': 'Cor inválida. Use o formato #rrggbb.'}, status=status.HTTP_400_BAD_REQUEST)
    obj = SystemSettings.get()
    obj.color_primary = primary
    obj.color_secondary = secondary
    obj.save(update_fields=['color_primary', 'color_secondary'])
    return Response({'color_primary': obj.color_primary, 'color_secondary': obj.color_secondary})


@api_view(['POST'])
def branding_title_set(request):
    """Define o título da aba do navegador. body: title (texto; vazio = limpar)."""
    from users_api.permissions import has_any_perm
    if not has_any_perm(request.user, 'manage_settings', 'settings_operating_company_logos_edit'):
        return Response(status=status.HTTP_403_FORBIDDEN)
    obj = SystemSettings.get()
    obj.browser_title = (request.data.get('title') or '').strip()[:120]
    obj.save(update_fields=['browser_title'])
    return Response({'title': obj.browser_title})


@api_view(['POST'])
@parser_classes([MultiPartParser, FormParser])
def branding_logo_set(request, slot):
    """Define/remove o logo de um lugar. body: image (multipart) OU clear=1."""
    from users_api.permissions import has_any_perm
    if not has_any_perm(request.user, 'manage_settings', 'settings_operating_company_logos_edit'):
        return Response(status=status.HTTP_403_FORBIDDEN)
    field = BRANDING_SLOTS.get(slot)
    if not field:
        return Response({'error': 'Lugar inválido.'}, status=status.HTTP_404_NOT_FOUND)
    ofield = BRANDING_ORIGINAL_SLOTS.get(slot)
    obj = SystemSettings.get()
    if str(request.data.get('clear', '')).lower() in ('1', 'true'):
        for fld in (field, ofield):
            old = getattr(obj, fld, None)
            if old:
                old.delete(save=False)
            setattr(obj, fld, None)
        crops = dict(obj.branding_crops or {}); crops.pop(slot, None); obj.branding_crops = crops
        obj.save(update_fields=[field, ofield, 'branding_crops'])
        return Response({'url': None})
    up = request.FILES.get('image') or request.FILES.get('logo')
    if not up:
        return Response({'error': 'Envie a imagem.'}, status=status.HTTP_400_BAD_REQUEST)
    from passengers.validators import validate_document_file, sanitize_image, parse_crop
    from django.core.exceptions import ValidationError as DjangoValidationError
    try:
        # Pipeline central: valida o conteúdo real e devolve WebP sem metadados.
        up = validate_document_file(up, allow_images=True, preset='logo')
    except DjangoValidationError as e:
        return Response({'error': (e.messages[0] if e.messages else 'Imagem inválida.')}, status=status.HTTP_400_BAD_REQUEST)
    # SUBSTITUIÇÃO SEGURA: guarda a referência antiga e só apaga o arquivo depois
    # que o novo estiver gravado (ver o obj.save() no fim desta função).
    antiga = getattr(obj, field) or None
    antiga_nome = antiga.name if antiga else ''
    setattr(obj, field, up)
    update_fields = [field]

    # Não-destrutivo: guarda a ORIGINAL (para reabrir/desfazer) + o recorte.
    orig = request.FILES.get('original')
    antiga_orig_nome = ''
    if orig:
        try:
            cf = sanitize_image(orig, max_dim=1600)
        except DjangoValidationError:
            cf = None
        if cf is not None:
            oldo = getattr(obj, ofield, None)
            antiga_orig_nome = oldo.name if oldo else ''
            getattr(obj, ofield).save('logo_orig.webp', cf, save=False)
            update_fields.append(ofield)
    crop = parse_crop(request.data.get('crop'))
    if crop:
        crops = dict(obj.branding_crops or {}); crops[slot] = crop; obj.branding_crops = crops
        update_fields.append('branding_crops')

    obj.save(update_fields=update_fields)
    # Referência nova já persistida → agora sim é seguro descartar os arquivos
    # antigos do storage (evita órfão no S3 sem arriscar perder a logo).
    _descartar_arquivo(obj, field, antiga_nome)
    _descartar_arquivo(obj, ofield, antiga_orig_nome)
    return Response({'url': request.build_absolute_uri(getattr(obj, field).url)})


def _descartar_arquivo(obj, field, nome_antigo):
    """Apaga do storage um arquivo que acabou de ser SUBSTITUÍDO. Só roda depois
    que a referência nova já está no banco; falha aqui não é fatal (um órfão é
    melhor do que uma imagem perdida)."""
    if not nome_antigo:
        return
    atual = getattr(obj, field, None)
    if atual and atual.name == nome_antigo:
        return                      # não trocou de arquivo: não apaga nada
    try:
        obj._meta.get_field(field).storage.delete(nome_antigo)
    except Exception:
        import logging
        logging.getLogger(__name__).warning('Não foi possível remover %s', nome_antigo, exc_info=True)


# ── Dados da operadora (UneWorld) — pré-preenche contratos ──────────────────

class OperatingCompanySerializer(serializers.ModelSerializer):
    # URL do endpoint que serve a imagem (com cache-bust por updated_at); o
    # arquivo em si é gravado na view (não pelo serializer).
    ceo_signature = serializers.SerializerMethodField()

    class Meta:
        model  = OperatingCompany
        fields = ['company_name', 'cnpj', 'seller', 'phone', 'mobile', 'email', 'website', 'address',
                  'agency_invite_email',
                  'pix_key_type', 'pix_key',
                  'default_signature_type', 'sms_verification',
                  'ceo_name', 'ceo_email', 'ceo_autentique_token', 'ceo_auto_sign', 'ceo_signature',
                  'updated_at']

    def get_ceo_signature(self, obj):
        if not obj.ceo_signature:
            return None
        ts = int(obj.updated_at.timestamp()) if obj.updated_at else 0
        return f'/api/config/operating-company/ceo-signature/?v={ts}'


CEO_SENSITIVE_FIELDS = ['ceo_name', 'ceo_email', 'ceo_autentique_token', 'ceo_auto_sign']


@api_view(['GET', 'PATCH'])
@parser_classes([MultiPartParser, FormParser, JSONParser])
@permission_classes([IsAuthenticated])
def operating_company(request):
    from users_api.permissions import has_any_perm
    # Ver os dados da operadora: base (legado) OU qualquer aba de dados/pix/assinatura.
    can_settings = has_any_perm(request.user, 'manage_settings',
                                'settings_operating_company_view', 'settings_operating_company_edit',
                                'settings_operating_company_dados_view', 'settings_operating_company_dados_edit',
                                'settings_operating_company_pix_view', 'settings_operating_company_pix_edit',
                                'settings_operating_company_assinatura_view', 'settings_operating_company_assinatura_edit')
    # Campos sensíveis do CEO ficam SÓ para quem pode ver a aba Assinatura.
    can_assinatura = has_any_perm(request.user, 'manage_settings',
                                  'settings_operating_company_view', 'settings_operating_company_edit',
                                  'settings_operating_company_assinatura_view', 'settings_operating_company_assinatura_edit')
    # Quem cria/vê contratos também precisa dos dados da operadora (cabeçalho do
    # contrato, PIX, forma de assinatura padrão) — mas NÃO dos campos sensíveis do
    # CEO (token Autentique). Sem isso, o form de contrato quebra para usuários de
    # agência, que podem criar contrato mas não têm acesso às Configurações.
    can_contract = has_any_perm(request.user, 'contracts_view', 'contracts_edit')
    if not (can_settings or can_contract):
        return Response(status=403)
    obj = OperatingCompany.get()
    if request.method == 'PATCH':
        if not has_any_perm(request.user, 'manage_settings', 'settings_operating_company_edit',
                            'settings_operating_company_dados_edit', 'settings_operating_company_pix_edit',
                            'settings_operating_company_assinatura_edit'):
            return Response({'error': 'Você não tem permissão para executar esta ação.'}, status=403)
        ser = OperatingCompanySerializer(obj, data=request.data, partial=True)
        ser.is_valid(raise_exception=True)
        ser.save()
        # Imagem da assinatura do CEO (multipart) — tratada fora do serializer.
        sig = request.FILES.get('ceo_signature')
        if sig is not None:
            from django.core.exceptions import ValidationError as DjangoValidationError
            from passengers.validators import validate_document_file
            try:
                # Pipeline central: assinatura vira WebP com transparência.
                sig = validate_document_file(sig, allow_images=True, preset='logo')
            except DjangoValidationError as e:
                return Response({'error': 'Assinatura inválida: ' + ' '.join(e.messages)}, status=400)
            obj.ceo_signature = sig
            obj.save(update_fields=['ceo_signature', 'updated_at'])
        elif str(request.data.get('ceo_signature_clear', '')).lower() in ('1', 'true', 'yes', 'on'):
            if obj.ceo_signature:
                obj.ceo_signature.delete(save=False)
            obj.ceo_signature = None
            obj.save(update_fields=['ceo_signature', 'updated_at'])
        return Response(OperatingCompanySerializer(obj).data)
    data = OperatingCompanySerializer(obj).data
    if not can_assinatura:
        for k in CEO_SENSITIVE_FIELDS:
            data.pop(k, None)
    return Response(data)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def operating_company_ceo_signature(request):
    """Serve a imagem da assinatura do CEO (para embutir no PDF físico)."""
    from django.http import FileResponse, Http404
    from users_api.permissions import has_any_perm
    if not has_any_perm(request.user, 'manage_settings', 'settings_operating_company_view',
                        'settings_operating_company_edit', 'settings_operating_company_assinatura_view',
                        'settings_operating_company_assinatura_edit', 'contracts_view', 'contracts_edit'):
        return Response(status=403)
    obj = OperatingCompany.get()
    if not obj.ceo_signature:
        raise Http404
    resp = FileResponse(obj.ceo_signature.open('rb'), as_attachment=False)
    resp['X-Frame-Options'] = 'SAMEORIGIN'
    return resp


# ── Termos e condições ───────────────────────────────────────────────────────

class TermsAndConditionsSerializer(serializers.ModelSerializer):
    class Meta:
        model  = TermsAndConditions
        fields = ['content', 'updated_at']
        read_only_fields = ['updated_at']

    def validate_content(self, value):
        from core.sanitize import sanitize_html
        return sanitize_html(value)


@api_view(['GET', 'PATCH'])
@permission_classes([AllowAny])
def terms_and_conditions(request):
    """GET é público (precisa ser lido antes/sem login, ex: tela de convite).
    PATCH exige permissão de edição dos termos."""
    obj = TermsAndConditions.get()
    if request.method == 'PATCH':
        from users_api.permissions import has_any_perm
        if not has_any_perm(request.user, 'manage_settings', 'settings_terms_edit'):
            return Response({'error': 'Você não tem permissão para executar esta ação.'}, status=403)
        ser = TermsAndConditionsSerializer(obj, data=request.data, partial=True)
        ser.is_valid(raise_exception=True)
        ser.save()
        return Response(ser.data)
    return Response(TermsAndConditionsSerializer(obj).data)


# ── Passo a passo de acionamento do seguro ───────────────────────────────────

class InsuranceStepsSerializer(serializers.ModelSerializer):
    class Meta:
        model  = InsuranceSteps
        fields = ['content', 'updated_at']
        read_only_fields = ['updated_at']

    def validate_content(self, value):
        from core.sanitize import sanitize_html
        return sanitize_html(value)


@api_view(['GET', 'PATCH'])
def insurance_steps(request):
    """O texto que o guia leva impresso (combo pré-viagem). LER é para quem
    está dentro do sistema — é o mesmo papel que vai na pasta da viagem;
    ESCREVER exige a permissão da seção."""
    obj = InsuranceSteps.get()
    if request.method == 'PATCH':
        from users_api.permissions import has_any_perm
        if not has_any_perm(request.user, 'manage_settings', 'settings_insurance_edit'):
            return Response({'error': 'Você não tem permissão para executar esta ação.'}, status=403)
        ser = InsuranceStepsSerializer(obj, data=request.data, partial=True)
        ser.is_valid(raise_exception=True)
        ser.save()
        return Response(ser.data)
    return Response(InsuranceStepsSerializer(obj).data)


# ── Perfis de permissão ───────────────────────────────────────────────────────

class PermissionProfileSerializer(serializers.ModelSerializer):
    class Meta:
        model  = PermissionProfile
        fields = ['id', 'name', 'permissions', 'is_agency_default', 'created_at', 'updated_at', 'is_deleted', 'deleted_at']


class PermissionProfileViewSet(SoftDeleteViewSetMixin, viewsets.ModelViewSet):
    queryset         = PermissionProfile.objects.all()
    serializer_class = PermissionProfileSerializer
    pagination_class = None

    def perform_create(self, serializer):
        obj = serializer.save()
        self._ensure_single_agency_default(obj)

    def perform_update(self, serializer):
        obj = serializer.save()
        self._ensure_single_agency_default(obj)
        self._reapply_to_linked_users(obj)

    def _ensure_single_agency_default(self, obj):
        # Só UM perfil pode ser o padrão de agência — ao marcar um, desmarca os demais.
        if obj.is_agency_default:
            demoted = list(PermissionProfile.objects.exclude(pk=obj.pk).filter(is_agency_default=True))
            PermissionProfile.objects.filter(pk__in=[p.pk for p in demoted]).update(is_agency_default=False)
            # Bulk update burla o signal — perda do "padrão de agência" é relevante p/
            # segurança (define as permissões que toda nova agência herda). Loga cada um.
            from audit.tracking import log_event
            for p in demoted:
                log_event('update', model_name='PermissionProfile', model_label='Perfil de permissão',
                          object_id=p.pk, object_repr=str(p),
                          changes={'Padrão de agência': {'antes': 'Sim', 'depois': 'Não'}})

    def _reapply_to_linked_users(self, profile):
        # Link VIVO: ao editar o perfil, re-aplica as permissões a todos os usuários
        # vinculados a ele (inclui os usuários de agência ligados ao perfil padrão).
        # actor = quem editou o perfil: não-super só propaga o que ele mesmo tem
        # (não escala os vinculados via edição de perfil).
        from users_api.permissions import apply_profile
        actor = getattr(self.request, 'user', None)
        for perms in profile.linked_permissions.select_related('user').all():
            apply_profile(perms.user, profile, actor=actor)

    def get_permissions(self):
        if self.action in ['list', 'retrieve']:
            return [IsAuthenticated()]
        if self.action == 'destroy':
            return [RequirePermission('manage_settings', 'settings_user_profiles', 'settings_user_profiles_delete')()]
        return [RequirePermission('manage_settings', 'settings_user_profiles', 'settings_user_profiles_edit')()]


# ── Modelos de documentos (calibração de gabaritos de etiqueta/PDF) ──────────────
# Whitelist dos campos numéricos sobrescrevíveis por modelo, com faixa segura. NADA
# fora disto é aceito (sem código/HTML/URL/caminho; só número dentro do limite).
LABEL_OVERRIDE_LIMITS = {
    'marginLeftMm': (0, 120), 'marginTopMm': (0, 160),
    'horizontalGapMm': (-10, 40), 'verticalGapMm': (-10, 40),
    'labelWidthMm': (5, 400), 'labelHeightMm': (5, 400),
    'paddingLeftMm': (0, 30), 'paddingRightMm': (0, 30),
    'paddingTopMm': (0, 30), 'paddingBottomMm': (0, 30),
    'printerOffsetXMm': (-10, 10), 'printerOffsetYMm': (-10, 10),
}


def _clean_overrides(data):
    """Valida o JSON de overrides: só chaves conhecidas, numéricas e dentro do limite.
    Levanta ValidationError com mensagem clara. Retorna dict limpo (arredondado 0,01)."""
    if not isinstance(data, dict):
        raise serializers.ValidationError('Configuração inválida.')
    out = {}
    for k, v in data.items():
        if k not in LABEL_OVERRIDE_LIMITS:
            raise serializers.ValidationError(f'Campo não permitido: {k}')
        try:
            n = float(v)
        except (TypeError, ValueError):
            raise serializers.ValidationError(f'{k}: valor não numérico.')
        lo, hi = LABEL_OVERRIDE_LIMITS[k]
        if n < lo or n > hi:
            raise serializers.ValidationError(f'{k}: fora do limite ({lo} a {hi} mm).')
        out[k] = round(n, 2)
    return out


class DocumentTemplateConfigSerializer(serializers.ModelSerializer):
    updated_by_name = serializers.SerializerMethodField()
    published_by_name = serializers.SerializerMethodField()

    class Meta:
        model = DocumentTemplateConfig
        fields = ['document_type', 'model_code', 'draft_json', 'published_json', 'version',
                  'history', 'updated_at', 'published_at', 'updated_by_name', 'published_by_name']

    def get_updated_by_name(self, obj):
        return getattr(obj.updated_by, 'first_name', '') or getattr(obj.updated_by, 'username', '') if obj.updated_by else ''

    def get_published_by_name(self, obj):
        u = obj.published_by
        return (getattr(u, 'first_name', '') or getattr(u, 'username', '')) if u else ''


def _doc_row(model_code, document_type='label'):
    row, _ = DocumentTemplateConfig.objects.get_or_create(document_type=document_type, model_code=model_code)
    return row


@api_view(['GET'])
def doc_models_list(request):
    """Lista todas as configurações (rascunho + publicado) para a tela admin."""
    if not (request.user.is_superuser or _has(request.user, 'manage_settings', 'settings_doc_models_view')):
        return Response({'detail': 'Sem permissão.'}, status=403)
    dt = request.query_params.get('document_type', 'label')
    rows = DocumentTemplateConfig.objects.filter(document_type=dt)
    return Response(DocumentTemplateConfigSerializer(rows, many=True).data)


@api_view(['GET'])
def doc_models_published(request):
    """PUBLICADO por modelo — lido pelo GERADOR (qualquer usuário autenticado). Só os
    números publicados; é o que os PDFs reais aplicam."""
    dt = request.query_params.get('document_type', 'label')
    out = {}
    for row in DocumentTemplateConfig.objects.filter(document_type=dt):
        if row.published_json:
            out[row.model_code] = row.published_json
    return Response(out)


@api_view(['PATCH'])
def doc_model_draft(request, model_code):
    """Salva o RASCUNHO (não afeta produção)."""
    if not (request.user.is_superuser or _has(request.user, 'manage_settings', 'settings_doc_models_edit')):
        return Response({'detail': 'Sem permissão.'}, status=403)
    clean = _clean_overrides(request.data if isinstance(request.data, dict) else {})
    row = _doc_row(model_code, request.query_params.get('document_type', 'label'))
    before = dict(row.draft_json or {})
    row.draft_json = clean
    row.updated_by = request.user
    row.save(update_fields=['draft_json', 'updated_by', 'updated_at'])
    from audit.tracking import log_event
    log_event('update', model_name='DocumentTemplateConfig', model_label='Modelo de documento',
              object_id=row.id, object_repr=f'{row.model_code} (rascunho)',
              changes={'Rascunho': {'antes': before, 'depois': clean}})
    return Response(DocumentTemplateConfigSerializer(row).data)


@api_view(['POST'])
def doc_model_publish(request, model_code):
    """PUBLICA o rascunho: vira publicado, versão sobe, versão anterior vai pro histórico."""
    if not (request.user.is_superuser or _has(request.user, 'manage_settings', 'settings_doc_models_publish')):
        return Response({'detail': 'Sem permissão.'}, status=403)
    from django.utils import timezone
    row = _doc_row(model_code, request.query_params.get('document_type', 'label'))
    before = dict(row.published_json or {})
    new_cfg = _clean_overrides(row.draft_json or {})
    # Snapshot da versão ANTERIOR no histórico (imutável).
    if row.version or row.published_json:
        row.history = (row.history or []) + [{
            'version': row.version, 'config': before,
            'published_by': (row.published_by.username if row.published_by else ''),
            'published_at': row.published_at.isoformat() if row.published_at else None,
            'note': (request.data or {}).get('note', ''),
        }]
    row.published_json = new_cfg
    row.version = (row.version or 0) + 1
    row.published_by = request.user
    row.published_at = timezone.now()
    row.save()
    from audit.tracking import log_event
    log_event('update', model_name='DocumentTemplateConfig', model_label='Modelo de documento',
              object_id=row.id, object_repr=f'{row.model_code} v{row.version}',
              changes={'Publicação': {'antes': before, 'depois': new_cfg}, 'Versão': row.version})
    return Response(DocumentTemplateConfigSerializer(row).data)


@api_view(['POST'])
def doc_model_discard(request, model_code):
    """Descarta o rascunho (volta ao publicado)."""
    if not (request.user.is_superuser or _has(request.user, 'manage_settings', 'settings_doc_models_edit')):
        return Response({'detail': 'Sem permissão.'}, status=403)
    row = _doc_row(model_code, request.query_params.get('document_type', 'label'))
    row.draft_json = dict(row.published_json or {})
    row.updated_by = request.user
    row.save(update_fields=['draft_json', 'updated_by', 'updated_at'])
    return Response(DocumentTemplateConfigSerializer(row).data)


@api_view(['POST'])
def doc_model_restore_default(request, model_code):
    """Restaura o PADRÃO do código (publica config vazia = usa o gabarito do código)."""
    if not (request.user.is_superuser or _has(request.user, 'manage_settings', 'settings_doc_models_publish')):
        return Response({'detail': 'Sem permissão.'}, status=403)
    from django.utils import timezone
    row = _doc_row(model_code, request.query_params.get('document_type', 'label'))
    before = dict(row.published_json or {})
    if row.version or row.published_json:
        row.history = (row.history or []) + [{
            'version': row.version, 'config': before,
            'published_by': (row.published_by.username if row.published_by else ''),
            'published_at': row.published_at.isoformat() if row.published_at else None,
            'note': 'restaurar padrão',
        }]
    row.published_json = {}
    row.draft_json = {}
    row.version = (row.version or 0) + 1
    row.published_by = request.user
    row.published_at = timezone.now()
    row.save()
    from audit.tracking import log_event
    log_event('update', model_name='DocumentTemplateConfig', model_label='Modelo de documento',
              object_id=row.id, object_repr=f'{row.model_code} (padrão)',
              changes={'Restaurar padrão': {'antes': before, 'depois': {}}, 'Versão': row.version})
    return Response(DocumentTemplateConfigSerializer(row).data)


@api_view(['POST'])
def doc_model_rollback(request, model_code):
    """Cria uma NOVA versão publicada a partir de uma versão do histórico (não apaga o histórico)."""
    if not (request.user.is_superuser or _has(request.user, 'manage_settings', 'settings_doc_models_publish')):
        return Response({'detail': 'Sem permissão.'}, status=403)
    from django.utils import timezone
    row = _doc_row(model_code, request.query_params.get('document_type', 'label'))
    target_v = (request.data or {}).get('version')
    snap = next((h for h in (row.history or []) if h.get('version') == target_v), None)
    if snap is None:
        return Response({'detail': 'Versão não encontrada no histórico.'}, status=404)
    before = dict(row.published_json or {})
    new_cfg = _clean_overrides(snap.get('config') or {})
    row.history = (row.history or []) + [{
        'version': row.version, 'config': before,
        'published_by': (row.published_by.username if row.published_by else ''),
        'published_at': row.published_at.isoformat() if row.published_at else None,
        'note': f'antes do rollback p/ v{target_v}',
    }]
    row.published_json = new_cfg
    row.draft_json = dict(new_cfg)
    row.version = (row.version or 0) + 1
    row.published_by = request.user
    row.published_at = timezone.now()
    row.save()
    from audit.tracking import log_event
    log_event('update', model_name='DocumentTemplateConfig', model_label='Modelo de documento',
              object_id=row.id, object_repr=f'{row.model_code} rollback→v{target_v}',
              changes={'Rollback': {'para_versao': target_v, 'depois': new_cfg}, 'Versão': row.version})
    return Response(DocumentTemplateConfigSerializer(row).data)


def _has(user, *keys):
    from users_api.permissions import has_any_perm
    return has_any_perm(user, *keys)
