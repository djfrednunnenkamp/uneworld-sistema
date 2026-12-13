import io
import re
from datetime import datetime, time, timedelta
import os
import zipfile
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.core.validators import validate_email
from django.db.models import F, Q
from django.http import FileResponse, Http404
from django.utils import timezone
from django.utils.crypto import get_random_string
from django.views.decorators.csrf import csrf_exempt
from rest_framework import viewsets, status
from rest_framework.authentication import SessionAuthentication
from rest_framework.decorators import (action, api_view, authentication_classes,
                                       permission_classes, throttle_classes)
from rest_framework.permissions import IsAuthenticated, AllowAny
from rest_framework.response import Response
from rest_framework.parsers import JSONParser, MultiPartParser, FormParser

from core.file_cleanup import delete_fieldfile
from core.nomesDeDownload import nome_de_arquivo_do_drive
from core.throttling import LinkPublicoSenhaRateThrottle
from core.pagination import StandardResultsPagination
from itineraries import blank_office, onlyoffice
from users_api.permissions import RequirePermission, has_any_perm

# Content-Types que é SEGURO servir inline (o navegador renderiza sem executar
# script). Qualquer outra coisa é baixada como attachment/octet-stream. A decisão
# vem dos BYTES reais do arquivo, nunca do mime_type declarado no upload.
from core.tipo_de_arquivo import tipo_seguro
from .models import DriveNode, DriveNodeVersion
from .serializers import DriveNodeSerializer, _user_label


def _validade(dados):
    """(quando_expira, erro) a partir do que a tela mandou.

    Dois jeitos de dizer a mesma coisa, porque as duas perguntas aparecem na
    vida real: "quero que valha por 10 dias" (`dias`) e "quero que acabe no dia
    10/11" (`ate`, data ISO). Nenhum dos dois = sem prazo, que é o padrão.
    A data vence o prazo em dias quando os dois vêm juntos: ela é a mais
    específica das duas."""
    from django.utils.dateparse import parse_date, parse_datetime

    ate = str(dados.get('ate') or '').strip()
    if ate:
        # Só a data (sem hora): vale até o FIM daquele dia. Sem isto, "até 10/11"
        # morreria à meia-noite do dia 10 — um dia a menos do que se quis dizer.
        # (O `parse_datetime` do Django aceita data pura e devolve 00:00, então a
        # distinção tem de ser feita AQUI, olhando se veio hora junto.)
        so_data = 'T' not in ate and ' ' not in ate
        quando = None if so_data else parse_datetime(ate)
        if quando is None:
            dia = parse_date(ate[:10])
            if dia is None:
                return None, 'Data de validade inválida.'
            quando = datetime.combine(dia, time.max)
        if timezone.is_naive(quando):
            quando = timezone.make_aware(quando, timezone.get_current_timezone())
        if quando <= timezone.now():
            return None, 'A data de validade já passou.'
        if quando > timezone.now() + timedelta(days=3650):
            return None, 'Prazo máximo: 10 anos. Deixe em branco para não expirar.'
        return quando, None

    bruto = dados.get('dias')
    if bruto in (None, '', 0, '0'):
        return None, None
    try:
        dias = int(bruto)
    except (TypeError, ValueError):
        return None, 'Prazo inválido.'
    if dias < 0:
        return None, 'O prazo não pode ser negativo.'
    if dias > 3650:
        return None, 'Prazo máximo: 3650 dias (10 anos). Deixe em branco para não expirar.'
    return (timezone.now() + timedelta(days=dias)) if dias else None, None


def _prazo_texto(quando):
    """Como o prazo aparece no histórico."""
    if not quando:
        return 'sem prazo'
    from django.utils import timezone as tz
    return 'expira em ' + tz.localtime(quando).strftime('%d/%m/%Y %H:%M')


def _url_publica(request, link):
    """O endereço que se copia e manda para fora.

    Aponta para a PÁGINA do front (`/p/<token>`), não para o arquivo cru: quem
    recebe vê o documento numa tela com a marca da operadora e um botão de
    baixar, em vez de um download seco. O arquivo em si continua saindo por
    `/api/drive/p/<token>/`, que a página usa por baixo.

    Sai de FRONTEND_URL porque o link vai viver longe daqui — num WhatsApp, num
    e-mail — e o host da API pode nem ser o mesmo do site."""
    base = (getattr(settings, 'FRONTEND_URL', '') or '').rstrip('/')
    if not base:
        return request.build_absolute_uri(f'/p/{link.token}')
    return f'{base}/p/{link.token}'


def _link_publico_ativo(token, pasta=False):
    """O link vivo daquele token, ou None. Uma função só para as rotas públicas
    concordarem sobre o que é um link válido.

    `pasta=True` aceita também o link de uma PASTA — é o que o combo
    pré-viagem manda por e-mail: vários PDFs num endereço só. Quem espera
    arquivo continua recusando pasta (e vice-versa), porque servir os bytes de
    uma pasta não quer dizer nada."""
    from .models import DrivePublicLink
    link = (DrivePublicLink.objects.select_related('node')
            .filter(token=token, revoked_at__isnull=True).first())
    if link is None or not link.ativo:
        return None
    node = link.node
    if node.kind == 'folder':
        return link if pasta else None
    if node.kind != 'file' or not node.file:
        return None
    return link


#: O cookie que diz "esta pessoa já provou a senha DESTE link". Um por link:
#: provar a senha de um não pode abrir o outro.
def _nome_do_cookie(token):
    return f'up_{token[:10]}'


#: Quanto tempo a prova vale. Doze horas cobre o dia de trabalho de quem
#: recebeu o material e evita que um computador emprestado siga aberto amanhã.
HORAS_DA_PROVA = 12


def _assinador():
    from django.core.signing import TimestampSigner
    return TimestampSigner(salt='drive.link.publico')


def _exigencias(link):
    """O que ESTE link pede na porta, como uma marca curta: 's' de senha, 'i'
    de identificação do guia, '' quando não pede nada.

    A marca entra na prova (o cookie). Assim, quando a porta MUDA — o material
    do guia passou a pedir CPF, ou alguém pôs senha depois — a prova de ontem
    deixa de valer sozinha, em vez de continuar abrindo uma porta que hoje é
    outra. Sem isso, apertar a segurança de um link não teria efeito sobre
    quem já estava do lado de dentro.
    """
    return ('i' if link.exige_identificacao else '') + ('s' if link.exige_senha else '')


def liberou(request, link):
    """A pessoa já passou pela porta deste link?

    Sem porta, sim — o link é o que sempre foi. Com porta, só o cookie
    ASSINADO por nós vale: ele carrega o token E o que foi exigido, então um
    cookie forjado, copiado de outro link ou anterior ao aperto da porta não
    abre nada.

    QUEM ESTÁ LOGADO E JÁ PODE VER O ARQUIVO PASSA DIRETO. A porta existe para
    quem recebeu o endereço por fora — pedir o CPF do guia a quem acabou de
    montar o combo, dentro do sistema, é pedir o documento de outra pessoa para
    abrir o próprio arquivo: ninguém consegue. O teste de quem pode ver é o
    mesmo do Drive (`can_access`), então isso não abre nada que a pessoa já não
    pudesse abrir por lá.

    PARA ISTO FUNCIONAR, as rotas públicas de LEITURA declaram
    `SessionAuthentication` em vez de lista vazia. Com a lista vazia o DRF nem
    olha o cookie e `request.user` é sempre anônimo — a exceção acima existia
    no código e nunca acontecia no navegador. Só acontecia nos TESTES, que
    empurram o usuário com `force_authenticate` e por isso davam verde sobre um
    caminho que não existia (foi assim que o "Baixar tudo" chegou quebrado ao
    Fred, em 28/09/2026). São rotas GET: não há CSRF a cumprir, e quem chega
    sem sessão continua caindo na porta, como sempre.
    """
    usuario = getattr(request, 'user', None)
    if usuario is not None and getattr(usuario, 'is_authenticated', False) \
            and link.node.can_access(usuario):
        return True
    exigidas = _exigencias(link)
    if not exigidas:
        return True
    from django.core.signing import BadSignature, SignatureExpired
    bruto = request.COOKIES.get(_nome_do_cookie(link.token)) or ''
    if not bruto:
        return False
    try:
        valor = _assinador().unsign(bruto, max_age=HORAS_DA_PROVA * 3600)
    except (BadSignature, SignatureExpired):
        return False
    return valor == f'{link.token}|{exigidas}'


def _marcar_a_prova(resposta, link):
    """Grava a prova no navegador de quem passou pela porta."""
    from django.conf import settings
    resposta.set_cookie(
        _nome_do_cookie(link.token), _assinador().sign(f'{link.token}|{_exigencias(link)}'),
        max_age=HORAS_DA_PROVA * 3600, httponly=True, samesite='Lax',
        secure=not settings.DEBUG, path='/api/drive/p/')
    return resposta


