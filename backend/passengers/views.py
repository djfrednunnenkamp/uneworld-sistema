import os
import re
import secrets
from django.db import transaction, IntegrityError
from django.http import FileResponse, Http404
import datetime

from django.db.models import Q
from rest_framework import viewsets, filters, status
from django.db.models import F
from rest_framework.decorators import (action, api_view, authentication_classes,
                                       permission_classes, parser_classes, throttle_classes)
from rest_framework.permissions import IsAuthenticated, AllowAny
from core.throttling import (DocRequestFotoRateThrottle, DocRequestRateThrottle,
                             DocRequestSubmitRateThrottle)
from rest_framework.response import Response
from rest_framework.parsers import MultiPartParser, FormParser
from core.pagination import StandardResultsPagination
from core.soft_delete import SoftDeleteViewSetMixin
from core.merge import MergeViewSetMixin
from users_api.permissions import RequirePermission, has_any_perm
from .models import (Passenger, PassengerDocument, DocumentRequest, DocumentUploadStaging,
                     DocumentInProgress)
from .serializers import (PassengerSerializer, PassengerListSerializer, PassengerDocumentSerializer,
                          DocumentRequestSerializer, DocumentInProgressSerializer,
                          rotulo_do_tipo, campos_obrigatorios_do_tipo, extras_do_tipo,
                          tem_verso)
from core.search import AccentInsensitiveSearchFilter
from core.csv_import import ImportError_
from dashboard.jobs import run_job
from audit.tracking import log_event
from django.core.exceptions import ValidationError as DjangoValidationError
from .validators import validate_document_file
from django.core.files.uploadedfile import SimpleUploadedFile
from .importer import (
    CANON_COLUMNS, analyze_rows, apply_rows, escrever_csv, ler_csv,
)

VIEW_PERMS = ('passengers_view_basic', 'passengers_view_full')

# Content-Type derivado dos BYTES reais do arquivo (magic bytes), nunca do
# mime_type enviado pelo cliente no upload (A-10). Os uploads já são validados por
# passengers.validators (só JPEG/PNG/PDF passam), então esta allowlist cobre todos
# os arquivos legítimos; qualquer outra coisa cai em octet-stream + attachment.
from core.tipo_de_arquivo import tipo_seguro_de_arquivo as _sniff_safe_content_type


# Teto do `?ids=`: é um atalho para ler ALGUMAS fichas de uma vez, não uma porta
# para baixar o cadastro inteiro numa requisição. Uma lista de passageiros grande
# do Fred tem ~200 pessoas; o dobro disso é folga suficiente.
LIMITE_DE_IDS = 400


