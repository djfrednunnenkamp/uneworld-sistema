from django.db import models
from django.db.models import Prefetch
from django.shortcuts import get_object_or_404
from itineraries.models import Itinerary
from rest_framework import viewsets, filters, status
from rest_framework.decorators import action
from rest_framework.response import Response
from core.pagination import StandardResultsPagination
from core.soft_delete import SoftDeleteViewSetMixin
from users_api.permissions import RequirePermission
from .models import Destination, Trip, Enrollment, Supplier, ListAdditional, CrewRole, Roteiro, PassengerList, ListEnrollment, Room, ListTask
from .serializers import (
    DestinationSerializer, TripSerializer, TripListSerializer, EnrollmentSerializer,
    SupplierSerializer, ListAdditionalSerializer, CrewRoleSerializer, RoteiroSerializer, PassengerListSerializer, ListEnrollmentSerializer,
    RoomSerializer, ListTaskSerializer,
)
from core.search import AccentInsensitiveSearchFilter


def _rbac(view=(), write=(), delete=()):
    """Factory de get_permissions RBAC — mesmo padrão de PassengerListViewSet e do
    _settings_perm de config_api: cada ação exige QUALQUER uma das permissões do
    conjunto correspondente (superusuário sempre passa). Sem isto os ViewSets
    caíam no default global IsAuthenticated, liberando CRUD (inclusive DELETE) a
    qualquer usuário logado.

    Fornecedores/adicionais/roteiros/tripulação são catálogos globais que também
    são criados/removidos pelo popup de edição de lista (ListModal) — por isso os
    conjuntos de escrita/exclusão incluem lists_edit/roteiros_edit além da
    permissão específica de Configurações, para não quebrar esse fluxo."""
    def get_permissions(self):
        if self.action == 'destroy':
            return [RequirePermission(*delete)()]
        if self.action in ('create', 'update', 'partial_update'):
            return [RequirePermission(*write)()]
        return [RequirePermission(*view)()]
    return get_permissions


class DestinationViewSet(viewsets.ModelViewSet):
    queryset         = Destination.objects.all()
    serializer_class = DestinationSerializer
    filter_backends  = [AccentInsensitiveSearchFilter]
    search_fields    = ['name', 'country']
    get_permissions  = _rbac(
        view=['settings_destinations_view', 'lists_view', 'manage_settings'],
        write=['settings_destinations_edit', 'manage_settings'],
        delete=['settings_destinations_delete', 'manage_settings'],
    )


class TripViewSet(viewsets.ModelViewSet):
    queryset        = Trip.objects.select_related('destination').all()
    pagination_class = StandardResultsPagination
    filter_backends = [AccentInsensitiveSearchFilter, filters.OrderingFilter]
    search_fields   = ['title', 'destination__name', 'destination__country']
    ordering_fields = ['departure_date', 'created_at', 'price_per_person']
    get_permissions = _rbac(
        view=['lists_view', 'manage_settings'],
        write=['lists_edit', 'manage_settings'],
        delete=['lists_delete', 'manage_settings'],
    )

    def get_serializer_class(self):
        return TripListSerializer if self.action == 'list' else TripSerializer


class EnrollmentViewSet(viewsets.ModelViewSet):
    queryset         = Enrollment.objects.select_related('trip', 'passenger').all()
    serializer_class = EnrollmentSerializer
    filter_backends  = [AccentInsensitiveSearchFilter]
    search_fields    = ['passenger__full_name', 'trip__title']
    get_permissions  = _rbac(
        view=['lists_view', 'manage_settings'],
        write=['lists_edit', 'manage_settings'],
        delete=['lists_delete', 'manage_settings'],
    )


# ── Lista de Passageiros ─────────────────────────────────────────────────────

def _doc_type_labels():
    """Mapa doc_type -> rótulo legível (CustomDocType configurável + fallback dos
    tipos padrão). Usado para nomear os documentos no ZIP e no seletor."""
    from passengers.models import PassengerDocument
    labels = dict(PassengerDocument.DOC_TYPE_CHOICES)
    try:
        from config_api.models import CustomDocType
        for k, l in CustomDocType.objects.values_list('key', 'label'):
            if l:
                labels[k] = l
    except Exception:
        pass
    return labels


def _doc_parts(d, type_labels):
    """Divide o documento em (grupo, variante, nome_completo):

    - grupo    = rótulo do TIPO (Passaporte, Vacina, Visto, RG…).
    - variante = o que distingue dentro do tipo (Brasil, Covid, Americano…);
                 vem do nome personalizado (label) e/ou, no passaporte, da ORIGEM
                 (país emissor, guardado em issued_by).
    - nome_completo = grupo + variante (ex.: "Passaporte Brasil").

    Assim o seletor pode agrupar por tipo e perguntar "qual?" e o download por
    nome completo continua batendo."""
    from core.search import strip_accents
    group = (type_labels.get(d.doc_type) or d.doc_type or 'Documento').strip()
    parts = []
    lbl = (d.label or '').strip()
    if lbl:
        if strip_accents(lbl).lower().startswith(strip_accents(group).lower()):
            rest = lbl[len(group):].strip(' -–—·').strip()
            if rest:
                parts.append(rest)
        else:
            parts.append(lbl)
    origin = (d.issued_by or '').strip()
    if origin and d.doc_type == 'passport' \
            and not any(strip_accents(origin).lower() in strip_accents(p).lower() for p in parts):
        parts.append(origin)
    variant = ' '.join(parts).strip()
    full = f'{group} {variant}'.strip() if variant else group
    return group, variant, full


def _doc_display_name(d, type_labels):
    """Nome completo do documento (grupo + variante) — usado no nome do arquivo."""
    return _doc_parts(d, type_labels)[2]


def _autocheck_guia(enrollment):
    """Se o passageiro é guia no CADASTRO (is_guide), já marca a função "Guia" na
    Equipe Técnica desta inscrição — a caixinha vem checada por padrão (pode ser
    desmarcada depois). É isso que faz a viagem contar no counter de guias.
    Passageiros sem is_guide entram sem a caixa (podem ser marcados à mão).

    Devolve True quando marcou — e é esse True que manda o chamador RENUMERAR a
    lista (o guia é o número 1, ver trips/ordem_da_lista.py). A renumeração não
    acontece aqui dentro de propósito: ela escreve `order_in_list` no banco, e um
    `e.save()` posterior (o PATCH) ou um contador de ordem em laço (a criação
    pelo contrato) passariam por cima do que ela acabou de escrever."""
    from .models import CrewRole
    from .ordem_da_lista import ids_do_papel_de_guia
    p = enrollment.passenger
    if not p or not p.is_guide:
        return False
    guia = CrewRole.objects.filter(pk__in=ids_do_papel_de_guia()).first()
    if not guia:
        return False
    enrollment.crew_roles.add(guia)
    return True


def _cleanup_empty_rooms(pl):
    """Apaga acomodações (Room) sem ninguém dentro. A regra vive em trips/rooms.py
    (a sincronização das reservas também precisa dela)."""
    from .rooms import cleanup_empty_rooms
    cleanup_empty_rooms(pl)


def _as_int(value):
    """Converte para int com segurança; None se não for numérico. Evita que um
    id malformado (ex.: "abc") em filter(pk=...)/get(pk=...) estoure ValueError → 500."""
    try:
        return int(value)
    except (TypeError, ValueError):
        return None

class SupplierViewSet(viewsets.ModelViewSet):
    queryset         = Supplier.objects.all()
    serializer_class = SupplierSerializer
    filter_backends  = [AccentInsensitiveSearchFilter]
    search_fields    = ['name']
    get_permissions  = _rbac(
        view=['lists_view', 'roteiros_view', 'manage_settings'],
        write=['lists_edit', 'roteiros_edit', 'manage_settings'],
        delete=['lists_edit', 'roteiros_edit', 'manage_settings'],
    )


class ListAdditionalViewSet(viewsets.ModelViewSet):
    queryset         = ListAdditional.objects.all()
    serializer_class = ListAdditionalSerializer
    filter_backends  = [AccentInsensitiveSearchFilter]
    search_fields    = ['name']
    get_permissions  = _rbac(
        view=['settings_list_additionals_view', 'lists_view', 'manage_settings'],
        write=['settings_list_additionals_edit', 'lists_edit', 'manage_settings'],
        delete=['settings_list_additionals_delete', 'lists_edit', 'manage_settings'],
    )


class CrewRoleViewSet(viewsets.ModelViewSet):
    queryset         = CrewRole.objects.all()
    serializer_class = CrewRoleSerializer
    filter_backends  = [AccentInsensitiveSearchFilter]
    search_fields    = ['name']
    get_permissions  = _rbac(
        view=['settings_crew_roles_view', 'lists_view', 'manage_settings'],
        write=['settings_crew_roles_edit', 'lists_edit', 'manage_settings'],
        delete=['settings_crew_roles_delete', 'lists_edit', 'manage_settings'],
    )