def _pede_a_porta(link, errou=False):
    """A resposta de quem ainda não passou pela porta.

    401 e não 404: aqui o endereço EXISTE e a página precisa saber o que
    desenhar — o campo de senha, os campos de CPF e nascimento, ou os dois. O
    que não se diz é nada sobre o conteúdo: nem o nome da pasta, nem quantos
    arquivos há dentro, nem de que viagem é.

    `errou` diz apenas que a tentativa que acabou de chegar não passou — nunca
    QUAL campo não bateu. "O CPF existe, erre só a data" é meio caminho
    andado para quem está adivinhando.
    """
    return Response({
        'precisa_senha': link.exige_senha,
        'precisa_identificacao': link.exige_identificacao,
        'errou': errou,
    }, status=401)


def _itens_da_pasta_publica(node):
    """Os arquivos que um link de pasta mostra: os filhos diretos, vivos, na
    ordem da pasta. NÃO desce em subpastas — o link é de uma pasta montada para
    mandar (o combo), não de uma árvore inteira; descer entregaria mais do que
    quem criou o link viu na tela."""
    return [c for c in node.children.filter(kind='file', is_deleted=False).order_by('name')
            if c.file]


def zip_dos_arquivos_da_pasta(node):
    """Os arquivos de uma pasta num .zip, ou None quando não há nenhum.

    Mora aqui porque o Drive é o dono dos arquivos, e é usada por DOIS
    caminhos: o link público (o guia, que recebeu o endereço) e o botão "Baixar
    tudo" do combo (quem montou, que entra pela porta do voucher e pode nem ter
    permissão de Documentos). Duas montagens do mesmo zip acabariam divergindo
    — e a diferença só apareceria na mão de quem está viajando.

    Só os filhos DIRETOS, os mesmos que a tela lista: descer a árvore
    entregaria mais do que quem criou o link viu.
    """
    from urllib.parse import quote

    itens = _itens_da_pasta_publica(node)
    if not itens:
        return None
    buf = io.BytesIO()
    usados = set()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
        for c in itens:
            nome = _safe(nome_de_arquivo_do_drive(c))
            final, i = nome, 1
            while final in usados:
                base, ext = os.path.splitext(nome)
                final = f'{base} ({i}){ext}'; i += 1
            usados.add(final)
            try:
                with c.file.open('rb') as fh:
                    z.writestr(final, fh.read())
            except Exception:                                   # noqa: BLE001
                # Um arquivo ilegível não pode levar os outros cinco junto.
                continue
    buf.seek(0)
    resp = FileResponse(buf, as_attachment=True, content_type='application/zip')
    resp['Content-Disposition'] = f"attachment; filename*=UTF-8''{quote((node.name or 'arquivos') + '.zip')}"
    return resp


def _safe(name):
    """Nome seguro para entrada de zip: sem barras nem componentes de caminho."""
    return (name or 'arquivo').replace('/', '_').replace('\\', '_').strip() or 'arquivo'


def snapshot_version(node, user=None, name='', note='', max_keep=50):
    """Guarda uma cópia do conteúdo ATUAL do arquivo como uma versão do histórico.
    Chamar DEPOIS de gravar node.file. Poda mantendo as `max_keep` mais recentes."""
    if not node.file:
        return None
    try:
        fh = node.file.open('rb'); content = fh.read(); fh.close()
    except Exception:
        return None
    label = name or (_user_label(user) if user else '')
    v = DriveNodeVersion(
        node=node,
        edited_by=user if (user and getattr(user, 'is_authenticated', False)) else None,
        edited_by_name=label, note=note, file_size=len(content),
        doc_key=get_random_string(20))
    v.file.save(f'{node.id}.dat', ContentFile(content), save=True)
    # Poda versões antigas (guarda só as mais recentes).
    for old in list(node.versions.all()[max_keep:]):
        delete_fieldfile(old.file, 'versão antiga do Drive (poda)')
        old.delete()
    return v


def _breadcrumb(folder):
    crumb, node, seen = [], folder, 0
    while node is not None and seen < 100:
        crumb.insert(0, {'id': node.id, 'name': node.name})
        node = node.parent
        seen += 1
    return crumb


def aplicar_compartilhamento(node, dados, actor, de_quem=None):
    """QUEM PASSA A VER ESTE ITEM — a regra, num lugar só.

    `dados` aceita { shares: [{user, level}] } (level = view|comment|edit) e o
    formato antigo { user_ids: [...] } (tudo em 'view'). A lista é ABSOLUTA:
    quem não está nela deixa de ver.

    Devolve None quando deu certo, ou a `Response` de recusa. Usada pelo dono
    (action `share`) e pelo painel de Usuários, quando alguém com
    `users_files_share` compartilha o arquivo DE OUTRA PESSOA — daí o `de_quem`,
    que entra no log para o registro não parecer coisa do dono.
    """
    from django.contrib.auth.models import User
    raw = dados.get('shares')
    if raw is None:
        raw = [{'user': uid, 'level': 'view'} for uid in (dados.get('user_ids') or [])]
    wanted = {}
    for s in raw or []:
        uid = s.get('user') if isinstance(s, dict) else s
        lvl = (s.get('level') if isinstance(s, dict) else 'view') or 'view'
        if lvl not in ('view', 'comment', 'edit'):
            lvl = 'view'
        try:
            wanted[int(uid)] = lvl
        except (TypeError, ValueError):
            continue
    wanted.pop(node.owner_id, None)
    users = list(User.objects.filter(id__in=list(wanted.keys())))
    blocked = [u for u in users if not has_any_perm(u, 'documentos_receive')]
    if blocked:
        names = ', '.join(_user_label(u) for u in blocked)
        return Response({'error': f'Sem permissão para receber documentos compartilhados: {names}.'},
                        status=status.HTTP_400_BAD_REQUEST)
    before = set(node.shared_with.values_list('id', flat=True))
    node.shared_with.set(users)
    node.share_levels = {str(u.id): wanted[u.id] for u in users}
    node.save(update_fields=['share_levels'])
    # Rastro no log: com quem passou a ser compartilhado (mostra a lista atual).
    after = {u.id: u for u in users}
    if before != set(after.keys()):
        from audit.tracking import log_event
        LVL = {'view': 'ver', 'comment': 'comentar', 'edit': 'editar'}
        shared_desc = ', '.join(f'{_user_label(u)} ({LVL.get(wanted[uid], wanted[uid])})'
                                for uid, u in after.items()) or 'ninguém'
        mudancas = {'Compartilhado com': shared_desc}
        if de_quem:
            mudancas['Arquivo de'] = de_quem
        log_event('share', model_name='DriveNode',
                  model_label='Pasta' if node.kind == 'folder' else 'Documento',
                  object_id=node.id, object_repr=node.name, user=actor,
                  changes=mudancas)
    return None