class PassengerViewSet(SoftDeleteViewSetMixin, MergeViewSetMixin, viewsets.ModelViewSet):
    # A tela de Passageiros escuta o scope 'stats' (o mesmo do painel), e não
    # 'passengers' — ver dashboard/signals.py.
    ws_scope = 'stats'
    queryset = Passenger.objects.prefetch_related('agencies').all()
    pagination_class = StandardResultsPagination
    filter_backends = [AccentInsensitiveSearchFilter, filters.OrderingFilter]
    # A busca do SERVIDOR (o seletor de passageiro, o filtro do Log) procura
    # pelos mesmos documentos e contatos que a busca da página de Passageiros —
    # senão volta o "acho na lista e o seletor não acha" que este app já viveu
    # (ver tests_seletor_acha_a_pessoa). Nascimento fica de fora de propósito:
    # é coluna de data, e `icontains` em data não é comparação de texto.
    search_fields = ['full_name', 'first_name', 'last_name', 'email', 'cpf',
                     'rg', 'passport', 'phone1', 'mobile', 'city']
    # Ninguém digita "069.309.480-04" — digita "069309". A coluna guarda com
    # pontuação, então o `icontains` não achava o CPF certo e a tela respondia
    # "nenhum resultado" para a pessoa que estava ali. (A página de Passageiros
    # acha porque filtra no navegador, ignorando pontuação — era mais uma razão
    # para "acho na lista e o seletor não acha".)
    search_number_fields = ['cpf', 'phone1', 'mobile', 'rg']
    ordering_fields = ['full_name', 'created_at', 'city']
    MERGE_LABEL = 'Passageiro'
    # `cpf` entra junto com o `email`: ele também tem índice único (o
    # condicional `uniq_cpf_de_passageiro_ativo`, migração 0038), e a
    # condição dele — vivo e não-rascunho — ainda vale para o perdedor na
    # hora em que o vencedor grava. Escolher o CPF do perdedor no pop-up de
    # mesclar estourava ali.
    MERGE_UNIQUE_FIELDS = ['email', 'cpf']

    @property
    def MERGE_RELATED(self):
        from trips.models import Enrollment, ListEnrollment
        return [
            (ListEnrollment, 'passenger', ['passenger_list']),
            (Enrollment,     'passenger', ['trip']),
            (PassengerDocument, 'passenger', None),
        ]

    def get_serializer_class(self):
        if self.action == 'list':
            # `?para=seletor`: só o necessário para desenhar o nome numa lista.
            if self.request.query_params.get('para') == 'seletor':
                from .serializers import PassengerPickerSerializer
                return PassengerPickerSerializer
            # `?para=completo`: a FICHA inteira, a mesma que o detalhe devolve —
            # para quem precisa de campos que a listagem não carrega (endereço,
            # documentos, preferências). Anda junto com `?ids=`: é para ler
            # algumas fichas de uma vez, não para varrer o cadastro.
            # Não expõe nada a mais: é o mesmo serializer do GET de cada uma
            # (com o `SensitiveFieldsMixin`) sobre o mesmo queryset recortado.
            if self.request.query_params.get('para') == 'completo':
                return PassengerSerializer
            return PassengerListSerializer
        return PassengerSerializer

    def get_queryset(self):
        from users_api.permissions import agency_scope_ids
        qs = super().get_queryset()   # aplica o filtro de soft-delete (is_deleted)
        # No seletor ninguém lê o nome da agência: o prefetch dela é uma consulta
        # (e um monte de objetos) por nada.
        if self.action == 'list' and self.request.query_params.get('para') == 'seletor':
            # `gender` ENTRA NA LISTA, e não é detalhe: o serializer do seletor o
            # mostra (o contrato usa para palpitar casal × twin). Fora do `only`
            # ele vira campo ADIADO, e o Django vai buscá-lo UMA VEZ POR LINHA —
            # 161 consultas para abrir um pop-up de 160 pessoas (medido em
            # 03/10/2026). Campo que o serializer mostra tem de estar aqui.
            qs = qs.prefetch_related(None).only('id', 'full_name', 'cpf', 'email', 'gender',
                                                'status', 'created_by', 'is_deleted')
        elif self.action == 'list':
            # Os documentos que o cliente mandou e ninguém conferiu vão na
            # listagem (coluna + filtro). Numa consulta só: sem o prefetch, cada
            # linha da tabela viraria uma ida ao banco.
            from django.db.models import Prefetch
            qs = qs.prefetch_related(Prefetch(
                'documents',
                queryset=PassengerDocument.objects.filter(review_status='pending')
                                                  .only('id', 'passenger_id', 'doc_type', 'label',
                                                        'doc_number', 'issued_by')
                                                  .order_by('uploaded_at'),
                to_attr='docs_pendentes'))
        # `?ids=3,9,14`: estas fichas, nesta ordem de chegada. Quem tem uma lista
        # de passageiros na mão (as linhas de uma lista de viagem, por exemplo) e
        # precisa da ficha de cada um faria uma requisição por pessoa; numa lista
        # de trinta isso é trinta idas ao servidor para montar uma tela só.
        ids = self.request.query_params.get('ids')
        if self.action == 'list' and ids:
            pedidos = [int(x) for x in ids.split(',') if x.strip().isdigit()][:LIMITE_DE_IDS]
            qs = qs.filter(pk__in=pedidos)
        # `?excluir=3,9`: quem NÃO pode ser oferecido — quem já está na lista de
        # passageiros para onde a reserva vai, por exemplo. Sem isto, o seletor
        # pedia os 25 primeiros, descobria no navegador que todos já estavam na
        # lista e mostrava uma sugestão VAZIA (Fred, 01/10/2026): quem decide o
        # recorte tem de ser quem monta a página, não quem a recebe.
        excluir = self.request.query_params.get('excluir')
        if self.action == 'list' and excluir:
            fora = [int(x) for x in excluir.split(',') if x.strip().isdigit()][:LIMITE_DE_IDS]
            if fora:
                qs = qs.exclude(pk__in=fora)
        """O QUE MAIS VIAJOU COM A GENTE VEM PRIMEIRO (`?ordem=viagens`).

        Pedido do Fred (01/10/2026): *"a lista de sugestões vai da pessoa que
        mais viajou com a gente para a que menos viajou"*. Em ordem alfabética,
        a sugestão abria com quem nunca viajou — e quem se procura para pôr numa
        viagem é, quase sempre, quem já foi em outras. Inscrição cancelada não
        conta: ela é a viagem que não aconteceu.
        """
        if self.action == 'list' and self.request.query_params.get('ordem') == 'viagens':
            from django.db.models import Count
            qs = qs.annotate(
                _viagens=Count('list_enrollments',
                               filter=~Q(list_enrollments__enrollment_status='cancelado'),
                               distinct=True),
            ).order_by('-_viagens', 'full_name')
        # Usuário de agência só vê passageiros ligados à(s) própria(s) agência(s).
        scope = agency_scope_ids(self.request.user)
        if scope is not None:
            qs = qs.filter(agencies__in=scope).distinct()
        # Filtro por agência (?agency=<id>): usado por quem monta uma reserva/
        # contrato PARA uma agência e precisa ver só as pessoas dela. Para o
        # usuário de agência isso já é obrigatório acima; aqui é para a operadora
        # trabalhar dentro do mesmo recorte, por vontade dela.
        ag = self.request.query_params.get('agency')
        if ag:
            qs = qs.filter(agencies__id=ag).distinct()
        # Rascunhos são PRIVADOS de quem criou (listar/abrir/editar/descartar).
        qs = qs.filter(~Q(status='rascunho') | Q(created_by=self.request.user))
        # Na listagem, rascunhos ficam fora por padrão; ?status=rascunho traz só eles.
        if self.action == 'list':
            if self.request.query_params.get('status') == 'rascunho':
                qs = qs.filter(status='rascunho')
            elif not self.request.query_params.get('search'):
                # …MAS QUEM PROCURA UM NOME QUER ACHAR A PESSOA.
                #
                # O rascunho nasce do salvamento automático de um cadastro novo, e
                # ele pode nascer sem nome nenhum. Quem põe alguém na lista e
                # depois vai lá preencher o nome tinha o pior dos mundos: a pessoa
                # aparecia na aba "Rascunhos" da página de Passageiros e sumia de
                # TODA busca — inclusive do seletor que a colocaria na viagem. Daí
                # "eu acho na lista de passageiros e o seletor não acha".
                #
                # Sem termo de busca (a listagem da página), rascunho continua de
                # fora: ele é cadastro pela metade e polui a tela de trabalho. Com
                # termo, ele entra — e só o SEU, que a linha acima já garante.
                qs = qs.exclude(status='rascunho')
        return qs

    def perform_create(self, serializer):
        serializer.save(created_by=self.request.user)

    def get_permissions(self):
        if self.action == 'destroy':
            return [RequirePermission('passengers_delete')()]
        # `juntar` é EDIÇÃO, não exclusão: ela só aceita como perdedor um
        # RASCUNHO MEU (a cerca está na própria action, em core/merge.py), e
        # descartar o próprio rascunho já é coisa de quem edita. Exigir
        # também a permissão de excluir — a do `merge` da lista — trancaria
        # o único caminho de quem perdeu a corrida pelo documento.
        if self.action in ('create', 'update', 'partial_update', 'discard', 'claim_cpf', 'juntar'):
            return [RequirePermission('passengers_edit')()]
        if self.action == 'merge':
            return [RequirePermission('passengers_edit')(), RequirePermission('passengers_delete')()]
        if self.action in ('check_cpf', 'active'):
            # Endpoints utilitários de leitura usados durante o fluxo de criação/edição
            return [RequirePermission(*VIEW_PERMS, 'passengers_edit')()]
        if self.action in ('import_analyze', 'import_apply', 'template'):
            # Só `passengers_import`, de propósito: a exigência de também poder
            # editar é regra da INTERFACE (permGroups.js), como nos 103
            # importadores de Configurações. O backend checa a chave da ação.
            return [RequirePermission('passengers_import')()]
        if self.action == 'export':
            # O CSV sai do modelo direto, sem passar pelo SensitiveFieldsMixin —
            # leva CPF, RG, nascimento, telefone e passaporte. Sem exigir
            # passengers_view_full, quem via o CPF mascarado na tela baixava o
            # número inteiro no arquivo.
            return [RequirePermission('passengers_export')(), RequirePermission('passengers_view_full')()]
        if self.action in ('guides', 'guide_trips'):
            return [RequirePermission('guides_view')()]
        # As viagens do passageiro são dado das LISTAS — quem as vê é quem pode
        # ver lista de passageiros.
        if self.action == 'trips':
            return [RequirePermission('lists_view')()]
        if self.action in ('list', 'retrieve', 'agencies'):
            # Quem faz contratos também precisa LER/buscar passageiros (seletor de
            # hóspedes do contrato). Sem passengers_view_full os campos sensíveis
            # (CPF, RG, nascimento…) continuam mascarados pelo SensitiveFieldsMixin.
            return [RequirePermission(*VIEW_PERMS, 'contracts_view', 'contracts_edit')()]
        return super().get_permissions()

    # ── Importação e exportação por CSV ───────────────────────────────────
    # Mesmo fluxo de agências: analisar (sem gravar) → prévia na tela → aplicar
    # como job no servidor, com progresso e resumo no fim.

    @action(detail=False, methods=['post'], url_path='import/analyze',
            parser_classes=[MultiPartParser, FormParser])
    def import_analyze(self, request):
        """Lê o arquivo e diz o que vai acontecer com cada linha. NÃO grava."""
        f = request.FILES.get('file')
        if f is None:
            return Response({'error': 'Envie o arquivo em "file".'}, status=400)
        try:
            rows, mapping = ler_csv(f.read())
        except ImportError_ as e:
            return Response({'error': str(e)}, status=400)
        results, counts = analyze_rows(rows)
        return Response({'mapping': mapping, 'columns': CANON_COLUMNS,
                         'summary': counts, 'rows': results})

    @action(detail=False, methods=['post'], url_path='import/apply')
    def import_apply(self, request):
        """Aplica a importação como JOB no servidor (progresso linha a linha)."""
        mode = (request.data.get('mode') or 'upsert').strip()
        if mode not in ('create', 'upsert', 'all', 'delete'):
            mode = 'upsert'
        # Os modos que apagam exigem a MESMA permissão do botão de excluir da
        # lista: sem isso, quem só pode importar esvaziaria a base por um CSV.
        if mode in ('delete', 'all') and not has_any_perm(request.user, 'passengers_delete'):
            return Response(
                {'error': 'Você não tem permissão para excluir passageiros.'}, status=403)

        raw_rows = request.data.get('rows')
        filename = (request.data.get('filename') or '').strip()
        if not isinstance(raw_rows, list) or not raw_rows:
            f = request.FILES.get('file')
            if f is None:
                return Response({'error': 'Nada para importar.'}, status=400)
            try:
                raw_rows, _mapping = ler_csv(f.read())
            except ImportError_ as e:
                return Response({'error': str(e)}, status=400)

        usuario = request.user
        total_linhas = len(raw_rows)
        verbo = 'Excluindo' if mode == 'delete' else 'Importando'

        def tarefa(progress):
            summary = apply_rows(raw_rows, mode, usuario, progress=progress)
            self._registrar_evento_de_importacao(summary, filename, mode, usuario)
            return {'resumo': summary}

        job_id = run_job('import_passengers', f'{verbo} {total_linhas} passageiros', tarefa,
                         scope='stats')
        return Response({'job_id': job_id, 'total': total_linhas}, status=202)

    def _registrar_evento_de_importacao(self, summary, filename, mode, usuario):
        # Evento agregado (cada passageiro já é auditado pelos signals).
        log_event('upload', model_name='Passenger', model_label='Passageiro',
                  object_repr=filename or 'Importação de passageiros',
                  changes={'importacao': {
                      'arquivo': filename, 'modo': mode,
                      'total': summary['total'], 'criados': summary['created'],
                      'atualizados': summary['updated'], 'excluidos': summary['deleted'],
                      'ignorados': summary['skipped'],
                      'duplicados': summary['duplicated'], 'erros': summary['errors'],
                  }},
                  user=usuario)

    @action(detail=False, methods=['get'], url_path='export')
    def export(self, request):
        """Exporta os passageiros em CSV — no MESMO formato do modelo de
        importação, para o arquivo exportado poder voltar sem edição."""
        qs = self.filter_queryset(self.get_queryset())
        ids = request.query_params.get('ids')
        if ids:
            id_list = [int(x) for x in ids.split(',') if x.strip().isdigit()]
            qs = qs.filter(id__in=id_list)
        # `chunk_size` porque o queryset da tela vem com prefetch de agências;
        # sem ele o Django recusa o iterator (e carregar tudo de uma vez com
        # milhares de passageiros seria pior).
        conteudo = escrever_csv(qs.iterator(chunk_size=500))
        resp = Response(conteudo, content_type='text/csv; charset=utf-8')
        resp['Content-Disposition'] = 'attachment; filename="passageiros.csv"'
        # BOM: sem ele o Excel abre os acentos errados.
        resp.content = '\ufeff'.encode('utf-8') + conteudo.encode('utf-8')
        return resp

    @action(detail=False, methods=['get'], url_path='template')
    def template(self, request):
        """Modelo de importação: cabeçalhos + uma linha de exemplo."""
        import csv as _csv
        import io as _io
        buf = _io.StringIO()
        w = _csv.writer(buf, delimiter=';')
        w.writerow([rotulo for _c, rotulo in CANON_COLUMNS])
        w.writerow(['EXEMPLO — apague esta linha', 'maria@exemplo.com', '123.456.789-09', '',
                    '31/12/1980', 'Feminino', 'Professora', 'BRASILEIRA', 'Não',
                    '(51) 3333-4444', '(51) 99999-8888', '', '', ''])
        conteudo = buf.getvalue()
        resp = Response(conteudo, content_type='text/csv; charset=utf-8')
        resp['Content-Disposition'] = 'attachment; filename="modelo_passageiros.csv"'
        resp.content = '\ufeff'.encode('utf-8') + conteudo.encode('utf-8')
        return resp

    @action(detail=True, methods=['get'], url_path='trips')
    def trips(self, request, pk=None):
        """TODAS as viagens deste passageiro — as que já fez, a que está
        fazendo e as que ainda vai fazer.

        A pergunta que isto responde é a do balcão: "quantas vezes essa pessoa
        já viajou com a gente?". A resposta existia espalhada em 68 listas de
        passageiros, e para montá-la alguém abria lista por lista procurando o
        nome. Aqui ela sai de uma vez, pela inscrição (`ListEnrollment`), que é
        onde o passageiro encontra a viagem.

        Vem TUDO (sem paginar, sem filtrar por data): uma pessoa faz dezenas de
        viagens numa vida, não milhares, e com a lista inteira na mão a tela
        filtra e recalcula os números na hora, sem uma ida ao servidor por
        clique. Os filtros são todos do front; o servidor entrega o material.

        Cancelada aparece — com a situação na linha. Quem está conferindo
        histórico precisa justamente saber que houve uma viagem desmarcada; o
        resumo é que não a conta como viagem feita.
        """
        from collections import defaultdict
        from django.utils import timezone
        from trips.models import ListEnrollment
        from trips.services import situacao_da_viagem
        from users_api.permissions import agency_scope_ids

        p = self.get_object()
        hoje = timezone.localdate()

        enr = (ListEnrollment.objects
               .filter(passenger_id=p.id, passenger_list__is_deleted=False)
               .select_related('passenger_list', 'passenger_list__departure_city',
                               'passenger_list__departure_country', 'agency')
               .prefetch_related('passenger_list__roteiros',
                                 'passenger_list__roteiros__countries',
                                 'passenger_list__roteiros__cities',
                                 'crew_roles'))
        # A viagem de OUTRA agência não é desta agência: o passageiro pode ser
        # o mesmo, o histórico não. (A ficha já é limitada pelo escopo; esta é a
        # segunda camada, a das linhas.)
        escopo = agency_scope_ids(request.user)
        if escopo is not None:
            enr = enr.filter(agency_id__in=escopo)

        por_ano = defaultdict(int)
        viagens = []
        for e in enr:
            lista = e.passenger_list
            inicio, fim = lista.start_date, lista.end_date
            situacao = situacao_da_viagem(inicio, fim, hoje)
            roteiro = lista.roteiros.first()   # M2M, mas 1:1 na prática
            cancelada = e.enrollment_status == 'cancelado'
            ano = inicio.year if inicio else None
            if ano and not cancelada:
                por_ano[ano] += 1
            viagens.append({
                'id': e.id,
                'list_id': lista.id,
                'name': (roteiro.name if roteiro else None) or lista.name or f'Lista #{lista.id}',
                'itinerary_id': roteiro.id if roteiro else None,
                'start_date': inicio.isoformat() if inicio else None,
                'end_date': fim.isoformat() if fim else None,
                'status': situacao,
                'year': ano,
                # Quantos dias durou/dura — a pergunta seguinte de quem olha o histórico.
                'nights': (fim - inicio).days if (inicio and fim and fim >= inicio) else None,
                'category': lista.category or '',
                'list_type': lista.list_type or '',
                'countries': [c.name for c in roteiro.countries.all()][:6] if roteiro else [],
                'cities': [c.name for c in roteiro.cities.all()][:6] if roteiro else [],
                'departure_city': getattr(lista.departure_city, 'name', '') or '',
                'enrollment_status': e.enrollment_status or '',
                'accommodation': e.accommodation or '',
                'seat': e.seat or '',
                'agency_id': e.agency_id,
                'agency_name': getattr(e.agency, 'name', '') or '',
                'crew_roles': [r.name for r in e.crew_roles.all()],
                'origin': e.origin or '',
                'enrolled_at': e.enrolled_at.isoformat() if e.enrolled_at else None,
            })

        viagens.sort(key=lambda v: (v['start_date'] or '0000'), reverse=True)
        feitas = [v for v in viagens if v['enrollment_status'] != 'cancelado']
        return Response({
            'passenger_id': p.id,
            'today': hoje.isoformat(),
            'year': hoje.year,
            # O resumo conta o que VALE como viagem: cancelada não é viagem feita.
            'total': len(feitas),
            'this_year': por_ano.get(hoje.year, 0),
            'by_year': {str(a): q for a, q in sorted(por_ano.items())},
            'trips': viagens,
        })

    @action(detail=True, methods=['get'], url_path='guide-trips')
    def guide_trips(self, request, pk=None):
        """Detalhe de um guia: as viagens que ele faz COMO GUIA (função "Guia"
        marcada na inscrição), com total, total do ano, contagem por ano (para o
        gráfico) e a lista das viagens (clicáveis). Status relativo a hoje."""
        from collections import defaultdict
        from django.utils import timezone
        from trips.models import CrewRole, ListEnrollment
        from core.search import strip_accents

        p = self.get_object()
        today = timezone.localdate()
        guia_ids = {r.id for r in CrewRole.objects.all()
                    if strip_accents(r.name or '').lower() == 'guia'}

        by_year = defaultdict(int)
        trips = []
        enr = (ListEnrollment.objects
               .filter(passenger_id=p.id)
               .exclude(enrollment_status='cancelado')
               .select_related('passenger_list')
               .prefetch_related('crew_roles'))
        for e in enr:
            if not ({r.id for r in e.crew_roles.all()} & guia_ids):
                continue
            l = e.passenger_list
            s, en = l.start_date, l.end_date
            if not s:
                status = 'undated'
            elif s > today:
                status = 'scheduled'
            elif en and en < today:
                status = 'done'
            else:
                status = 'ongoing'
            year = s.year if s else None
            if year:
                by_year[year] += 1
            trips.append({
                'id': l.id,
                'name': l.name or f'Lista #{l.id}',
                'start_date': s.isoformat() if s else None,
                'end_date': en.isoformat() if en else None,
                'status': status,
                'year': year,
            })
        trips.sort(key=lambda t: (t['start_date'] or '0000'), reverse=True)
        return Response({
            'id': p.id,
            'name': p.full_name or f'{p.first_name} {p.last_name}'.strip() or 'Guia',
            'is_guide': p.is_guide,
            'total': len(trips),
            'this_year': by_year.get(today.year, 0),
            'year': today.year,
            'by_year': {str(y): c for y, c in sorted(by_year.items())},
            'trips': trips,
        })

    @action(detail=False, methods=['get'])
    def guides(self, request):
        """Guias e as viagens que cada um faz COMO GUIA — por ANO e por STATUS
        (agendada / em andamento / concluída).

        É considerado guia quem: (a) está marcado como guia no cadastro
        (is_guide), OU (b) tem a função "Guia" (Equipe Técnica) em ALGUMA viagem —
        mesmo sem estar marcado no cadastro. A CONTAGEM é sempre EXPLÍCITA: só
        conta a viagem em que a função "Guia" foi marcada naquela inscrição. Ser
        guia no cadastro NÃO faz as outras viagens contarem — cada viagem só conta
        se você escolheu que ali a pessoa é guia. O ano é o de início da viagem; o
        status é relativo a hoje."""
        from collections import defaultdict
        from django.utils import timezone
        from trips.models import CrewRole, ListEnrollment
        from core.search import strip_accents
        from users_api.permissions import agency_scope_ids

        today = timezone.localdate()
        guia_ids = {r.id for r in CrewRole.objects.all()
                    if strip_accents(r.name or '').lower() == 'guia'}

        scope = agency_scope_ids(request.user)

        def in_scope(qs):
            return qs.filter(agencies__in=scope).distinct() if scope is not None else qs

        # (a) guias de cadastro
        is_guide_ids = set(in_scope(
            Passenger.objects.filter(is_guide=True, is_deleted=False)
        ).values_list('id', flat=True))
        # (b) quem teve a função "Guia" em alguma inscrição (não cancelada)
        role_guide_ids = set()
        if guia_ids:
            role_guide_ids = set(in_scope(Passenger.objects.filter(
                is_deleted=False,
                list_enrollments__crew_roles__in=guia_ids,
            ).exclude(list_enrollments__enrollment_status='cancelado')
            ).values_list('id', flat=True))
        all_ids = is_guide_ids | role_guide_ids
        pax_map = {p.id: p for p in Passenger.objects.filter(id__in=all_ids)}

        def blank():
            return {'scheduled': 0, 'ongoing': 0, 'done': 0}
        per_pax = defaultdict(lambda: defaultdict(blank))   # pax -> ano -> status
        no_date = defaultdict(int)
        years = set()
        if all_ids:
            enr = (ListEnrollment.objects
                   .filter(passenger_id__in=all_ids)
                   .exclude(enrollment_status='cancelado')
                   .select_related('passenger_list')
                   .prefetch_related('crew_roles'))
            for e in enr:
                p = pax_map.get(e.passenger_id)
                if not p:
                    continue
                role_ids = {r.id for r in e.crew_roles.all()}
                # Conta SÓ as viagens onde a função "Guia" foi marcada nesta
                # inscrição (Equipe Técnica). Ser guia no cadastro (is_guide) NÃO
                # faz a viagem contar por padrão — só a viagem escolhida conta.
                if not (role_ids & guia_ids):
                    continue
                s = e.passenger_list.start_date
                en = e.passenger_list.end_date
                if not s:
                    no_date[p.id] += 1
                    continue
                y = s.year
                years.add(y)
                if s > today:
                    bucket = 'scheduled'
                elif en and en < today:
                    bucket = 'done'
                else:
                    bucket = 'ongoing'
                per_pax[p.id][y][bucket] += 1

        result = []
        for p in pax_map.values():
            by_year = per_pax.get(p.id, {})
            total = sum(sum(v.values()) for v in by_year.values()) + no_date.get(p.id, 0)
            result.append({
                'id': p.id,
                'name': p.full_name or f'{p.first_name} {p.last_name}'.strip() or 'Guia',
                'total': total,
                'by_year': {str(y): v for y, v in by_year.items()},
                'no_date': no_date.get(p.id, 0),
            })
        result.sort(key=lambda g: (-g['total'], g['name'].lower()))
        return Response({'years': sorted(years, reverse=True), 'guides': result})

    @staticmethod
    def _passenger_by_cpf_qs(cpf, apagados=False):
        """Quem tem ESTE CPF — escrito de qualquer um dos jeitos.

        O campo guarda o que foi digitado, e ninguém digita igual duas vezes:
        o mesmo documento está no banco como "069.309.480-04" e como
        "06930948004". Comparar só com o texto recebido fazia a conferência
        passar por cima do cadastro que existe — e criar o segundo. As duas
        formas são montadas aqui (e a busca continua usando o índice do campo,
        que uma normalização em SQL jogaria fora).
        """
        # Pela CLASSE, e não por `self`: isto aqui é `@staticmethod`.
        return (Passenger.objects.filter(cpf__in=PassengerViewSet._formas_do_cpf(cpf), is_deleted=apagados)
                .exclude(cpf='').exclude(status='rascunho'))

    @staticmethod
    def _formas_do_cpf(cpf):
        """As grafias do mesmo CPF que podem estar gravadas no campo.

        A regra mora em `core/documento_unico.py`, junto com a da agência: era
        a mesma função escrita duas vezes, e quem arrumasse uma deixava a
        outra para trás.
        """
        from core.documento_unico import grafias_do_documento
        return grafias_do_documento(cpf)

    def _meu_rascunho_por_cpf(self, request, cpf):
        """O RASCUNHO QUE **EU** DEIXEI PELA METADE COM ESTE CPF.

        O cadastro novo salva sozinho como rascunho, e quem fecha a aba no meio
        volta depois pelo "Novo passageiro", digita o mesmo CPF e começava do
        ZERO: a conferência de CPF ignora rascunhos de propósito (eles ficam de
        fora do índice único, porque meio cadastro não pode travar o cadastro de
        verdade). Resultado: dois registros da mesma pessoa, um deles para
        sempre na aba Rascunhos (Fred, 01/10/2026).

        É SÓ O MEU. O rascunho é privado de quem o criou — a listagem, abrir,
        editar e descartar já são (`get_queryset`), e aqui não pode ser
        diferente: oferecer a outra pessoa o cadastro pela metade de um colega
        mostraria a ela um nome, um documento e um telefone que ela não tem
        motivo para ver. Quem não é o dono segue cadastrando do zero."""
        return (Passenger.objects
                .filter(cpf__in=self._formas_do_cpf(cpf), is_deleted=False,
                        status='rascunho', created_by=request.user)
                .exclude(cpf='').first())

    @staticmethod
    def _passenger_brief(p):
        return {'id': p.id, 'name': (p.full_name or
                                     f'{p.first_name} {p.last_name}'.strip() or 'Passageiro')}

    @action(detail=False, methods=['get'], url_path='check-cpf')
    def check_cpf(self, request):
        """Este CPF já existe?

        O EXCLUÍDO TAMBÉM CONTA (24/09/2026). A exclusão aqui é REVERSÍVEL — a
        pessoa vai para a lixeira e pode voltar —, mas a conferência olhava só
        os vivos: excluir alguém e cadastrar o mesmo CPF de novo criava a
        SEGUNDA ficha da mesma pessoa, com o mesmo documento, e o sistema
        passava a ter dois cadastros que são um só (relato do Fred). Agora o
        excluído é encontrado e a tela oferece o que realmente se quer ali:
        reativar quem já existe.
        """
        cpf = request.query_params.get('cpf', '').strip()
        if not cpf:
            return Response({'error': 'CPF não informado.'}, status=400)
        base = self._passenger_by_cpf_qs(cpf)
        # Isolamento por agência (A-01): por padrão, usuário de agência não pode usar
        # o check-cpf como oráculo para descobrir passageiros de OUTRAS agências.
        # `?claim=1` (fluxo "Novo passageiro") abre exceção: revela que o passageiro
        # já existe no sistema para permitir ASSOCIÁ-LO à agência (claim-cpf abaixo).
        from users_api.permissions import agency_scope_ids
        scope = agency_scope_ids(request.user)
        # Na lixeira. Só entra em cena quando não há um VIVO com este CPF — a
        # ficha ativa é sempre a resposta certa quando ela existe.
        apagados = self._passenger_by_cpf_qs(cpf, apagados=True)
        # O meu rascunho é a ÚLTIMA resposta, nunca a primeira: ficha viva,
        # ficha na lixeira e ficha de outra agência são todas cadastro de
        # verdade, com histórico — o rascunho é só o que eu não terminei.
        rascunho = self._meu_rascunho_por_cpf(request, cpf)

        def resposta_do_rascunho():
            return Response({'exists': True, 'draft': True, 'in_scope': True,
                             **self._passenger_brief(rascunho)})

        if scope is None:
            p = base.first()
            if p:
                return Response({'exists': True, 'in_scope': True, **self._passenger_brief(p)})
            morto = apagados.first()
            if morto:
                return Response({'exists': True, 'deleted': True, 'in_scope': True,
                                 **self._passenger_brief(morto)})
            if rascunho:
                return resposta_do_rascunho()
            return Response({'exists': False})
        in_p = base.filter(agencies__in=scope).first()
        if in_p:
            return Response({'exists': True, 'in_scope': True, **self._passenger_brief(in_p)})
        # O excluído da PRÓPRIA agência também aparece; o de outra, não — o
        # mesmo isolamento do vivo (A-01), e nada de revelar quem foi apagado
        # lá dentro.
        morto_meu = apagados.filter(agencies__in=scope).first()
        if morto_meu:
            return Response({'exists': True, 'deleted': True, 'in_scope': True,
                             **self._passenger_brief(morto_meu)})
        if request.query_params.get('claim'):
            out_p = base.first()
            if out_p:
                return Response({'exists': True, 'in_scope': False, 'can_claim': True,
                                 **self._passenger_brief(out_p)})
        if rascunho:
            return resposta_do_rascunho()
        return Response({'exists': False})

    @action(detail=False, methods=['post'], url_path='claim-cpf')
    def claim_cpf(self, request):
        """Associa um passageiro JÁ EXISTENTE (por CPF) à(s) agência(s) do usuário —
        para quando a agência vai vender para alguém que já está no banco (cadastrado
        por outra agência/operadora). Depois disso o passageiro entra no escopo da
        agência e o cadastro completo fica acessível. Interno/superusuário não precisa
        associar (já vê tudo)."""
        cpf = request.data.get('cpf', '').strip()
        if not cpf:
            return Response({'error': 'CPF não informado.'}, status=400)
        passenger = self._passenger_by_cpf_qs(cpf).first()
        if not passenger:
            return Response({'error': 'Passageiro não encontrado.'}, status=404)
        from users_api.permissions import agency_scope_ids
        scope = agency_scope_ids(request.user)
        if scope:
            from agencies.models import Agency
            passenger.agencies.add(*Agency.objects.filter(id__in=scope))
        return Response(self._passenger_brief(passenger))

    @action(detail=False, methods=['get'], url_path='check-email')
    def check_email(self, request):
        email = request.query_params.get('email', '').strip()
        if not email:
            return Response({'error': 'E-mail não informado.'}, status=400)
        qs = Passenger.objects.filter(email__iexact=email, is_deleted=False)
        exclude_id = request.query_params.get('exclude')
        if exclude_id:
            qs = qs.exclude(pk=exclude_id)
        passenger = qs.first()
        if not passenger:
            return Response({'exists': False})
        # O e-mail é único globalmente, então precisamos avisar mesmo quando o
        # passageiro é de outra agência. Mas o NOME só é revelado se estiver no
        # escopo do usuário — evita usar o endpoint para enumerar PII cross-tenant
        # (mesma proteção do check-cpf).
        from users_api.permissions import agency_scope_ids
        scope = agency_scope_ids(request.user)
        in_scope = scope is None or passenger.agencies.filter(id__in=scope).exists()
        data = {'exists': True, 'id': passenger.id if in_scope else None}
        if in_scope:
            data['name'] = (passenger.full_name or
                            f'{passenger.first_name} {passenger.last_name}'.strip() or
                            'Passageiro')
        return Response(data)

    @action(detail=False, methods=['get'])
    def active(self, request):
        qs = self.get_queryset().filter(status='active')
        return Response(PassengerListSerializer(qs, many=True, context={'request': request}).data)

    @action(detail=True, methods=['delete'], url_path='discard')
    def discard(self, request, pk=None):
        """Descarta um RASCUNHO de passageiro — apaga de vez (nunca foi real)."""
        obj = self.get_object()
        if obj.status != 'rascunho':
            return Response({'error': 'Apenas rascunhos podem ser descartados.'}, status=400)
        obj.delete()
        return Response(status=204)

    @action(detail=True, methods=['get'], url_path='agencies')
    def agencies(self, request, pk=None):
        """Retorna as agências vinculadas a este passageiro."""
        passenger = self.get_object()
        data = [{
            'id':           a.id,
            'name':         a.company_name or a.name or f'Agência #{a.pk}',
            'company_name': a.company_name,
            'cnpj':         a.cnpj,
            'cpf':          a.cpf,
            'person_type':  a.person_type,
        } for a in passenger.agencies.all()]
        return Response(data)

    @action(detail=True, methods=['post'], url_path='documents/staging',
            parser_classes=[MultiPartParser, FormParser])
    def documents_staging(self, request, pk=None):
        """A FOTO COMEÇA A SUBIR ASSIM QUE É ESCOLHIDA, enquanto se preenche.

        É a mesma área de espera do link público (`doc_request_foto`), pela
        porta de dentro: quem está na agência também fotografa o documento com
        o celular e também ficava olhando um botão travado no fim, com a foto
        inteira para subir de uma vez.

        Aqui a foto sobe sozinha durante o preenchimento e fica presa ao
        PASSAGEIRO + CARIMBO daquele envio, sem virar documento de ninguém — o
        documento só nasce quando o formulário chega. Mandar de novo o mesmo
        lado substitui: endireitar a foto não deixa a torta para trás.

        O arquivo passa pela MESMA validação do envio final (a assinatura do
        conteúdo manda, não a extensão) e imagem volta re-encodada em WebP, sem
        EXIF e sem GPS — que numa foto de documento é a casa da pessoa.
        """
        if not has_any_perm(request.user, 'passengers_upload_docs'):
            return Response({'error': 'Sem permissão.'}, status=403)
        passenger = self.get_object()
        _limpar_fotos_velhas()

        # A ESPERA TEM IDENTIDADE PRÓPRIA, separada do carimbo de repetição do
        # envio final. Os dois parecem a mesma coisa e não são: o carimbo é
        # trocado sempre que o arquivo muda (senão uma resposta perdida faria o
        # servidor devolver o documento ANTIGO e ignorar a foto nova), enquanto
        # a espera tem de sobreviver a essa troca — trocar a frente não pode
        # obrigar a subir o verso de novo.
        carimbo = (request.data.get('staging_uid') or request.data.get('upload_uid') or '').strip()[:64]
        lado = (request.data.get('lado') or 'frente').strip()
        tipo = (request.data.get('doc_type') or '').strip()[:30]
        if not carimbo or lado not in ('frente', 'verso'):
            return Response({'error': 'Envio sem identificação.'}, status=400)
        enviado = request.FILES.get('file')
        if not enviado:
            return Response({'error': 'Nenhum arquivo.'}, status=400)

        try:
            arquivo = validate_document_file(enviado)
        except DjangoValidationError as e:
            return Response({'error': e.messages[0] if e.messages else 'Arquivo rejeitado.'}, status=400)

        anterior = DocumentUploadStaging.objects.filter(
            passenger=passenger, carimbo=carimbo, doc_type=tipo, lado=lado).first()
        if anterior:
            anterior.apagar_com_arquivo()
        espera = DocumentUploadStaging.objects.create(
            passenger=passenger, carimbo=carimbo, doc_type=tipo, lado=lado, file=arquivo,
            file_size=getattr(arquivo, 'size', 0) or 0,
            mime_type=getattr(arquivo, 'content_type', '') or '')
        return Response({'ok': True, 'lado': lado, 'bytes': espera.file_size}, status=201)

    @action(detail=True, methods=['post'], url_path='documents/staging/descartar')
    def documents_staging_descartar(self, request, pk=None):
        """Desistiu no meio — a foto que estava esperando some AGORA.

        Sem isto ela só morreria na varredura por idade, e um documento que a
        pessoa decidiu não mandar ficaria horas guardado no servidor."""
        if not has_any_perm(request.user, 'passengers_upload_docs'):
            return Response({'error': 'Sem permissão.'}, status=403)
        passenger = self.get_object()
        carimbo = (request.data.get('staging_uid') or request.data.get('upload_uid') or '').strip()[:64]
        if not carimbo:
            return Response({'ok': True, 'apagadas': 0})
        apagadas = 0
        for espera in list(DocumentUploadStaging.objects.filter(passenger=passenger, carimbo=carimbo)):
            espera.apagar_com_arquivo()
            apagadas += 1
        return Response({'ok': True, 'apagadas': apagadas})

    @action(detail=True, methods=['get', 'post'], url_path='documents',
            parser_classes=[MultiPartParser, FormParser])
    def documents(self, request, pk=None):
        if request.method == 'GET':
            if not has_any_perm(request.user, 'passengers_view_full'):
                return Response({'error': 'Sem permissão.'}, status=403)
        elif not has_any_perm(request.user, 'passengers_upload_docs'):
            return Response({'error': 'Sem permissão.'}, status=403)

        passenger = self.get_object()
        if request.method == 'GET':
            docs = passenger.documents.all()
            return Response(PassengerDocumentSerializer(docs, many=True, context={'request': request}).data)

        # MANDOU DE NOVO O MESMO ENVIO? Devolve o que já foi guardado.
        #
        # Upload é a requisição que mais falha depois de dar certo: os bytes
        # sobem, o servidor grava, e a resposta se perde no caminho (rede caiu,
        # proxy desistiu de esperar, aba fechada). Quem está do outro lado vê
        # "não foi enviado" e manda de novo — criando a segunda cópia do mesmo
        # RG. Com o carimbo da tentativa, repetir é seguro: o segundo POST
        # encontra o primeiro e devolve ELE, sem gravar nada nem gastar o
        # processamento da imagem outra vez.
        carimbo = (request.data.get('upload_uid') or '').strip()[:64]
        if carimbo:
            ja = PassengerDocument.objects.filter(upload_uid=carimbo).first()
            if ja is not None:
                if ja.passenger_id != passenger.id:
                    return Response({'error': 'Carimbo de envio já usado em outro passageiro.'}, status=409)
                # 200 (e não 201): não foi criado agora — já existia.
                return Response(PassengerDocumentSerializer(ja, context={'request': request}).data,
                                status=status.HTTP_200_OK)

        # A FOTO PODE JÁ TER SUBIDO (`documents/staging`): o caminho normal é ela
        # estar esperando aqui, presa a este carimbo. O envio com o arquivo
        # junto continua valendo — é o que mantém esta porta funcionando mesmo
        # quando a área de espera falha no meio, e é o que os envios antigos
        # fazem.
        esperando = {}
        espera_uid = (request.data.get('staging_uid') or carimbo or '').strip()[:64]
        if espera_uid and not request.FILES.get('file'):
            esperando = {e.lado: e for e in DocumentUploadStaging.objects.filter(
                passenger=passenger, carimbo=espera_uid)}

        def _da_espera(espera, padrao):
            """O arquivo guardado vira um enviado — aberto de propósito.

            `FieldFile` não está aberto até alguém pedir, e ler sem abrir
            devolve vazio: o documento nascia com 0 byte e sem a marca da
            emenda, que é o que revelou isto no teste."""
            espera.file.open('rb')
            try:
                return SimpleUploadedFile(
                    os.path.basename(espera.file.name) or padrao, espera.file.read(),
                    espera.mime_type or 'application/octet-stream')
            finally:
                espera.file.close()

        dados = request.data
        if esperando.get('frente'):
            # O ARQUIVO PRECISA APARECER NOS DOIS LUGARES, e não é capricho: o
            # campo `file` do serializer lê de `data`, mas quem empilha as duas
            # faces, converte para WebP e mede o tamanho lê de `request.FILES`
            # (é o mesmo caminho do envio com os arquivos junto). Faltando de
            # um lado, o documento nascia com zero byte e sem a marca da
            # emenda — foi assim que o teste pegou.
            #
            # E `data` tem de ser uma CÓPIA: mexer em `request.FILES` depois de
            # `request.data` já ter sido lido não muda mais nada.
            dados = request.data.copy()
            frente = _da_espera(esperando['frente'], 'documento')
            dados['file'] = frente
            request.FILES['file'] = frente
            if esperando.get('verso'):
                request.FILES['file_back'] = _da_espera(esperando['verso'], 'verso')

        serializer = PassengerDocumentSerializer(data=dados, context={'request': request})
        if serializer.is_valid():
            try:
                serializer.save(passenger=passenger, upload_uid=carimbo or None)
                # Virou documento: a espera não tem mais razão de existir, e o
                # arquivo dela é uma cópia a mais ocupando espaço.
                for espera in esperando.values():
                    espera.apagar_com_arquivo()
            except IntegrityError:
                # Duas tentativas do mesmo envio chegaram juntas (a repetição
                # partiu antes de a primeira terminar). Quem perdeu a corrida
                # devolve o que a outra gravou — o resultado é o mesmo.
                ja = PassengerDocument.objects.filter(upload_uid=carimbo).first() if carimbo else None
                if ja is None:
                    raise
                return Response(PassengerDocumentSerializer(ja, context={'request': request}).data,
                                status=status.HTTP_200_OK)
            return Response(serializer.data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class PassengerDocumentViewSet(viewsets.GenericViewSet):
    queryset = PassengerDocument.objects.all()
    serializer_class = PassengerDocumentSerializer
    permission_classes = [IsAuthenticated]

    def get_permissions(self):
        if self.action in ('preview', 'download'):
            return [RequirePermission('passengers_download_docs')()]
        if self.action in ('partial_update', 'destroy', 'conferir', 'girar'):
            return [RequirePermission('passengers_edit')()]
        if self.action == 'retrieve':
            # Ver UM documento é ver a ficha dele — a mesma porta da lista de
            # documentos do passageiro (`PassengerViewSet.documents`).
            return [RequirePermission('passengers_view_full')()]
        return super().get_permissions()

    def retrieve(self, request, pk=None):
        """A ficha de UM documento.

        A listagem de passageiros abre a conferência direto da linha, e ali não
        existe a lista de documentos do passageiro — só o id. Sem esta porta, o
        pop-up ficava girando: o viewset respondia 405 e a tela não tinha o que
        mostrar."""
        try:
            doc = self.get_queryset().get(pk=pk)
        except PassengerDocument.DoesNotExist:
            raise Http404
        return Response(PassengerDocumentSerializer(doc, context={'request': request}).data)

    def get_queryset(self):
        """Isolamento por agência (A-01): usuário de agência só acessa documentos de
        passageiros ligados à(s) própria(s) agência(s). Sem isso, o download por pk
        vazaria PII (passaporte/RG) de passageiros de outras agências (IDOR)."""
        from users_api.permissions import agency_scope_ids
        qs = PassengerDocument.objects.all()
        scope = agency_scope_ids(self.request.user)
        if scope is not None:
            qs = qs.filter(passenger__agencies__in=scope).distinct()
        return qs

    def partial_update(self, request, pk=None):
        """Atualiza metadados do documento (sem substituir o arquivo)."""
        try:
            doc = self.get_queryset().get(pk=pk)
        except PassengerDocument.DoesNotExist:
            raise Http404
        # Remove o campo file do request para não sobrescrever
        data = {k: v for k, v in request.data.items() if k != 'file'}
        serializer = PassengerDocumentSerializer(doc, data=data, partial=True, context={'request': request})
        if serializer.is_valid():
            serializer.save()
            return Response(serializer.data)
        return Response(serializer.errors, status=400)

    @action(detail=True, methods=['post'])
    def conferir(self, request, pk=None):
        """A agência olhou a foto e os dados e diz se valem.

        O que o cliente manda entra 'pending' — foto ilegível e número digitado
        errado são o caso comum, e descobrir isso no balcão do aeroporto é
        tarde. `aprovar=false` recusa, com motivo, e o documento fica à vista
        para alguém pedir de novo."""
        from django.utils import timezone
        try:
            doc = self.get_queryset().get(pk=pk)
        except PassengerDocument.DoesNotExist:
            raise Http404
        if doc.review_status not in ('pending', 'rejected', 'approved'):
            return Response({'error': 'Este documento não passa por conferência.'}, status=400)
        aprovar = request.data.get('aprovar', True)
        aprovar = aprovar if isinstance(aprovar, bool) else str(aprovar).lower() not in ('false', '0')
        antes = doc.review_status
        doc.review_status = 'approved' if aprovar else 'rejected'
        doc.review_note = '' if aprovar else (request.data.get('motivo') or '')[:300]
        doc.reviewed_by = request.user
        doc.reviewed_at = timezone.now()
        doc.save(update_fields=['review_status', 'review_note', 'reviewed_by', 'reviewed_at'])
        # O MOTIVO entra no log: é a única memória de por que o documento foi
        # recusado depois que alguém pedir outro e a linha for substituída.
        mudancas = {'Conferência': {'antes': antes or '—', 'depois': doc.review_status}}
        if doc.review_note:
            mudancas['Motivo da recusa'] = {'antes': '—', 'depois': doc.review_note}
        log_event('update', model_name='PassengerDocument', model_label='Documento',
                  object_id=doc.id, object_repr=str(doc),
                  changes=mudancas, user=request.user)
        return Response(PassengerDocumentSerializer(doc, context={'request': request}).data)

    @action(detail=True, methods=['post'])
    def girar(self, request, pk=None):
        """Endireita o documento: gira 90/180/270 e espelha.

        Documento fotografado com celular chega deitado, de cabeça para baixo ou
        espelhado (a câmera frontal inverte). Antes o único conserto era pedir a
        foto de novo a um cliente que já tinha mandado a dele.

        A correção é gravada NO ARQUIVO — quem abrir o documento depois vê a
        versão certa, sem depender de um ângulo guardado à parte. O arquivo
        antigo é apagado: guardar as duas versões seria guardar PII em dobro,
        e a versão torta não serve para nada.
        """
        from core.rotacao import girar_arquivo, girar_pedaco, achar_divisao, RotacaoInvalida
        try:
            doc = self.get_queryset().get(pk=pk)
        except PassengerDocument.DoesNotExist:
            raise Http404
        graus = request.data.get('graus', 0)
        espelho = (request.data.get('espelho') or '').strip()
        # Documento de dois lados: a frente pode ter saído deitada e o verso
        # não. Sem escolher o lado, girar consertaria um e quebraria o outro.
        lado = (request.data.get('lado') or '').strip()
        try:
            graus = int(graus or 0)
        except (TypeError, ValueError):
            return Response({'error': 'Giro inválido.'}, status=400)
        if not graus and not espelho:
            return Response({'error': 'Nada a fazer: informe o giro ou o espelho.'}, status=400)
        try:
            caminho = doc.file.path
        except ValueError:
            raise Http404
        if not os.path.isfile(caminho):
            raise Http404
        with open(caminho, 'rb') as fh:
            bruto = fh.read()
        nova_divisao = doc.divisao_y
        try:
            if lado:
                # A marca da emenda só existe nos documentos guardados depois
                # dela; nos antigos, a faixa branca deixada ao empilhar é
                # procurada na imagem.
                divisao = doc.divisao_y or achar_divisao(bruto)
                novo, nova_divisao = girar_pedaco(bruto, divisao=divisao, lado=lado,
                                                  graus=graus, espelho=espelho)
            else:
                novo = girar_arquivo(bruto, graus=graus, espelho=espelho)
        except RotacaoInvalida as e:
            return Response({'error': str(e)}, status=400)

        # O RECORTE ACOMPANHA O GIRO. O retângulo aponta para pedaços da imagem
        # em frações dela; girando os pixels sem girar o retângulo, o corte
        # passaria a pegar outro lugar da foto — e ninguém ligaria uma coisa à
        # outra. Girando UM LADO só, a geometria deixa de ser a da imagem
        # inteira (a metade gira dentro dela), e não há retângulo equivalente:
        # aí o enquadramento é desfeito, com isso dito no log.
        from core.recorte import girar_recorte, normalizar as normalizar_recorte, por_lado
        recorte_antes = doc.recorte or {}
        if lado:
            # O LADO GIRADO PERDE O ENQUADRAMENTO — o outro fica. A metade gira
            # dentro da imagem e é reescalada para a largura da outra: não há
            # retângulo equivalente para ela. O outro lado não foi tocado, e
            # desfazer o corte dele seria apagar trabalho de quem enquadrou.
            lados = por_lado(normalizar_recorte(recorte_antes))
            doc.recorte = ({k: v for k, v in lados.items() if k != lado} if lados else {})
        else:
            doc.recorte = girar_recorte(recorte_antes, graus=graus, espelho=espelho)

        from django.core.files.base import ContentFile
        nome_antigo = doc.file.name
        # Nome NOVO: o arquivo é servido por uma URL fixa (…/preview/), então
        # sobrescrever no mesmo caminho deixaria caches (navegador, proxy, o
        # cache de blobs do front) servindo a versão torta por tempo indefinido.
        base = os.path.basename(nome_antigo)
        doc.file.save(base, ContentFile(novo), save=False)
        doc.file_size = len(novo)
        doc.divisao_y = nova_divisao
        doc.save(update_fields=['file', 'file_size', 'divisao_y', 'recorte'])
        # O arquivo torto sai de cena (o `file` do modelo é ignorado no diff do
        # log, então o evento é registrado à mão, com o que foi feito).
        try:
            antigo_caminho = os.path.join(os.path.dirname(caminho), os.path.basename(nome_antigo))
            if os.path.isfile(antigo_caminho) and doc.file.name != nome_antigo:
                os.remove(antigo_caminho)
        except OSError:
            pass
        feito = ', '.join(filter(None, [
            f'girado {graus}°' if graus else '',
            f'espelhado na {espelho}' if espelho else '',
            f'({lado})' if lado else '',
            'o recorte foi desfeito' if (recorte_antes and not doc.recorte) else '',
        ]))
        log_event('update', model_name='PassengerDocument', model_label='Documento',
                  object_id=doc.id, object_repr=str(doc),
                  changes={'Imagem': {'antes': 'como estava', 'depois': feito}},
                  user=request.user)
        return Response(PassengerDocumentSerializer(doc, context={'request': request}).data)

    def destroy(self, request, pk=None):
        try:
            doc = self.get_queryset().get(pk=pk)
        except PassengerDocument.DoesNotExist:
            raise Http404
        # Remove o arquivo físico do disco
        if doc.file and os.path.isfile(doc.file.path):
            os.remove(doc.file.path)
        doc.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=True, methods=['get'])
    def preview(self, request, pk=None):
        """Serve o arquivo inline para exibição no navegador (thumbnail/preview)."""
        try:
            doc = self.get_queryset().get(pk=pk)
        except PassengerDocument.DoesNotExist:
            raise Http404
        try:
            file_path = doc.file.path
        except ValueError:
            raise Http404
        if not os.path.isfile(file_path):
            raise Http404
        # Content-Type derivado dos bytes reais (A-10), nunca do mime_type do
        # cliente. Tipo desconhecido → força download (não renderiza inline).
        ctype = _sniff_safe_content_type(file_path)

        # MINIATURA NÃO É "ABRIR O DOCUMENTO", e por isso não entra no
        # histórico. O registro ficava AQUI, antes de tudo — e uma grade com
        # trinta documentos escrevia trinta linhas dizendo "documento aberto",
        # sem ninguém ter aberto nada. Eram 3.459 linhas assim só no banco de
        # desenvolvimento: ruído que esconde a visita de verdade, e uma escrita
        # no banco no caminho de CADA imagem da tela (Fred, 28/09/2026: "está
        # muito devagar para buscar as imagens, os documentos, tudo").
        #
        # O registro passou a acontecer depois, no caminho de quem pede o
        # arquivo INTEIRO — que é o que "abrir o documento" quer dizer.
        e_miniatura = bool(request.GET.get('w')) and bool(ctype) and ctype.startswith('image/')
        if not e_miniatura:
            from audit.tracking import log_event
            log_event('download', model_name='PassengerDocument', model_label='Documento',
                      object_id=doc.id, object_repr=str(doc),
                      changes={'Visualização': {'antes': '—', 'depois': 'documento aberto/preview'}})

        # O RECORTE ENTRA AQUI, e não no arquivo (Fred, 24/09/2026: "cortar não
        # pode ser destrutivo"). O documento guarda um retângulo; quem expõe
        # serve a imagem já cortada, gerada UMA vez e guardada no mesmo storage
        # privado (`core/recorte.py`). Desfazer o corte é apagar o retângulo —
        # a foto inteira nunca saiu do disco.
        #
        # A partir daqui, `file_path`/`servir` é o arquivo CORTADO quando há
        # corte, e o original quando não há; a miniatura sai dele também, senão
        # a grade mostraria um enquadramento e o pop-up, outro.
        #
        # `?inteira=1` PULA O CORTE, e é o que o editor de recorte pede: a
        # moldura é desenhada sobre a foto COMPLETA. Sem esta porta, reabrir o
        # corte mostraria a imagem já cortada, e cada ajuste comeria um pedaço
        # novo — o contrário de não-destrutivo.
        servir, nome_no_storage = file_path, doc.file.name
        inteira = request.GET.get('inteira') in ('1', 'true', 'sim')
        if doc.recorte and not inteira and ctype and ctype.startswith('image/'):
            from django.core.files.storage import default_storage
            from core import recorte as recortes
            cortado = recortes.recorte_em_storage(default_storage, doc.file.name, doc.recorte,
                                                   divisao=doc.divisao_y)
            if cortado:
                nome_no_storage = cortado
                try:
                    servir = default_storage.path(cortado)
                except (NotImplementedError, ValueError):   # storage remoto
                    servir = None

        # MINIATURA (`?w=320`): a grade de documentos mostra o RG num quadrado de
        # poucos centímetros, e o arquivo guardado tem até 4000 px de lado —
        # baixá-lo inteiro para isso é o que fazia a tela demorar. A versão
        # pequena é gerada na primeira vez e fica no MESMO storage privado,
        # saindo por ESTA view, com a mesma permissão: a miniatura de um
        # documento é tão sensível quanto ele.
        #
        # Só imagem. PDF continua inteiro — quem desenha a primeira página dele
        # é o pdf.js, no navegador.
        largura = request.GET.get('w')
        if e_miniatura:
            from django.core.files.storage import default_storage
            from core import thumbs
            menor = thumbs.miniatura_em_storage(default_storage, nome_no_storage,
                                                thumbs.largura_valida(largura))
            if menor:
                resp = FileResponse(default_storage.open(menor, 'rb'), content_type='image/webp')
                resp['Content-Disposition'] = 'inline'
                resp['X-Content-Type-Options'] = 'nosniff'
                # `private`: pode ficar no navegador de quem tem acesso, nunca
                # num cache compartilhado no caminho.
                resp['Cache-Control'] = 'private, max-age=3600'
                return resp

        if ctype is None:
            response = FileResponse(open(file_path, 'rb'), as_attachment=True,
                                    filename=os.path.basename(file_path))
            response['Content-Type'] = 'application/octet-stream'
        else:
            from django.core.files.storage import default_storage
            corpo = open(servir, 'rb') if servir else default_storage.open(nome_no_storage, 'rb')
            response = FileResponse(corpo)
            response['Content-Type'] = ctype
            response['Content-Disposition'] = 'inline'
            # O ARQUIVO CHEIO TAMBÉM PODE FICAR NO NAVEGADOR. Só a miniatura
            # tinha prazo; a foto grande voltava do servidor a cada vez que
            # alguém abria o mesmo documento, e ela tem até 4000 px de lado.
            # `private`: no navegador de quem tem acesso, nunca num cache
            # compartilhado no caminho. O endereço carrega a marca do recorte
            # (`?r=`), então cortar a foto muda o endereço e o prazo não segura
            # o enquadramento velho.
            response['Cache-Control'] = 'private, max-age=3600'
        response['X-Content-Type-Options'] = 'nosniff'
        return response

    @action(detail=True, methods=['get'])
    def download(self, request, pk=None):
        try:
            doc = self.get_queryset().get(pk=pk)
        except PassengerDocument.DoesNotExist:
            raise Http404
        try:
            file_path = doc.file.path
        except ValueError:
            raise Http404
        if not os.path.isfile(file_path):
            raise Http404

        # O NOME DESCRITIVO É MONTADO NOS DADOS, numa regra só para todo o
        # sistema (`core/nomesDeDownload.py`): tipo do documento, nome do
        # passageiro e validade. Antes era um `slug()` local que tirava os
        # acentos e trocava espaço por sublinhado — "maria_souza_passaporte" —,
        # e o nome que o cliente tinha dado ao arquivo ainda vivia numa coluna
        # do banco só para este momento.
        from core.nomesDeDownload import nome_de_documento_de_passageiro
        filename = nome_de_documento_de_passageiro(doc)

        # O QUE SE BAIXA É O QUE SE VÊ. O recorte é uma decisão de quem cuida do
        # documento (tirar a mesa, a mão, metade do teclado), e o arquivo baixado
        # costuma ir direto para a companhia aérea ou para o hotel. Entregar aqui
        # a foto com a bagunça em volta faria o corte parecer que não pegou — e
        # nada se perde: o original continua no disco, a um "desfazer corte" de
        # distância.
        from django.core.files.storage import default_storage

        from core.recorte import abrir_como_visto
        corpo = abrir_como_visto(default_storage, doc.file.name, doc.recorte, divisao=doc.divisao_y)
        response = FileResponse(
            corpo,
            as_attachment=True,
            filename=filename,
        )
        # Content-Type seguro derivado dos bytes (A-10), nunca do cliente. Como é
        # sempre anexo (as_attachment), octet-stream para o desconhecido é seguro.
        response['Content-Type'] = _sniff_safe_content_type(file_path) or 'application/octet-stream'
        response['X-Content-Type-Options'] = 'nosniff'

        from audit.models import AuditLog
        from audit.middleware import get_current_user, get_current_ip
        from audit.tracking import user_display
        from audit.files import meta_from_fieldfile
        user = get_current_user()
        _m = meta_from_fieldfile(doc.file, original_name=filename,
                                 mime=getattr(doc, 'mime_type', None) or '', size=getattr(doc, 'file_size', None) or None)
        AuditLog.objects.create(
            user=user,
            user_display=user_display(user),
            action='download',
            model_name='PassengerDocument',
            model_label='Documento',
            object_id=str(doc.pk),
            object_repr=str(doc)[:500],
            changes=({'_file': _m} if _m else {}),
            ip_address=get_current_ip(),
        )
        return response


