import csv
import io
import re
from django.contrib.auth.models import User
from django.http import HttpResponse
from rest_framework import viewsets, filters, status
from rest_framework.decorators import action
from rest_framework.parsers import MultiPartParser, FormParser
from rest_framework.permissions import IsAdminUser
from rest_framework.response import Response
from audit.tracking import log_event
from core.pagination import StandardResultsPagination
from dashboard.jobs import run_job
from core.soft_delete import SoftDeleteViewSetMixin
from core.merge import MergeViewSetMixin
from users_api.permissions import RequirePermission, has_any_perm
from .models import Agency, AgencyMember
from .serializers import AgencySerializer, AgencyListSerializer
from .importer import (
    parse_csv_bytes, analyze_rows, apply_rows, ImportError_,
    CANON_COLUMNS, STATUS_LABELS, pix_keys_para_csv, contas_para_csv,
)
from fornecedores.normalize import format_cpf, format_cnpj, only_digits
from core.search import AccentInsensitiveSearchFilter
from core.file_cleanup import delete_fieldfile

# Quem pode editar passageiros/listas precisa enxergar/buscar agências
# (AgencyPicker, autocomplete de agência responsável etc.), então essas
# permissões também liberam list/retrieve, além de agencies_view.
VIEW_PERMS = ['agencies_view', 'passengers_edit', 'passengers_view_full', 'lists_edit']