class DriveNodeViewSet(viewsets.ModelViewSet):
    """Drive do usuário — pastas e arquivos, privados por padrão."""
    serializer_class   = DriveNodeSerializer
    permission_classes = [IsAuthenticated]
    parser_classes     = [JSONParser, MultiPartParser, FormParser]

    def get_permissions(self):
        # Cada ação exige a permissão de Documentos correspondente. "Ver" é a base;
        # criar/enviar/editar/compartilhar/excluir/apagar têm as suas. Superusuário
        # passa em qualquer uma (has_any_perm/RequirePermission já tratam isso).
        a = self.action
        if a == 'create':                     # criar PASTA — quem cria docs OU envia arquivos
            need = ('documentos_create', 'documentos_upload')
        elif a == 'create_blank':
            need = ('documentos_create',)
        elif a == 'upload':
            need = ('documentos_upload',)
        elif a in ('share', 'transfer'):
            need = ('documentos_share',)
        elif a == 'shareable_users':
            # A lista de "com quem dá para compartilhar" também serve ao painel
            # de Usuários › Arquivos, onde quem compartilha não é o dono.
            need = ('documentos_share', 'users_files_share')
        elif a == 'public_link':
            # Abrir um arquivo para a INTERNET é decisão de outro tamanho que
            # compartilhar com um colega — por isso permissão própria.
            need = ('documentos_public_link',)
        elif a == 'destroy':
            need = ('documentos_delete',)
        elif a == 'purge':
            need = ('documentos_purge',)
        elif a in ('update', 'partial_update', 'restore_version'):
            need = ('documentos_edit',)
        elif a in ('download', 'preview', 'thumb', 'details', 'history', 'history_data'):
            # Ler UM arquivo já identificado: quem entra pelo painel de Usuários
            # (users_files_view) chega aqui sem ter o Drive próprio liberado.
            # Quem pode ver o quê continua sendo decidido por `can_access`.
            need = ('documentos_view', 'users_files_view')
        else:
            # list/retrieve/config/restore…
            need = ('documentos_view',)
        return [IsAuthenticated(), RequirePermission(*need)()]

    def get_queryset(self):
        # Ações que mexem no próprio nó operam só sobre os do dono e FORA da lixeira
        # (item excluído não pode ser aberto/editado/baixado). A leitura de arquivos
        # compartilhados passa por can_access nas actions de download.
        #
        # O espaço DA EMPRESA entra aqui para quem pode vê-lo — mas ALCANÇAR o nó
        # não é poder mexer nele: toda ação de escrita passa por `_exigir_edicao`,
        # que exige ser o dono ou ter documentos_empresa_edit_any.
        qs = DriveNode.objects.filter(is_deleted=False)
        if has_any_perm(self.request.user, 'documentos_empresa_view'):
            return qs.filter(Q(owner=self.request.user) | Q(scope='empresa'))
        return qs.filter(owner=self.request.user)

    def _exigir_edicao(self, node):
        """None quando pode mexer; a resposta de recusa quando não.

        Ver e mexer são coisas diferentes no espaço comum: todo mundo com acesso
        enxerga tudo, mas mexer no que OUTRA pessoa subiu exige
        documentos_empresa_edit_any."""
        if node.can_edit(self.request.user):
            return None
        return Response(
            {'error': 'Este item foi enviado por outra pessoa. Você não tem permissão '
                      'para alterar arquivos dos outros nos Documentos da empresa.'},
            status=status.HTTP_403_FORBIDDEN)

    def _escopo_de_destino(self, request, folder):
        """(escopo, recusa) para quem está criando/enviando.

        O espaço nunca é escolha livre: dentro de uma pasta, é o dela — senão
        daria para injetar um arquivo "da empresa" dentro do Drive pessoal de
        outra pessoa, ou o contrário. Só na raiz a tela informa qual espaço está
        aberto, e aí a permissão do espaço comum é cobrada."""
        if folder is not None:
            escopo = folder.scope
        else:
            escopo = 'empresa' if request.data.get('scope') == 'empresa' else 'pessoal'
        if escopo == 'empresa' and not has_any_perm(request.user, 'documentos_empresa_upload'):
            return escopo, Response(
                {'error': 'Sem permissão para colocar arquivos nos Documentos da empresa.'},
                status=status.HTTP_403_FORBIDDEN)
        return escopo, None

    def _accessible_folder(self, parent_id):
        """Devolve a pasta se o usuário pode acessá-la, senão None."""
        if not parent_id:
            return None
        f = DriveNode.objects.filter(pk=parent_id, kind='folder', is_deleted=False).first()
        if f and f.can_access(self.request.user):
            return f
        return False   # explicit "not allowed / not found"

    def list(self, request):
        u = request.user
        # Lixeira: itens excluídos do dono. Mostra só as RAÍZES (pai não excluído):
        # excluir uma pasta manda o conteúdo junto, e ele aparece "dentro" dela — não
        # solto na lista. Ordena pelos excluídos mais recentes.
        if request.query_params.get('deleted'):
            qs = (DriveNode.objects.filter(owner=u, is_deleted=True)
                  .filter(Q(parent__isnull=True) | Q(parent__is_deleted=False))
                  .select_related('owner').prefetch_related('shared_with__permissions', 'public_links')
                  .order_by('-deleted_at'))
            return Response({'breadcrumb': [], 'folder': None, 'trash': True,
                             'nodes': DriveNodeSerializer(qs, many=True, context={'request': request}).data})
        if request.query_params.get('shared'):
            qs = (DriveNode.objects.filter(shared_with=u, is_deleted=False)
                  .select_related('owner').prefetch_related('shared_with__permissions', 'public_links').distinct())
            return Response({'breadcrumb': [], 'folder': None, 'shared': True,
                             'nodes': DriveNodeSerializer(qs, many=True, context={'request': request}).data})
        # Espaço DA EMPRESA: a raiz é comum a todo mundo — não é "os meus da
        # empresa", é tudo o que está lá, de quem quer que seja.
        empresa = request.query_params.get('scope') == 'empresa'
        if empresa and not has_any_perm(u, 'documentos_empresa_view'):
            return Response({'error': 'Sem permissão para ver os Documentos da empresa.'},
                            status=status.HTTP_403_FORBIDDEN)

        parent_id = request.query_params.get('parent') or None
        folder = self._accessible_folder(parent_id)
        if folder is False:
            return Response({'error': 'Pasta não encontrada.'}, status=status.HTTP_404_NOT_FOUND)
        if folder is not None:
            # Dentro de uma pasta, quem manda é o espaço DELA: assim não dá para
            # pedir ?scope=empresa apontando para uma pasta pessoal de outro.
            empresa = folder.scope == 'empresa'
        children = (folder.children.filter(is_deleted=False) if folder
                    else DriveNode.objects.filter(scope='empresa', parent__isnull=True, is_deleted=False) if empresa
                    else DriveNode.objects.filter(owner=u, scope='pessoal', parent__isnull=True, is_deleted=False))
        children = children.select_related('owner').prefetch_related('shared_with__permissions', 'public_links')
        return Response({
            'breadcrumb': _breadcrumb(folder),
            'folder': ({'id': folder.id, 'name': folder.name, 'is_owner': folder.owner_id == u.id} if folder else None),
            'scope': 'empresa' if empresa else 'pessoal',
            # O que a tela precisa para decidir se mostra "Novo": no espaço comum
            # a régua é outra (documentos_empresa_upload), e ela não pode adivinhar.
            'can_upload': bool(has_any_perm(u, 'documentos_empresa_upload') if empresa
                               else has_any_perm(u, 'documentos_upload', 'documentos_create')),
            'nodes': DriveNodeSerializer(children, many=True, context={'request': request}).data,
        })

    def create(self, request, *args, **kwargs):
        """Cria uma PASTA. { name, parent? }"""
        name = (request.data.get('name') or 'Nova pasta').strip()[:255]
        folder = self._accessible_folder(request.data.get('parent'))
        if folder is False:
            return Response({'error': 'Pasta inválida.'}, status=status.HTTP_400_BAD_REQUEST)
        # O espaço vem da pasta-mãe (nada de item da empresa dentro de pasta
        # pessoal, nem o contrário) ou do que a tela pediu, na raiz.
        escopo, recusa = self._escopo_de_destino(request, folder)
        if recusa:
            return recusa
        node = DriveNode.objects.create(owner=request.user, kind='folder', name=name,
                                        parent=folder or None, scope=escopo)
        return Response(DriveNodeSerializer(node, context={'request': request}).data, status=status.HTTP_201_CREATED)

    @action(detail=False, methods=['post'], parser_classes=[MultiPartParser, FormParser])
    def upload(self, request):
        """Upload de arquivo(s). multipart: file (um ou vários), parent?"""
        folder = self._accessible_folder(request.data.get('parent'))
        if folder is False:
            return Response({'error': 'Pasta inválida.'}, status=status.HTTP_400_BAD_REQUEST)
        escopo, recusa = self._escopo_de_destino(request, folder)
        if recusa:
            return recusa
        files = request.FILES.getlist('file') or ([request.FILES['file']] if 'file' in request.FILES else [])
        if not files:
            return Response({'error': 'Nenhum arquivo enviado.'}, status=status.HTTP_400_BAD_REQUEST)
        # Sem "enviar não-Office", só Word/Excel/PowerPoint. Qualquer outro tipo
        # (imagem, PDF, zip…) exige documentos_upload_any.
        if not has_any_perm(request.user, 'documentos_upload_any'):
            blocked = [f.name for f in files if onlyoffice.office_document_type(f.name) not in ('word', 'cell', 'slide')]
            if blocked:
                return Response({'error': 'Você só pode enviar Word, Excel ou PowerPoint. '
                                          'Sem permissão para enviar outros tipos (imagem, PDF, zip…).'},
                                status=status.HTTP_403_FORBIDDEN)
        # Limite de armazenamento: não deixa passar do teto definido para o usuário.
        from .usage import would_exceed
        incoming = sum(getattr(f, 'size', 0) or 0 for f in files)
        if would_exceed(request.user, incoming):
            return Response({'error': 'Limite de armazenamento atingido. Libere espaço ou peça '
                                      'um limite maior ao administrador.'},
                            status=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE)
        created = []
        for f in files:
            node = DriveNode(owner=request.user, kind='file', parent=folder or None, scope=escopo,
                             name=f.name,
                             file_size=getattr(f, 'size', 0) or 0,
                             mime_type=getattr(f, 'content_type', '') or '')
            node.file.save(f.name, f, save=False)
            node.save()
            if onlyoffice.office_document_type(node.name or ''):
                snapshot_version(node, user=request.user, note='Enviado')
            from audit.files import log_file_event
            log_file_event('upload', file=node.file, model_name='DriveNode', model_label='Documento',
                           object_id=node.id, object_repr=node.name, user=request.user,
                           original_name=nome_de_arquivo_do_drive(node),
                           mime=node.mime_type, size=node.file_size)
            created.append(node)
        return Response(DriveNodeSerializer(created, many=True, context={'request': request}).data,
                        status=status.HTTP_201_CREATED)

    @action(detail=False, methods=['post'], url_path='create_blank')
    def create_blank(self, request):
        """Cria um documento Office EM BRANCO (Word/Excel/PowerPoint) já no Drive,
        pronto para editar no navegador. body: { parent?, kind, name? }.
        kind = word|cell|slide."""
        kind = request.data.get('kind')
        ext = blank_office.KIND_EXT.get(kind)
        if not ext:
            return Response({'error': 'Tipo inválido (use word, cell ou slide).'}, status=status.HTTP_400_BAD_REQUEST)
        folder = self._accessible_folder(request.data.get('parent'))
        if folder is False:
            return Response({'error': 'Pasta inválida.'}, status=status.HTTP_400_BAD_REQUEST)
        default = {'word': 'Documento', 'cell': 'Planilha', 'slide': 'Apresentação'}[kind]
        name = (request.data.get('name') or '').strip() or default
        if not name.lower().endswith('.' + ext):
            name = f'{name}.{ext}'
        escopo, recusa = self._escopo_de_destino(request, folder)
        if recusa:
            return recusa
        content = blank_office.blank_file(kind)
        from .usage import would_exceed
        if would_exceed(request.user, len(content)):
            return Response({'error': 'Limite de armazenamento atingido. Libere espaço ou peça '
                                      'um limite maior ao administrador.'},
                            status=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE)
        node = DriveNode(owner=request.user, kind='file', parent=folder or None, scope=escopo,
                         name=name, file_size=len(content))
        node.file.save(f'novo.{ext}', ContentFile(content), save=False)
        node.save()
        snapshot_version(node, user=request.user, note='Criado')
        from audit.files import log_file_event
        log_file_event('create', file=node.file, model_name='DriveNode', model_label='Documento',
                       object_id=node.id, object_repr=node.name, user=request.user,
                       original_name=nome_de_arquivo_do_drive(node),
                       mime=node.mime_type, size=node.file_size)
        return Response(DriveNodeSerializer(node, context={'request': request}).data,
                        status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['get'], url_path='config')
    def config(self, request, pk=None):
        """Config assinada para abrir o arquivo no editor OnlyOffice no navegador."""
        node = DriveNode.objects.filter(pk=pk, kind='file').first()
        if node is None or not node.file:
            raise Http404
        if not node.can_access(request.user):
            return Response({'detail': 'Sem permissão.'}, status=status.HTTP_403_FORBIDDEN)
        if not onlyoffice.is_configured():
            return Response({'detail': 'Editor OnlyOffice não configurado.'}, status=status.HTTP_409_CONFLICT)
        # Nível de acesso: o DONO edita se tiver documentos_edit; quem recebeu o
        # compartilhamento usa o NÍVEL concedido (ver / comentar / editar).
        if node.owner_id == request.user.id:
            can_edit = has_any_perm(request.user, 'documentos_edit')
            can_comment = can_edit
        else:
            level = node.share_level_for(request.user)
            can_edit = (level == 'edit')
            can_comment = (level in ('edit', 'comment'))
        try:
            file_url = (onlyoffice.ds_file_url('/api/drive/oo-download/', {'t': 'node', 'id': node.id})
                        or node.file.url)
            return Response(onlyoffice.build_editor_config(
                doc_key=f'drive{node.id}', edit_key=node.edit_key,
                fname=node.name or node.file.name, file_url=file_url,
                callback_url=f'/api/drive/{node.id}/callback/',
                user=request.user, user_can_edit=can_edit, can_comment=can_comment,
                allow_download=False))   # Drive: tudo fica virtual, sem baixar
        except ValueError as e:
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)

    def partial_update(self, request, *args, **kwargs):
        """Renomear ({name}) e/ou mover ({parent})."""
        node = self.get_object()
        recusa = self._exigir_edicao(node)
        if recusa:
            return recusa
        old_name = node.name
        renamed = moved = False
        if 'name' in request.data:
            new_name = (request.data.get('name') or node.name).strip()[:255] or node.name
            if new_name != node.name:
                renamed = True
            node.name = new_name
        if 'parent' in request.data:
            new_parent = self._accessible_folder(request.data.get('parent'))
            if new_parent is False:
                return Response({'error': 'Pasta de destino inválida.'}, status=status.HTTP_400_BAD_REQUEST)
            # Evita mover uma pasta para dentro dela mesma / de um descendente.
            p, seen = new_parent, 0
            while p is not None and seen < 100:
                if p.id == node.id:
                    return Response({'error': 'Não é possível mover para dentro da própria pasta.'},
                                    status=status.HTTP_400_BAD_REQUEST)
                p = p.parent; seen += 1
            if (node.parent_id or None) != ((new_parent.id if new_parent else None)):
                moved = True
            node.parent = new_parent or None
        node.save()
        # Rastro no log: renomear e mover são ações distintas que o usuário espera ver.
        if renamed or moved:
            from audit.tracking import log_event
            label = 'Pasta' if node.kind == 'folder' else 'Documento'
            if renamed:
                log_event('rename', model_name='DriveNode', model_label=label,
                          object_id=node.id, object_repr=node.name, user=request.user,
                          changes={'Nome': {'antes': old_name, 'depois': node.name}})
            if moved:
                dest = node.parent.name if node.parent else 'Meus arquivos (raiz)'
                log_event('update', model_name='DriveNode', model_label=label,
                          object_id=node.id, object_repr=f'{node.name} → {dest}', user=request.user,
                          changes={'Movido para': dest})
        return Response(DriveNodeSerializer(node, context={'request': request}).data)

    def destroy(self, request, *args, **kwargs):
        # SOFT delete: manda o nó (e a subárvore) para a lixeira. Nada é apagado do
        # disco agora — o expurgo automático faz isso 30 dias depois. Dá pra restaurar.
        node = self.get_object()
        recusa = self._exigir_edicao(node)
        if recusa:
            return recusa
        from audit.tracking import log_event
        from . import trash
        trash.soft_delete(node)
        from dashboard.signals import broadcast_drive
        broadcast_drive()   # soft-delete usa bulk_update → sem signal automático
        log_event('delete', model_name='DriveNode',
                  model_label='Pasta' if node.kind == 'folder' else 'Documento',
                  object_id=node.id, object_repr=node.name, user=request.user)
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=True, methods=['post'])
    def restore(self, request, pk=None):
        """Tira o item (e a subárvore) da lixeira. Só o dono, e só o que está lá."""
        node = DriveNode.objects.filter(owner=request.user, pk=pk, is_deleted=True).first()
        if not node:
            return Response({'error': 'Item não encontrado na lixeira.'}, status=status.HTTP_404_NOT_FOUND)
        from audit.tracking import log_event
        from . import trash
        trash.restore(node)
        log_event('restore', model_name='DriveNode',
                  model_label='Pasta' if node.kind == 'folder' else 'Documento',
                  object_id=node.id, object_repr=node.name, user=request.user)
        return Response(DriveNodeSerializer(node, context={'request': request}).data)

    @action(detail=True, methods=['delete'], url_path='purge')
    def purge(self, request, pk=None):
        """Apaga DE VEZ um item da lixeira, antes dos 30 dias. Requer documentos_purge
        (só o dono, e só o que está na lixeira). Leva arquivos + subárvore junto."""
        node = DriveNode.objects.filter(owner=request.user, pk=pk, is_deleted=True).first()
        if not node:
            return Response({'error': 'Item não encontrado na lixeira.'}, status=status.HTTP_404_NOT_FOUND)
        from audit.tracking import log_event
        from . import trash
        log_event('purge', model_name='DriveNode',
                  model_label='Pasta' if node.kind == 'folder' else 'Documento',
                  object_id=node.id, object_repr=node.name, user=request.user)
        trash.delete_subtree_files(node)
        node.delete()   # cascata do banco leva os descendentes
        return Response(status=status.HTTP_204_NO_CONTENT)

    def _delete_files(self, node):
        """Apaga os arquivos físicos do nó e descendentes (best-effort)."""
        stack = [node]
        while stack:
            n = stack.pop()
            stack.extend(list(n.children.all()))
            delete_fieldfile(n.file, 'arquivo do Drive')
            delete_fieldfile(n.thumb, 'miniatura do Drive')
            for v in n.versions.all():
                delete_fieldfile(v.file, 'versão do Drive')
                delete_fieldfile(v.changes_file, 'diff de versão do Drive')

    @action(detail=False, methods=['get'], url_path='shareable_users')
    def shareable_users(self, request):
        """Usuários para os seletores de compartilhar/transferir. Requer
        documentos_share (via get_permissions), exceto o próprio, ativos.
        ?perm=view → quem pode USAR o Drive (documentos_view) — para TRANSFERIR a
        propriedade. Padrão → quem pode RECEBER compartilhamentos (documentos_receive).

        `?q=` procura no servidor (nome, sobrenome, username, e-mail; ignora
        acento e caixa) e a resposta é PAGINADA:
        `{count, next, previous, results:[{id, full_name, username, email, avatar_url}]}`.
        Antes vinha todo mundo de uma vez e era o navegador que filtrava — com a
        base cheia, abrir o pop-up de compartilhar travava a tela.

        O padrão continua em 200 por página (`StandardResultsPagination`, o mesmo
        das outras listagens) de propósito: a tela atual ainda filtra no
        navegador o que recebe, e cortar em 20 sumiria com gente do seletor sem
        avisar. Quem manda `q`/`page_size` já busca no servidor."""
        from django.contrib.auth.models import User
        need = 'documentos_view' if request.query_params.get('perm') == 'view' else 'documentos_receive'
        qs = (User.objects.filter(is_active=True)
              .filter(Q(is_superuser=True) | Q(**{f'permissions__{need}': True}))
              .exclude(id=request.user.id).distinct().order_by('username'))
        q = (request.query_params.get('q') or '').strip()
        if q:
            from users_api.views import _busca_do_seletor   # a mesma busca do seletor de usuário
            qs = _busca_do_seletor(qs, q)
        paginacao = StandardResultsPagination()
        pagina = paginacao.paginate_queryset(qs.select_related('permissions'), request, view=self)
        out = [{'id': u.id, 'full_name': (f'{u.first_name} {u.last_name}'.strip() or u.username),
                'username': u.username, 'email': u.email,
                'avatar_url': (u.permissions.avatar.url if getattr(u, 'permissions', None) and u.permissions.avatar else None)}
               for u in pagina]
        return paginacao.get_paginated_response(out)

    @action(detail=True, methods=['post'])
    def share(self, request, pk=None):
        """Compartilha o nó. body: { shares: [{user, level}] } (level = view|comment|edit)
        ou { user_ids: [...] } (compat, level 'view'). Só o dono, e só com quem tem
        permissão de RECEBER compartilhamentos (documentos_receive)."""
        node = self.get_object()
        erro = aplicar_compartilhamento(node, request.data, request.user)
        if erro:
            return erro
        return Response(DriveNodeSerializer(node, context={'request': request}).data)

    @action(detail=True, methods=['post'])
    def transfer(self, request, pk=None):
        """Transfere a PROPRIEDADE do nó (e de toda a subárvore) para outro usuário.
        Só o dono; o alvo precisa poder usar o Drive (documentos_view). O item vai
        para a RAIZ do novo dono (aparece em "Meus arquivos" dele). O dono ANTIGO NÃO
        perde o acesso: vira colaborador com EDIÇÃO (vê em "Compartilhados")."""
        node = self.get_object()   # get_queryset garante que é do dono e fora da lixeira
        from django.contrib.auth.models import User
        from . import trash
        from dashboard.signals import broadcast_drive
        target = User.objects.filter(id=request.data.get('user_id')).first()
        if not target or target.id == node.owner_id:
            return Response({'error': 'Escolha um usuário válido (diferente do dono atual).'},
                            status=status.HTTP_400_BAD_REQUEST)
        if not has_any_perm(target, 'documentos_view'):
            return Response({'error': f'{_user_label(target)} não tem acesso ao Meus Documentos.'},
                            status=status.HTTP_400_BAD_REQUEST)
        old_owner = request.user
        old_owner_id = node.owner_id
        nodes = trash._subtree(node)
        for n in nodes:
            n.owner = target
        DriveNode.objects.bulk_update(nodes, ['owner'])   # muda o dono da subárvore
        # O novo dono sai dos "compartilhados" (agora é dono) e o item vai pra raiz dele;
        # o dono ANTIGO entra como colaborador com nível EDITAR.
        node.shared_with.remove(target)
        node.shared_with.add(old_owner)
        levels = node.share_levels if isinstance(node.share_levels, dict) else {}
        levels.pop(str(target.id), None)
        levels[str(old_owner_id)] = 'edit'
        node.share_levels = levels
        node.parent = None
        node.save(update_fields=['parent', 'share_levels'])
        broadcast_drive()   # bulk_update não dispara signal
        from audit.tracking import log_event
        log_event('transfer', model_name='DriveNode',
                  model_label='Pasta' if node.kind == 'folder' else 'Documento',
                  object_id=node.id, object_repr=f'{node.name} → {_user_label(target)}', user=request.user,
                  changes={'Novo dono': _user_label(target), 'Dono anterior': _user_label(old_owner)})
        return Response({'ok': True, 'new_owner': _user_label(target)})

    @action(detail=True, methods=['post', 'delete'], url_path='public-link')
    def public_link(self, request, pk=None):
        """Liga (POST) ou desliga (DELETE) o endereço público deste arquivo.

        Só o DONO: `get_queryset` já limita a isso, e é a mesma régua do
        compartilhamento interno. Ligar duas vezes devolve o MESMO endereço — o
        botão é "copiar o link", não "gerar mais um" —, mas religar depois de
        desligar cria um token novo, para o endereço antigo não voltar a valer.
        """
        node = self.get_object()
        if node.kind not in ('file', 'folder'):
            return Response({'error': 'Só arquivo ou pasta têm link público.'},
                            status=status.HTTP_400_BAD_REQUEST)
        # Abrir para a internet é decisão de quem RESPONDE pelo arquivo. No espaço
        # da empresa, poder mexer no arquivo do outro não inclui expô-lo para fora.
        if node.owner_id != request.user.id:
            return Response({'error': 'Só quem enviou o arquivo pode criar um link externo dele.'},
                            status=status.HTTP_403_FORBIDDEN)

        from .models import DrivePublicLink
        from audit.tracking import log_event
        # Um link EXPIRADO conta como encerrado: cria-se outro, com token novo.
        # Reaproveitá-lo faria um endereço que já circulou e morreu voltar a
        # abrir o arquivo — a mesma surpresa que religar um desligado traria.
        atual = next((l for l in node.public_links.filter(revoked_at__isnull=True) if not l.expirado), None)

        if request.method == 'DELETE':
            # Desliga TODOS os ativos, não só o primeiro. A action nunca cria dois,
            # mas um script de manutenção ou uma corrida podem — e "desliguei o
            # link" tem de significar que NENHUM endereço daquele arquivo abre.
            quantos = node.public_links.filter(revoked_at__isnull=True).update(revoked_at=timezone.now())
            if quantos:
                log_event('update', model_name='DriveNode', model_label='Documento',
                          object_id=node.id, object_repr=node.name, user=request.user,
                          changes={'Link público': 'desligado'})
            return Response({'ok': True, 'url': None})

        # Prazo OPCIONAL, em dias. Ausente/0/vazio = para sempre, que é o padrão:
        # um link que morre sozinho sem ninguém ter pedido é pior do que um que
        # fica — quem mandou o endereço descobre pelo cliente que parou de valer.
        expira, erro = _validade(request.data)
        if erro:
            return Response({'error': erro}, status=status.HTTP_400_BAD_REQUEST)

        if atual:
            # Já existe: o endereço é o mesmo (o botão é "copiar", não "gerar
            # outro"), mas o prazo pode ser mudado a qualquer momento.
            if atual.expires_at != expira:
                antes = atual.expires_at
                atual.expires_at = expira
                atual.save(update_fields=['expires_at'])
                log_event('update', model_name='DriveNode', model_label='Documento',
                          object_id=node.id, object_repr=node.name, user=request.user,
                          changes={'Prazo do link público': f'{_prazo_texto(antes)} → {_prazo_texto(expira)}'})
        else:
            atual = DrivePublicLink.objects.create(node=node, created_by=request.user, expires_at=expira)
            # Quem abriu o arquivo para fora, e quando. Sem isto, um vazamento
            # por link não teria autor no histórico.
            log_event('update', model_name='DriveNode', model_label='Documento',
                      object_id=node.id, object_repr=node.name, user=request.user,
                      changes={'Link público': f'ligado ({_prazo_texto(expira)}) — qualquer pessoa com o endereço abre o arquivo'})
        return Response({'ok': True, 'url': _url_publica(request, atual), 'opens': atual.opens,
                         'expires_at': atual.expires_at})

    @action(detail=True, methods=['get'])
    def download(self, request, pk=None):
        return self._serve(pk, request, inline=False)

    @action(detail=True, methods=['get'])
    def preview(self, request, pk=None):
        return self._serve(pk, request, inline=True)

    # ── Histórico NATIVO do OnlyOffice (realce das mudanças dentro do documento) ──
    @action(detail=True, methods=['get'], url_path='history')
    def history(self, request, pk=None):
        """Lista de versões no formato do refreshHistory do OnlyOffice."""
        node = DriveNode.objects.filter(pk=pk, kind='file').first()
        if node is None:
            raise Http404
        if not node.can_access(request.user):
            return Response({'error': 'Sem permissão.'}, status=status.HTTP_403_FORBIDDEN)
        from django.utils import timezone
        vers = list(node.versions.all().order_by('created_at', 'id'))   # mais antiga → mais nova
        history = []
        for idx, v in enumerate(vers, start=1):
            entry = {
                'created': timezone.localtime(v.created_at).strftime('%Y-%m-%d %H:%M:%S'),
                'key': v.doc_key or f'drive{node.id}ver{v.id}',
                'user': {'id': str(v.edited_by_id or ''), 'name': v.edited_by_name or 'Alguém'},
                'version': idx,
                'id': v.id,   # extra (o OnlyOffice ignora) — o front usa p/ restaurar
            }
            if v.changes_json:
                entry['changes'] = v.changes_json
                entry['serverVersion'] = v.server_version or ''
            history.append(entry)
        return Response({'currentVersion': len(vers), 'history': history})

    @action(detail=True, methods=['get'], url_path='history_data')
    def history_data(self, request, pk=None):
        """Dados de uma versão (setHistoryData do OnlyOffice): url + changesUrl +
        previous, tudo assinado com JWT. O DS usa isso para realçar as mudanças."""
        node = DriveNode.objects.filter(pk=pk, kind='file').first()
        if node is None:
            raise Http404
        if not node.can_access(request.user):
            return Response({'error': 'Sem permissão.'}, status=status.HTTP_403_FORBIDDEN)
        vers = list(node.versions.all().order_by('created_at', 'id'))
        try:
            n = int(request.query_params.get('version'))
        except (TypeError, ValueError):
            n = 0
        if n < 1 or n > len(vers):
            return Response({'error': 'Versão inválida.'}, status=status.HTTP_400_BAD_REQUEST)
        v = vers[n - 1]
        ext = os.path.splitext(node.name or node.file.name)[1].lower().lstrip('.')
        def _ver_url(fieldfile, vid, scope='ver'):
            signed = onlyoffice.ds_file_url('/api/drive/oo-download/', {'t': scope, 'id': vid})
            return onlyoffice._backend(signed or fieldfile.url)   # dev sem segredo: /media/
        data = {
            'fileType': ext,
            'version': n,
            'key': v.doc_key or f'drive{node.id}ver{v.id}',
            'url': _ver_url(v.file, v.id),
        }
        if n > 1 and v.changes_file:
            prev = vers[n - 2]
            data['changesUrl'] = _ver_url(v.changes_file, v.id, 'verchanges')
            data['previous'] = {
                'key': prev.doc_key or f'drive{node.id}ver{prev.id}',
                'url': _ver_url(prev.file, prev.id),
            }
        secret = getattr(settings, 'ONLYOFFICE_JWT_SECRET', '')
        if secret:
            data['token'] = onlyoffice.jwt_encode(data, secret)
        return Response(data)

    @action(detail=True, methods=['post'], url_path='restore_version')
    def restore_version(self, request, pk=None):
        """Restaura o arquivo para uma versão do histórico. Só o dono."""
        node = self.get_object()
        recusa = self._exigir_edicao(node)
        if recusa:
            return recusa
        if node.kind != 'file' or not node.file:
            return Response({'error': 'Item inválido.'}, status=status.HTTP_400_BAD_REQUEST)
        v = node.versions.filter(pk=request.data.get('version')).first()
        if not v or not v.file:
            return Response({'error': 'Versão inválida.'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            fh = v.file.open('rb'); content = fh.read(); fh.close()
        except Exception:
            return Response({'error': 'Não foi possível ler a versão.'}, status=status.HTTP_400_BAD_REQUEST)
        node.file.save(node.file.name.split('/')[-1], ContentFile(content), save=False)
        node.file_size = len(content)
        node.edit_key = get_random_string(12)   # força o editor a recarregar o conteúdo
        if node.thumb:
            delete_fieldfile(node.thumb, 'miniatura do Drive')
            node.thumb = None
        node.save(update_fields=['file', 'file_size', 'edit_key', 'thumb', 'updated_at'])
        from django.utils import timezone
        snapshot_version(node, user=request.user,
                         note=f'Restaurado da versão de {timezone.localtime(v.created_at):%d/%m/%Y %H:%M}')
        return Response({'ok': True})

    @action(detail=True, methods=['get'], url_path='download_zip')
    def download_zip(self, request, pk=None):
        """Baixa uma PASTA inteira como .zip (recursivo, preservando subpastas).
        Monta o zip em memória para ter Content-Length e a barra de % funcionar."""
        folder = DriveNode.objects.filter(pk=pk, kind='folder').first()
        if folder is None:
            raise Http404
        if not folder.can_access(request.user):
            return Response({'error': 'Sem permissão.'}, status=status.HTTP_403_FORBIDDEN)

        buf = io.BytesIO()
        names = set()   # evita nomes duplicados dentro do mesmo caminho
        n_files = [0]
        with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
            def walk(node, prefix, depth):
                if depth > 60:
                    return
                for child in node.children.all():
                    if child.kind == 'folder':
                        walk(child, f'{prefix}{_safe(child.name)}/', depth + 1)
                    elif child.file:
                        arc = f'{prefix}{_safe(child.name)}'
                        n, i = arc, 1
                        while n in names:      # "arquivo (2).ext" se repetir
                            base, ext = os.path.splitext(arc)
                            n = f'{base} ({i}){ext}'; i += 1
                        names.add(n)
                        try:
                            with child.file.open('rb') as fh:
                                z.writestr(n, fh.read())
                            n_files[0] += 1
                        except Exception:
                            pass
            walk(folder, f'{_safe(folder.name)}/', 0)
        buf.seek(0)
        from urllib.parse import quote
        # Extração em massa do repositório de documentos → deixa rastro (quem baixou a
        # pasta inteira e quantos arquivos saíram).
        from audit.tracking import log_event
        log_event('download', model_name='DriveNode', model_label='Pasta',
                  object_id=folder.id, object_repr=f'{folder.name} (.zip)', user=request.user,
                  changes={'Arquivos baixados': n_files[0]})
        resp = FileResponse(buf, as_attachment=True, content_type='application/zip')
        resp['Content-Disposition'] = f"attachment; filename*=UTF-8''{quote(folder.name + '.zip')}"
        return resp

    @action(detail=True, methods=['post'], url_path='enviar_link')
    def enviar_link(self, request, pk=None):
        """Manda por e-mail o ENDEREÇO público deste item (arquivo ou pasta).

        O que viaja é o link, não os arquivos: anexo de dez megabytes é recusado
        por metade dos provedores e não pode ser desligado depois. O link pode —
        e o dono vê quantas vezes foi aberto.

        Só manda o que JÁ está aberto: se não há link ativo, não é este botão
        que abre o item para a internet (isso é decisão do dono, no
        `public_link`, e fica registrado como tal).
        """
        node = self.get_object()
        if node.owner_id != request.user.id:
            return Response({'error': 'Só quem enviou o arquivo pode mandar o link dele.'},
                            status=status.HTTP_403_FORBIDDEN)
        link = next((l for l in node.public_links.filter(revoked_at__isnull=True) if l.ativo), None)
        if link is None:
            return Response({'error': 'Este item não tem link público ativo.'},
                            status=status.HTTP_400_BAD_REQUEST)

        brutos = request.data.get('emails') or request.data.get('para') or []
        if isinstance(brutos, str):
            brutos = [e for e in re.split(r'[;,\s]+', brutos) if e]
        emails, invalidos = [], []
        for e in brutos[:20]:      # teto: este botão manda para um punhado de pessoas, não é lista de mala direta
            e = str(e).strip()
            try:
                validate_email(e)
                emails.append(e)
            except ValidationError:
                invalidos.append(e)
        if not emails:
            return Response({'error': 'Informe ao menos um e-mail válido.' + (f' Inválido: {", ".join(invalidos)}' if invalidos else '')},
                            status=status.HTTP_400_BAD_REQUEST)

        from users_api.email_service import send_public_link
        from audit.tracking import log_event
        url = _url_publica(request, link)
        quantos = len(_itens_da_pasta_publica(node)) if node.kind == 'folder' else 1
        assinatura = (request.user.get_full_name() or request.user.username or '').strip()
        mensagem = str(request.data.get('mensagem') or '')[:2000]
        enviados = [e for e in emails
                    if send_public_link(e, node.name, url, mensagem, assinatura, quantos)]
        if enviados:
            log_event('update', model_name='DriveNode', model_label='Documento',
                      object_id=node.id, object_repr=node.name, user=request.user,
                      changes={'Link enviado por e-mail': ', '.join(enviados)})
        return Response({'ok': bool(enviados), 'enviados': enviados,
                         'falharam': [e for e in emails if e not in enviados],
                         'invalidos': invalidos, 'url': url})

    @action(detail=True, methods=['get'])
    def details(self, request, pk=None):
        """Informações completas de um item (para o pop-up "Ver detalhes"). Pasta:
        inclui quantos itens e o tamanho total (recursivo)."""
        node = DriveNode.objects.filter(pk=pk).first()
        if node is None:
            raise Http404
        if not node.can_access(request.user):
            return Response({'error': 'Sem permissão.'}, status=status.HTTP_403_FORBIDDEN)
        # Localização: caminho das pastas-mãe (Início / Pasta / …).
        crumb, p, seen = [], node.parent, 0
        while p is not None and seen < 100:
            crumb.insert(0, p.name); p = p.parent; seen += 1
        location = ' / '.join(['Início'] + crumb)

        data = {
            'id': node.id, 'kind': node.kind, 'name': node.name,
            'ext': (os.path.splitext(node.name or node.file.name or '')[1] or '').lower().lstrip('.'),
            'mime_type': node.mime_type or '',
            'created_at': node.created_at.isoformat() if node.created_at else None,
            'updated_at': node.updated_at.isoformat() if node.updated_at else None,
            'owner_name': _user_label(node.owner) if node.owner_id else '',
            'is_owner': node.owner_id == request.user.id,
            'shared_with': [_user_label(u) for u in node.shared_with.all()],
            'location': location,
        }
        if node.kind == 'file':
            data['file_size'] = node.file_size or 0
        else:
            # Pasta: conta itens e soma tamanhos (recursivo).
            n_files = n_folders = total = 0
            stack, seen = [node], 0
            while stack and seen < 100000:
                cur = stack.pop(); seen += 1
                for ch in cur.children.all():
                    if ch.kind == 'folder':
                        n_folders += 1; stack.append(ch)
                    else:
                        n_files += 1; total += (ch.file_size or 0)
            data['item_count'] = n_files + n_folders
            data['file_count'] = n_files
            data['folder_count'] = n_folders
            data['total_size'] = total
        return Response(data)

    @action(detail=True, methods=['get'])
    def thumb(self, request, pk=None):
        """Miniatura (PNG) do conteúdo — Word/Excel/PPT/PDF. Gera sob demanda na
        primeira visualização (via OnlyOffice) e guarda; regenera após edição."""
        node = DriveNode.objects.filter(pk=pk, kind='file').first()
        if node is None or not node.file:
            raise Http404
        if not node.can_access(request.user):
            return Response({'error': 'Sem permissão.'}, status=status.HTTP_403_FORBIDDEN)
        if not node.thumb:
            ext = os.path.splitext(node.name or node.file.name)[1].lower().lstrip('.')
            png = onlyoffice.render_thumbnail(
                file_url=(onlyoffice.ds_file_url('/api/drive/oo-download/', {'t': 'node', 'id': node.id})
                          or node.file.url), ext=ext,
                doc_key=f'drivethumb{node.id}v{node.edit_key or "0"}', title=node.name or node.file.name)
            if not png:
                raise Http404
            node.thumb.save(f'{node.id}.png', ContentFile(png), save=False)
            node.save(update_fields=['thumb'])
        try:
            fh = node.thumb.open('rb')
        except Exception:
            raise Http404
        return FileResponse(fh, content_type='image/png')

    def _clear_thumb(self, node):
        delete_fieldfile(node.thumb, 'miniatura do Drive')
        node.thumb = None

    def _serve(self, pk, request, inline):
        node = DriveNode.objects.filter(pk=pk, kind='file').first()
        if node is None or not node.file:
            raise Http404
        if not node.can_access(request.user):
            return Response({'error': 'Sem permissão.'}, status=status.HTTP_403_FORBIDDEN)
        try:
            fh = node.file.open('rb')
        except Exception:
            raise Http404
        # Content-Type derivado dos BYTES reais (allowlist), nunca do mime_type
        # enviado pelo cliente no upload: um .docx com bytes de HTML e content_type
        # 'text/html' seria servido inline e executaria na origem da API (stored XSS).
        head = fh.read(16)
        try:
            fh.seek(0)
        except Exception:
            fh = node.file.open('rb')
        ctype = tipo_seguro(head)
        fname = nome_de_arquivo_do_drive(node)
        from urllib.parse import quote
        if inline and ctype:
            resp = FileResponse(fh, content_type=ctype)
            resp['Content-Disposition'] = f"inline; filename*=UTF-8''{quote(fname)}"
        else:
            # Tipo não previsível OU download explícito → nunca renderiza inline.
            resp = FileResponse(fh, content_type='application/octet-stream')
            resp['Content-Disposition'] = f"attachment; filename*=UTF-8''{quote(fname)}"
        resp['X-Content-Type-Options'] = 'nosniff'
        # Leitura de arquivo do Drive: download explícito ('download') ou visualização
        # inline ('view'). Antes, uploads/exclusões eram logados mas as LEITURAS não —
        # deixava o vazamento de um arquivo sem rastro.
        from audit.files import log_file_event
        log_file_event('view' if inline else 'download', file=node.file, model_name='DriveNode',
                       model_label='Documento', object_id=node.id, object_repr=node.name,
                       user=request.user, original_name=fname,
                       mime=node.mime_type, size=node.file_size)
        return resp


@api_view(['GET'])
@authentication_classes([])          # o Document Server baixa sem sessão de usuário
@permission_classes([AllowAny])      # autorizado pelo token JWT curto (ds_file_url)
def drive_oo_download(request):
    """Entrega arquivos do Drive AO OnlyOffice Document Server. /media/ não é servido
    em produção (A-11), então o editor baixa o conteúdo por aqui. O DS não tem sessão;
    a autorização é o token JWT curto assinado em onlyoffice.ds_file_url (fail-closed:
    sem segredo/assinatura válida → 404). O id do objeto vem DENTRO do token assinado."""
    claims = onlyoffice.verify_ds_token(request.query_params.get('token'))
    if not claims:
        raise Http404
    scope, oid = claims.get('t'), claims.get('id')
    ff = None
    if scope == 'node':
        n = DriveNode.objects.filter(pk=oid, kind='file').first()
        ff = n.file if n else None
    elif scope == 'ver':
        v = DriveNodeVersion.objects.filter(pk=oid).first()
        ff = v.file if v else None
    elif scope == 'verchanges':
        v = DriveNodeVersion.objects.filter(pk=oid).first()
        ff = v.changes_file if v else None
    if not ff:
        raise Http404
    try:
        fh = ff.open('rb')
    except Exception:
        raise Http404
    return FileResponse(fh, content_type='application/octet-stream')


@csrf_exempt
@api_view(['POST'])
@authentication_classes([])          # o Document Server chama sem sessão de usuário
@permission_classes([AllowAny])      # protegido pela assinatura JWT, não por login
def drive_document_callback(request, pk):
    """Callback do OnlyOffice: ao salvar, o DS envia o arquivo editado aqui e nós
    sobrescrevemos o nó do Drive."""
    node = DriveNode.objects.filter(pk=pk, kind='file').first()
    if not node:
        return Response(onlyoffice.recusar_callback('arquivo não encontrado no Drive', no=pk))
    payload = request.data or {}

    # Fail-closed: endpoint AllowAny (o DS chama sem sessão). Sem o OnlyOffice
    # configurado E sem o segredo JWT, um POST forjado por qualquer anônimo
    # controlaria `url`/`changesurl` → SSRF/LFI e sobrescrita do nó. Exigimos o JWT.
    secret = getattr(settings, 'ONLYOFFICE_JWT_SECRET', '')
    if not onlyoffice.is_configured() or not secret:
        return Response(onlyoffice.recusar_callback(
            'OnlyOffice sem configuração completa no servidor — rode '
            '"manage.py conferir_onlyoffice"', no=pk))
    token = payload.get('token') or (request.headers.get('Authorization', '').replace('Bearer ', '') or '')
    try:
        decoded = onlyoffice.jwt_decode(token, secret)
        payload = decoded.get('payload', decoded)
    except Exception:
        return Response(onlyoffice.recusar_callback(
            'JWT do callback inválido — o segredo do Django e o do Document Server '
            'são diferentes?', no=pk))

    # status 2 = pronto para salvar; 6 = force save (salvamento manual/intermediário).
    if payload.get('status') in (2, 6):
        file_url = payload.get('url')
        if file_url:
            try:
                content = onlyoffice.fetch_saved_file(file_url)
                node.file.save(node.file.name.split('/')[-1], ContentFile(content), save=False)
                node.file_size = len(content)
                node.edit_key = get_random_string(12)
                # Conteúdo mudou → miniatura antiga não vale mais; será regerada.
                if node.thumb:
                    delete_fieldfile(node.thumb, 'miniatura do Drive')
                    node.thumb = None
                node.save(update_fields=['file', 'file_size', 'edit_key', 'thumb', 'updated_at'])
                # Guarda a versão no histórico, atribuindo a quem editou.
                from django.contrib.auth.models import User as _User
                editor, ename = None, ''
                for uid in reversed(payload.get('users') or []):
                    if str(uid).isdigit():
                        editor = _User.objects.filter(pk=int(uid)).first()
                        if editor: break
                history = payload.get('history') or {}
                for ch in reversed(history.get('changes') or []):
                    nm = (ch.get('user') or {}).get('name')
                    if nm: ename = nm; break
                v = snapshot_version(node, user=editor, name=ename)
                # Guarda os "changes" do OnlyOffice → realce das mudanças no histórico.
                if v:
                    v.server_version = str(history.get('serverVersion') or '')
                    v.changes_json = history.get('changes') or []
                    changesurl = payload.get('changesurl')
                    if changesurl:
                        try:
                            v.changes_file.save(f'{node.id}_changes.zip',
                                                ContentFile(onlyoffice.fetch_saved_file(changesurl)), save=False)
                        except Exception:
                            pass
                    v.save(update_fields=['server_version', 'changes_json', 'changes_file'])
                # Substituição do arquivo (salvamento do editor) deixa rastro no log,
                # apontando para a VERSÃO exata gerada (não a "mais recente" genérica).
                from audit.files import log_file_event
                log_file_event('update',
                               file=(v.file if v else node.file),
                               model_name='DriveNode', model_label='Documento',
                               object_id=node.id, object_repr=node.name, user=editor,
                               original_name=nome_de_arquivo_do_drive(node), mime=node.mime_type,
                               size=node.file_size, version_id=(v.id if v else None),
                               changes={'Arquivo substituído (edição no navegador)': node.name})
            except Exception as e:
                return Response(onlyoffice.recusar_callback(
                    f'falha ao baixar do Document Server o arquivo já editado: {e}', no=pk))
    return Response({'error': 0})


@api_view(['GET'])
@authentication_classes([SessionAuthentication])   # ver `liberou`: usa a sessão, quando há
@permission_classes([AllowAny])
def drive_public_file(request, token):
    """Entrega um arquivo do Drive por um link público, sem login.

    A autorização é o token da URL, e nada mais — por isso tudo o que puder
    negar, nega com 404 e não com 403: um 403 confirmaria que aquele endereço um
    dia existiu. Link desligado, arquivo na lixeira ou token que nunca existiu
    respondem a mesma coisa.

    O Content-Type sai dos BYTES do arquivo, por allowlist, igual ao download
    interno: aqui isso é ainda mais importante, porque a página é aberta por
    quem não tem sessão nenhuma e um arquivo com bytes de HTML servido inline
    executaria na origem da API.
    """
    from .models import DrivePublicLink

    link = _link_publico_ativo(token, pasta=True)
    if link is None:
        raise Http404
    if not liberou(request, link):
        return _pede_a_porta(link)
    node = link.node
    if node.kind == 'folder':
        # Link de pasta serve UM filho por vez, pelo id que a própria página
        # recebeu do `info`. Id de fora da pasta responde 404 como todo o resto:
        # um 403 confirmaria que aquele arquivo existe.
        try:
            item_id = int(request.query_params.get('item') or 0)
        except (TypeError, ValueError):
            raise Http404
        node = next((c for c in _itens_da_pasta_publica(link.node) if c.id == item_id), None)
        if node is None:
            raise Http404
    try:
        fh = node.file.open('rb')
    except Exception:
        raise Http404

    head = fh.read(16)
    try:
        fh.seek(0)
    except Exception:
        fh = node.file.open('rb')
    ctype = tipo_seguro(head)
    fname = nome_de_arquivo_do_drive(node)
    from urllib.parse import quote
    # `?download=1` força baixar mesmo o que abriria na tela — é o "Baixar" da
    # página de quem recebeu o link.
    baixar = request.query_params.get('download') in ('1', 'true', 'True')
    if ctype and not baixar:
        resp = FileResponse(fh, content_type=ctype)
        resp['Content-Disposition'] = f"inline; filename*=UTF-8''{quote(fname)}"
    else:
        resp = FileResponse(fh, content_type='application/octet-stream')
        resp['Content-Disposition'] = f"attachment; filename*=UTF-8''{quote(fname)}"
    resp['X-Content-Type-Options'] = 'nosniff'
    # Um link público não pode virar cache de CDN nem de proxy compartilhado:
    # desligá-lo depois não retiraria as cópias já guardadas por aí.
    resp['Cache-Control'] = 'private, no-store'
    # Fora do sistema não se sabe QUEM abriu — dá para saber quantas vezes, que
    # é o que deixa o dono perceber que o endereço circulou mais do que devia.
    DrivePublicLink.objects.filter(pk=link.pk).update(
        opens=F('opens') + 1, last_opened_at=timezone.now())
    from audit.files import log_file_event
    log_file_event('download' if (baixar or not ctype) else 'view', file=node.file,
                   model_name='DriveNode', model_label='Documento (link público)',
                   object_id=node.id, object_repr=node.name, user=None,
                   original_name=fname, mime=node.mime_type, size=node.file_size)
    return resp


@api_view(['GET'])
@authentication_classes([SessionAuthentication])   # ver `liberou`: usa a sessão, quando há
@permission_classes([AllowAny])
def drive_public_info(request, token):
    """O que a página do link público precisa saber para se montar.

    De propósito NÃO devolve dono, pasta, data de criação nem nada sobre o
    sistema: quem abre este endereço está fora da operadora, e o que ele precisa
    é o nome do arquivo, o tamanho e como mostrá-lo. Vazar quem é o dono seria
    entregar o organograma para qualquer um com um link.
    """
    from itineraries import onlyoffice

    link = _link_publico_ativo(token, pasta=True)
    if link is None:
        raise Http404
    # A INFO É A ÚNICA QUE RESPONDE ALGO SEM A SENHA — e o que ela responde é
    # só "precisa de senha". É o que permite à página desenhar o formulário em
    # vez de um erro; o nome da pasta e a relação de arquivos ficam do outro
    # lado da porta.
    if not liberou(request, link):
        return _pede_a_porta(link)
    node = link.node
    if node.kind == 'folder':
        # PASTA: a página mostra a relação de arquivos, cada um com o seu
        # endereço de download, mais o "baixar tudo". Nada sobre o sistema.
        itens = _itens_da_pasta_publica(node)
        return Response({
            'kind': 'folder',
            'name': node.name,
            'count': len(itens),
            'zip_url': f'/api/drive/p/{token}/zip/',
            'itens': [{
                'id': c.id,
                'name': nome_de_arquivo_do_drive(c),
                'size': c.file_size,
                'ext': (os.path.splitext(c.name or c.file.name or '')[1] or '').lower().lstrip('.'),
                'doc_kind': onlyoffice.doc_kind(c.name or '') or 'other',
                'file_url': f'/api/drive/p/{token}/?item={c.id}',
            } for c in itens],
        })
    tipo = onlyoffice.doc_kind(node.name or '') or 'other'
    return Response({
        'name': nome_de_arquivo_do_drive(node),
        'size': node.file_size,
        'ext': (os.path.splitext(node.name or node.file.name or '')[1] or '').lower().lstrip('.'),
        'doc_kind': tipo,
        'is_image': bool(node.is_image),
        'is_pdf': tipo == 'pdf',
        # A página monta os endereços a partir do token — não recebe id de nó.
        'file_url':  f'/api/drive/p/{token}/',
        'thumb_url': f'/api/drive/p/{token}/thumb/' if tipo in ('word', 'excel', 'powerpoint', 'pdf') else None,
    })


@api_view(['POST'])
@authentication_classes([])          # é público: não há sessão do outro lado
@permission_classes([AllowAny])
@throttle_classes([LinkPublicoSenhaRateThrottle])
def drive_public_entrar(request, token):
    """A porta: passou, o navegador leva a prova e o resto abre.

    Ela pede o que o link exigir — a senha, a identificação do guia (CPF e
    data de nascimento conferidos contra o cadastro dele) ou as duas coisas —
    e TUDO na mesma tentativa. Conferir em duas etapas diria a quem está
    adivinhando qual metade já acertou.

    A prova é um COOKIE ASSINADO por nós, preso a este token e ao que foi
    exigido, válido por doze horas. Cookie e não "manda a senha em cada
    pedido" porque os arquivos são baixados por links e pelo zip — em
    `<a href>` não há como acrescentar cabeçalho, e pôr a senha na URL a
    deixaria no histórico do navegador, no log do servidor e no aplicativo
    para onde o endereço for encaminhado.

    Errar responde a mesma coisa para qualquer campo errado: quem está
    adivinhando não descobre daqui o que acertou.
    """
    link = _link_publico_ativo(token, pasta=True)
    if link is None:
        raise Http404
    if not _exigencias(link):
        # Link sem porta: responder "entrou" aqui daria a impressão de
        # proteção onde não há.
        return Response({'ok': True})

    if link.exige_senha and not link.confere_senha(request.data.get('senha')):
        return _pede_a_porta(link, errou=True)

    guia = None
    if link.exige_identificacao:
        from drive.identificacao import confere
        guia = confere(link.lista_do_guia,
                       request.data.get('cpf'), request.data.get('nascimento'))
        if guia is None:
            return _pede_a_porta(link, errou=True)
        """QUEM ABRIU FICA REGISTRADO. O link conta aberturas, mas um número
           não diz quem entrou — e num material com o passaporte de quarenta
           pessoas, é o nome que importa quando alguém precisar perguntar."""
        from audit.tracking import log_event
        log_event('view', model_name='DrivePublicLink', model_label='Link público de documento',
                  object_id=link.id, object_repr=link.node.name, user=link.created_by,
                  changes={'Material do guia aberto por': guia.full_name})
    return _marcar_a_prova(Response({'ok': True, 'guia': guia.full_name if guia else ''}), link)


@api_view(['GET'])
@authentication_classes([SessionAuthentication])   # ver `liberou`: usa a sessão, quando há
@permission_classes([AllowAny])
def drive_public_zip(request, token):
    """Os arquivos de um link de PASTA, num .zip.

    É o "baixar tudo" de quem recebeu o combo pré-viagem por e-mail: são cinco
    ou seis PDFs, e baixar um por um é o tipo de coisa que faz alguém esquecer
    metade. Só os filhos diretos, os mesmos que a página lista — nada de descer
    a árvore por um endereço sem login.
    """
    link = _link_publico_ativo(token, pasta=True)
    if link is None or link.node.kind != 'folder':
        raise Http404
    if not liberou(request, link):
        return _pede_a_porta(link)
    resposta = zip_dos_arquivos_da_pasta(link.node)
    if resposta is None:
        raise Http404
    return resposta


@api_view(['GET'])
@authentication_classes([SessionAuthentication])   # ver `liberou`: usa a sessão, quando há
@permission_classes([AllowAny])
def drive_public_thumb(request, token):
    """A miniatura (1ª página) do documento, para a página mostrar uma prévia.

    Só serve o que o OnlyOffice já gerou: aqui não se dispara geração nenhuma —
    seria trabalho pesado disparado por quem não tem login."""
    link = _link_publico_ativo(token)
    if link is None or not link.node.thumb:
        raise Http404
    if not liberou(request, link):
        return _pede_a_porta(link)
    try:
        fh = link.node.thumb.open('rb')
    except Exception:
        raise Http404
    resp = FileResponse(fh, content_type='image/png')
    resp['X-Content-Type-Options'] = 'nosniff'
    resp['Cache-Control'] = 'private, no-store'
    return resp