# ═══════════════════════════════════════════════════════════════════════════
#  PEDIR O DOCUMENTO AO CLIENTE
#
#  A agência precisa do passaporte e não o tem. Em vez de pedir por WhatsApp e
#  receber uma foto tremida por e-mail, ela gera um endereço (ou um QR, para o
#  cliente ler com o próprio celular) que abre UMA página: a foto enquadrada, os
#  campos do documento, e pronto.
#
#  É a segunda porta do sistema aberta a quem não tem conta — e a primeira que
#  ESCREVE. Vale a doutrina inteira do link público do Drive (ver o guia), mais
#  o que só a escrita exige: segundo fator, uso único, prazo curto, o pedido que
#  se queima ao ser adivinhado e a validação dos campos NO SERVIDOR, porque quem
#  preenche está fora da operadora.
# ═══════════════════════════════════════════════════════════════════════════

class DocumentRequestViewSet(viewsets.GenericViewSet):
    """O lado da AGÊNCIA: pedir, acompanhar e fechar."""
    serializer_class = DocumentRequestSerializer
    permission_classes = [IsAuthenticated]

    def get_permissions(self):
        # Pedir um documento é a mesma autoridade de anexá-lo.
        if self.action in ('create', 'revoke'):
            return [RequirePermission('passengers_upload_docs')()]
        return [RequirePermission('passengers_view_full')()]

    def get_queryset(self):
        """Mesmo isolamento por agência dos documentos: um pedido revela nome e
        data de nascimento de quem não é da sua agência."""
        from users_api.permissions import agency_scope_ids
        qs = DocumentRequest.objects.select_related('passenger', 'created_by')
        scope = agency_scope_ids(self.request.user)
        if scope is not None:
            qs = qs.filter(passenger__agencies__in=scope).distinct()
        return qs

    def list(self, request):
        qs = self.get_queryset()
        passenger = request.query_params.get('passenger')
        if passenger:
            qs = qs.filter(passenger_id=passenger)
        return Response(DocumentRequestSerializer(qs[:50], many=True).data)

    def create(self, request):
        from django.utils import timezone
        from datetime import timedelta
        import secrets
        passenger_id = request.data.get('passenger')
        # Um pedido pode levar VÁRIOS documentos (RG + passaporte num link só).
        # Aceita a lista ou um tipo solto, para quem chama com um só.
        tipos = request.data.get('doc_types') or ([request.data.get('doc_type')] if request.data.get('doc_type') else [])
        tipos = [str(t).strip() for t in tipos if str(t or '').strip()]
        # `dict.fromkeys` tira repetido SEM embaralhar: a ordem é a que a agência
        # escolheu, e é nela que o cliente vai preenchendo.
        tipos = list(dict.fromkeys(tipos))
        if not passenger_id or not tipos:
            return Response({'error': 'Informe o passageiro e ao menos um tipo de documento.'}, status=400)
        from users_api.permissions import agency_scope_ids
        qs = Passenger.objects.all()
        scope = agency_scope_ids(request.user)
        if scope is not None:
            qs = qs.filter(agencies__in=scope).distinct()
        try:
            passenger = qs.get(pk=passenger_id)
        except Passenger.DoesNotExist:
            raise Http404
        pedido = DocumentRequest.objects.create(
            passenger=passenger, doc_types=tipos,
            # Imprevisível e sem relação nenhuma com o passageiro ou com a hora.
            token=secrets.token_urlsafe(32),
            # Sem data de nascimento no cadastro não há segundo fator possível —
            # a tela avisa, e o link vale só pelo token.
            requires_birth_date=bool(passenger.birth_date),
            created_by=request.user,
            expires_at=timezone.now() + timedelta(hours=48),
        )
        rotulos = ', '.join(rotulo_do_tipo(t) for t in tipos)
        log_event('create', model_name='DocumentRequest', model_label='Pedido de documento',
                  object_id=pedido.id, object_repr=f'{rotulos} — {passenger}',
                  changes={'Pedido criado': {'antes': '—', 'depois': f'link enviado ao cliente (48h) · {rotulos}'}},
                  user=request.user)
        return Response(DocumentRequestSerializer(pedido).data, status=201)

    @action(detail=True, methods=['post'])
    def revoke(self, request, pk=None):
        """Fechar o endereço antes da hora. Não apaga a linha: fica o histórico
        de que ele existiu, quem pediu e quantas vezes foi aberto."""
        from django.utils import timezone
        try:
            pedido = self.get_queryset().get(pk=pk)
        except DocumentRequest.DoesNotExist:
            raise Http404
        if pedido.revoked_at is None:
            pedido.revoked_at = timezone.now()
            pedido.save(update_fields=['revoked_at'])
            log_event('update', model_name='DocumentRequest', model_label='Pedido de documento',
                      object_id=pedido.id, object_repr=str(pedido),
                      changes={'Pedido fechado': {'antes': 'aberto', 'depois': 'fechado pela agência'}},
                      user=request.user)
        return Response(DocumentRequestSerializer(pedido).data)


