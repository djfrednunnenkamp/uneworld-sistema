import csv
import io

from django.db.models import Q
from django.http import HttpResponse
from rest_framework import viewsets, filters
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated, IsAdminUser
from rest_framework.response import Response

from core.pagination import StandardResultsPagination
from core.search import SeletorSearchFilter
from core.soft_delete import SoftDeleteViewSetMixin
from users_api.permissions import RequirePermission, has_any_perm
from audit.tracking import log_event

from .models import Fornecedor, FornecedorCartao
from .serializers import (
    FornecedorSerializer, FornecedorListSerializer, FornecedorPickerSerializer,
    FornecedorCartaoSerializer,
)
from .importer import (
    parse_csv_bytes, analyze_rows, apply_rows, ImportError_,
    CANON_COLUMNS, CANON_LABELS,
)
from .normalize import format_cpf, format_cnpj, CATEGORY_LABELS
from dashboard.jobs import run_job

VIEW_PERMS = ['fornecedores_view', 'fornecedores_edit', 'fornecedores_create']


class FornecedorViewSet(SoftDeleteViewSetMixin, viewsets.ModelViewSet):
    """CRUD de fornecedores + importação/exportação. Mesmo padrão das agências:
    soft-delete via mixin, paginação StandardResultsPagination, busca
    acento-insensível e ordenação por coluna."""
    queryset = Fornecedor.objects.all()
    pagination_class = StandardResultsPagination
    # SeletorSearchFilter: o mesmo filtro, aceitando `?q=` além de `?search=` —
    # é assim que o seletor de fornecedor busca no SERVIDOR.
    filter_backends = [SeletorSearchFilter, filters.OrderingFilter]
    # Os mesmos campos da busca da tela (Fred, 30/09/2026): documento, rede,
    # categoria e onde fica. Sem isto o seletor de fornecedor do custo acha
    # menos do que a lista de Fornecedores, com o mesmo termo digitado.
    search_fields = ['name', 'company_name', 'cpf', 'cnpj', 'airline_abbr',
                     'supplier_network', 'cost_category', 'city', 'country',
                     # O cartão do evento também se procura pelo evento onde ele
                     # foi recolhido — e pela PESSOA, que mora na tabela de
                     # contatos (campo de outra tabela entra pelo caminho
                     # antigo, somado à coluna normalizada: ver
                     # `core/busca_normalizada.py`).
                     'met_at', 'contatos__name', 'contatos__email', 'contatos__phone']
    # Ninguém digita a pontuação do documento — nem a do CNPJ de fornecedor.
    search_number_fields = ['cpf', 'cnpj']
    ordering_fields = ['name', 'status', 'category', 'city', 'country', 'created_at', 'tipo']
    ordering = ['name']

    def _para_seletor(self):
        """`?para=seletor`: quem só vai desenhar o nome do fornecedor numa lista."""
        return (self.action == 'list'
                and self.request.query_params.get('para') == 'seletor')

    def get_serializer_class(self):
        if self._para_seletor():
            return FornecedorPickerSerializer
        return FornecedorListSerializer if self.action == 'list' else FornecedorSerializer

    def get_permissions(self):
        a = self.action
        if a == 'create':
            return [RequirePermission('fornecedores_create', 'fornecedores_edit')()]
        if a in ('update', 'partial_update'):
            return [RequirePermission('fornecedores_edit')()]
        if a == 'destroy':
            return [RequirePermission('fornecedores_delete')()]
        if a in ('add_cartao', 'del_cartao'):
            return [RequirePermission('fornecedores_edit', 'fornecedores_create')()]
        if a == 'set_status':
            return [RequirePermission('fornecedores_status', 'fornecedores_edit')()]
        if a == 'restore':
            return [RequirePermission('fornecedores_delete')()]
        if a == 'purge':
            return [IsAdminUser()]
        if a in ('import_analyze', 'import_apply'):
            return [RequirePermission('fornecedores_import')()]
        if a == 'export':
            return [RequirePermission('fornecedores_export')()]
        if a == 'template':
            return [RequirePermission('fornecedores_import', *VIEW_PERMS)()]
        if a in ('list', 'retrieve'):
            return [RequirePermission(*VIEW_PERMS)()]
        return super().get_permissions()

    def get_queryset(self):
        from django.db.models import Count
        qs = (super().get_queryset()
              .select_related('created_by', 'city_ref', 'state_ref', 'country_ref', 'country_ref__continent')
              .annotate(cartoes_n=Count('cartoes', distinct=True))
              # A busca por nome de CONTATO junta a tabela de contatos: sem o
              # `distinct`, um fornecedor com três pessoas apareceria três vezes.
              .distinct())
        # PEGAR UM PELO ID NÃO HERDA OS FILTROS DA LISTAGEM — a regra da casa
        # (ver o `get_queryset` fatiado no guia): editar um fornecedor enquanto a
        # tela está filtrada por país não pode responder 404.
        if self.action != 'list':
            return qs
        # As pessoas só são lidas pela LISTAGEM (a coluna mostra a primeira).
        # Na exportação o `prefetch` atrapalha: ela percorre com `iterator()`,
        # que exige `chunk_size` depois de um prefetch.
        qs = qs.prefetch_related('contatos')
        # Filtros server-side opcionais (a lista principal filtra no front, mas a
        # exportação e chamadas diretas podem restringir por aqui).
        p = self.request.query_params
        if p.get('status'):
            qs = qs.filter(status=p['status'])
        if p.get('category'):
            qs = qs.filter(category=p['category'])
        if p.get('city'):
            qs = qs.filter(city__iexact=p['city'].strip())
        if p.get('country'):
            qs = qs.filter(country__iexact=p['country'].strip())
        # O LEAD E O FORNECEDOR MORAM NA MESMA LISTA e se separam por `?tipo=`.
        # Sem o parâmetro vêm os dois: a busca tem de achar o cartão do evento
        # tanto quanto o hotel de sempre.
        if p.get('tipo') in ('fornecedor', 'lead'):
            qs = qs.filter(tipo=p['tipo'])
        # Onde fica, pelo catálogo — é isto que responde "só os do Peru" sem
        # depender de alguém ter escrito "Peru" do mesmo jeito que o vizinho.
        for param, campo in (('pais', 'country_ref_id'), ('estado', 'state_ref_id'),
                             ('cidade', 'city_ref_id'), ('continente', 'country_ref__continent_id')):
            valor = (p.get(param) or '').strip()
            if valor.isdigit():
                qs = qs.filter(**{campo: int(valor)})
        return qs

    def perform_create(self, serializer):
        from django.db import transaction
        # Ficha, contatos e contas num bloco só: meio salvo (três contatos
        # gravados e o quarto não) é pior do que não salvo.
        with transaction.atomic():
            serializer.save(created_by=self.request.user)

    def perform_update(self, serializer):
        from django.db import transaction
        with transaction.atomic():
            serializer.save()

    # ── Cartões de visita ─────────────────────────────────────────────────────
    @action(detail=True, methods=['post'], url_path='cartoes')
    def add_cartao(self, request, pk=None):
        """POST /fornecedores/{id}/cartoes/ — sobe a foto de um cartão.

        Passa pelo mesmo pipeline de imagem do resto do sistema
        (`validate_document_file`): ele confere que é imagem de verdade, corta o
        tamanho e converte para WebP. Foto de cartão vem do celular com 4 MB e
        metadados de GPS — nada disso precisa entrar no banco.
        """
        obj = self.get_object()
        arquivo = request.FILES.get('image') or request.FILES.get('file')
        if not arquivo:
            return Response({'image': 'Envie a imagem do cartão.'}, status=400)
        from django.core.exceptions import ValidationError as DjangoValidationError
        from passengers.validators import validate_document_file
        try:
            arquivo = validate_document_file(arquivo, allow_images=True)
        except DjangoValidationError as e:
            return Response({'image': e.messages}, status=400)
        cartao = FornecedorCartao.objects.create(
            fornecedor=obj, image=arquivo,
            caption=(request.data.get('caption') or '').strip()[:200],
            created_by=request.user if request.user.is_authenticated else None,
        )
        log_event('upload', model_name='Fornecedor', model_label='Fornecedor',
                  object_id=str(obj.pk), object_repr=obj.name,
                  changes={'Cartão de visita': 'enviado'}, user=request.user)
        return Response(FornecedorCartaoSerializer(cartao).data, status=201)

    @action(detail=True, methods=['delete'], url_path=r'cartoes/(?P<cartao_id>[0-9]+)')
    def del_cartao(self, request, pk=None, cartao_id=None):
        """DELETE /fornecedores/{id}/cartoes/{cartao_id}/ — tira a foto do cadastro."""
        obj = self.get_object()
        cartao = obj.cartoes.filter(pk=cartao_id).first()
        if not cartao:
            return Response({'detail': 'Cartão não encontrado.'}, status=404)
        # O ARQUIVO SAI DO STORAGE JUNTO (padrão da casa: `campo.delete(save=False)`).
        # Apagar só a linha deixaria a foto no bucket para sempre — ninguém mais
        # sabe que ela existe, e ela continua sendo paga e continua acessível.
        try:
            cartao.image.delete(save=False)
        except Exception:
            pass          # arquivo já sumiu do storage: a linha ainda tem de sair
        cartao.delete()
        log_event('delete', model_name='Fornecedor', model_label='Fornecedor',
                  object_id=str(obj.pk), object_repr=obj.name,
                  changes={'Cartão de visita': 'removido'}, user=request.user)
        return Response(status=204)

    # ── Ativar / inativar (permissão própria) ─────────────────────────────────
    @action(detail=True, methods=['post'], url_path='set-status')
    def set_status(self, request, pk=None):
        obj = self.get_object()
        new_status = (request.data.get('status') or '').strip()
        if new_status not in ('ativo', 'inativo'):
            return Response({'status': 'Status inválido (use ativo|inativo).'}, status=400)
        obj.status = new_status
        obj.save(update_fields=['status', 'updated_at'])   # auditado automaticamente
        return Response(FornecedorSerializer(obj, context={'request': request}).data)

    # ── Importação: análise (sem gravar) ──────────────────────────────────────
    @action(detail=False, methods=['post'], url_path='import/analyze')
    def import_analyze(self, request):
        raw_rows, mapping = self._read_rows(request)
        if raw_rows is None:
            return Response({'error': self._read_error}, status=400)
        results, counts = analyze_rows(raw_rows)
        return Response({'mapping': mapping, 'columns': CANON_COLUMNS,
                         'summary': counts, 'rows': results})

    # ── Importação: aplicação (transacional) ──────────────────────────────────
    @action(detail=False, methods=['post'], url_path='import/apply')
    def import_apply(self, request):
        mode = (request.data.get('mode') or 'upsert').strip()
        if mode not in ('create', 'upsert', 'all', 'delete'):
            mode = 'upsert'
        # Os modos que apagam exigem a MESMA permissão do botão de excluir da
        # lista: sem isso, quem só pode importar esvaziaria a base por um
        # caminho lateral.
        if mode in ('delete', 'all') and not has_any_perm(request.user, 'fornecedores_delete'):
            return Response(
                {'error': 'Você não tem permissão para excluir fornecedores.'}, status=403)
        raw_rows = request.data.get('rows')
        filename = (request.data.get('filename') or '').strip()
        if not isinstance(raw_rows, list) or not raw_rows:
            # também aceita re-upload do arquivo
            raw_rows, _mapping = self._read_rows(request)
            if raw_rows is None:
                return Response({'error': self._read_error}, status=400)
        usuario = request.user
        total_linhas = len(raw_rows)

        def tarefa(progress):
            summary = apply_rows(raw_rows, mode, usuario, progress=progress)
            self._registrar_evento_de_importacao(summary, filename, mode, usuario)
            return {'resumo': summary}

        # Mesmo desenho de agências: job no servidor, progresso linha a linha e
        # o resumo no evento de conclusão. Erro dentro da tarefa vira o evento
        # de 'error' do job (a resposta já saiu antes de o trabalho começar).
        job_id = run_job('import_fornecedores', f'Importando {total_linhas} fornecedores', tarefa,
                         scope='fornecedores')
        return Response({'job_id': job_id, 'total': total_linhas}, status=202)

    def _registrar_evento_de_importacao(self, summary, filename, mode, usuario):
        # Log resumido da importação (o campo-a-campo de cada registro já é
        # auditado pelos signals; aqui fica o evento agregado com o arquivo).
        log_event('upload', model_name='Fornecedor', model_label='Fornecedor',
                  object_repr=filename or 'Importação de fornecedores',
                  changes={'importacao': {
                      'arquivo': filename, 'modo': mode,
                      'total': summary['total'], 'criados': summary['created'],
                      'atualizados': summary['updated'], 'ignorados': summary['skipped'],
                      'duplicados': summary['duplicated'], 'erros': summary['errors'],
                  }},
                  user=usuario)

    def _read_rows(self, request):
        """Lê as linhas cruas de um upload (multipart 'file') ou de {rows:[...]}.
        Define self._read_error e retorna None em caso de falha."""
        self._read_error = ''
        f = request.FILES.get('file')
        if f is not None:
            try:
                return parse_csv_bytes(f.read())
            except ImportError_ as e:
                self._read_error = str(e)
                return None, None
        rows = request.data.get('rows')
        if isinstance(rows, list):
            return rows, {}
        self._read_error = 'Envie um arquivo CSV ou a lista de linhas.'
        return None, None

    # ── Exportação CSV (respeita filtros + ordenação) ─────────────────────────
    @action(detail=False, methods=['get'], url_path='export')
    def export(self, request):
        qs = self.filter_queryset(self.get_queryset())   # aplica busca + ordenação
        ids = request.query_params.get('ids')
        if ids:
            id_list = [int(x) for x in ids.split(',') if x.strip().isdigit()]
            qs = qs.filter(id__in=id_list)

        buf = io.StringIO()
        w = csv.writer(buf, delimiter=';')   # ';' para o Excel pt-BR
        w.writerow([label for _f, label in CANON_COLUMNS])
        n = 0
        for o in qs.iterator():
            w.writerow([
                o.name,
                'Ativo' if o.status == 'ativo' else 'Inativo',
                CATEGORY_LABELS.get(o.category, ''),
                o.airline_abbr,
                o.city,
                o.country,
                format_cpf(o.cpf) if o.cpf else '',
                format_cnpj(o.cnpj) if o.cnpj else '',
                o.company_name,
                o.supplier_network,
            ])
            n += 1
        content = buf.getvalue().encode('utf-8-sig')   # BOM → acentos no Excel
        fname = 'fornecedores.csv'
        log_event('download', model_name='Fornecedor', model_label='Fornecedor',
                  object_repr=fname,
                  changes={'exportacao': {'arquivo': fname, 'registros': n,
                                          'filtros': dict(request.query_params)}},
                  user=request.user)
        resp = HttpResponse(content, content_type='text/csv; charset=utf-8')
        resp['Content-Disposition'] = f'attachment; filename="{fname}"'
        resp['X-Content-Type-Options'] = 'nosniff'
        return resp

    # ── Modelo de importação (cabeçalhos + 1 linha de exemplo) ────────────────
    @action(detail=False, methods=['get'], url_path='template')
    def template(self, request):
        buf = io.StringIO()
        w = csv.writer(buf, delimiter=';')
        w.writerow([label for _f, label in CANON_COLUMNS])
        # Linha de EXEMPLO (claramente identificada — remova antes de importar).
        w.writerow([
            'EXEMPLO - Fornecedor Modelo Ltda', 'Ativo', 'Operadora', 'G3',
            'São Paulo', 'Brasil', '', '12.345.678/0001-90',
            'Fornecedor Modelo Ltda', 'Rede Exemplo',
        ])
        content = buf.getvalue().encode('utf-8-sig')
        resp = HttpResponse(content, content_type='text/csv; charset=utf-8')
        resp['Content-Disposition'] = 'attachment; filename="modelo_fornecedores.csv"'
        resp['X-Content-Type-Options'] = 'nosniff'
        return resp