class RoteiroViewSet(viewsets.ReadOnlyModelViewSet):
    """Roteiros disponíveis para vincular a uma lista de passageiros: só os
    ATIVOS e que ainda não terminaram (prontos/futuros) — os que já passaram não
    aparecem. Fonte: itineraries.Itinerary (a página Roteiros)."""
    serializer_class = RoteiroSerializer
    filter_backends  = [AccentInsensitiveSearchFilter]
    search_fields    = ['name']
    get_permissions  = _rbac(
        view=['roteiros_view', 'lists_view', 'lists_edit', 'manage_settings'],
    )

    @action(detail=True, methods=['get'], url_path='departure-city')
    def departure_city(self, request, pk=None):
        """Cidade de saída sugerida para a lista: a do PRIMEIRO ponto do mapa
        do roteiro (é por onde a viagem começa).

        O ponto do mapa guarda coordenada e título, não uma cidade — a ligação
        é feita pelo título, na mesma busca que o campo de cidade usa (sem
        acento, com apelido em português), dando preferência aos países do
        roteiro. Título que não é nome de cidade ("Hotel X") simplesmente não
        casa: devolve `city: null` e o campo fica vazio para quem escolhe.
        """
        from config_api.models import ConfigCity
        from config_api.views import CitySerializer
        from config_api.textsearch import normalize_text
        from django.db.models import Q, Case, When, Value, IntegerField

        roteiro = self.get_object()
        ponto = roteiro.map_points.order_by('order', 'id').first()
        titulo = (ponto.title if ponto else '') or ''
        if not titulo.strip():
            return Response({'city': None, 'point_title': titulo})

        prefer = list(roteiro.countries.values_list('id', flat=True))
        # Tenta o título inteiro; depois só o que vem antes de um separador
        # ("Cidade do México — Zócalo" → "Cidade do México"). Nessa ordem: o
        # nome completo é o que casa certo quando existe.
        tentativas = [titulo]
        for sep in ('—', '–', '-', ',', '/', '|', ':'):
            if sep in titulo:
                tentativas.append(titulo.split(sep)[0])
        for bruto in tentativas:
            nq = normalize_text(bruto.strip())
            if len(nq) < 3:
                continue
            # Os OUTROS NOMES da cidade entram aqui também (`ConfigPlaceName`):
            # um ponto do mapa escrito "Cidade do México" tem de achar Mexico
            # City como acha na busca de lugar. Enquanto isto olhava só a coluna
            # `aliases`, conhecia 78 apelidos de anos atrás e ignorava os 341 mil
            # que a importação trouxe.
            from config_api.nomesDeLugar import ids_com_nome_exato, ids_que_casam
            por_nome = ids_que_casam(nq, 'cidade')
            achado = Q(name_ascii=nq) | Q(aliases__icontains=nq) | Q(name_ascii__startswith=nq)
            if por_nome:
                achado |= Q(id__in=por_nome)
            qs = ConfigCity.objects.filter(achado).select_related('state__country__continent')
            if prefer:
                qs = qs.annotate(_pref=Case(
                    When(state__country_id__in=prefer, then=Value(0)),
                    default=Value(1), output_field=IntegerField()))
            # Nome exato antes de "começa com"; país do roteiro antes dos demais.
            exatos = ids_com_nome_exato(nq, 'cidade')
            qs = qs.annotate(_exato=Case(
                *([When(id__in=exatos, then=Value(0))] if exatos else []),
                When(name_ascii=nq, then=Value(0)),
                default=Value(1), output_field=IntegerField()))
            # Entre duas cidades de mesmo nome, a maior — com o catálogo do
            # mundo, "Paris" bate em oito lugares e sete são vilarejos.
            ordem = (['_pref'] if prefer else []) + ['_exato', '-populacao', 'name']
            cidade = qs.order_by(*ordem).first()
            if cidade:
                return Response({'city': CitySerializer(cidade).data, 'point_title': titulo})
        return Response({'city': None, 'point_title': titulo})

    def get_queryset(self):
        from django.db.models import Q
        from django.utils import timezone
        today = timezone.localdate()
        return (Itinerary.objects
                .filter(status='ativo', is_deleted=False)
                .filter(Q(end_date__isnull=True) | Q(end_date__gte=today))
                # Tudo que o RoteiroSerializer usa por item (capa, cabines,
                # aeroportos, categoria) — era ~4 queries por roteiro.
                .select_related('category')
                .prefetch_related('images', 'accommodation_lines__ship_cabin',
                                  'departures__airport')
                .order_by('name'))