def _pedido_aberto(token):
    """O pedido, se ele ainda aceita envio. TUDO o que nega, nega com 404:
    expirado, usado, fechado, queimado ou inexistente respondem igual — um 403
    confirmaria que aquele endereço existiu."""
    pedido = DocumentRequest.objects.select_related('passenger').filter(token=token).first()
    if pedido is None or not pedido.aberto:
        raise Http404
    return pedido


def _confere_nascimento(pedido, valor):
    """O segundo fator. Erra cinco vezes e o pedido QUEIMA — o limite duro é por
    pedido, não por IP (um escritório inteiro sai pelo mesmo IP, e quem ataca
    troca de IP). Mesma regra do desafio de 2FA.

    A conferência acontece com a LINHA TRAVADA (`select_for_update`), e não sobre
    o objeto que já estava em memória. Sem isso o limite não era limite: cem
    tentativas disparadas ao mesmo tempo liam todas `failed_checks = 0`, passavam
    todas pela porta e davam cem palpites — a data de nascimento tem umas poucas
    dezenas de milhares de valores plausíveis, e um punhado de rajadas assim
    chega lá. Travada, cada palpite espera o anterior e o sexto não acontece.

    A comparação é feita por `compare_digest`: o tempo de resposta não conta
    quantos dígitos da data estavam certos.
    """
    if not pedido.requires_birth_date:
        return True
    esperado = pedido.passenger.birth_date
    with transaction.atomic():
        travado = (DocumentRequest.objects.select_for_update()
                   .select_related('passenger').filter(pk=pedido.pk).first())
        # Queimou (ou fechou) enquanto esta tentativa esperava a vez: 404, como
        # tudo o que nega nesta porta.
        if travado is None or not travado.aberto:
            raise Http404
        ok = bool(valor and esperado
                  and secrets.compare_digest(str(valor).strip(), esperado.isoformat()))
        if not ok:
            travado.failed_checks += 1
            travado.save(update_fields=['failed_checks'])
        return ok