class AgencyViewSet(SoftDeleteViewSetMixin, MergeViewSetMixin, viewsets.ModelViewSet):
    queryset        = Agency.objects.all()
    pagination_class = StandardResultsPagination
    filter_backends = [AccentInsensitiveSearchFilter, filters.OrderingFilter]
    # A busca do SERVIDOR procura pelos MESMOS campos que a tela (Fred,
    # 30/09/2026 — "qualquer dado ali deles, que seja um dado mais individual").
    # Se o seletor procurar por menos que a lista, o mesmo termo acha numa tela
    # e não acha na outra. `last_name` entra porque agência pessoa física é uma
    # PESSOA, e `city`/`state` porque é assim que se procura a agência de uma
    # praça sem lembrar o nome dela.
    search_fields   = ['name', 'last_name', 'company_name', 'email', 'cnpj', 'cpf',
                       'responsible', 'city', 'state', 'website']
    # Procurar agência pelo documento digitado só com números.
    search_number_fields = ['cnpj', 'cpf', 'phone', 'mobile']
    ordering_fields = ['name', 'created_at']
    MERGE_LABEL = 'Agência'
    # Os dois índices condicionais de documento (migração 0026): sem isto, o
    # vencedor que herda o CNPJ do perdedor colide com a linha do perdedor,
    # que ainda está viva nessa hora.
    MERGE_UNIQUE_FIELDS = ['cnpj', 'cpf']

    @property
    def MERGE_RELATED(self):
        from trips.models import ListEnrollment
        return [
            (ListEnrollment, 'agency', None),
            (AgencyMember,   'agency', ['user']),
        ]

    def get_serializer_class(self):
        if self.action != 'list':
            return AgencySerializer
        # `?para=seletor`: só o necessário para desenhar o nome numa lista.
        if self.request.query_params.get('para') == 'seletor':
            from .serializers import AgencyPickerSerializer
            return AgencyPickerSerializer
        return AgencyListSerializer

    def get_queryset(self):
        from django.db.models import Q
        from users_api.permissions import agency_scope_ids
        qs = super().get_queryset().select_related('promoter', 'promoter__permissions')   # aplica o filtro de soft-delete (is_deleted)
        # Usuário de agência só enxerga a(s) própria(s) agência(s).
        scope = agency_scope_ids(self.request.user)
        if scope is not None:
            qs = qs.filter(id__in=scope)
        # Rascunhos são PRIVADOS de quem criou (listar/abrir/editar/descartar).
        qs = qs.filter(~Q(status='rascunho') | Q(created_by=self.request.user))
        # Na listagem, rascunhos ficam fora por padrão; ?status=rascunho traz só eles.
        if self.action == 'list':
            if self.request.query_params.get('status') == 'rascunho':
                qs = qs.filter(status='rascunho')
            else:
                qs = qs.exclude(status='rascunho')
        return qs

    def perform_create(self, serializer):
        agency = serializer.save(created_by=self.request.user)
        # Agência criada já ativa (sem passar por rascunho) → provisiona o admin.
        if agency.status != 'rascunho':
            from .provisioning import ensure_agency_admin_user
            ensure_agency_admin_user(agency, self.request.user)

    def perform_update(self, serializer):
        # Ao finalizar (rascunho → ativa/pendente/...), cria o usuário admin da
        # agência com o e-mail do cadastro. Transição evita reprovisionar em edições.
        was_draft = serializer.instance.status == 'rascunho'
        agency = serializer.save()
        if was_draft and agency.status != 'rascunho':
            from .provisioning import ensure_agency_admin_user
            ensure_agency_admin_user(agency, self.request.user)

    def get_permissions(self):
        if self.action == 'destroy':
            return [RequirePermission('agencies_delete')()]
        # `juntar` é EDIÇÃO, não exclusão: ela só aceita como perdedor um
        # RASCUNHO MEU (a cerca está na própria action, em core/merge.py), e
        # descartar o próprio rascunho já é coisa de quem edita. Exigir
        # também a permissão de excluir — a do `merge` da lista — trancaria
        # o único caminho de quem perdeu a corrida pelo documento.
        if self.action in ('create', 'update', 'partial_update', 'discard', 'juntar'):
            return [RequirePermission('agencies_edit')()]
        if self.action == 'merge':
            return [RequirePermission('agencies_edit')(), RequirePermission('agencies_delete')()]
        if self.action == 'check_cnpj':
            # Endpoint utilitário usado durante o fluxo de criação/edição
            return [RequirePermission(*VIEW_PERMS, 'agencies_edit')()]
        if self.action in ('list', 'retrieve'):
            # Quem faz contratos também precisa LER/buscar agências (o seletor de
            # agência do contrato). O get_queryset já limita o que cada um enxerga.
            return [RequirePermission(*VIEW_PERMS, 'contracts_view', 'contracts_edit')()]
        if self.action == 'members':
            if self.request.method == 'POST':
                return [RequirePermission('agencies_edit')()]
            return [RequirePermission(*VIEW_PERMS)()]
        if self.action == 'attachable_users':
            return [RequirePermission('agencies_edit')()]
        if self.action in ('by_promoter', 'transfer_promoter'):
            return [RequirePermission('agencies_edit')()]
        if self.action in ('autentique_config', 'self_update', 'logo'):
            # Admin da agência OU operadora — o gate fino é feito dentro da action.
            from rest_framework.permissions import IsAuthenticated
            return [IsAuthenticated()]
        if self.action in ('import_analyze', 'import_apply'):
            return [RequirePermission('agencies_import')()]
        if self.action == 'export':
            return [RequirePermission('agencies_export')()]
        if self.action == 'template':
            return [RequirePermission('agencies_import', *VIEW_PERMS)()]
        return super().get_permissions()

    @action(detail=True, methods=['patch'], url_path='autentique-config')
    def autentique_config(self, request, pk=None):
        """Credenciais Autentique da agência (assinatura automática). Quem configura
        é SÓ o ADMIN DA AGÊNCIA (AgencyMember role='admin') — a operadora NÃO mexe no
        token (nunca precisa vê-lo). O token é write-only (entra, nunca volta). Só
        funciona depois que a operadora permitiu (auto_sign_allowed). Superuser é
        mantido como último recurso técnico, mas a UI não o oferece à operadora."""
        from users_api.permissions import agency_admin_ids
        agency = self.get_object()
        u = request.user
        is_admin_here = agency.id in (agency_admin_ids(u) or [])
        if not (is_admin_here or bool(getattr(u, 'is_superuser', False))):
            return Response({'error': 'Só o administrador da agência pode configurar a assinatura automática.'}, status=403)
        if not agency.auto_sign_allowed:
            return Response({'error': 'A operadora ainda não liberou a assinatura automática para esta agência.'}, status=400)
        data = request.data
        fields = []
        if 'auto_sign' in data:
            agency.auto_sign = bool(data.get('auto_sign')); fields.append('auto_sign')
        if 'autentique_email' in data:
            agency.autentique_email = (data.get('autentique_email') or '').strip(); fields.append('autentique_email')
        # Token: só grava se veio um valor não-vazio (em branco = mantém o atual).
        tok = data.get('autentique_token')
        if tok is not None and str(tok).strip():
            agency.autentique_token = str(tok).strip(); fields.append('autentique_token')
        if fields:
            agency.save(update_fields=fields)
        return Response(AgencySerializer(agency, context={'request': request}).data)

    # Campos que a PRÓPRIA agência (admin) pode editar na página "Minha Agência".
    # NÃO inclui comissão, status, tipo de cadastro nem a permissão de auto-assinatura
    # (auto_sign_allowed) — isso é controle da OPERADORA. Token/e-mail/auto_sign vão
    # pelo endpoint autentique-config; logo pelo endpoint logo.
    _SELF_EDIT_FIELDS = {
        'person_type', 'cnpj', 'cpf', 'company_name', 'name', 'last_name',
        'state_registration', 'municipal_registration', 'responsible',
        'phone', 'mobile', 'email', 'website',
        'cep', 'street', 'number', 'complement', 'neighborhood', 'city', 'state', 'country',
        'receives_mail', 'pix_key_type', 'pix_key', 'use_agency_pix', 'pix_keys', 'bank_accounts', 'notes',
    }

    @action(detail=True, methods=['patch'], url_path='self-update')
    def self_update(self, request, pk=None):
        """Autoedição do cadastro pelo ADMIN DA AGÊNCIA (role='admin') — página "Minha
        Agência". Edita identidade/contatos/endereço/PIX/obs; IGNORA comissão, status,
        tipo de cadastro e auto_sign_allowed (controle da operadora)."""
        from users_api.permissions import agency_admin_ids
        agency = self.get_object()
        u = request.user
        if not (agency.id in (agency_admin_ids(u) or []) or bool(getattr(u, 'is_superuser', False))):
            return Response({'error': 'Só o administrador da agência pode editar os dados dela.'}, status=403)
        data = {k: v for k, v in request.data.items() if k in self._SELF_EDIT_FIELDS}
        ser = AgencySerializer(agency, data=data, partial=True, context={'request': request})
        ser.is_valid(raise_exception=True)
        ser.save()
        return Response(ser.data)

    @action(detail=False, methods=['get'], url_path='by-promoter')
    def by_promoter(self, request):
        """Agências (não-rascunho) de um ou mais promotores — alimenta o pop-up de
        transferência de agências entre promotores. Query: ?promoters=1,2,3"""
        raw = request.query_params.get('promoters', '')
        ids = [int(x) for x in raw.split(',') if x.strip().lstrip('-').isdigit()]
        if not ids:
            return Response([])
        qs = (self.get_queryset().exclude(status='rascunho')
              .filter(promoter_id__in=ids)
              .order_by('state', 'city', 'name'))
        out = [{
            'id': a.id,
            'name': a.name or a.company_name or '—',
            'city': a.city or '',
            'state': a.state or '',
            'promoter_id': a.promoter_id,
        } for a in qs]
        return Response(out)

    @action(detail=False, methods=['post'], url_path='transfer-promoter')
    def transfer_promoter(self, request):
        """Move as agências informadas para o promotor de destino. Usado quando um
        promotor sai (repassa a carteira) ou entra (recebe agências de outros). O
        front resolve o filtro por região/cidade e envia os IDs exatos a mover."""
        data = request.data
        target_id = data.get('target_id')
        agency_ids = data.get('agency_ids') or []
        try:
            target = User.objects.get(pk=target_id)
        except (User.DoesNotExist, ValueError, TypeError):
            return Response({'error': 'Promotor de destino inválido.'}, status=status.HTTP_400_BAD_REQUEST)
        if not getattr(getattr(target, 'permissions', None), 'is_promoter', False):
            return Response({'error': 'O destino precisa ser um promotor.'}, status=status.HTTP_400_BAD_REQUEST)
        if not isinstance(agency_ids, list) or not agency_ids:
            return Response({'error': 'Selecione ao menos uma agência para transferir.'}, status=status.HTTP_400_BAD_REQUEST)
        # get_queryset aplica soft-delete + escopo; exclui rascunhos. Salva 1 a 1
        # (update_fields) para acionar a auditoria por signals de cada agência.
        qs = self.get_queryset().exclude(status='rascunho').filter(id__in=agency_ids)
        moved = 0
        for a in qs:
            if a.promoter_id == target.id:
                continue
            a.promoter = target
            a.save(update_fields=['promoter', 'updated_at'])
            moved += 1
        return Response({'moved': moved, 'target': target.get_full_name() or target.username})

    @action(detail=True, methods=['post', 'delete'], parser_classes=[MultiPartParser, FormParser])
    def logo(self, request, pk=None):
        """Upload/remoção da LOGO da agência. SEGURO: valida tamanho, verifica a
        imagem com Pillow e re-encoda como PNG (mantém transparência; descarta
        qualquer payload embutido). Nunca serve o arquivo enviado como veio."""
        from audit.tracking import log_event
        from users_api.permissions import agency_admin_ids, has_any_perm
        agency = self.get_object()
        # Operadora (agencies_edit/superuser) OU o admin DESTA agência (Minha Agência).
        if not (has_any_perm(request.user, 'agencies_edit')
                or bool(getattr(request.user, 'is_superuser', False))
                or agency.id in (agency_admin_ids(request.user) or [])):
            return Response({'error': 'Sem permissão para alterar a logo desta agência.'}, status=403)
        if request.method == 'DELETE':
            if agency.logo or agency.logo_original:
                if agency.logo:
                    delete_fieldfile(agency.logo, 'logo da agência')
                if agency.logo_original:
                    delete_fieldfile(agency.logo_original, 'logo original da agência')
                agency.logo = None; agency.logo_original = None; agency.logo_crop = {}
                agency._skip_audit_signal = True    # logamos como 'delete' de logo, não 'update'
                agency.save(update_fields=['logo', 'logo_original', 'logo_crop'])
                log_event('delete', model_name='Agency', model_label='Logo da agência',
                          object_id=agency.id, object_repr=f'Logo — {agency}', user=request.user)
            return Response(self.get_serializer(agency).data)

        f = request.FILES.get('logo') or request.FILES.get('file')
        if not f:
            return Response({'error': 'Nenhuma imagem enviada.'}, status=status.HTTP_400_BAD_REQUEST)

        # Pipeline CENTRAL de imagem (core.images): conteúdo real, orientação do
        # EXIF, metadados fora e saída em WebP — preservando a transparência da
        # logo (sem flatten_bg).
        from core import images as imgsvc
        from django.core.exceptions import ValidationError as DjangoValidationError
        try:
            processed = imgsvc.process_image(f, preset='logo', max_dim=512,
                                             max_bytes=5 * 1024 * 1024)
        except DjangoValidationError as e:
            return Response({'error': (e.messages[0] if e.messages else 'Arquivo de imagem inválido.')},
                            status=status.HTTP_400_BAD_REQUEST)

        # SUBSTITUIÇÃO SEGURA: a antiga só sai depois que a nova estiver gravada.
        logo_antiga = agency.logo if agency.logo else None
        agency.logo.save(f'{agency.id}.webp', processed.content, save=False)
        update_fields = ['logo']

        # Não-destrutivo: guarda a logo ORIGINAL (para reabrir/desfazer) + o recorte.
        from passengers.validators import sanitize_image, parse_crop
        orig = request.FILES.get('original')
        original_antiga = None
        if orig:
            try:
                cf = sanitize_image(orig, max_dim=1600, max_bytes=5 * 1024 * 1024)
            except DjangoValidationError:
                cf = None
            if cf is not None:
                original_antiga = agency.logo_original if agency.logo_original else None
                agency.logo_original.save(f'{agency.id}_orig.webp', cf, save=False)
                update_fields.append('logo_original')
        crop = parse_crop(request.data.get('crop'))
        if crop:
            agency.logo_crop = crop
            update_fields.append('logo_crop')

        agency._skip_audit_signal = True        # logamos como 'upload' de logo, não 'update'
        agency.save(update_fields=update_fields)
        if logo_antiga and logo_antiga.name != agency.logo.name:
            delete_fieldfile(logo_antiga, 'logo da agência')
        if original_antiga and original_antiga.name != agency.logo_original.name:
            delete_fieldfile(original_antiga, 'logo original da agência')
        log_event('upload', model_name='Agency', model_label='Logo da agência',
                  object_id=agency.id, object_repr=f'Logo — {agency}', user=request.user)
        return Response(self.get_serializer(agency).data)

    @action(detail=False, methods=['get'], url_path='check-cnpj')
    def check_cnpj(self, request):
        """Este documento já é de alguma agência? (e, se não for, já é um
        rascunho MEU?)

        O parâmetro continua se chamando `cnpj` por compatibilidade, mas o que
        chega aqui é o DOCUMENTO: a agência pode ser pessoa física, e aí ele
        mora na coluna `cpf`. Procurar só no `cnpj` fazia a agência-pessoa
        passar batida pela conferência inteira.
        """
        doc = request.query_params.get('cnpj', '').strip()
        if not doc:
            return Response({'error': 'CNPJ não informado.'}, status=400)
        digits = re.sub(r'\D', '', doc)
        formas = [f for f in {doc, digits} if f]
        from django.db.models import Q
        mesmo_doc = Q(cnpj__in=formas) | Q(cpf__in=formas)
        viva = (Agency.objects.filter(mesmo_doc, is_deleted=False)
                .exclude(status='rascunho').first())
        if viva:
            name = viva.company_name or viva.name or f'Agência #{viva.pk}'
            return Response({'exists': True, 'id': viva.id, 'name': name})
        # O MEU RASCUNHO, E SÓ O MEU. O cadastro novo salva sozinho como
        # rascunho; quem fechou a aba no meio voltava pelo "Nova agência",
        # digitava o mesmo documento e começava do ZERO, deixando um cadastro
        # pela metade para sempre na aba Rascunhos. Ele é privado de quem o
        # criou (como já são listar, abrir, editar e descartar): oferecer a
        # outra pessoa o cadastro inacabado de um colega mostraria a ela dados
        # que não tem motivo para ver.
        rascunho = (Agency.objects.filter(mesmo_doc, is_deleted=False, status='rascunho',
                                          created_by=request.user).first())
        if rascunho:
            name = rascunho.company_name or rascunho.name or 'Cadastro sem nome'
            return Response({'exists': True, 'draft': True, 'id': rascunho.id, 'name': name})
        return Response({'exists': False})

    # ── Importação/Exportação CSV — mesmo fluxo dos fornecedores ─────────────

    @action(detail=False, methods=['post'], url_path='import/analyze')
    def import_analyze(self, request):
        """Análise da planilha (sem gravar): classifica cada linha em
        novo/atualizar/duplicado/erro. Aceita o modelo oficial e o relatório
        de agências do Infotravel."""
        raw_rows, mapping = self._read_rows(request)
        if raw_rows is None:
            return Response({'error': self._read_error}, status=400)
        results, counts = analyze_rows(raw_rows)
        return Response({'mapping': mapping, 'columns': CANON_COLUMNS,
                         'summary': counts, 'rows': results})

    @action(detail=False, methods=['post'], url_path='import/apply')
    def import_apply(self, request):
        """Aplica a importação (create|upsert|delete) como JOB no servidor.

        Antes era uma requisição só, e a tela media o ENVIO das linhas — que é
        instantâneo. A barra ia a 100% e ficava lá durante todo o trabalho de
        verdade, sem contar nada; e quem recarregasse a página perdia o
        acompanhamento. Agora o progresso é contado linha a linha (ver
        importer.apply_rows) e o resumo volta no evento de conclusão do job,
        que é o que a tela usa para oferecer "ver o resultado" no fim.

        A gravação continua transacional: erro geral desfaz tudo."""
        mode = (request.data.get('mode') or 'upsert').strip()
        if mode not in ('create', 'upsert', 'all', 'delete'):
            mode = 'upsert'
        # Excluir pelo CSV é exclusão em massa: além de agencies_import, exige a
        # MESMA permissão do botão de excluir da lista. Sem isso, quem só pode
        # importar apagaria a base inteira por um caminho lateral.
        # Os dois modos que apagam ('all' manda para a lixeira quem não veio no
        # arquivo) exigem a MESMA permissão do botão de excluir da lista. Sem
        # isso, quem só pode importar esvaziaria a base por um caminho lateral.
        if mode in ('delete', 'all') and not has_any_perm(request.user, 'agencies_delete'):
            return Response(
                {'error': 'Você não tem permissão para excluir agências.'}, status=403)
        raw_rows = request.data.get('rows')
        filename = (request.data.get('filename') or '').strip()
        if not isinstance(raw_rows, list) or not raw_rows:
            raw_rows, _mapping = self._read_rows(request)   # aceita re-upload do arquivo
            if raw_rows is None:
                return Response({'error': self._read_error}, status=400)
        usuario = request.user
        total_linhas = len(raw_rows)
        verbo = 'Excluindo' if mode == 'delete' else 'Importando'   # 'all' também importa

        def tarefa(progress):
            summary = apply_rows(raw_rows, mode, usuario, progress=progress)
            # Convites dos admins provisionados na importação: envios SMTP, um
            # por agência. Ficam fora da transação (que já fechou) e numa thread
            # à parte — dentro dela, mil agências deixariam o banco preso
            # durante todos os envios. Falha de envio não desfaz nada.
            novos_admins = summary.pop('_admins_novos', [])
            if novos_admins:
                self._enviar_convites_em_segundo_plano(novos_admins, usuario)
            self._registrar_evento_de_importacao(summary, filename, mode, usuario)
            return {'resumo': summary}

        # Um erro dentro da tarefa (CSV inválido, por exemplo) vira o evento de
        # 'error' do job, com a mensagem — não dá mais para devolvê-lo aqui,
        # porque a resposta sai antes de o trabalho começar.
        job_id = run_job('import_agencies', f'{verbo} {total_linhas} agências', tarefa,
                         scope='agencies')
        return Response({'job_id': job_id, 'total': total_linhas}, status=202)

    def _registrar_evento_de_importacao(self, summary, filename, mode, usuario):
        # Evento agregado da importação (cada agência já é auditada pelos signals).
        log_event('upload', model_name='Agency', model_label='Agência',
                  object_repr=filename or 'Importação de agências',
                  changes={'importacao': {
                      'arquivo': filename, 'modo': mode,
                      'total': summary['total'], 'criadas': summary['created'],
                      'atualizadas': summary['updated'], 'excluidas': summary['deleted'],
                      'ignoradas': summary['skipped'],
                      'duplicadas': summary['duplicated'], 'erros': summary['errors'],
                  }},
                  user=usuario)

    @staticmethod
    def _enviar_convites_em_segundo_plano(user_ids, actor):
        """Manda os convites de senha fora da requisição (ver import_apply)."""
        import threading

        from django.contrib.auth.models import User
        from django.db import connection

        from .provisioning import enviar_convite_admin

        def _worker():
            try:
                for u in User.objects.filter(pk__in=user_ids):
                    enviar_convite_admin(u, actor)
            finally:
                # Thread própria = conexão própria com o banco; sem fechar, ela
                # ficaria aberta para sempre.
                connection.close()

        threading.Thread(target=_worker, daemon=True, name='convites-import').start()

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

    @action(detail=False, methods=['get'], url_path='export')
    def export(self, request):
        """Exporta as agências em CSV (';' p/ Excel pt-BR) no MESMO formato do
        modelo de importação — o arquivo exportado é reimportável."""
        qs = (self.filter_queryset(self.get_queryset())   # busca + ordenação + escopo
              .exclude(status='rascunho'))
        ids = request.query_params.get('ids')
        if ids:
            id_list = [int(x) for x in ids.split(',') if x.strip().isdigit()]
            qs = qs.filter(id__in=id_list)

        buf = io.StringIO()
        w = csv.writer(buf, delimiter=';')
        w.writerow([label for _f, label in CANON_COLUMNS])
        n = 0
        for o in qs.iterator():
            promoter = o.promoter
            promoter_name = (f'{promoter.first_name} {promoter.last_name}'.strip()
                             or promoter.username) if promoter else ''
            w.writerow([
                o.name,
                o.company_name,
                STATUS_LABELS.get(o.status, o.status),
                format_cnpj(only_digits(o.cnpj)) if o.cnpj else '',
                format_cpf(only_digits(o.cpf)) if o.cpf else '',
                o.email,
                o.phone,
                o.mobile,
                o.website,
                o.responsible,
                str(o.commission_rate) if o.commission_rate is not None else '',
                promoter_name,
                o.cep,
                o.street,
                o.number,
                o.complement,
                o.neighborhood,
                o.city,
                o.state,
                o.country,
                o.pix_key_type,
                o.pix_key,
                pix_keys_para_csv(o.pix_keys),
                contas_para_csv(o.bank_accounts),
                o.notes,
            ])
            n += 1
        content = buf.getvalue().encode('utf-8-sig')   # BOM → acentos no Excel
        fname = 'agencias.csv'
        log_event('download', model_name='Agency', model_label='Agência',
                  object_repr=fname,
                  changes={'exportacao': {'arquivo': fname, 'registros': n,
                                          'filtros': dict(request.query_params)}},
                  user=request.user)
        resp = HttpResponse(content, content_type='text/csv; charset=utf-8')
        resp['Content-Disposition'] = f'attachment; filename="{fname}"'
        resp['X-Content-Type-Options'] = 'nosniff'
        return resp

    @action(detail=False, methods=['get'], url_path='template')
    def template(self, request):
        """Modelo de importação (cabeçalhos + 1 linha de exemplo)."""
        buf = io.StringIO()
        w = csv.writer(buf, delimiter=';')
        w.writerow([label for _f, label in CANON_COLUMNS])
        # Linha de EXEMPLO (claramente identificada — remova antes de importar).
        w.writerow([
            'EXEMPLO - Agência Modelo', 'Agência Modelo Viagens Ltda', 'Ativa',
            '12.345.678/0001-90', '', 'contato@agenciamodelo.com.br',
            '51 3333-0000', '51 99999-0000', 'https://agenciamodelo.com.br',
            'Maria da Silva', '12', 'Luciano',
            '90000-000', 'Rua Exemplo', '100', 'Sala 1', 'Centro',
            'Porto Alegre', 'RS', 'Brasil', 'cnpj', '12.345.678/0001-90',
            'cnpj:12.345.678/0001-90 // email:contato@agenciamodelo.com.br',
            '001 — Banco do Brasil|Conta corrente|BRL|3007-4|102888-0',
            'Importada do modelo de exemplo',
        ])
        content = buf.getvalue().encode('utf-8-sig')
        resp = HttpResponse(content, content_type='text/csv; charset=utf-8')
        resp['Content-Disposition'] = 'attachment; filename="modelo_agencias.csv"'
        resp['X-Content-Type-Options'] = 'nosniff'
        return resp

    @action(detail=True, methods=['delete'], url_path='discard')
    def discard(self, request, pk=None):
        """Descarta um RASCUNHO de agência — apaga de vez (nunca foi real)."""
        obj = self.get_object()
        if obj.status != 'rascunho':
            return Response({'error': 'Apenas rascunhos podem ser descartados.'}, status=400)
        obj.delete()
        return Response(status=204)

    # ── Membros ──────────────────────────────────────────────────────────────

    @action(detail=True, methods=['get'], url_path='attachable-users')
    def attachable_users(self, request, pk=None):
        """Usuários que podem ser ANEXADOS a esta agência (pop-up "Adicionar").

        BUSCA NO SERVIDOR, em página. Mandar a base inteira era o desenho antigo:
        com 2 mil contas, o pop-up baixava 2 mil linhas, montava 2 mil elementos e
        refazia o filtro a cada tecla — e o servidor perguntava as agências de CADA
        usuário, uma consulta por pessoa (2.127 no total).

        Parâmetros: `q` (nome, e-mail ou login), `type` (all|agency|internal|super)
        e `limit`. A resposta traz `total` para a tela poder dizer que há mais.

        Liberado por `agencies_edit`, sem precisar da permissão de gerência de
        usuários. Exclui: já-membros, inativos, superusuários e (para quem não é
        superusuário) contas staff (regra A-08).
        """
        from django.db.models import Q, Exists, OuterRef
        from agencies.models import AgencyMember
        agency = self.get_object()
        is_super_actor = request.user.is_superuser
        tipo = (request.query_params.get('type') or 'all').strip()
        busca = (request.query_params.get('q') or '').strip()
        try:
            limite = min(max(int(request.query_params.get('limit') or 30), 1), 100)
        except (TypeError, ValueError):
            limite = 30

        qs = User.objects.filter(is_active=True).exclude(
            id__in=agency.members.values_list('user_id', flat=True))
        # Contas privilegiadas só entram para um superusuário (regra A-08).
        if not is_super_actor:
            qs = qs.exclude(Q(is_staff=True) | Q(is_superuser=True))

        """`de_agencia` numa subconsulta: é o que respondia com uma consulta por
        usuário. Usuário de agência = tem vínculo e não é equipe interna."""
        tem_vinculo = AgencyMember.objects.filter(user_id=OuterRef('pk'))
        qs = qs.annotate(tem_vinculo=Exists(tem_vinculo))

        if tipo == 'agency':
            qs = qs.filter(tem_vinculo=True, is_staff=False, is_superuser=False)
        elif tipo == 'internal':
            # Equipe interna: staff que não é superusuário. (Staff nunca conta como
            # usuário de agência, mesmo tendo vínculo — ver `is_agency_user`.)
            qs = qs.filter(is_staff=True, is_superuser=False)
        elif tipo != 'super':          # 'all' (padrão): sem superadmins
            qs = qs.exclude(is_superuser=True)

        if busca:
            # Cada palavra tem de aparecer em algum dos campos — "ana silva"
            # encontra "Ana Maria Silva".
            for termo in busca.split():
                qs = qs.filter(Q(first_name__icontains=termo) | Q(last_name__icontains=termo)
                               | Q(email__icontains=termo) | Q(username__icontains=termo))

        total = qs.count()
        linhas = (qs.order_by('first_name', 'username')
                    .values('id', 'first_name', 'last_name', 'email', 'username',
                            'is_staff', 'is_superuser', 'tem_vinculo')[:limite])
        out = [{
            'id': u['id'],
            'full_name': f"{u['first_name']} {u['last_name']}".strip() or u['username'],
            'email': u['email'],
            'username': u['username'],
            'is_staff': u['is_staff'],
            'is_superuser': u['is_superuser'],
            'is_agency_user': bool(u['tem_vinculo']) and not (u['is_staff'] or u['is_superuser']),
        } for u in linhas]
        return Response({'results': out, 'total': total})

    @action(detail=False, methods=['get'], url_path='promoters')
    def promoters(self, request):
        """Usuários marcados como PROMOTOR (UserPermissions.is_promoter) — para o
        combobox "Promotor" no cadastro da agência (controle da operadora). Dados
        mínimos (id/nome); liberado pela permissão do próprio viewset de agências."""
        qs = (User.objects.filter(is_active=True, permissions__is_promoter=True)
                          .select_related('permissions')
                          .order_by('first_name', 'username'))

        def _avatar(u):
            perms = getattr(u, 'permissions', None)
            if not perms or not perms.avatar:
                return None
            return request.build_absolute_uri(perms.avatar.url)

        out = [
            {'id': u.id,
             'full_name': f'{u.first_name} {u.last_name}'.strip() or u.username,
             'avatar': _avatar(u)}
            for u in qs
        ]
        return Response(out)

    @action(detail=True, methods=['get', 'post'], url_path='members')
    def members(self, request, pk=None):
        """GET: lista membros. POST: adiciona membro."""
        agency = self.get_object()

        if request.method == 'GET':
            # Só lista usuários DE agência: exclui excluídos (soft-delete → aba
            # "Excluídos") e contas internas (staff/superusuário) — se um membro
            # virou interno, ele deixa de ser da agência e some daqui.
            members = agency.members.select_related('user', 'user__permissions').exclude(
                user__permissions__is_deleted=True).exclude(
                user__is_staff=True).exclude(user__is_superuser=True).all()
            def _avatar(u):
                # Mesma foto que o resto do sistema mostra (UserPermissions.avatar),
                # absoluta para o front carregar pelo MediaImg.
                av = getattr(getattr(u, 'permissions', None), 'avatar', None)
                return request.build_absolute_uri(av.url) if av else None
            def _cpf(u):
                # O CPF vem junto porque a tela de editar PRECISA saber se a conta
                # já tem um: sem ele o back recusa qualquer troca de nome/e-mail
                # (é o CPF que diz de quem é a conta), e o pop-up tinha de pedi-lo.
                from fornecedores.normalize import format_cpf
                doc = getattr(getattr(u, 'permissions', None), 'cpf', '') or ''
                return format_cpf(doc) if doc else ''
            return Response([{
                'id':         m.id,
                'user_id':    m.user.id,
                'avatar':     _avatar(m.user),
                'cpf':        _cpf(m.user),
                'email':      m.user.email,
                'first_name': m.user.first_name,
                'last_name':  m.user.last_name,
                'full_name':  f'{m.user.first_name} {m.user.last_name}'.strip() or m.user.email,
                'is_staff':   m.user.is_staff,
                'is_active':  m.user.is_active,
                'role':       m.role,
                'added_at':   m.added_at,
            } for m in members])

        # POST — adiciona membro por user_id ou email
        return self._add_member(request, agency)

    def _add_member(self, request, agency):
        role    = request.data.get('role', 'operator')
        user_id = request.data.get('user_id')
        email   = request.data.get('email', '').strip().lower()

        if user_id:
            user = User.objects.filter(pk=user_id).first()
        elif email:
            user = User.objects.filter(email__iexact=email).first()
        else:
            return Response({'error': 'Informe user_id ou email.'}, status=400)

        if not user:
            return Response({'error': 'Usuário não encontrado.'}, status=404)
        # A-08: o cadastro de membros exige só `agencies_edit` e aceita user_id/
        # email arbitrários. Membro de agência é informativo (não concede acesso),
        # mas mesmo assim NÃO deixamos anexar contas privilegiadas (staff/super)
        # por ID arbitrário — só um superusuário pode fazer isso. Evita usar a rota
        # para referenciar/vincular contas admin sem uma permissão forte.
        if (user.is_staff or user.is_superuser) and not request.user.is_superuser:
            return Response({'error': 'Você não tem permissão para adicionar este usuário.'}, status=403)
        if agency.members.filter(user=user).exists():
            return Response({'error': 'Usuário já pertence a esta agência.'}, status=400)
        m = AgencyMember.objects.create(agency=agency, user=user, role=role)
        # Anexar um usuário EXISTENTE faz ele ASSUMIR as permissões de agência:
        # se era conta interna (staff/superusuário), rebaixa para usuário comum e
        # aplica o perfil "padrão de agência". Só um superusuário chega aqui com uma
        # conta interna (A-08); e nunca rebaixa a si mesmo (evita se trancar fora).
        if request.data.get('apply_agency_profile'):
            from config_api.models import PermissionProfile
            from users_api.permissions import apply_profile
            if (user.is_superuser or user.is_staff) and user.pk != request.user.pk:
                user.is_superuser = False
                user.is_staff = False
                user.save(update_fields=['is_superuser', 'is_staff'])
            prof = PermissionProfile.objects.filter(is_agency_default=True, is_deleted=False).first()
            if prof and not user.is_superuser:
                apply_profile(user, prof)   # agora aplica (não é mais superusuário)
        return Response({'id': m.id, 'email': user.email,
                         'full_name': f'{user.first_name} {user.last_name}'.strip() or user.email,
                         'role': m.role, 'is_active': user.is_active}, status=201)

    # PATCH (alterar papel, ex.: tornar admin da agência) e DELETE (remover da
    # agência) na MESMA rota members/<id>. Precisam ficar numa única @action —
    # dois @action com o mesmo url_path geram padrões duplicados e um dos métodos
    # cai em 405 (o router usa o primeiro que casa a URL).
    @action(detail=True, methods=['patch', 'delete'], url_path=r'members/(?P<member_id>\d+)',
            permission_classes=[IsAdminUser])
    def member_detail(self, request, pk=None, member_id=None):
        agency = self.get_object()
        try:
            m = agency.members.get(id=member_id)
        except AgencyMember.DoesNotExist:
            return Response({'error': 'Membro não encontrado.'}, status=404)
        if request.method == 'DELETE':
            m.delete()
            return Response(status=status.HTTP_204_NO_CONTENT)
        if 'role' in request.data:
            if request.data['role'] not in {c[0] for c in AgencyMember.ROLE_CHOICES}:
                return Response({'error': 'Função inválida.'}, status=400)
            m.role = request.data['role']
            m.save(update_fields=['role'])
        return Response({'id': m.id, 'role': m.role})