class PassengerListViewSet(SoftDeleteViewSetMixin, viewsets.ModelViewSet):
    queryset         = PassengerList.objects.select_related(
        'default_airport', 'departure_country', 'departure_state',
        'departure_city__state__country', 'bus_map'
    ).prefetch_related(
        # QUEM É AVISADO vem junto. São três relações de usuário que o
        # serializer escreve em toda linha (`notification_users`,
        # `notification_excluded_users` e o `_data` que deriva da primeira), e
        # sem isto cada viagem da listagem ia ao banco buscar as suas — 10
        # consultas a `auth_user` para desenhar 10 viagens, e com 200 por
        # página a conta é essa vezes vinte (medido em 03/10/2026).
        'notification_users', 'notification_excluded_users',
    ).annotate(
        # Contagem de inscritos no SQL — o property `enrolled_count` fazia 1
        # COUNT por lista na listagem (200/página). Mesma regra do property:
        # lixeira não conta; bloqueios (passenger nulo) contam.
        _enrolled_count=models.Count(
            'list_enrollments', distinct=True,
            filter=models.Q(list_enrollments__passenger__isnull=True)
            | models.Q(list_enrollments__passenger__is_deleted=False)),
    ).order_by(
        # OBRIGATÓRIO junto do annotate() agregado acima: uma agregação faz o
        # Django DESCARTAR o Meta.ordering do modelo, e o queryset ficaria sem
        # ORDER BY nenhum — no Postgres isso torna LIMIT/OFFSET indefinido (a
        # paginação passaria a repetir/pular listas). Repete o Meta.ordering.
        '-created_at',
    ).prefetch_related(
        'suppliers', 'additionals', 'default_airports',
        # Tudo que o RoteiroSerializer aninhado consome — sem isto eram ~4
        # queries por roteiro vinculado (capa, cabines, aeroportos, categoria).
        Prefetch('roteiros', queryset=Itinerary.objects.select_related('category')),
        'roteiros__images',
        'roteiros__accommodation_lines__ship_cabin',
        'roteiros__departures__airport',
        # Pílulas de usuários notificados (nome + foto) sem 1 query por usuário.
        'notification_users__permissions',
        # Bloqueios de disponibilidade dos roteiros (capacidade/acomodações
        # derivadas) — evita N+1 na listagem/detalhe.
        'roteiros__inventory_blocks',
        # Guias da lista (passageiros marcados como guia, não cancelados) — p/ a
        # coluna "Guia" na listagem, sem N+1.
        Prefetch('list_enrollments',
                 queryset=ListEnrollment.objects.filter(passenger__is_guide=True)
                          .exclude(enrollment_status='cancelado').select_related('passenger'),
                 to_attr='guide_enrollments'),
    ).all()
    serializer_class = PassengerListSerializer
    pagination_class = StandardResultsPagination
    filter_backends  = [AccentInsensitiveSearchFilter, filters.OrderingFilter]
    search_fields    = ['name']
    ordering_fields  = ['name', 'start_date', 'created_at']

    def get_queryset(self):
        from users_api.permissions import agency_scope_ids
        qs     = super().get_queryset()
        # Usuário de agência só vê listas em que a agência dele tem passageiros
        # (a Lista não tem agência direta; o vínculo é via ListEnrollment.agency).
        scope = agency_scope_ids(self.request.user)
        if scope is not None:
            qs = qs.filter(list_enrollments__agency_id__in=scope).distinct()
        status = self.request.query_params.get('status')
        if status:
            qs = qs.filter(status=status)
        return qs

    def destroy(self, request, *args, **kwargs):
        # Lista vinculada 1:1 a um roteiro ATIVO NÃO pode ser excluída aqui — ela
        # só sai junto quando o roteiro é excluído. Mas se o roteiro já está na
        # lixeira, o vínculo não vale mais e a lista (avulsa) pode ser excluída.
        instance = self.get_object()
        if instance.roteiros.filter(is_deleted=False).exists():
            return Response(
                {'error': 'Esta lista pertence a um roteiro. Para removê-la, '
                          'exclua o roteiro correspondente.'},
                status=status.HTTP_400_BAD_REQUEST)
        return super().destroy(request, *args, **kwargs)

    def get_permissions(self):
        if self.action == 'destroy':
            return [RequirePermission('lists_delete')()]
        if self.action in ('create', 'update', 'partial_update', 'em_massa'):
            return [RequirePermission('lists_edit')()]
        if self.action in ('list', 'retrieve'):
            return [RequirePermission('lists_view')()]
        if self.action == 'passageiros':
            if self.request.method == 'GET':
                return [RequirePermission('lists_view')()]
            return [RequirePermission('lists_passengers_add')()]
        if self.action == 'rooms':
            if self.request.method == 'GET':
                return [RequirePermission('lists_view')()]
            return [RequirePermission('lists_edit')()]
        if self.action == 'manage_passenger':
            if self.request.method == 'DELETE':
                return [RequirePermission('lists_passengers_remove')()]
            return [RequirePermission('lists_passengers_edit')()]
        if self.action == 'manage_room':
            return [RequirePermission('lists_edit')()]
        if self.action == 'notify_reservation':
            return [RequirePermission('lists_passengers_add')()]
        if self.action == 'log_download':
            return [RequirePermission('lists_download')()]
        if self.action in ('documents_zip', 'document_types'):
            return [RequirePermission('passengers_download_docs')()]
        if self.action in ('tasks', 'manage_task', 'origin_options', 'aniversariantes'):
            return [RequirePermission('lists_view')()]
        return super().get_permissions()

    # ── QUEM FAZ ANIVERSÁRIO DENTRO DE UMA VIAGEM ────────────────────────────
    @action(detail=False, methods=['get'], url_path='aniversariantes')
    def aniversariantes(self, request):
        """Os aniversariantes das viagens num período.

        Pedido do Fred (01/10/2026): *"escolho o mês, e ele me dá as pessoas
        que vão estar de aniversário naquele mês e em qual viagem elas vão
        estar"*. É pergunta de OPERAÇÃO: quem faz anos longe de casa, numa
        viagem nossa — a casa combina o bolo com o hotel.

        O PERÍODO RECORTA A DATA DO ANIVERSÁRIO, não a viagem. Uma viagem que
        atravessa março e abril aparece nos dois meses, mas em cada um só com
        quem faz anos naquele mês — o contrário devolveria o grupo inteiro.

        A conta é dia a dia dentro de cada viagem (`trips/aniversarios.py`), e
        não em SQL: "o mês e o dia do nascimento caem entre duas datas" vira
        uma expressão diferente em cada banco e quebra na virada do ano. Em
        Python ela é a mesma do navegador, e o volume é pequeno porque só
        entram as viagens que ENCOSTAM no período pedido.
        """
        from datetime import date as _date, timedelta as _timedelta
        from django.utils.dateparse import parse_date
        from users_api.permissions import agency_scope_ids
        from .aniversarios import aniversario_na_viagem

        de = parse_date((request.query_params.get('de') or '').strip())
        ate = parse_date((request.query_params.get('ate') or '').strip())
        if not de or not ate or ate < de:
            return Response({'error': 'Informe o período (de/ate) em AAAA-MM-DD.'}, status=400)
        # O TETO É DE DEZ ANOS — e era de um (Fred, 05/10/2026: *"botei esse
        # time frame bem grande e não funciona"*, com 2026→2029 batendo em 400).
        #
        # O limite antigo protegia contra um custo que não existe: a varredura
        # dia a dia é dos dias DA VIAGEM (duas semanas, em geral), não do
        # período pedido — `aniversario_na_viagem` roda uma vez por inscrição.
        # Pedir três anos não faz a conta ser mais funda, faz entrar mais
        # viagem; e quantas viagens entram é a consulta logo abaixo que decide,
        # presa ao que existe no banco. O que sobra para o teto é barrar o
        # absurdo (do ano 1 ao 9999), e para isso dez anos basta — nenhuma
        # operação de turismo vende além disso.
        if (ate - de).days > 3700:
            return Response({'error': 'O período não pode passar de dez anos.'}, status=400)

        # Só as viagens que ENCOSTAM no período — o resto não tem como ter um
        # aniversário dentro dele.
        listas = (self.get_queryset()
                  .filter(start_date__lte=ate, end_date__gte=de,
                          start_date__isnull=False, end_date__isnull=False))
        escolhidas = [i for i in (request.query_params.get('listas') or '').split(',') if i.strip().isdigit()]
        if escolhidas:
            listas = listas.filter(id__in=escolhidas)

        inscricoes = (ListEnrollment.objects
                      .filter(passenger_list__in=listas, is_block=False,
                              passenger__isnull=False, passenger__is_deleted=False,
                              passenger__birth_date__isnull=False)
                      .exclude(enrollment_status='cancelado')
                      .select_related('passenger', 'passenger_list', 'agency'))
        # ISOLAMENTO DA AGÊNCIA: a lista pode ser compartilhada, mas as PESSOAS
        # não — quem só enxerga a própria agência não leva a lista inteira por
        # esta porta.
        escopo = agency_scope_ids(request.user)
        if escopo is not None:
            inscricoes = inscricoes.filter(agency_id__in=escopo)
        agencias_pedidas = [i for i in (request.query_params.get('agencias') or '').split(',') if i.strip().isdigit()]
        if agencias_pedidas:
            inscricoes = inscricoes.filter(agency_id__in=agencias_pedidas)

        linhas = []
        for e in inscricoes:
            lista = e.passenger_list
            info = aniversario_na_viagem(e.passenger.birth_date, lista.start_date, lista.end_date)
            if not info or not (de <= info['data'] <= ate):
                continue
            nome = (e.passenger.full_name
                    or f'{e.passenger.first_name} {e.passenger.last_name}'.strip()
                    or 'Passageiro')
            # As datas saem em TEXTO ISO, e não como objeto: é o que a tela
            # recebe de verdade, e deixa o contrato da porta explícito.
            linhas.append({
                'passageiro_id': e.passenger_id, 'passageiro': nome,
                'nascimento': e.passenger.birth_date.isoformat(), 'idade': info['idade'],
                'data': info['data'].isoformat(),
                'dia_da_viagem': info['dia'], 'dias_da_viagem': info['total'],
                'lista_id': lista.id, 'lista': lista.name,
                'lista_inicio': lista.start_date.isoformat(), 'lista_fim': lista.end_date.isoformat(),
                'agencia': e.agency.name if e.agency_id else '',
                'agencia_id': e.agency_id,
            })
        # Pela data do aniversário: é a ordem em que as coisas vão acontecer.
        linhas.sort(key=lambda x: (x['data'], x['passageiro']))
        return Response({'de': de.isoformat(), 'ate': ate.isoformat(),
                         'total': len(linhas), 'linhas': linhas})

    # ── EDIÇÃO EM MASSA ───────────────────────────────────────────────────────
    @action(detail=False, methods=['post'], url_path='em-massa')
    def em_massa(self, request):
        """Aplica os MESMOS campos a várias listas de uma vez.

        Pedido do Fred (25/09/2026): *"esse passageiro tem que observar que ela
        tá em massa… fazer todas essas saídas de Porto Alegre, e outras coisas
        que eu faria em massa pra várias"*. A casa abre cinquenta listas de um
        roteiro anual e todas saem da mesma cidade, com a mesma categoria e o
        mesmo guia — e isso era cinquenta vezes a mesma edição, uma por uma.

        DUAS REGRAS que fazem a diferença entre uma ferramenta e um estrago:

        1. **SÓ MEXE NO QUE FOI MANDADO.** Campo ausente do corpo não é
           "esvaziar", é "não toque". Sem isso, um formulário que manda tudo
           apagaria a saída de quarenta listas porque quem editava só queria
           trocar a categoria.
        2. **O QUE NÃO SE APLICA ÀQUELA LISTA É PULADO, não forçado.** Cidade
           de saída é de lista terrestre; aeroporto base é de aérea. Mandar os
           dois para as duas deixaria cada lista com metade de uma configuração
           que a tela dela nem mostra.

        Cada lista alterada entra na auditoria com o que mudou nela — é o que
        permite desfazer na mão quando alguém marca a seleção errada.
        """
        from audit.tracking import log_event
        from config_api.models import Airport, ConfigCity

        ids = request.data.get('ids') or []
        campos = request.data.get('campos') or {}
        if not isinstance(ids, list) or not ids:
            return Response({'error': 'Nenhuma lista selecionada.'}, status=status.HTTP_400_BAD_REQUEST)
        if not isinstance(campos, dict) or not campos:
            return Response({'error': 'Nenhum campo para aplicar.'}, status=status.HTTP_400_BAD_REQUEST)
        # Teto: a tela manda o que está selecionado, e a seleção é da página
        # inteira. Mil listas de uma vez é engano, não trabalho.
        if len(ids) > 1000:
            return Response({'error': 'Seleção grande demais.'}, status=status.HTTP_400_BAD_REQUEST)

        listas = list(PassengerList.objects.filter(pk__in=ids, is_deleted=False))
        if not listas:
            return Response({'error': 'Nenhuma lista encontrada.'}, status=status.HTTP_404_NOT_FOUND)

        # O que se pode mudar em massa — e nada além disso. Datas, nome e
        # roteiro ficam de fora de propósito: são o que identifica cada lista.
        PERMITIDOS = {'category', 'status', 'required_documents', 'requires_visa',
                      'visa_country', 'departure_city', 'default_airports',
                      'default_airport', 'additionals', 'notes'}
        desconhecidos = set(campos) - PERMITIDOS
        if desconhecidos:
            return Response({'error': f'Campo não permitido em massa: {", ".join(sorted(desconhecidos))}.'},
                            status=status.HTTP_400_BAD_REQUEST)

        if 'status' in campos and campos['status'] not in dict(PassengerList.STATUS_CHOICES):
            return Response({'error': 'Status inválido.'}, status=status.HTTP_400_BAD_REQUEST)
        if 'required_documents' in campos:
            docs = campos['required_documents']
            if not isinstance(docs, list) or any(d not in PassengerList.DOC_CHOICES for d in docs):
                return Response({'error': 'Documento requerido inválido.'}, status=status.HTTP_400_BAD_REQUEST)

        cidade = None
        if campos.get('departure_city'):
            cidade = (ConfigCity.objects.filter(pk=campos['departure_city'])
                      .select_related('state__country').first())
            if cidade is None:
                return Response({'error': 'Cidade de saída inválida.'}, status=status.HTTP_400_BAD_REQUEST)
        aeroportos = None
        if 'default_airports' in campos:
            aeroportos = list(Airport.objects.filter(pk__in=campos['default_airports'] or []))

        mudadas, puladas = [], []
        for pl in listas:
            mudou = {}
            if 'category' in campos and pl.category != campos['category']:
                pl.category = campos['category']; mudou['Categoria'] = campos['category']
            if 'status' in campos and pl.status != campos['status']:
                pl.status = campos['status']; mudou['Status'] = campos['status']
            if 'notes' in campos and pl.notes != campos['notes']:
                pl.notes = campos['notes']; mudou['Observações'] = 'alteradas'
            if 'required_documents' in campos and pl.required_documents != campos['required_documents']:
                pl.required_documents = campos['required_documents']
                mudou['Documentos requeridos'] = ', '.join(campos['required_documents']) or '—'
            if 'requires_visa' in campos and pl.requires_visa != bool(campos['requires_visa']):
                pl.requires_visa = bool(campos['requires_visa']); mudou['Exige visto'] = 'sim' if pl.requires_visa else 'não'
            if 'visa_country' in campos and pl.requires_visa and pl.visa_country != (campos['visa_country'] or ''):
                pl.visa_country = campos['visa_country'] or ''; mudou['Visto de'] = pl.visa_country or '—'
            # A SAÍDA SEGUE O TIPO DA LISTA (ver a regra 2 acima).
            if cidade is not None and pl.list_type == 'terrestre' and pl.departure_city_id != cidade.id:
                pl.departure_city = cidade
                pl.departure_state = cidade.state
                pl.departure_country = cidade.state.country if cidade.state_id else None
                mudou['Cidade de saída'] = cidade.name
            if aeroportos is not None and pl.list_type == 'aereo':
                antes = set(pl.default_airports.values_list('id', flat=True))
                depois = {a.id for a in aeroportos}
                if antes != depois:
                    pl.default_airports.set(aeroportos)
                    mudou['Aeroportos base'] = ', '.join(a.iata_code or a.name for a in aeroportos) or '—'
                # O padrão só vale se for um dos base — a mesma regra do pop-up
                # da lista, que existe para ninguém carimbar passageiro com um
                # aeroporto que a lista não usa.
                novo_padrao = campos.get('default_airport')
                if novo_padrao and novo_padrao in depois and pl.default_airport_id != novo_padrao:
                    pl.default_airport_id = novo_padrao
                    mudou['Aeroporto padrão'] = next((a.iata_code or a.name for a in aeroportos if a.id == novo_padrao), '')
                elif not depois and pl.default_airport_id:
                    pl.default_airport = None
                    mudou['Aeroporto padrão'] = '—'
            if 'additionals' in campos:
                from .models import ListAdditional
                novos = list(ListAdditional.objects.filter(pk__in=campos['additionals'] or []))
                antes = set(pl.additionals.values_list('id', flat=True))
                if antes != {a.id for a in novos}:
                    pl.additionals.set(novos)
                    mudou['Adicionais'] = ', '.join(a.name for a in novos) or '—'

            if not mudou:
                puladas.append(pl.id)
                continue
            pl.save()
            mudadas.append(pl.id)
            log_event('update', model_name='PassengerList', model_label='Lista de passageiros',
                      object_id=pl.id, object_repr=pl.name, user=request.user,
                      changes={**mudou, 'Edição em massa': f'{len(listas)} listas selecionadas'})

        return Response({'alteradas': len(mudadas), 'sem_mudanca': len(puladas), 'ids': mudadas})

    @action(detail=True, methods=['get'], url_path='document-types')
    def document_types(self, request, pk=None):
        """Tipos de documento disponíveis entre os passageiros da lista, para o
        seletor de download. Cada item: {key, label, count} — ex.: Passaporte,
        Visto Americano, Vacina Febre Amarela — com quantos arquivos existem."""
        from users_api.permissions import agency_scope_ids
        pl = self.get_object()
        type_labels = _doc_type_labels()
        agg = {}
        seen = set()
        # Isolamento por agência (A-01): usuário de agência só conta/baixa documentos
        # dos passageiros da própria agência, mesmo numa lista compartilhada.
        scope = agency_scope_ids(request.user)
        enr = (pl.list_enrollments.select_related('passenger')
               .prefetch_related('passenger__documents').filter(passenger__isnull=False))
        if scope is not None:
            enr = enr.filter(agency_id__in=scope)
        for e in enr:
            p = e.passenger
            if p.id in seen:
                continue
            seen.add(p.id)
            for d in p.documents.all():
                if not d.file:
                    continue
                group, variant, full = _doc_parts(d, type_labels)
                entry = agg.setdefault(full, {
                    'group': group, 'variant': variant, 'doc_type': d.doc_type, 'count': 0,
                })
                entry['count'] += 1
        items = [{'key': k, 'label': k, 'group': v['group'], 'variant': v['variant'],
                  'doc_type': v['doc_type'], 'count': v['count']}
                 for k, v in sorted(agg.items(), key=lambda kv: kv[0].lower())]
        return Response(items)

    @action(detail=True, methods=['post'], url_path='documents-zip')
    def documents_zip(self, request, pk=None):
        """ZIP com os documentos dos passageiros, numa ÚNICA pasta nomeada com a
        lista e as datas da viagem. Cada arquivo: "Nº - Documento Nome completo".
        Body: `doc_names` (tipos escolhidos; vazio = todos) e `passenger_ids`
        (opcional; restringe aos selecionados)."""
        import io, os, re, zipfile
        from django.http import HttpResponse

        from core.nomesDeDownload import content_disposition, montar

        pl = self.get_object()
        ids = request.data.get('passenger_ids') or None
        wanted = request.data.get('doc_names') or None
        wanted_set = set(wanted) if wanted else None
        type_labels = _doc_type_labels()

        def safe(s):
            # Remove caracteres inválidos de nome de arquivo e limita o tamanho
            # (nomes muito longos estouram o path ao extrair em alguns sistemas).
            return (re.sub(r'[\\/:*?"<>|]+', '-', (s or '').strip()).strip('. ')[:110]).strip() or 'sem-nome'

        # Numeração dos passageiros = a mesma da tela: ordem padrão da inscrição
        # (order_in_list, enrolled_at) e os cancelados fora da contagem.
        seqmap = {}
        seq = 0
        for e in pl.list_enrollments.all():
            if e.enrollment_status == 'cancelado':
                continue
            seq += 1
            seqmap[e.id] = seq

        enrolls = (pl.list_enrollments.select_related('passenger')
                   .prefetch_related('passenger__documents').filter(passenger__isnull=False))
        # Isolamento por agência (A-01): não incluir no ZIP documentos de passageiros
        # de outra agência numa lista compartilhada.
        from users_api.permissions import agency_scope_ids
        scope = agency_scope_ids(request.user)
        if scope is not None:
            enrolls = enrolls.filter(agency_id__in=scope)
        if ids:
            enrolls = enrolls.filter(passenger_id__in=ids)

        # Nome da pasta (e do ZIP): "Documentos - Lista - DD-MM-AAAA a DD-MM-AAAA",
        # no formato dos nomes de download do sistema (`core/nomesDeDownload.py`).
        def br(dt):
            return dt.strftime('%d-%m-%Y') if dt else ''
        folder_parts = ['Documentos', pl.name or f'Lista {pl.id}']
        if pl.start_date or pl.end_date:
            folder_parts.append(f'{br(pl.start_date) or "?"} a {br(pl.end_date) or "?"}')
        folder = montar(folder_parts, reserva=f'Documentos - Lista {pl.id}')

        buf = io.BytesIO()
        count = 0
        used = {}   # nome de arquivo -> contador, evita sobrescrever nomes iguais
        seen = set()
        with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as zf:
            for e in enrolls:
                p = e.passenger
                if p.id in seen:
                    continue
                seen.add(p.id)
                num = seqmap.get(e.id)
                full = (p.full_name or f'passageiro-{p.id}').strip()
                for d in p.documents.all():
                    if not d.file:
                        continue
                    name = _doc_display_name(d, type_labels)
                    if wanted_set is not None and name not in wanted_set:
                        continue
                    ext = os.path.splitext(d.file.name)[1] or ''
                    prefix = f'{num} - ' if num else ''
                    base = safe(f'{prefix}{name} {full}')
                    key = base + ext
                    n = used.get(key, 0)
                    used[key] = n + 1
                    fname = f'{base}{ext}' if n == 0 else f'{base} ({n + 1}){ext}'
                    try:
                        # O ZIP LEVA O DOCUMENTO COMO ELE É VISTO (Fred,
                        # 24/09/2026: "quando eu baixar, ele já me manda tudo
                        # cropadinho, no tamanho que eu defini"). O recorte é um
                        # retângulo guardado ao lado do arquivo, e quem expõe o
                        # documento é quem corta — aqui inclusive, senão a
                        # agência enquadrava o passaporte e recebia de volta a
                        # foto com a mesa em volta.
                        from django.core.files.storage import default_storage

                        from core.recorte import abrir_como_visto
                        with abrir_como_visto(default_storage, d.file.name, d.recorte,
                                              divisao=d.divisao_y) as fh:
                            zf.writestr(f'{folder}/{fname}', fh.read())
                        count += 1
                    except Exception:
                        continue

        if count == 0:
            return Response({'error': 'Nenhum documento encontrado para baixar.'},
                            status=status.HTTP_400_BAD_REQUEST)
        buf.seek(0)
        zipname = folder + '.zip'
        from audit.tracking import log_event
        log_event('download', model_name='PassengerList', model_label='Lista de Passageiros',
                  object_id=pl.id, object_repr=str(pl),
                  changes={'Documentos (ZIP)': {'antes': '—', 'depois': f'{count} arquivo(s) baixado(s)'}})
        resp = HttpResponse(buf.getvalue(), content_type='application/zip')
        resp['Content-Disposition'] = content_disposition(zipname)
        return resp

    # ── Passageiros na lista ─────────────────────────────────────────────────

    @action(detail=True, methods=['get', 'post'], url_path='passageiros')
    def passageiros(self, request, pk=None):
        """GET: lista passageiros. POST: adiciona passageiro ou bloqueio."""
        pl = self.get_object()

        if request.method == 'GET':
            from passengers.models import DocumentInProgress, PassengerDocument
            from config_api.models import ConfigCountry
            from .documentos import COM_FOTO

            passport_docs_qs = PassengerDocument.objects.filter(
                doc_type='passport'
            ).exclude(doc_number='').order_by('-expiry_date', 'id')

            entries = list(pl.list_enrollments.select_related(
                'passenger', 'agency', 'responsible_user', 'departure_airport', 'selected_passport',
                'selected_visa',
                'reservation', 'reservation__created_by',
                # Origem do passageiro: sem isto o serializer fazia uma consulta
                # por inscrição que tem origem definida (cidade/estado/país e
                # aeroporto são lidos linha a linha).
                'origin_country', 'origin_state', 'origin_city__state__country', 'origin_airport',
            ).prefetch_related(
                'additionals', 'crew_roles', 'passenger__agencies', 'passenger__special_needs',
                'passenger__allergies',
                Prefetch('passenger__documents', queryset=passport_docs_qs, to_attr='passport_docs'),
                # Os candidatos a documento DESTA viagem — sem isto o serializer
                # fazia 1 query por passageiro sem documento escolhido.
                # A lista de tipos é a da REGRA (`trips/documentos.COM_FOTO`), e
                # não uma cópia: estava fixa em passaporte+RG, então quem só
                # tinha CNH ficava sem sugestão numa viagem nacional — a regra
                # aceitava, mas o documento nem chegava até ela.
                Prefetch('passenger__documents',
                         queryset=PassengerDocument.objects.filter(doc_type__in=COM_FOTO),
                         to_attr='id_docs'),
                # As marcas de "este documento está sendo feito" (abertas). Sem
                # isto, cada linha da lista perguntaria ao banco se aquela
                # pessoa está refazendo alguma coisa — quarenta consultas para
                # desenhar duas colunas.
                Prefetch('passenger__documentos_em_andamento',
                         queryset=(DocumentInProgress.objects
                                   .filter(resolved_at__isnull=True)
                                   .select_related('created_by')),
                         to_attr='em_andamento_abertos'),
            ).all())

            # Resolve códigos de país dos passaportes em UMA única consulta
            # (em vez de 1 consulta a ConfigCountry por passageiro)
            issued_by_names = set()
            for e in entries:
                if e.passenger:
                    for d in e.passenger.passport_docs[:2]:
                        if d.issued_by:
                            issued_by_names.add(d.issued_by)
            country_codes = dict(
                ConfigCountry.objects.filter(name__in=issued_by_names).values_list('name', 'code')
            )

            contracts_by_passenger = self._contracts_by_passenger(request.user, pl)

            # Conflitos de data de TODOS os passageiros numa única consulta —
            # o serializer fazia 1 query por inscrição (o maior N+1 desta tela).
            date_conflicts = {}
            if pl.start_date and pl.end_date:
                pids = [e.passenger_id for e in entries if e.passenger_id]
                if pids:
                    others = (ListEnrollment.objects
                              .filter(passenger_id__in=pids,
                                      passenger_list__is_deleted=False,
                                      passenger_list__start_date__lte=pl.end_date,
                                      passenger_list__end_date__gte=pl.start_date)
                              .exclude(passenger_list_id=pl.id)
                              .select_related('passenger_list'))
                    for oe in others:
                        opl = oe.passenger_list
                        date_conflicts.setdefault(oe.passenger_id, []).append({
                            'list_id': opl.id, 'list_name': opl.name,
                            'start_date': str(opl.start_date), 'end_date': str(opl.end_date)})

            # "Reserva feita por agência?" em 2 consultas para a lista inteira
            # (era 1-2 queries por linha com reserva).
            res_user_ids = {e.reservation.created_by_id for e in entries
                            if e.reservation_id and e.reservation and e.reservation.created_by_id}
            agency_reserved_user_ids = set()
            if res_user_ids:
                from django.contrib.auth import get_user_model
                from django.db.models import Q as DQ
                from agencies.models import AgencyMember
                internal = set(get_user_model().objects
                               .filter(id__in=res_user_ids)
                               .filter(DQ(is_staff=True) | DQ(is_superuser=True))
                               .values_list('id', flat=True))
                members = set(AgencyMember.objects.filter(user_id__in=res_user_ids)
                              .values_list('user_id', flat=True))
                agency_reserved_user_ids = members - internal

            # Anexos do voucher por passageiro (entry_key + URLs): a confirmação
            # de VOO e o SEGURO — duas colunas irmãs na lista, mesmo caminho.
            voucher_by_passenger = {}
            try:
                from vouchers import build as voucher_build
                from vouchers.models import VoucherList
                voucher = VoucherList.objects.filter(passenger_list=pl).first()
                for en in voucher_build.build_entries(pl, request=request, voucher=voucher):
                    for pid in en.get('passenger_ids', []):
                        # CADA LINHA MOSTRA O QUE É DELA. O voucher do casal é
                        # um só e carrega os anexos dos dois; a linha, não —
                        # senão anexar o aéreo de um deixa o outro verde.
                        voos = voucher_build.anexos_de(en, pid, 'flight_confirmations')
                        seguros = voucher_build.anexos_de(en, pid, 'insurance_attachments')
                        voucher_by_passenger[pid] = {
                            'entry_key': en['key'],
                            'flight_confirmation': (voos or [{}])[0].get('url'),
                            'flight_confirmations': voos,
                            'insurance_attachments': seguros,
                            'passengers': en.get('passengers', []),
                            # Os ids na MESMA ORDEM dos nomes: é com eles que a
                            # lista pergunta de quem é o anexo que está sendo
                            # enviado (a mesma pergunta da tela de vouchers).
                            'passenger_ids': en.get('passenger_ids', []),
                        }
            except Exception:
                voucher_by_passenger = {}

            return Response(ListEnrollmentSerializer(
                entries, many=True, context={
                    'country_codes': country_codes,
                    'contracts_by_passenger': contracts_by_passenger,
                    'voucher_by_passenger': voucher_by_passenger,
                    'date_conflicts': date_conflicts,
                    'agency_reserved_user_ids': agency_reserved_user_ids,
                }
            ).data)

        return self._add_passenger(request, pl)

    def _contracts_by_passenger(self, user, pl):
        """Mapa {passenger_id: {...}} do contrato de cada passageiro relacionado
        a ESTA lista — o contrato com o mesmo roteiro da lista OU vinculado a
        ela. Preenchido só para quem pode ver contratos. Prioridade: contrato
        ligado à própria lista e, dentro disso, o mais recente."""
        from users_api.permissions import has_any_perm
        if not has_any_perm(user, 'contracts_view'):
            return {}
        from django.db.models import Q
        from contracts.models import Contract
        roteiro_ids = list(pl.roteiros.values_list('id', flat=True))
        q = Q(passenger_list=pl)
        if roteiro_ids:
            q |= Q(itinerary_id__in=roteiro_ids)
        contracts = list(
            Contract.objects.filter(q, is_deleted=False).prefetch_related('guests')
        )
        # ordena por prioridade CRESCENTE — o último a sobrescrever vence:
        # (não-desta-lista antes de desta-lista; mais antigo antes de mais novo)
        contracts.sort(key=lambda c: (c.passenger_list_id == pl.id, c.created_at))
        out = {}
        for c in contracts:
            info = {
                'id': c.id,
                'status': c.status,
                'status_label': c.get_status_display(),
                'stage': c.stage,
                'stage_label': c.get_stage_display(),
            }
            for g in c.guests.all():
                if g.passenger_id:
                    out[g.passenger_id] = info
        return out

    def _add_passenger(self, request, pl):
        is_block          = request.data.get('is_block', False)
        is_provisional    = request.data.get('is_provisional', False)
        accommodation     = request.data.get('accommodation', '')
        estatus           = request.data.get('enrollment_status', 'pendente')
        pending_until     = request.data.get('pending_until') or None
        pending_reason    = request.data.get('pending_reason', '')
        notes             = request.data.get('notes', '')
        agency_id         = request.data.get('agency')
        responsible_uid   = request.data.get('responsible_user')

        if is_block:
            # Bloqueio de agência ou passageiro provisório — cria N vagas sem passageiro
            agency_name = request.data.get('block_agency', '').strip()
            quantity    = _as_int(request.data.get('block_quantity', 1))
            # A VAGA A COMPARTILHAR é um bloqueio SEM nome: ela não é de
            # ninguém ainda — é a cama sobrando que se oferece a quem viaja
            # sozinho. Por isso ela não passa pela exigência do nome da agência.
            a_compartilhar = bool(request.data.get('a_compartilhar', False))
            if not agency_name and not a_compartilhar:
                return Response({'error': 'Nome da agência é obrigatório.'}, status=400)
            if quantity is None or quantity < 1 or quantity > 100:
                return Response({'error': 'Quantidade inválida (1–100).'}, status=400)
            created = []
            # O FIM DA FILA, de verdade. Sem isto a linha nova nascia com o `0`
            # de fábrica e se desempatava por `enrolled_at` — numa lista já
            # numerada, esse 0 a jogaria para o topo, na frente do guia.
            from .ordem_da_lista import proxima_ordem
            ordem = proxima_ordem(pl)
            from django.contrib.auth.models import User as DjUser
            resp_user = DjUser.objects.filter(pk=_as_int(responsible_uid)).first() if responsible_uid else None
            from agencies.models import Agency as AgencyModel
            agency_obj = AgencyModel.objects.filter(pk=_as_int(agency_id)).first() if agency_id else None
            for _ in range(quantity):
                e = ListEnrollment.objects.create(
                    passenger_list=pl, passenger=None,
                    is_block=True, is_provisional=bool(is_provisional), block_agency=agency_name,
                    a_compartilhar=a_compartilhar,
                    agency=agency_obj, responsible_user=resp_user,
                    accommodation=accommodation, enrollment_status=estatus,
                    pending_until=pending_until, pending_until_created_by=(request.user if pending_until else None),
                    pending_reason=pending_reason, notes=notes,
                    order_in_list=ordem,
                )
                ordem += 1
                created.append(ListEnrollmentSerializer(e).data)
            return Response(created, status=201)

        # Passageiro individual
        passenger_id = request.data.get('passenger')
        if not passenger_id:
            return Response({'error': 'passenger é obrigatório.'}, status=400)
        from passengers.models import Passenger as PassengerModel
        try:
            p = PassengerModel.objects.get(pk=_as_int(passenger_id))
        except PassengerModel.DoesNotExist:
            return Response({'error': 'Passageiro não encontrado.'}, status=404)
        if pl.list_enrollments.filter(passenger=p).exists():
            return Response({'error': 'Passageiro já está nesta lista.'}, status=400)
        from django.contrib.auth.models import User as DjUser
        resp_user = DjUser.objects.filter(pk=_as_int(responsible_uid)).first() if responsible_uid else None
        from agencies.models import Agency as AgencyModel
        agency_obj = AgencyModel.objects.filter(pk=_as_int(agency_id)).first() if agency_id else None
        from .ordem_da_lista import proxima_ordem
        e = ListEnrollment.objects.create(
            passenger_list=pl, passenger=p,
            agency=agency_obj, responsible_user=resp_user,
            accommodation=accommodation, enrollment_status=estatus, notes=notes,
            # O "Prazo" do pop-up vale para passageiro individual também — sem
            # gravá-lo, o lembrete de prazo do agendador nunca via essas linhas.
            pending_until=pending_until,
            pending_until_created_by=(request.user if pending_until else None),
            pending_reason=pending_reason,
            # Embarque padrão = aeroporto preferido da lista (pré-preenche o EMB).
            departure_airport=pl.default_airport,
            # Entra no fim da fila (ver `proxima_ordem`).
            order_in_list=proxima_ordem(pl),
        )
        if _autocheck_guia(e):   # guia de cadastro já entra com a função "Guia"
            # …e com ela vem o número 1 da lista (trips/ordem_da_lista.py).
            from .ordem_da_lista import ordenar_com_guia_primeiro
            ordenar_com_guia_primeiro(pl)
            e.refresh_from_db()
        return Response(ListEnrollmentSerializer(e).data, status=201)

    # ── Aviso de reserva ao responsável ──────────────────────────────────────

    @action(detail=True, methods=['post'], url_path='notify-reservation')
    def notify_reservation(self, request, pk=None):
        """Avisa por e-mail o RESPONSÁVEL de cada assento recém-reservado.

        O pop-up "Adicionar acomodação e passageiros" cria um passageiro por
        requisição; se o e-mail saísse de dentro do POST, um responsável com 4
        assentos receberia 4 e-mails. Por isso o front manda aqui, ao final do
        lote, os ids criados — e aqui eles são AGRUPADOS por responsável: um
        e-mail por pessoa, dizendo quantos assentos foram reservados e em que
        roteiro. Falha de envio nunca derruba a reserva (já está gravada)."""
        from agenda.email_service import send_reservation_notice

        pl  = self.get_object()
        ids = request.data.get('enrollment_ids') or []
        if not isinstance(ids, list) or not ids:
            return Response({'error': 'enrollment_ids é obrigatório.'}, status=400)

        entries = list(
            pl.list_enrollments.filter(pk__in=[_as_int(i) for i in ids if _as_int(i)])
              .exclude(responsible_user__isnull=True)
              .exclude(enrollment_status='cancelado')
              .select_related('passenger', 'agency', 'responsible_user')
        )
        if not entries:
            return Response({'sent': 0, 'recipients': []})

        itinerary = ', '.join(pl.roteiros.filter(is_deleted=False).values_list('name', flat=True))
        period    = ' a '.join(d.strftime('%d/%m/%Y') for d in (pl.start_date, pl.end_date) if d)
        created_by = (request.user.get_full_name() or request.user.username or '').strip()

        # Agrupa por responsável (o e-mail é o destino real; sem e-mail, não há aviso).
        by_user = {}
        for e in entries:
            email = (e.responsible_user.email or '').strip()
            if not email:
                continue
            by_user.setdefault(email, {'user': e.responsible_user, 'items': []})['items'].append(e)

        sent = []
        for email, grp in by_user.items():
            items = grp['items']
            # Bloqueio/provisório ocupa 1 assento por linha (é assim que são criados).
            rows = [{
                'name': (e.passenger.full_name if e.passenger
                         else (e.block_agency or 'Assento sem passageiro')),
                'status': e.enrollment_status,
                'prazo': e.pending_until,
                'accommodation': e.accommodation,
                'notes': e.pending_reason or e.notes,
            } for e in items]
            accoms = {e.accommodation for e in items if e.accommodation}
            agencies = {(e.agency.name if e.agency else e.block_agency) for e in items}
            agencies.discard('')
            ok = send_reservation_notice(
                email, rows,
                responsible_name=(grp['user'].get_full_name() or '').strip(),
                list_name=pl.name, itinerary=itinerary, period=period,
                agency=', '.join(sorted(a for a in agencies if a)),
                accommodation=(accoms.pop() if len(accoms) == 1 else ''),
                seats=len(items), created_by=created_by,
            )
            if ok:
                sent.append(email)

        return Response({'sent': len(sent), 'recipients': sent})


    @action(detail=True, methods=['patch', 'delete'], url_path=r'passageiros/(?P<enrollment_id>\d+)')
    def manage_passenger(self, request, pk=None, enrollment_id=None):
        """PATCH: atualiza enrollment. DELETE: remove enrollment."""
        pl = self.get_object()
        try:
            e = pl.list_enrollments.get(id=enrollment_id)
        except ListEnrollment.DoesNotExist:
            return Response({'error': 'Inscrição não encontrada.'}, status=404)

        # Isolamento por agência (A-01): numa lista COMPARTILHADA, um usuário de
        # agência não pode editar/remover/reatribuir a inscrição de OUTRA agência
        # (senão "captura" o passageiro alheio mudando a agency da inscrição).
        from users_api.permissions import agency_scope_ids
        scope = agency_scope_ids(request.user)
        if scope is not None and e.agency_id is not None and e.agency_id not in scope:
            return Response({'error': 'Esta inscrição é de outra agência.'}, status=403)

        if request.method == 'DELETE':
            e.delete()
            _cleanup_empty_rooms(pl)
            return Response(status=status.HTTP_204_NO_CONTENT)

        # PATCH
        _valid_status = {c[0] for c in ListEnrollment.STATUS_CHOICES}
        # '' = sem origem definida (é assim que o pop-up "remove a origem").
        _valid_origin = {''} | {c[0] for c in ListEnrollment.ORIGIN_MODE_CHOICES}
        for field in ('accommodation', 'seat', 'enrollment_status', 'order_in_list', 'notes',
                      'pending_until', 'pending_reason',
                      'ticket_status', 'connection_ticket_status', 'origin_mode'):
            if field in request.data:
                val = request.data[field]
                if field == 'enrollment_status' and val not in _valid_status:
                    return Response({'error': 'Status de inscrição inválido.'}, status=400)
                if field == 'origin_mode' and val not in _valid_origin:
                    return Response({'error': 'Modo de origem inválido.'}, status=400)
                if field == 'order_in_list':
                    # PositiveIntegerField: valor não-numérico estouraria no save() → 500.
                    val = _as_int(val)
                    if val is None or val < 0:
                        return Response({'error': 'order_in_list inválido.'}, status=400)
                if field == 'pending_until':
                    val = val or None
                    e.pending_until_created_by = request.user if val else None
                setattr(e, field, val)
        if 'departure_airport' in request.data:
            e.departure_airport_id = request.data['departure_airport'] or None
        if 'origin_country' in request.data:
            e.origin_country_id = request.data['origin_country'] or None
        if 'origin_state' in request.data:
            e.origin_state_id = request.data['origin_state'] or None
        if 'origin_city' in request.data:
            e.origin_city_id = request.data['origin_city'] or None
            # A cidade manda em estado/país. O seletor de origem é UMA busca de
            # cidade — estado e país existem só para agrupar na aba "Origens", e
            # deixá-los por conta do cliente é como eles ficavam em branco (ou
            # com o par errado, de uma escolha anterior).
            if e.origin_city_id:
                from config_api.models import ConfigCity
                _c = (ConfigCity.objects.filter(pk=e.origin_city_id)
                      .select_related('state').first())
                if _c:
                    e.origin_state_id   = _c.state_id
                    e.origin_country_id = _c.state.country_id
        if 'origin_airport' in request.data:
            e.origin_airport_id = request.data['origin_airport'] or None
        if 'selected_passport' in request.data:
            e.selected_passport_id = request.data['selected_passport'] or None
        # O VISTO desta viagem e o "só ela precisa" — o mesmo caminho do
        # documento (ver trips/models.py).
        if 'selected_visa' in request.data:
            # O VISTO É DA PESSOA DESTA INSCRIÇÃO. Um id qualquer aqui apontaria
            # a coluna para o visto de outro passageiro — e a tela mostraria "em
            # ordem" sobre um documento que não é dela.
            _vid = request.data['selected_visa'] or None
            if _vid:
                from passengers.models import PassengerDocument
                _ok = PassengerDocument.objects.filter(
                    pk=_vid, passenger_id=e.passenger_id, doc_type='visa').exists()
                if not _ok:
                    return Response({'detail': 'Visto inválido para este passageiro.'},
                                    status=status.HTTP_400_BAD_REQUEST)
            e.selected_visa_id = _vid
        if 'requires_visa' in request.data:
            e.requires_visa = bool(request.data['requires_visa'])
        _old_add = set(e.additionals.values_list('name', flat=True)) if 'additionals' in request.data else None
        _old_crew = set(e.crew_roles.values_list('name', flat=True)) if 'crew_roles' in request.data else None
        _renumerar = False
        if 'additionals' in request.data:
            from .models import ListAdditional
            e.additionals.set(ListAdditional.objects.filter(pk__in=request.data['additionals']))
        if 'crew_roles' in request.data:
            from .models import CrewRole
            e.crew_roles.set(CrewRole.objects.filter(pk__in=request.data['crew_roles']))
            # A função "Guia" é POR VIAGEM: não marca a pessoa como guia no cadastro
            # (is_guide). Mesmo sem is_guide, a página Guias já a inclui por ter a
            # função "Guia" em alguma viagem.
            # Marcar (ou desmarcar) muda QUEM É O NÚMERO 1 — mas a renumeração
            # só pode rodar DEPOIS do `e.save()` lá embaixo: esta inscrição está
            # em memória com a ordem antiga, e o save() a gravaria de volta por
            # cima do que a renumeração acabou de escrever.
            _renumerar = True
        if 'agency' in request.data:
            from agencies.models import Agency
            ag_id = request.data['agency']
            # Usuário de agência só atribui a inscrição a uma agência do próprio escopo.
            if scope is not None and ag_id and _as_int(ag_id) not in scope:
                return Response({'error': 'Agência fora do seu escopo.'}, status=403)
            e.agency = Agency.objects.filter(pk=_as_int(ag_id)).first() if ag_id else None
        if 'responsible_user' in request.data:
            from django.contrib.auth.models import User
            ru_id = request.data['responsible_user']
            e.responsible_user = User.objects.filter(pk=_as_int(ru_id)).first() if ru_id else None
        # Vincular / trocar / desvincular passageiro
        if 'passenger' in request.data:
            from passengers.models import Passenger as PassengerModel
            pid = request.data['passenger']
            if pid:
                p = PassengerModel.objects.filter(pk=_as_int(pid)).first()
                if p:
                    # unique_together(passenger_list, passenger): impedir duplicar o mesmo
                    # passageiro na lista (senão e.save() estoura IntegrityError → 500).
                    if pl.list_enrollments.filter(passenger=p).exclude(pk=e.pk).exists():
                        return Response(
                            {'error': 'Este passageiro já está nesta lista.'}, status=400)
                    e.passenger    = p
                    e.is_block     = False
                    e.is_provisional = False
                    # A OFERTA ACABOU: alguém ocupou a cama. A linha deixa de
                    # ser "a compartilhar" e passa a ser a pessoa.
                    e.a_compartilhar = False
                    # O RÓTULO DO BLOQUEIO MORRE AQUI. `block_agency` é o que
                    # se escreve na linha enquanto ela não tem gente — o nome
                    # da agência que segurou a vaga ou, num nome digitado à
                    # mão, a própria pessoa ("bb"). Virando passageiro de
                    # verdade, ele não é mais nem uma coisa nem outra: ficando,
                    # aparecia na coluna AGÊNCIA como se a pessoa fosse de uma
                    # agência chamada "bb" (relato do Fred, 24/09/2026).
                    e.block_agency = ''
                    # Ao virar passageiro real, se ainda não tem embarque, herda o
                    # aeroporto padrão da lista.
                    if e.departure_airport_id is None:
                        e.departure_airport = pl.default_airport
                    # Vincular um guia a uma vaga também o põe em primeiro.
                    if _autocheck_guia(e):
                        _renumerar = True
            else:
                # Desvincular: converte de volta para bloco
                e.passenger = None
                e.is_block  = True
        e.save()
        if _renumerar:
            # O guia é o número 1 da lista (trips/ordem_da_lista.py). Depois do
            # save() e com `refresh_from_db`, porque a resposta leva a ordem nova.
            from .ordem_da_lista import ordenar_com_guia_primeiro
            ordenar_com_guia_primeiro(pl)
            e.refresh_from_db()
        # M2M (adicionais/equipe técnica) não entram no diff do signal — loga à parte.
        _m2m = {}
        if _old_add is not None:
            _new = set(e.additionals.values_list('name', flat=True))
            if _new != _old_add:
                _m2m['Adicionais'] = {'antes': sorted(_old_add), 'depois': sorted(_new)}
        if _old_crew is not None:
            _new = set(e.crew_roles.values_list('name', flat=True))
            if _new != _old_crew:
                _m2m['Equipe técnica'] = {'antes': sorted(_old_crew), 'depois': sorted(_new)}
        if _m2m:
            from audit.tracking import log_event
            log_event('update', model_name='ListEnrollment', model_label='Passageiro na lista',
                      object_id=e.id, object_repr=str(e), changes=_m2m)
        _cleanup_empty_rooms(pl)
        return Response(ListEnrollmentSerializer(e).data)

    # ── Trechos individuais de voo por passageiro ───────────────────────────

    def _get_enrollment(self, pl, enrollment_id):
        try:
            return pl.list_enrollments.get(id=enrollment_id)
        except ListEnrollment.DoesNotExist:
            return None

    # ── Acomodações (quartos) ────────────────────────────────────────────────

    @action(detail=True, methods=['get'], url_path='origin-options')
    def origin_options(self, request, pk=None):
        """Contexto geográfico do roteiro para o seletor de origem do passageiro.

        - `prefer`: países do roteiro (a região escolhida lá). NÃO filtra a busca
          de cidades — só põe as de lá na frente, senão quem mora fora da região
          ficaria impossível de cadastrar.
        - `route_cities`: por onde o ônibus passa (cidades de partida e pontas
          dos trechos terrestres). É a lista curta de quem "sobe no caminho".
        - `cities`: as cidades do próprio roteiro, sugeridas a quem vem por conta
          até a cidade de saída.
        """
        pl = self.get_object()
        roteiro = pl.roteiros.first()
        if roteiro is None:
            return Response({'prefer': [], 'cities': [], 'route_cities': []})

        from config_api.models import ConfigCity
        from config_api.views import CitySerializer
        from itineraries.models import ItineraryTerrestreLeg

        route_ids = set(roteiro.terrestre_departures.values_list('city_id', flat=True))
        for _o, _d in (ItineraryTerrestreLeg.objects
                       .filter(departure__itinerary_id=roteiro.id)
                       .values_list('origin_id', 'destination_id')):
            route_ids.update((_o, _d))
        route_ids.discard(None)

        _rel = 'state__country__continent'
        cities = list(roteiro.cities.select_related(_rel).order_by('name'))
        route  = list(ConfigCity.objects.filter(pk__in=route_ids)
                      .select_related(_rel).order_by('name'))
        # Roteiro que só marcou cidades (sem país) continua tendo região: ela sai
        # das próprias cidades.
        prefer = set(roteiro.countries.values_list('id', flat=True))
        prefer.update(c.state.country_id for c in cities + route if c.state_id)
        return Response({
            'prefer':       sorted(prefer),
            'cities':       CitySerializer(cities, many=True).data,
            'route_cities': CitySerializer(route,  many=True).data,
        })

    @action(detail=True, methods=['get', 'post'], url_path='rooms')
    def rooms(self, request, pk=None):
        """GET: lista acomodações (com backfill das que só existem como string nas inscrições). POST: cria acomodação vazia."""
        pl = self.get_object()

        if request.method == 'GET':
            existing_names = set(Room.objects.filter(passenger_list=pl).values_list('name', flat=True))
            derived_names = set(
                pl.list_enrollments.exclude(accommodation='').values_list('accommodation', flat=True)
            )
            for name in derived_names - existing_names:
                Room.objects.get_or_create(passenger_list=pl, name=name)
            rooms = Room.objects.filter(passenger_list=pl)
            return Response(RoomSerializer(rooms, many=True).data)

        name = (request.data.get('name') or '').strip()
        if not name:
            return Response({'error': 'Nome da acomodação é obrigatório.'}, status=400)
        if Room.objects.filter(passenger_list=pl, name=name).exists():
            return Response({'error': 'Já existe uma acomodação com esse nome.'}, status=400)
        room = Room.objects.create(passenger_list=pl, name=name)
        return Response(RoomSerializer(room).data, status=201)

    @action(detail=True, methods=['patch', 'delete'], url_path=r'rooms/(?P<room_id>\d+)')
    def manage_room(self, request, pk=None, room_id=None):
        """PATCH: confirma o aviso de mesmo sexo. DELETE: remove a acomodação.

        RENOMEAR SAIU (23/09/2026, junto com o pop-up "Gerenciar acomodações"
        que era o único a chamá-lo). Trocar o nome de um quarto hoje se faz na
        própria faixa dele, e por outro caminho: os ocupantes são MOVIDOS para o
        quarto novo (`accommodation` de cada inscrição), que é o que a tela já
        mostra acontecendo. O rename daqui fazia a mesma coisa por baixo — dois
        caminhos para o mesmo efeito, e o daqui sem tela que o usasse.
        """
        pl = self.get_object()
        try:
            room = Room.objects.get(passenger_list=pl, id=room_id)
        except Room.DoesNotExist:
            return Response({'error': 'Acomodação não encontrada.'}, status=404)

        from audit.tracking import log_event
        if request.method == 'DELETE':
            occupants = pl.list_enrollments.filter(accommodation=room.name)
            n = occupants.count()
            if occupants.exists():
                resolution = request.data.get('resolution')
                if resolution == 'unassign':
                    occupants.update(accommodation='')
                    effect = f'{n} passageiro(s) desatribuído(s) da acomodação "{room.name}"'
                elif resolution == 'cancel':
                    occupants.update(enrollment_status='cancelado', accommodation='')
                    effect = f'{n} passageiro(s) cancelado(s) ao excluir "{room.name}"'
                elif resolution == 'remove':
                    occupants.delete()
                    effect = f'{n} passageiro(s) removido(s) da lista ao excluir "{room.name}"'
                else:
                    return Response({'error': 'Não é possível excluir uma acomodação com passageiros.'}, status=400)
                log_event('update', model_name='PassengerList', model_label='Lista de Passageiros',
                          object_id=pl.id, object_repr=str(pl), changes={'Acomodação': {'antes': room.name, 'depois': effect}})
            room.delete()
            return Response(status=status.HTTP_204_NO_CONTENT)

        # PATCH — confirmar o aviso de mesmo sexo. É o único campo que se muda
        # por aqui; qualquer outro é recusado com o motivo, e não em silêncio.
        if 'same_sex_ack' not in request.data:
            return Response(
                {'error': 'Só a confirmação de mesmo sexo se altera por aqui. '
                          'Para trocar o quarto de alguém, mude a acomodação da inscrição.'},
                status=400)
        room.same_sex_ack = bool(request.data.get('same_sex_ack'))
        room.save(update_fields=['same_sex_ack'])
        return Response(RoomSerializer(room).data)

    # ── Log de download (PDF/HTML gerados no frontend) ───────────────────────

    # ── Tarefas / Pendências da lista ─────────────────────────────────────────

    @action(detail=True, methods=['get', 'post'], url_path='tasks')
    def tasks(self, request, pk=None):
        pl = self.get_object()
        if request.method == 'GET':
            qs = pl.tasks.select_related('created_by').all()
            return Response(ListTaskSerializer(qs, many=True).data)
        ser = ListTaskSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        ser.save(passenger_list=pl, created_by=request.user)
        return Response(ListTaskSerializer(ser.instance).data, status=201)

    @action(detail=True, methods=['patch', 'delete'], url_path=r'tasks/(?P<task_id>\d+)')
    def manage_task(self, request, pk=None, task_id=None):
        pl   = self.get_object()
        task = get_object_or_404(ListTask, pk=task_id, passenger_list=pl)
        if request.method == 'PATCH':
            ser = ListTaskSerializer(task, data=request.data, partial=True)
            ser.is_valid(raise_exception=True)
            ser.save()
            return Response(ListTaskSerializer(ser.instance).data)
        task.delete()
        return Response(status=204)

    @action(detail=True, methods=['post'], url_path='log-download')
    def log_download(self, request, pk=None):
        """Registra no log de auditoria a exportação da lista (PDF/HTML), gerada no frontend."""
        pl  = self.get_object()
        fmt = (request.data.get('format') or '').upper()
        section_labels = request.data.get('sections') or []

        from audit.models import AuditLog
        from audit.middleware import get_current_user, get_current_ip
        from audit.tracking import user_display
        user = get_current_user()
        AuditLog.objects.create(
            user=user,
            user_display=user_display(user),
            action='download',
            model_name='PassengerList',
            model_label='Lista de Passageiros',
            object_id=str(pl.pk),
            object_repr=str(pl)[:500],
            changes={'Formato': fmt, 'Seções exportadas': ', '.join(section_labels)} if fmt else {},
            ip_address=get_current_ip(),
        )
        return Response({'ok': True})