def _sem_cache(resposta):
    """Nada que sai pela porta pública fica guardado.

    As respostas carregam o primeiro nome do passageiro e o que ele ainda deve
    mandar. Um proxy no meio do caminho, o cache do navegador ou o botão
    "voltar" guardariam isso — inclusive num computador emprestado, que é
    exatamente onde o cliente costuma abrir o link. Mesma regra do link público
    do Drive."""
    resposta['Cache-Control'] = 'private, no-store, max-age=0'
    resposta['Pragma'] = 'no-cache'
    return resposta


def _campos_do_tipo(tipo):
    """Os campos que aquele tipo de documento pede — a MESMA configuração que a
    tela da agência lê. `subtype` vai junto: é ele que decide se "país emissor"
    é país, país+estado ou país+estado+cidade."""
    from config_api.models import CustomDocField
    return [{'key': f.key, 'label': f.label, 'type': f.field_type,
             'subtype': f.subtype or 'country_state_city',
             'options': [o.value for o in f.options.all()], 'required': f.required,
             # Como o campo se comporta ao ser digitado (core/formatoDoCampo.py).
             'charset': f.charset, 'allow_spaces': f.allow_spaces, 'text_case': f.text_case,
             'max_length': f.max_length, 'pattern': f.pattern or []}
            for f in CustomDocField.objects.filter(doc_type__key=tipo)
                                           .prefetch_related('options').order_by('order', 'id')]


@api_view(['GET'])
@authentication_classes([])
@permission_classes([AllowAny])
@throttle_classes([DocRequestRateThrottle])
def doc_request_info(request, token):
    """O que a página do cliente precisa saber ANTES de ele se identificar.

    Nada sobre o sistema e nada sobre a viagem: só QUE documento está sendo
    pedido, DE QUEM, e se há segundo fator.

    O nome não saía daqui — a ideia era que quem abriu ainda não provou ser ele.
    Na prática isso deixava a pessoa no escuro justamente onde ela precisa se
    reconhecer: a agência manda um link para cada integrante da família, todos
    iguais, e quem recebe quatro deles não tem como saber qual é o seu (nem de
    quem é a data de nascimento que a tela está pedindo). O nome passa a
    aparecer, e o que ele revela a quem tem o endereço é justamente o que essa
    pessoa já teria de saber para passar do segundo fator. O que continua
    protegido é o resto: documentos, campos e a viagem só depois da data."""
    pedido = _pedido_aberto(token)
    DocumentRequest.objects.filter(pk=pedido.pk).update(opens=F('opens') + 1)
    faltando = pedido.faltando()
    passageiro = pedido.passenger
    return _sem_cache(Response({
        # De quem é este pedido — é o que a página escreve grande no alto, para a
        # pessoa saber que o link é dela antes de digitar a data de nascimento.
        'passenger_name': (passageiro.full_name or passageiro.first_name or '').strip(),
        # O que ainda falta, na ordem em que a agência pediu — é essa lista que
        # a página percorre, um documento por vez.
        # Os CAMPOS do documento (validade, país emissor, naturalidade…) vinham
        # só na resposta do segundo fator. Quando o pedido NÃO pede a data de
        # nascimento, aquela chamada nunca acontece — e a página chegava ao passo
        # dos dados sem campo nenhum: ninguém era perguntado nada, e o documento
        # entrava sem validade e sem país emissor. Sem segundo fator não há o que
        # proteger aqui: o que sai é a FORMA do formulário (rótulo e tipo), a
        # mesma que a agência configurou.
        'pendentes': [{'key': t, 'label': rotulo_do_tipo(t), 'two_sided': tem_verso(t),
                       **({} if pedido.requires_birth_date else {'fields': _campos_do_tipo(t)})}
                      for t in faltando],
        'total': len(pedido.doc_types or []),
        'recebidos': len(pedido.doc_types or []) - len(faltando),
        'needs_birth_date': pedido.requires_birth_date,
        'expires_at': pedido.expires_at,
    }))


@api_view(['POST'])
@authentication_classes([])
@permission_classes([AllowAny])
@throttle_classes([DocRequestRateThrottle])
def doc_request_verify(request, token):
    """O segundo fator. Acertou, a página se abre e o primeiro nome aparece —
    é o que diz à pessoa que ela está no lugar certo, e só depois de ela provar
    quem é. Errou, 404: a mesma resposta de um endereço que não existe."""
    pedido = _pedido_aberto(token)
    if not _confere_nascimento(pedido, request.data.get('birth_date')):
        raise Http404
    campos_de = _campos_do_tipo
    return _sem_cache(Response({
        'first_name': (pedido.passenger.first_name or pedido.passenger.full_name or '').split(' ')[0],
        # `two_sided`: é ele que faz a tela pedir a foto da frente e a do verso.
        'pendentes': [{'key': t, 'label': rotulo_do_tipo(t), 'fields': campos_de(t),
                       'two_sided': tem_verso(t)}
                      for t in pedido.faltando()],
    }))


@api_view(['GET'])
@authentication_classes([])
@permission_classes([AllowAny])
@throttle_classes([DocRequestRateThrottle])
def doc_request_lugares(request, token):
    """A geografia para os campos de lugar, servida ATRÁS do token.

    O cliente precisa escolher o país emissor do jeito do sistema — digitando e
    vendo as sugestões —, e os mesmos componentes da tela da agência pedem esta
    lista. Como a página não tem sessão, ela entra por aqui.

    O que sai é geografia e nada mais: nome, código e id de país/estado/cidade.
    Nenhum dado da operadora, do passageiro ou do pedido passa por esta porta —
    e ela só responde enquanto o pedido está aberto, como todo o resto do fluxo.
    """
    from config_api.models import ConfigCountry, ConfigState, ConfigCity
    from config_api.buscaDeLugar import NIVEIS, buscar_lugares
    _pedido_aberto(token)
    tipo = (request.GET.get('tipo') or '').strip()
    ident = request.GET.get('id') or ''
    if tipo == 'busca':
        # Quem preenche escreve o que sabe e escolhe o que aparece — em qualquer
        # nível. É a MESMA busca da tela de dentro (config_api/buscaDeLugar.py).
        niveis = tuple(n for n in (request.GET.get('niveis') or '').split(',') if n in NIVEIS) or NIVEIS
        dados = buscar_lugares(request.GET.get('q') or '', niveis=niveis,
                               limite=request.GET.get('limite') or 8,
                               pais_fixo=(request.GET.get('pais') or '').strip() or None)
    elif tipo == 'paises':
        dados = [{'id': c.id, 'name': c.name, 'code': c.code}
                 for c in ConfigCountry.objects.all().order_by('name')]
    elif tipo == 'estados' and ident.isdigit():
        dados = [{'id': s.id, 'name': s.name, 'code': s.code}
                 for s in ConfigState.objects.filter(country_id=int(ident)).order_by('name')]
    elif tipo == 'cidades' and ident.isdigit():
        dados = [{'id': c.id, 'name': c.name}
                 for c in ConfigCity.objects.filter(state_id=int(ident)).order_by('name')]
    else:
        raise Http404
    return _sem_cache(Response(dados))


# Quanto tempo uma foto pode esperar pelo formulário. Passou disso, some: quem
# não terminou não vai terminar, e o arquivo não pode ficar no disco para sempre.
HORAS_DA_FOTO_EM_ESPERA = 6


def _limpar_fotos_velhas():
    """Varredura por idade, oportunista (roda junto das chamadas da porta).

    A desistência normal a própria página avisa; isto é para o resto — a aba que
    morreu com o celular, o navegador que fechou sem rodar nada."""
    from django.utils import timezone
    limite = timezone.now() - datetime.timedelta(hours=HORAS_DA_FOTO_EM_ESPERA)
    for velha in DocumentUploadStaging.objects.filter(created_at__lt=limite)[:50]:
        velha.apagar_com_arquivo()


@api_view(['POST'])
@authentication_classes([])
@permission_classes([AllowAny])
@throttle_classes([DocRequestFotoRateThrottle])
@parser_classes([MultiPartParser, FormParser])
def doc_request_foto(request, token):
    """A FOTO COMEÇA A SUBIR ASSIM QUE É CONFIRMADA, enquanto a pessoa digita.

    Quem preenche está no celular, muitas vezes numa conexão ruim: subir só no
    "Enviar" deixava a pessoa olhando um botão travado, e uma foto de 4 MB no 3G
    demora o bastante para ela achar que o site quebrou e fechar a página.

    O arquivo passa pela MESMA validação do envio final — a assinatura do
    conteúdo manda, não a extensão, e imagem volta re-encodada em WebP (sem EXIF
    e sem GPS, que numa foto de documento é a casa da pessoa). Ele fica preso ao
    pedido, sem virar documento de ninguém: o documento só nasce no envio.
    """
    pedido = _pedido_aberto(token)
    _limpar_fotos_velhas()

    tipo = (request.data.get('doc_type') or '').strip()
    lado = (request.data.get('lado') or 'frente').strip()
    if tipo not in pedido.faltando() or lado not in ('frente', 'verso'):
        raise Http404
    enviado = request.FILES.get('file')
    if not enviado:
        return Response({'error': 'Nenhum arquivo.'}, status=400)

    try:
        arquivo = validate_document_file(enviado)
    except DjangoValidationError as e:
        return Response({'error': e.messages[0] if e.messages else 'Arquivo rejeitado.'}, status=400)

    # UMA por lado: mandar de novo (endireitou a foto, tirou outra) substitui, em
    # vez de acumular arquivo no servidor a cada tentativa.
    anterior = DocumentUploadStaging.objects.filter(request=pedido, doc_type=tipo, lado=lado).first()
    if anterior:
        anterior.apagar_com_arquivo()
    espera = DocumentUploadStaging.objects.create(
        request=pedido, doc_type=tipo, lado=lado, file=arquivo,
        file_size=getattr(arquivo, 'size', 0) or 0,
        mime_type=getattr(arquivo, 'content_type', '') or '')
    return _sem_cache(Response({'ok': True, 'lado': lado, 'bytes': espera.file_size}, status=201))


@api_view(['POST'])
@authentication_classes([])
@permission_classes([AllowAny])
@throttle_classes([DocRequestFotoRateThrottle])
def doc_request_descartar(request, token):
    """Desistiu no meio — a foto que estava esperando some AGORA.

    Recarregar a página, fechar a aba, voltar para trás: a página avisa por
    aqui (`sendBeacon`, que sobrevive ao fechamento) e o arquivo é apagado. O
    que escapar disso morre na varredura por idade."""
    pedido = _pedido_aberto(token)
    quantas = 0
    for espera in list(DocumentUploadStaging.objects.filter(request=pedido)):
        espera.apagar_com_arquivo()
        quantas += 1
    return _sem_cache(Response({'ok': True, 'descartadas': quantas}))


@api_view(['POST'])
@authentication_classes([])
@permission_classes([AllowAny])
@throttle_classes([DocRequestSubmitRateThrottle])
@parser_classes([MultiPartParser, FormParser])
def doc_request_submit(request, token):
    """O envio. O arquivo passa pela MESMA validação do upload da agência
    (`PassengerDocumentSerializer`): tipo conferido pelos bytes, imagem
    re-encodada em WebP — o que apaga EXIF e GPS da foto do celular, que aqui
    não é detalhe: é a casa da pessoa junto do documento dela.

    Os campos obrigatórios do tipo são conferidos AQUI, e não só na tela: quem
    preenche está fora da operadora, e um passaporte sem número entraria calado.

    Uso único quer dizer ATÉ COMPLETAR O PEDIDO: um endereço pode levar o RG e o
    passaporte, e ele só fecha quando o último chega."""
    from django.utils import timezone
    pedido = _pedido_aberto(token)
    if not _confere_nascimento(pedido, request.data.get('birth_date')):
        raise Http404

    # QUAL documento está chegando. Só um dos que ainda faltam: mandar duas
    # vezes o mesmo tipo, ou um tipo que ninguém pediu, não passa por aqui.
    tipo = (request.data.get('doc_type') or '').strip()
    pendentes = pedido.faltando()
    if not tipo and len(pendentes) == 1:
        tipo = pendentes[0]          # pedido de um documento só: não precisa dizer
    if tipo not in pendentes:
        raise Http404
    # (a decisão final sobre o tipo é tomada de novo lá embaixo, com a linha
    #  travada — aqui é só para recusar cedo o que nem devia subir arquivo)

    faltando = [k for k in campos_obrigatorios_do_tipo(tipo)
                if not str(request.data.get(k) or '').strip()]
    if faltando:
        return Response({'error': 'Preencha todos os campos obrigatórios.', 'fields': faltando}, status=400)
    # A FOTO PODE JÁ TER SUBIDO. O caminho normal é ela estar esperando aqui
    # (subiu enquanto a pessoa preenchia); o envio direto continua valendo para
    # quem não passou por lá — e é o que mantém esta porta funcionando mesmo se
    # a área de espera falhar no meio do caminho.
    esperando = {e.lado: e for e in DocumentUploadStaging.objects.filter(request=pedido, doc_type=tipo)}
    if not request.FILES.get('file') and not esperando.get('frente'):
        return Response({'error': 'Anexe a foto ou o PDF do documento.'}, status=400)

    # O arquivo vai junto do resto: é o serializer de sempre que valida os bytes
    # e devolve a imagem re-encodada (sem EXIF nem GPS). Quando o tipo tem verso,
    # as duas faces chegam e o serializer as empilha num arquivo só.
    if request.FILES.get('file'):
        arquivo_final = request.FILES['file']
    else:
        # Veio da espera: as duas faces já foram validadas uma a uma na chegada.
        # Empilhar as duas num arquivo só é o mesmo trabalho do envio direto —
        # quem faz é o serializer, quando as duas chegam por `request.FILES`;
        # aqui elas são passadas adiante do mesmo jeito.
        frente = esperando['frente'].file
        frente.open('rb')
        arquivo_final = SimpleUploadedFile(
            os.path.basename(frente.name), frente.read(),
            esperando['frente'].mime_type or 'application/octet-stream')
        frente.close()
        verso_espera = esperando.get('verso')
        if verso_espera:
            verso_espera.file.open('rb')
            request.FILES['file_back'] = SimpleUploadedFile(
                os.path.basename(verso_espera.file.name),
                verso_espera.file.read(), verso_espera.mime_type or 'application/octet-stream')
            verso_espera.file.close()
        request.FILES['file'] = arquivo_final
    dados = {'doc_type': tipo, 'file': arquivo_final}
    for k in ('doc_number', 'issued_date', 'expiry_date', 'issued_by', 'doc_category'):
        v = request.data.get(k)
        if v not in (None, ''):
            dados[k] = v
    # O QUE A CASA ACRESCENTOU NO TIPO ("Nome do passageiro", "Nome da mãe"):
    # não tem coluna, vai para `extra_fields`. Mesma função que a tela da
    # agência usa — o que o cliente digita e o que a equipe digita têm de ser
    # guardados do mesmo jeito.
    dados['extra_fields'] = extras_do_tipo(tipo, request.data)
    ser = PassengerDocumentSerializer(data=dados, context={'request': request})
    if not ser.is_valid():
        return Response(ser.errors, status=400)

    with transaction.atomic():
        # Com a linha travada: dois envios simultâneos do MESMO tipo não viram
        # dois documentos, e o "uso único" não é decidido sobre uma lista que já
        # mudou. Quem chegou depois recebe 404, como qualquer tipo que não falta.
        travado = (DocumentRequest.objects.select_for_update()
                   .select_related('passenger').filter(pk=pedido.pk).first())
        if travado is None or not travado.aberto or tipo not in travado.faltando():
            raise Http404
        doc = ser.save(passenger=travado.passenger, origin='cliente', review_status='pending')
        travado.documents.add(doc)
        # O documento nasceu: o que estava esperando não tem mais razão de ser.
        for espera in list(DocumentUploadStaging.objects.filter(request=travado, doc_type=tipo)):
            espera.apagar_com_arquivo()
        restam = travado.faltando()
        if not restam:
            travado.used_at = timezone.now()
            travado.save(update_fields=['used_at'])
    from audit.files import log_file_event
    log_file_event('upload', file=doc.file, model_name='PassengerDocument',
                   model_label='Documento (enviado pelo cliente)', object_id=doc.id,
                   object_repr=f'{rotulo_do_tipo(tipo)} — {pedido.passenger}',
                   user=None)
    return _sem_cache(Response({'ok': True, 'faltando': [{'key': t, 'label': rotulo_do_tipo(t)} for t in restam]},
                               status=201))


class DocumentInProgressViewSet(viewsets.ModelViewSet):
    """A marca de "este documento está sendo feito" — criar, mudar o prazo, dar baixa.

    Ela pertence à PESSOA e não à viagem (ver `DocumentInProgress`), por isso
    mora aqui e não em `trips`: quem está refazendo o passaporte está refazendo
    um só, e todas as listas em que ela estiver passam a mostrar o mesmo prazo.

    Quem pode marcar é quem pode mexer no cadastro da pessoa (`passengers_edit`)
    — é um fato do cadastro dela, do mesmo tamanho de um documento.
    """
    serializer_class   = DocumentInProgressSerializer
    permission_classes = [RequirePermission('passengers_edit')]
    pagination_class   = None

    def get_queryset(self):
        qs = (DocumentInProgress.objects
              .select_related('passenger', 'created_by', 'resolved_by')
              .filter(passenger__is_deleted=False))
        passageiro = self.request.query_params.get('passenger')
        if passageiro and str(passageiro).isdigit():
            qs = qs.filter(passenger_id=int(passageiro))
        # Por padrão só as ABERTAS: é o que a tela desenha. `?todas=1` traz o
        # histórico (quem já refez o passaporte duas vezes tem duas linhas).
        if self.request.query_params.get('todas') not in ('1', 'true'):
            qs = qs.filter(resolved_at__isnull=True)
        return qs

    def perform_create(self, serializer):
        serializer.save(created_by=self.request.user)

    @action(detail=True, methods=['post'], url_path='baixar')
    def baixar(self, request, pk=None):
        """DEU BAIXA NA MÃO — "chegou", ou "era engano".

        O caminho normal é a marca cair sozinha quando o documento entra no
        cadastro (`passengers/signals.py`). Este é o outro: a pessoa resolveu
        por fora, ou a marca foi criada errada. Guardamos QUEM baixou — é o que
        distingue, no histórico, a baixa na mão da automática.
        """
        marca = self.get_object()
        if marca.resolved_at:
            return Response(self.get_serializer(marca).data)
        from django.utils import timezone
        marca.resolved_at = timezone.now()
        marca.resolved_by = request.user
        marca.save(update_fields=['resolved_at', 'resolved_by'])
        return Response(self.get_serializer(marca).data)
