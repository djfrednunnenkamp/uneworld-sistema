from django.contrib.auth import authenticate, login, logout, update_session_auth_hash
from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.conf import settings
from django.utils import timezone
from django.views.decorators.csrf import ensure_csrf_cookie
from rest_framework.decorators import api_view, permission_classes, throttle_classes, parser_classes
from rest_framework.parsers import MultiPartParser, FormParser
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework import status
from core.throttling import (LoginRateThrottle, PasswordResetRateThrottle, InviteRateThrottle,
                            TokenValidationRateThrottle)
from core.file_cleanup import delete_fieldfile
# AQUI, e não dentro da função que usa: importar `core.search` é o que registra o
# `unaccent()` do SQLite (o receiver de `connection_created`) e o transform
# `__unaccent`. Importado só na hora da busca, a conexão de dev/teste já estava
# aberta sem a função e o seletor estourava "no such function: unaccent".
from core.search import strip_accents
from .models import PasswordResetToken, InviteToken
from .email_service import send_reset_password, send_invite
from fornecedores.normalize import only_digits, validate_cpf, format_cpf
from .permissions import PERMISSION_FIELDS, permissions_dict, permissions_ligadas, permissoes_ligadas_em_lote, memberships_com_agencia, has_any_perm, sync_is_staff, get_user_permissions, apply_profile, agency_scope_ids, agency_admin_ids, is_operadora_user, can_manage_agency_user, drop_agency_memberships_if_internal


def _password_error(new_pw, user=None):
    """Aplica os validadores oficiais do Django (AUTH_PASSWORD_VALIDATORS: tamanho
    mínimo, senha comum, só-numérica, similaridade com dados do usuário) — F-03.
    Devolve uma mensagem amigável (traduzida via USE_I18N/pt-br) para o frontend,
    ou None se a senha for aceita. Deve ser chamada ANTES de set_password()."""
    try:
        validate_password(new_pw, user)
        return None
    except DjangoValidationError as e:
        return ' '.join(e.messages)


def _has_visible_text(html):
    """O editor rico salva '<p><br></p>' (ou similar) quando "vazio" — sem
    isso, esse HTML passaria como "tem conteúdo" numa checagem ingênua."""
    import re
    return bool(re.sub(r'<[^>]*>', '', html or '').strip())


def _needs_terms_acceptance(perms, terms=None):
    from config_api.models import TermsAndConditions
    terms = terms or TermsAndConditions.get()
    if not _has_visible_text(terms.content):
        return False  # ainda não há termos cadastrados — nada pra aceitar
    if not perms.terms_accepted_at:
        return True
    return perms.terms_accepted_at < terms.updated_at


def _data_de_aniversario(valor):
    """Data vinda do formulário: '' e None viram vazio; ISO (AAAA-MM-DD) vira data.

    Nada de `parse_date` cru: uma string inválida devolveria None em silêncio e a
    pessoa acharia que salvou. Aqui um valor que não é data é recusado.
    """
    from datetime import date
    if valor in (None, ''):
        return None, None
    if isinstance(valor, date):
        return valor, None
    try:
        ano, mes, dia = str(valor)[:10].split('-')
        return date(int(ano), int(mes), int(dia)), None
    except (ValueError, TypeError):
        return None, 'Data de aniversário inválida. Use o formato AAAA-MM-DD.'


# O QUE, dentro do "aparece no site", o site mostra da pessoa. Vive numa
# constante porque aparece em três lugares — o payload, os dois caminhos de
# gravação e os GUARDAS que decidem se a linha de permissões é tocada. Campo
# novo esquecido no guarda é gravado só quando outro campo vem junto, e some
# sozinho quando vem sozinho: foi o que o teste pegou em 30/09/2026.
MARCAS_DO_SITE = ('site_show_phone', 'site_show_email', 'site_show_photo')


def _estados_do_cargo(job_role_id, valor):
    """OS ESTADOS DESTA PESSOA — e quando eles valem.

    Estado só faz sentido em cargo POR REGIÃO (ConfigJobRole.por_regiao): o
    promotor é promotor DO RS E DE SC; o CEO é CEO e ponto. Por isso a lista é
    calculada a partir do cargo FINAL, e não simplesmente aceita: trocar de
    "Promotor" para "Gerência" apaga os estados sozinho, em vez de deixar para
    trás uma informação que a tela não mostra mais e ninguém lembra de limpar.

    `core.estados.limpar_estados` cuida do resto: ignora o que não é sigla, tira
    repetidos e devolve sempre na mesma ordem.
    """
    from config_api.models import ConfigJobRole
    from core.estados import limpar_estados
    if not job_role_id:
        return []
    if not ConfigJobRole.objects.filter(id=job_role_id, por_regiao=True).exists():
        return []
    return limpar_estados(valor)


def _valid_job_role_id(v):
    """Normaliza o cargo recebido: só aceita um id de ConfigJobRole existente; senão
    None (limpa o cargo). Import local para evitar ciclo config_api ↔ users_api."""
    if not v:
        return None
    from config_api.models import ConfigJobRole
    return v if ConfigJobRole.objects.filter(id=v).exists() else None


def _valid_team_id(v):
    """O GRUPO recebido: só aceita um id de ConfigTeam existente; senão None
    (limpa o grupo). Mesma regra do cargo, logo acima — id inventado não vira
    vínculo silencioso, e a pessoa some da página de contato do site em vez de
    aparecer num grupo que não existe."""
    if not v:
        return None
    from config_api.models import ConfigTeam
    return v if ConfigTeam.objects.filter(id=v).exists() else None


# ── Identidade da pessoa (CPF) ───────────────────────────────────────────────
# O e-mail da operadora é do CARGO: quem sai devolve o endereço e quem entra o
# assume. Por isso o e-mail não identifica ninguém — o CPF identifica.

def parse_cpf(bruto):
    """(cpf_em_digitos, erro). Vazio devolve ('', None) — quem exige é o chamador."""
    d = only_digits(bruto or '')
    if not d:
        return '', None
    if len(d) != 11:
        return '', 'CPF incompleto.'
    if not validate_cpf(d):
        return '', 'CPF inválido.'
    return d, None


def dono_do_cpf(cpf, excluir_user_id=None):
    """Quem já usa este CPF: (usuário ativo, usuário na lixeira). Um CPF na
    lixeira não bloqueia por acidente — significa que a pessoa já teve conta, e
    o certo é restaurar aquela, não abrir outra."""
    from .models import UserPermissions
    qs = UserPermissions.objects.filter(cpf=cpf).select_related('user')
    if excluir_user_id:
        qs = qs.exclude(user_id=excluir_user_id)
    ativo = qs.filter(is_deleted=False).first()
    lixeira = qs.filter(is_deleted=True).first()
    return (ativo.user if ativo else None), (lixeira.user if lixeira else None)


def erro_de_cpf_repetido(cpf, excluir_user_id=None):
    """Response de conflito quando o CPF já é de alguém, ou None se está livre."""
    ativo, lixeira = dono_do_cpf(cpf, excluir_user_id)
    if ativo:
        nome = f'{ativo.first_name} {ativo.last_name}'.strip() or ativo.email or ativo.username
        return Response({'error': f'Este CPF já é do usuário {nome}.'}, status=400)
    if lixeira:
        nome = f'{lixeira.first_name} {lixeira.last_name}'.strip() or lixeira.username
        perms = get_user_permissions(lixeira)
        return Response({
            'error': (f'Este CPF é de {nome}, que está em Excluídos. '
                      f'Restaure aquela conta em vez de criar outra — o histórico da pessoa fica junto.'),
            'code': 'cpf_na_lixeira',
            'deleted_user': {'id': lixeira.id, 'name': nome, 'former_email': perms.former_email},
        }, status=409)
    return None


def liberar_email(user, perms):
    """Tira o e-mail da conta para que outra pessoa possa assumi-lo.

    O endereço vai para `former_email` (a lixeira precisa continuar legível) e o
    username, que é obrigatório e único no Django, vira um marcador interno.
    Sem isso o e-mail ficaria preso a uma conta que ninguém mais usa — e o
    login, que busca por e-mail, veria duas contas com o mesmo endereço."""
    import uuid
    if user.email:
        perms.former_email = user.email
    user.email = ''
    user.username = f'excluido-{user.id}-{uuid.uuid4().hex[:8]}'
    user.save(update_fields=['email', 'username'])
    perms.save(update_fields=['former_email'])


def _marcar_hora_do_login(request):
    """Guarda na sessão QUANDO ela nasceu.

    É o que permite a exigência de 2FA valer "do próximo login em diante": sem
    esta marca não há como saber se a sessão é anterior ou posterior à decisão
    do administrador.
    """
    from django.utils import timezone as _tz
    request.session['auth_at'] = _tz.now().timestamp()


def estado_do_2fa(user, session=None):
    """O que o front precisa saber sobre o segundo fator DESTA sessão.

    `two_factor_blocked` é a única fonte da verdade para a tela: quem decide se
    a pessoa está travada é o mesmo cálculo que o middleware usa, e não a
    combinação de flags interpretada no navegador.
    """
    from core.middleware import TwoFactorRequiredMiddleware

    return {'two_factor_blocked': TwoFactorRequiredMiddleware.precisa_configurar_agora(user, session)}


def _two_factor_ligado(u):
    """O 2FA deste usuário está ativo?

    Usa a relação já carregada quando ela veio no select_related (listagem de
    usuários — sem isto seria uma consulta por linha). Sem ela, consulta: um
    `getattr(u, 'two_factor', None)` seco mentiria quando a instância em memória
    tivesse cacheado a ausência ANTES de o 2FA existir, e o campo diria
    "desligado" para quem acabou de ativar.
    """
    from .models import TwoFactorConfig

    carregado = getattr(getattr(u, '_state', None), 'fields_cache', {}) or {}
    if 'two_factor' in carregado:
        cfg = carregado['two_factor']
        return bool(cfg and cfg.is_enabled)
    return TwoFactorConfig.objects.filter(user_id=u.pk, is_enabled=True).exists()


# ── A LISTAGEM DE USUÁRIOS ───────────────────────────────────────────────────
# Ela não monta objetos do Django: lê COLUNAS (`.values()`) e devolve dicionários.
#
# Com 2.100 usuários, instanciar User + UserPermissions (esta com 465 colunas
# adiadas) + os vínculos de agência custava ~1s de processador e 3,3 MB de JSON
# por abertura da tela — para desenhar vinte colunas. Lendo só o que a lista
# mostra, filtra, ordena e exporta, sobra uma fração disso.
#
# O que só o pop-up de um usuário usa (recorte da foto, limite de armazenamento,
# 2FA, cargo, comissão…) NÃO vem aqui: chega quando ele abre, por
# `GET /api/users/<id>/`, que devolve o cadastro inteiro.

CAMPOS_DA_LISTA = (
    'id', 'username', 'email', 'first_name', 'last_name',
    'is_staff', 'is_superuser', 'is_active', 'date_joined', 'last_login',
    'password',                       # só para saber se a conta tem senha; nunca sai na resposta
    'permissions__phone', 'permissions__cpf', 'permissions__birth_date',
    'permissions__former_email', 'permissions__avatar',
    'permissions__is_seller', 'permissions__is_promoter',
    'permissions__job_role__name', 'permissions__job_role_states',
    'permissions__team__name',
    'permissions__profile_id', 'permissions__profile__name',
    'permissions__is_deleted', 'permissions__deleted_at', 'permissions__updated_at',
)

CAMPOS_DO_SELETOR = (
    'id', 'username', 'email', 'first_name', 'last_name',
    'is_staff', 'is_superuser', 'is_active',
    'permissions__avatar', 'permissions__is_deleted',
)


def _url_do_avatar(nome):
    """A URL da foto a partir do NOME do arquivo — sem instanciar o modelo.
    Quem responde é o mesmo storage do campo, então vale para o disco local e
    para o S3 igualmente."""
    if not nome:
        return None
    from .models import UserPermissions
    return UserPermissions._meta.get_field('avatar').storage.url(nome)


def _vinculos_de_agencia(so_estes=None):
    """`{user_id: [(agency_id, nome de exibição)…]}` — duas consultas para a
    lista inteira. O nome sai da propriedade do próprio modelo de agência (é ela
    que decide entre nome fantasia, razão social e responsável), para a lista não
    inventar uma regra de nome própria."""
    from agencies.models import Agency, AgencyMember
    from collections import defaultdict
    membros = AgencyMember.objects.all()
    if so_estes is not None:
        membros = membros.filter(user_id__in=so_estes)
    pares = list(membros.values_list('user_id', 'agency_id'))
    nomes = {a.id: a.display_name for a in Agency.objects.filter(
        id__in={aid for _, aid in pares}).only(
        'id', 'person_type', 'company_name', 'name', 'last_name', 'responsible', 'email')}
    por_usuario = defaultdict(list)
    for uid, aid in pares:
        por_usuario[uid].append((aid, nomes.get(aid) or f'Agência #{aid}'))
    return por_usuario


def linhas_da_listagem(users, seletor=False):
    """As linhas prontas da listagem de usuários (lista completa ou seletor)."""
    from django.contrib.auth.hashers import is_password_usable

    linhas = list(users.values(*(CAMPOS_DO_SELETOR if seletor else CAMPOS_DA_LISTA)))
    # Lista curta (a lixeira, um admin de agência) pergunta pelos vínculos DELA;
    # a lista inteira leva todos de uma vez, que sai mais barato do que mandar
    # dois mil identificadores para o banco.
    ids = [r['id'] for r in linhas]
    curta = len(ids) <= 500
    vinculos = _vinculos_de_agencia(ids if curta else None)
    ligadas = {} if seletor else permissoes_ligadas_em_lote(ids if curta else None)
    todas = [] if seletor else list(PERMISSION_FIELDS)

    prontas = []
    for r in linhas:
        uid = r['id']
        interno = r['is_superuser'] or r['is_staff']
        agencias = vinculos.get(uid, [])
        # "Usuário de agência" é quem tem vínculo e NÃO é equipe interna — a
        # mesma regra de `agency_scope_ids`.
        de_agencia = bool(agencias) and not interno
        nome = f"{r['first_name']} {r['last_name']}".strip() or r['username']
        base = {
            'id':             uid,
            'username':       r['username'],
            'email':          r['email'],
            'full_name':      nome,
            'avatar_url':     _url_do_avatar(r['permissions__avatar']),
            'is_staff':       r['is_staff'],
            'is_superuser':   r['is_superuser'],
            'is_active':      r['is_active'],
            'is_deleted':     bool(r['permissions__is_deleted']),
            'is_agency_user': de_agencia,
        }
        if seletor:
            prontas.append(base)
            continue
        cpf = r['permissions__cpf'] or ''
        prontas.append({
            **base,
            'first_name':    r['first_name'],
            'last_name':     r['last_name'],
            'phone':         r['permissions__phone'] or '',
            'cpf':           format_cpf(cpf) if cpf else '',
            'birth_date':    r['permissions__birth_date'].isoformat() if r['permissions__birth_date'] else None,
            'former_email':  r['permissions__former_email'] or '',
            'agency_ids':    [aid for aid, _ in agencias] if de_agencia else [],
            'agencies':      [{'id': aid, 'name': nome_ag} for aid, nome_ag in agencias] if de_agencia else [],
            'is_seller':     bool(r['permissions__is_seller']),
            'is_promoter':   bool(r['permissions__is_promoter']),
            'job_role_name': r['permissions__job_role__name'],
            # A coluna "Cargo" mostra "Promotor · RS, SC": sem os estados, dois
            # promotores de regiões diferentes ficam idênticos na lista.
            'job_role_states': list(r['permissions__job_role_states'] or []),
            'team_name':     r['permissions__team__name'],
            # A senha só é lida para responder "esta conta já tem senha?" — o
            # hash não entra na resposta.
            'has_account':   is_password_usable(r['password'] or ''),
            'date_joined':   r['date_joined'],
            'last_login':    r['last_login'],
            'updated_at':    r['permissions__updated_at'],
            # Superusuário tem todas por definição, não por linha no banco.
            'perms_on':      todas if r['is_superuser'] else ligadas.get(uid, []),
            'profile_id':    r['permissions__profile_id'],
            'profile_name':  r['permissions__profile__name'],
            'deleted_at':    r['permissions__deleted_at'],
        })
    return prontas


def serialize_user(u, perms=None, terms=None, enxuto=False, perms_on=None):
    """`enxuto=True` troca o dicionário de 465 permissões por `perms_on`, a lista
    das ligadas — é o que a LISTAGEM manda (ver `permissions_ligadas`). O front
    reexpande, então o formato que a tela enxerga é o mesmo dos dois jeitos.

    `perms_on` pronto evita a consulta por linha: a listagem lê as permissões de
    todo mundo de uma vez (`permissoes_ligadas_em_lote`) e passa a fatia de cada
    usuário."""
    perms = perms or get_user_permissions(u)
    scope = agency_scope_ids(u)   # None p/ interno/superusuário; lista de ids p/ usuário de agência
    admin_ids = agency_admin_ids(u)
    return {
        # Usuário de agência: front usa isto para travar/auto-preencher a agência
        # (ex.: no contrato ele não escolhe agência, já é a dele).
        'is_agency_user': scope is not None,
        'agency_ids':     scope or [],
        # Agências do usuário (id+nome) — usado no filtro de Agência da lista de
        # Usuários. Só para usuário de agência (interno não entra no filtro).
        'agencies': ([{'id': am.agency_id, 'name': am.agency.display_name}
                      for am in memberships_com_agencia(u)]
                     if scope is not None else []),
        # Só o ESTADO do segundo fator (ligado/desligado). Segredo, códigos e
        # hashes moram em TwoFactorConfig e não passam por aqui — este campo
        # existe para a tela de Segurança e para o admin saber quem já ativou.
        'two_factor_enabled': _two_factor_ligado(u),
        # Admin de agência: pode gerenciar os usuários da(s) agência(s) dele.
        'agency_admin_ids': admin_ids,
        'is_agency_admin':  bool(admin_ids),
        # Conta de operadora (agência tipo 'operadora'): front mostra a galeria só
        # com as lâminas; backend também restringe (GalleryImageViewSet).
        'is_operadora':     is_operadora_user(u),
        'id':           u.id,
        'username':     u.username,
        'email':        u.email,
        'first_name':   u.first_name,
        'last_name':    u.last_name,
        'full_name':    f"{u.first_name} {u.last_name}".strip() or u.username,
        'phone':        perms.phone,
        # Identidade da pessoa (o e-mail é do cargo, não dela). `former_email`
        # só existe em conta excluída — é o endereço que ela devolveu ao sair.
        'cpf':          format_cpf(perms.cpf) if perms.cpf else '',
        'birth_date':   perms.birth_date.isoformat() if perms.birth_date else None,
        'former_email': perms.former_email,
        'is_seller':    perms.is_seller,
        'is_promoter':  perms.is_promoter,
        'seller_commission_percent': perms.seller_commission_percent,
        'job_role':      perms.job_role_id,
        'job_role_name': perms.job_role.name if perms.job_role_id else None,
        # Os estados da pessoa quando o cargo é por região (['RS', 'SC']), e a
        # marca do cargo — é ela que faz a tela pedir (ou não) os estados.
        'job_role_states': list(perms.job_role_states or []),
        'job_role_por_regiao': bool(perms.job_role.por_regiao) if perms.job_role_id else False,
        # GRUPO (time) da pessoa — o que separa as pessoas na página de contato
        # do site. Ao lado do cargo porque são a mesma pergunta para quem
        # preenche ("onde esta pessoa está na operadora"), e o cargo não o diz.
        'team':          perms.team_id,
        'team_name':     perms.team.name if perms.team_id else None,
        'show_on_site':  perms.show_on_site,
        # O que, dentro do "aparece no site", o site mostra desta pessoa.
        'site_show_phone': perms.site_show_phone,
        'site_show_email': perms.site_show_email,
        'site_show_photo': perms.site_show_photo,
        'avatar_url':   perms.avatar.url if perms.avatar else None,
        'avatar_original_url': perms.avatar_original.url if perms.avatar_original else None,
        'avatar_crop':  perms.avatar_crop or {},
        'lock_photo':   perms.lock_photo,
        'lock_profile': perms.lock_profile,
        # Exigência do admin. O nome é o MESMO que se usa para gravar — e é
        # diferente do `two_factor_required` que o LOGIN devolve, que significa
        # outra coisa ("agora falta a segunda etapa"). Dois significados com um
        # nome só fizeram a tela de login pedir código para quem não tem 2FA.
        'require_two_factor': bool(perms.require_two_factor),
        'storage_limit_bytes': perms.storage_limit_bytes,
        'is_staff':     u.is_staff,
        'is_superuser': u.is_superuser,
        'is_active':    u.is_active,
        'has_account':  u.has_usable_password(),
        'date_joined':  u.date_joined,
        'last_login':   u.last_login,
        'updated_at':   perms.updated_at,
        **({'perms_on': perms_on if perms_on is not None else permissions_ligadas(u)} if enxuto
           else {'permissions': permissions_dict(u)}),
        # Perfil de permissão vinculado (link vivo). null = permissões personalizadas.
        'profile_id':   perms.profile_id,
        'profile_name': perms.profile.name if perms.profile_id else None,
        'is_deleted':   perms.is_deleted,
        'deleted_at':   perms.deleted_at,
        'needs_terms_acceptance': _needs_terms_acceptance(perms, terms=terms),
        # Exclusão definitiva (purge) liberada por .env — o front só mostra o
        # botão quando isto é True E o usuário é superusuário.
        'allow_hard_delete': bool(getattr(settings, 'ALLOW_HARD_DELETE', False)),
    }


def _filter_grantable_permissions(actor, perms_data):
    """Restringe as chaves de data['permissions'] às que o ator já possui.

    Evita que um usuário com uma permissão ampla (ex.: o flag legado
    'manage_users') conceda a si mesmo ou a outros permissões que ele
    próprio não tem — só pode repassar o que já possui.
    """
    if actor.is_superuser:
        return perms_data
    actor_perms = get_user_permissions(actor)
    return {
        key: val for key, val in perms_data.items()
        if key in PERMISSION_FIELDS and getattr(actor_perms, key, False)
    }


def _apply_permissions(user, data, actor=None):
    """Atualiza UserPermissions a partir de data['permissions'] (dict de booleanos) e sincroniza is_staff."""
    perms_data = data.get('permissions')
    if perms_data is None:
        return
    if actor is not None:
        perms_data = _filter_grantable_permissions(actor, perms_data)
    perms = get_user_permissions(user)
    for key in PERMISSION_FIELDS:
        if key in perms_data:
            setattr(perms, key, bool(perms_data[key]))
    perms.save()
    sync_is_staff(user)


@api_view(['POST'])
@throttle_classes([LoginRateThrottle])
@permission_classes([AllowAny])
def login_view(request):
    email    = request.data.get('email', '').strip()
    password = request.data.get('password', '')
    if not email or not password:
        return Response({'error': 'Preencha e-mail e senha.'}, status=400)

    # Busca usuário pelo e-mail e autentica com o username interno
    try:
        user_obj = User.objects.get(email__iexact=email)
    except User.DoesNotExist:
        # Anti-enumeração por timing: roda o hasher mesmo sem usuário, para o tempo
        # de resposta não revelar se o e-mail existe (mesma técnica do ModelBackend).
        User().set_password(password)
        return Response({'error': 'E-mail ou senha inválidos.'}, status=400)
    except User.MultipleObjectsReturned:
        return Response({'error': 'E-mail ambíguo. Contate o administrador.'}, status=400)

    user = authenticate(request, username=user_obj.username, password=password)
    if user is None:
        """SENHA CERTA E CONTA FECHADA NÃO É "SENHA ERRADA".

        `authenticate` recusa conta inativa ANTES de chegar aqui, então quem foi
        bloqueado recebia "e-mail ou senha inválidos" e ia procurar a senha que
        não tinha esquecido. Conferindo a senha por conta própria dá para
        separar os dois casos — e dizer o motivo só a quem PROVOU saber a senha
        não conta nada a quem está adivinhando.
        """
        if user_obj.check_password(password):
            from agencies.cascata import porque_nao_entra
            return Response({'error': porque_nao_entra(user_obj) or 'Usuário desativado.'}, status=400)
        return Response({'error': 'E-mail ou senha inválidos.'}, status=400)
    if not user.is_active:
        """A SEGUNDA CONFERÊNCIA DA PORTA DA AGÊNCIA.

        A conta já sai bloqueada pelo sinal (`agencies/cascata.py`), então este
        `if` normalmente basta. O que se acrescenta aqui é o MOTIVO: "usuário
        desativado" faz a pessoa ligar para a operadora perguntando o que houve
        com a conta dela, quando o que houve foi com a agência. E, se algum dia
        uma linha escapar por um caminho novo, é aqui que a porta continua
        fechada — a regra vale mesmo que o dado esteja errado.
        """
        from agencies.cascata import porque_nao_entra
        recado = porque_nao_entra(user)
        return Response({'error': recado or 'Usuário desativado.'}, status=400)
    from agencies.cascata import situacao_que_a_agencia_manda, porque_nao_entra as _porque
    if situacao_que_a_agencia_manda(user) != '':
        # Conta ativa mas agência fora do ar: o dado ficou para trás em algum
        # caminho que não passou pelo sinal. A porta fecha assim mesmo.
        return Response({'error': _porque(user)}, status=400)

    # ── Segunda etapa, quando a conta tem 2FA ativo ──────────────────────────
    # A senha certa NÃO cria sessão aqui: sai apenas um desafio de vida curta,
    # que não abre nenhum endpoint. Quem tem 2FA só passa por
    # users_api/views_2fa.py::twofa_login_verify. O aviso de que existe 2FA vem
    # DEPOIS da senha conferida — antes disso, a resposta é a mesma para todo
    # mundo e não conta quem usa segundo fator.
    from . import twofa as _twofa
    from .models import TwoFactorConfig
    cfg = TwoFactorConfig.objects.filter(user=user, is_enabled=True).first()
    if cfg is not None:
        try:
            desafio = _twofa.criar_desafio(user)
        except Exception:
            # O desafio mora no cache (Redis). Sem ele, a única saída segura é
            # NÃO entrar: cair para o login de uma etapa transformaria uma queda
            # de infraestrutura em 2FA desligado para todo mundo.
            return Response({'error': 'Não foi possível iniciar a verificação em duas '
                                      'etapas agora. Tente novamente em instantes.'}, status=503)
        return Response({
            'two_factor_required': True,
            'challenge': desafio,
            'expires_in': _twofa.DESAFIO_TTL,
            'recovery_available': cfg.recovery_remaining > 0,
        })

    login(request, user)
    _marcar_hora_do_login(request)

    from audit.models import AuditLog
    from audit.middleware import get_current_ip
    from audit.tracking import user_display
    AuditLog.objects.create(
        user=user, user_display=user_display(user), action='login',
        model_name='User', model_label='Login', object_id=str(user.pk),
        object_repr='Entrou no sistema', ip_address=get_current_ip(),
    )

    return Response({**serialize_user(user), **estado_do_2fa(user, request.session)})


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def logout_view(request):
    user = request.user
    if user.is_authenticated:
        from audit.models import AuditLog
        from audit.middleware import get_current_ip
        from audit.tracking import user_display
        AuditLog.objects.create(
            user=user, user_display=user_display(user), action='logout',
            model_name='User', model_label='Login', object_id=str(user.pk),
            object_repr='Saiu do sistema', ip_address=get_current_ip(),
        )
    logout(request)
    return Response({'message': 'Logout realizado com sucesso.'})


@ensure_csrf_cookie
@api_view(['GET', 'PATCH'])
@permission_classes([IsAuthenticated])
def me_view(request):
    # @ensure_csrf_cookie: reemite o cookie csrftoken a cada boot do app (chamada
    # do /me). Sem isso, em navegador mobile o cookie pode faltar/expirar e os POSTs
    # (ex.: criar documento no Drive) falham com 403 CSRF enquanto os GET funcionam.
    user = request.user
    if request.method == 'PATCH':
        # Trava do admin: usuário não altera o próprio perfil.
        if get_user_permissions(user).lock_profile:
            return Response({'error': 'Seu perfil foi travado pelo administrador.'}, status=status.HTTP_403_FORBIDDEN)
        data = request.data
        if 'first_name' in data:
            user.first_name = (data['first_name'] or '').strip() if isinstance(data['first_name'], str) else ''
        if 'last_name' in data:
            user.last_name = (data['last_name'] or '').strip() if isinstance(data['last_name'], str) else ''
        if 'email' in data:
            if not isinstance(data['email'], str):
                return Response({'error': 'E-mail inválido.'}, status=400)
            new_email = data['email'].strip().lower()
            if new_email != user.email:
                if User.objects.filter(email__iexact=new_email).exclude(pk=user.pk).exists():
                    return Response({'error': 'E-mail já está em uso por outra conta.'}, status=400)
                user.email    = new_email
                user.username = new_email
        user.save()
        if 'phone' in data:
            perms = get_user_permissions(user)
            perms.phone = (data['phone'] or '').strip()
            perms.save(update_fields=['phone'])
    # `two_factor_blocked` vai junto: é por ele que o front decide entre travar a
    # tela e apenas avisar — e quem calcula é o mesmo código do middleware.
    return Response({**serialize_user(user), **estado_do_2fa(user, request.session)})


# Formatos de imagem aceitos para a foto de perfil (o conteúdo é revalidado
# com Pillow e re-encodado como JPEG — não confiamos na extensão/mimetype).
_AVATAR_MAX_BYTES = 5 * 1024 * 1024          # 5 MB
_AVATAR_ALLOWED   = {'JPEG', 'PNG', 'WEBP', 'GIF', 'BMP'}


@api_view(['POST', 'DELETE'])
@permission_classes([IsAuthenticated])
@parser_classes([MultiPartParser, FormParser])
def me_avatar(request):
    """Upload/remoção da foto de perfil do PRÓPRIO usuário."""
    perms = get_user_permissions(request.user)
    if perms.lock_photo or perms.lock_profile:
        return Response({'error': 'Sua foto foi travada pelo administrador.'}, status=status.HTTP_403_FORBIDDEN)
    return _avatar_op(request, perms, request.user)


@api_view(['POST', 'DELETE'])
@permission_classes([IsAuthenticated])
@parser_classes([MultiPartParser, FormParser])
def user_avatar(request, pk):
    """Upload/remoção da foto de OUTRO usuário, feita pelo admin (com permissão)."""
    try:
        target = User.objects.get(pk=pk)
    except User.DoesNotExist:
        return Response({'error': 'Usuário não encontrado.'}, status=404)
    if not _can_target_user(request.user, target):
        return Response({'error': 'Você não tem permissão para editar esta conta.'}, status=status.HTTP_403_FORBIDDEN)
    if not (has_any_perm(request.user, 'manage_users', 'users_edit') or can_manage_agency_user(request.user, target)):
        return Response({'error': 'Sem permissão.'}, status=status.HTTP_403_FORBIDDEN)
    return _avatar_op(request, get_user_permissions(target), target)


def _avatar_op(request, perms, target):
    """Corpo compartilhado de upload/remoção de foto (self e admin). SEGURO: valida
    tamanho, VERIFICA a imagem com Pillow e a re-encoda como JPEG (descarta qualquer
    payload/EXIF). `target` = dono da foto; `request.user` = quem executou (log)."""
    from audit.tracking import log_event, user_display

    if request.method == 'DELETE':
        if perms.avatar or perms.avatar_original:
            if perms.avatar:
                delete_fieldfile(perms.avatar, 'avatar do usuário')
            if perms.avatar_original:
                delete_fieldfile(perms.avatar_original, 'avatar original do usuário')
            perms.avatar = None; perms.avatar_original = None; perms.avatar_crop = {}
            perms.save(update_fields=['avatar', 'avatar_original', 'avatar_crop'])
            log_event('delete', model_name='UserPermissions', model_label='Foto de perfil',
                      object_id=target.id, object_repr=f'Foto de perfil — {user_display(target)}', user=request.user)
        return Response(serialize_user(target))

    f = request.FILES.get('avatar') or request.FILES.get('file')
    if not f:
        return Response({'error': 'Nenhuma imagem enviada.'}, status=status.HTTP_400_BAD_REQUEST)

    # Pipeline CENTRAL de imagem (core.images): valida o conteúdo real (não a
    # extensão), corrige a orientação do EXIF, remove EXIF/GPS/ICC e converte
    # para WebP. Avatar não tem transparência → achata sobre branco.
    from core import images as imgsvc
    from django.core.exceptions import ValidationError as DjangoValidationError
    try:
        processed = imgsvc.process_image(
            f, preset='avatar', max_dim=512, flatten_bg=(255, 255, 255),
            max_bytes=_AVATAR_MAX_BYTES,
        )
    except DjangoValidationError as e:
        return Response({'error': (e.messages[0] if e.messages else 'Arquivo de imagem inválido.')},
                        status=status.HTTP_400_BAD_REQUEST)

    # SUBSTITUIÇÃO SEGURA: grava a nova, e só depois de o save() do registro
    # persistir a referência é que o arquivo antigo é apagado (ver abaixo).
    avatar_antigo = perms.avatar if perms.avatar else None
    perms.avatar.save(f'{target.id}.webp', processed.content, save=False)
    update_fields = ['avatar']

    # Não-destrutivo: guarda a imagem ORIGINAL (para reabrir/desfazer) + o recorte.
    from passengers.validators import sanitize_image, parse_crop
    orig = request.FILES.get('original')
    original_antigo = None
    if orig:
        try:
            cf = sanitize_image(orig, fmt='JPEG', max_dim=1600, bg=(255, 255, 255), max_bytes=_AVATAR_MAX_BYTES)
        except DjangoValidationError:
            cf = None
        if cf is not None:
            original_antigo = perms.avatar_original if perms.avatar_original else None
            perms.avatar_original.save(f'{target.id}_orig.webp', cf, save=False)
            update_fields.append('avatar_original')
    crop = parse_crop(request.data.get('crop'))
    if crop:
        perms.avatar_crop = crop
        update_fields.append('avatar_crop')

    perms.save(update_fields=update_fields)
    # Referências novas já persistidas → só agora os arquivos antigos saem do
    # storage (nunca antes: uma falha no meio deixaria o usuário sem foto).
    if avatar_antigo and avatar_antigo.name != perms.avatar.name:
        delete_fieldfile(avatar_antigo, 'avatar do usuário')
    if original_antigo and original_antigo.name != perms.avatar_original.name:
        delete_fieldfile(original_antigo, 'avatar original do usuário')
    log_event('upload', model_name='UserPermissions', model_label='Foto de perfil',
              object_id=target.id, object_repr=f'Foto de perfil — {user_display(target)}', user=request.user)
    return Response(serialize_user(target))


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def change_password(request):
    current = request.data.get('current_password', '')
    new_pw  = request.data.get('new_password', '')
    if not current or not new_pw:
        return Response({'error': 'Preencha todos os campos.'}, status=400)
    if not request.user.check_password(current):
        return Response({'error': 'Senha atual incorreta.'}, status=400)
    pw_err = _password_error(new_pw, request.user)
    if pw_err:
        return Response({'error': pw_err}, status=400)
    request.user.set_password(new_pw)
    request.user.save()
    update_session_auth_hash(request, request.user)
    return Response({'ok': True})


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def user_list(request):
    is_internal = has_any_perm(request.user, 'manage_users', 'users_view', 'users_edit', 'users_block', 'users_delete', 'users_manage_permissions')
    admin_ids = agency_admin_ids(request.user)
    if not is_internal and not admin_ids:
        return Response({'error': 'Sem permissão.'}, status=403)
    show_deleted = request.query_params.get('deleted') in ('1', 'true', 'True')
    if is_internal:
        users = User.objects.all().order_by('username')
    else:
        # Admin de agência: só vê os usuários da(s) agência(s) que ele administra,
        # e nunca contas internas (staff/superusuário).
        users = (User.objects
                 .filter(agency_memberships__agency_id__in=admin_ids, is_superuser=False, is_staff=False)
                 .distinct().order_by('username'))
    # Nada de select_related/prefetch/defer: `linhas_da_listagem` lê COLUNAS
    # (`.values()`), sem instanciar User nem UserPermissions — as 465 colunas de
    # permissão chegam prontas, numa consulta só, e os vínculos de agência em
    # outras duas. Era aqui que a listagem gastava o segundo dela.
    # Lixeira × lista: quem decide é o BANCO, não um `if` depois de montar
    # (quem decide é o BANCO, não um `if` depois de montar todo mundo:
    # filtrando em Python, abrir a lixeira — dois usuários — fazia o servidor
    # instanciar os 2.100 e jogar fora). Quem ainda não tem linha de permissões
    # conta como não-excluído: ela é criada na primeira leitura.
    from django.db.models import Q
    users = (users.filter(permissions__is_deleted=True) if show_deleted
             else users.filter(Q(permissions__is_deleted=False) | Q(permissions__isnull=True)))
    # `?para=seletor`: quem só vai desenhar um nome numa lista (o filtro do Log,
    # o seletor de usuário da operadora) não precisa de permissões, agências nem
    # datas — são 2.100 linhas, e o que ninguém lê é peso puro.
    return Response(linhas_da_listagem(users, seletor=request.query_params.get('para') == 'seletor'))


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def user_responsaveis(request):
    """Quem pode ASSUMIR um lead ou um currículo: id e nome, nada mais.

    Existe porque o campo "Responsável" das telas de Leads e Currículos é de
    quem atende (`leads_edit` / `curriculos_edit`), e a listagem de usuários
    acima é de quem administra usuários (`users_*`). Pedir as duas coisas ao
    mesmo tempo deixava quem só atende com a lista vazia (403) — e abrir a
    listagem inteira para ele entregaria e-mail, foto e vínculos de agência
    de 2.100 pessoas para escolher um nome.

    Só equipe interna, ativa e fora da lixeira: lead e currículo são
    atendidos pela operadora, e ninguém de agência assume um deles. A mesma
    regra de "interno" de `linhas_da_listagem` (sem vínculo de agência, ou
    staff/superusuário mesmo com vínculo).
    """
    if not has_any_perm(request.user, 'leads_edit', 'curriculos_edit'):
        return Response({'error': 'Sem permissão.'}, status=403)
    from .equipe import equipe_interna   # a mesma regra que valida o PATCH
    users = (equipe_interna()
             .order_by('first_name', 'last_name', 'username')
             .values('id', 'first_name', 'last_name', 'username'))
    return Response([
        {'id': u['id'], 'full_name': f"{u['first_name']} {u['last_name']}".strip() or u['username']}
        for u in users
    ])


# ── Seletor de usuário: busca no SERVIDOR, uma página por vez ────────────────
# As telas que oferecem "escolha uma pessoa" baixavam a lista inteira e
# filtravam no navegador. Com 2.100 usuários isso é megabytes por abertura de
# pop-up — e é o navegador que trava, não o servidor.

# Quem legitimamente usa um seletor de usuário. É a soma das telas que oferecem
# "escolha uma pessoa", cada uma com a permissão que já a governa:
#   · painel de Usuários e os arquivos de outra pessoa .... users_*
#   · filtro "usuário" do Log ............................. log_*/view_audit_log
#   · avisos da Lista de Passageiros ..................... lists_*
#   · vendedor do contrato e das comissões ............... contracts_*/commissions_*
#   · reservas e financeiro (quem lançou, quem recebe) ... reservas_*/financeiro_view
#   · compartilhar documento ............................. documentos_share
#   · responsável de Lead/Currículo ...................... leads_*/curriculos_*
#   · promotor da agência ................................ agencies_edit
# Autenticado sem NENHUMA delas não passa: um seletor aberto a qualquer conta
# seria uma listinha de e-mails de toda a operadora à disposição de quem só
# entrou no sistema.
PERMISSOES_DO_SELETOR = (
    'manage_users', 'users_view', 'users_edit', 'users_block', 'users_delete',
    'users_manage_permissions', 'users_files_view', 'users_files_share',
    'log_view', 'view_audit_log', 'log_page_views',
    'lists_view', 'lists_edit',
    'contracts_view', 'contracts_edit', 'contracts_change_seller',
    'commissions_view', 'commissions_view_all',
    'reservas_view', 'reservas_view_all',
    'financeiro_view',
    'documentos_share',
    'leads_view', 'leads_edit', 'curriculos_view', 'curriculos_edit',
    'agencies_edit',
)

SELETOR_PAGE_SIZE     = 20    # o que cabe numa lista suspensa sem rolar até o fim
SELETOR_PAGE_SIZE_MAX = 50    # teto: ninguém usa o seletor para baixar a base
SELETOR_MAX_IDS       = 50    # rótulos já escolhidos em UMA tela

# O seletor desenha foto + nome + e-mail — e DE ONDE a pessoa é. Nada de
# permissões, CPF nem datas: colunas que ninguém lê ali e que fazem a resposta
# crescer.
CAMPOS_DO_SELETOR_ENXUTO = ('id', 'first_name', 'last_name', 'username', 'email',
                            'permissions__avatar')


def _ids_do_seletor(valor):
    """"12,7,x,12" → [12, 7] (sem repetir, no máximo SELETOR_MAX_IDS).

    Devolve None quando o parâmetro não veio — que é diferente de ter vindo
    vazio/ilegível (aí a resposta é uma lista vazia mesmo, e não a base toda).
    """
    if valor is None:
        return None
    ids, vistos = [], set()
    for pedaco in str(valor).split(','):
        pedaco = pedaco.strip()
        if not pedaco.isdigit():
            continue
        numero = int(pedaco)
        if numero in vistos:
            continue
        vistos.add(numero)
        ids.append(numero)
        if len(ids) >= SELETOR_MAX_IDS:
            break
    return ids


def _page_size_do_seletor(valor):
    """Teto no servidor: `?page_size=5000` não pode virar "manda a base toda"."""
    try:
        pedido = int(valor)
    except (TypeError, ValueError):
        return SELETOR_PAGE_SIZE
    if pedido < 1:
        return SELETOR_PAGE_SIZE
    return min(pedido, SELETOR_PAGE_SIZE_MAX)


def _busca_do_seletor(users, q):
    """Casa nome, sobrenome, username, e-mail, telefone e CPF — ignorando
    acento e caixa.

    Cada palavra digitada tem de aparecer em ALGUM desses campos: é assim que
    "ana silva" acha quem tem `first_name='Ana'` e `last_name='Silva'` (um
    `icontains` do texto inteiro num campo só não acharia ninguém).

    DOCUMENTO E TELEFONE entram porque é por eles que se procura uma PESSOA
    quando o nome não basta (dois "Ana Silva" na operadora) — e porque a página
    de Usuários procura por eles desde 30/09/2026: sem isto, o mesmo termo acha
    na lista e não acha no seletor, que é o pior jeito de a busca errar.
    """
    from django.db.models import Q
    for termo in strip_accents(q).split():
        condicao = (
            Q(first_name__unaccent__icontains=termo) |
            Q(last_name__unaccent__icontains=termo) |
            Q(username__unaccent__icontains=termo) |
            Q(email__unaccent__icontains=termo) |
            Q(permissions__phone__unaccent__icontains=termo)
        )
        # O CPF do usuário é guardado só com os dígitos (11 caracteres), e quem
        # procura digita tanto "069.309.480-04" quanto "069309". Menos de três
        # dígitos casaria meio cadastro e não estreita nada.
        digitos = ''.join(c for c in termo if c.isdigit())
        if len(digitos) >= 3:
            condicao |= Q(permissions__cpf__contains=digitos)
        users = users.filter(condicao)
    return users


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def user_seletor(request):
    """Busca ENXUTA e paginada de usuários, para os seletores e filtros da tela.

    `GET /api/users/seletor/?q=&page=&page_size=&ids=`
      · `q`         — texto; ignora acento e caixa; casa nome, sobrenome,
                      username e e-mail (cada palavra em algum dos campos).
      · `page_size` — padrão 20, teto 50. O seletor mostra uma página; quem
                      precisa da base inteira tem a listagem de Usuários.
      · `page`      — 1 em diante; página fora do intervalo devolve a primeira.
      · `ids`       — "12,7": resolve o RÓTULO de quem já está escolhido no
                      formulário sem baixar a lista. Ignora `q`/`page_size` e
                      devolve os encontrados de uma vez (máx. 50). Só aqui
                      entram inativos e gente da lixeira: o formulário precisa
                      desenhar o nome de quem foi escolhido ANTES de sair.

    Resposta: `{"count": N, "results": [{id, full_name, email, avatar_url}]}` —
    nada além disso.

    Sem `q` devolve a PRIMEIRA PÁGINA em ordem de nome, nunca a base inteira:
    o seletor abre mostrando alguém e o resto vem quando se digita.

    Permissão: autenticado E com pelo menos uma das permissões das telas que
    têm seletor de usuário (`PERMISSOES_DO_SELETOR`, acima). Quem é de agência
    só enxerga usuários da(s) própria(s) agência(s) — a mesma regra de escopo
    de `agency_scope_ids`; sem isso, uma permissão qualquer de agência viraria
    a lista de e-mails da operadora inteira.
    """
    if not has_any_perm(request.user, *PERMISSOES_DO_SELETOR):
        return Response({'error': 'Sem permissão.'}, status=403)

    users = User.objects.all()
    scope = agency_scope_ids(request.user)   # None p/ equipe interna
    if scope is not None:
        users = users.filter(agency_memberships__agency_id__in=scope).distinct()

    ids = _ids_do_seletor(request.query_params.get('ids'))
    if ids is not None:
        # Rótulo do que já está escolhido: quem saiu da empresa continua
        # aparecendo no campo que o guardou (senão a tela mostra "Usuário #37").
        users = users.filter(id__in=ids)
        tamanho = max(len(ids), 1)
    else:
        from django.db.models import Q
        users = (users.filter(is_active=True)
                 .filter(Q(permissions__is_deleted=False) | Q(permissions__isnull=True)))
        q = (request.query_params.get('q') or '').strip()
        if q:
            users = _busca_do_seletor(users, q)
        tamanho = _page_size_do_seletor(request.query_params.get('page_size'))

    from django.core.paginator import Paginator
    from .equipe import e_da_operadora

    """A OPERADORA VEM PRIMEIRO, sempre.

    Pedido do Fred (29/09/2026), no filtro de usuário do Log: *"quero diferença
    entre os usuários da operadora e os de agência; as primeiras opções são
    sempre os da operadora"*. E é a casa dele: procurar quem fez alguma coisa
    começa pela equipe — só que a ordem alfabética punha duas mil contas de
    agência na frente, e a primeira página não tinha ninguém de dentro.

    A ordem é `operadora primeiro, depois nome`, e vai junto DE ONDE a pessoa é
    (`agencia`): sem o rótulo, dois nomes iguais em lados diferentes do balcão
    ficam indistinguíveis na lista.
    """
    # `.values()` em vez de instanciar User: o seletor lê cinco colunas, e é a
    # mesma economia da listagem (nada de UserPermissions com 465 campos).
    users = users.annotate(e_da_operadora=e_da_operadora())
    ordenado = (users.order_by('-e_da_operadora', 'first_name', 'last_name', 'username')
                     .values(*CAMPOS_DO_SELETOR_ENXUTO, 'e_da_operadora'))
    pagina = Paginator(ordenado, tamanho)
    atual = pagina.get_page(request.query_params.get('page'))   # trata página inválida
    # O nome da agência vem em UMA consulta para a página inteira: uma por linha
    # seria o N+1 de sempre, e são vinte linhas por abertura de menu.
    de_agencia = [r['id'] for r in atual if not r['e_da_operadora']]
    agencias = {}
    if de_agencia:
        from agencies.models import AgencyMember
        for vinculo in (AgencyMember.objects
                        .filter(user_id__in=de_agencia)
                        .select_related('agency')
                        .order_by('id')):
            agencias.setdefault(vinculo.user_id, vinculo.agency.name if vinculo.agency else '')
    return Response({
        'count': pagina.count,
        'results': [{
            'id':         r['id'],
            'full_name':  f"{r['first_name']} {r['last_name']}".strip() or r['username'],
            'email':      r['email'],
            'avatar_url': _url_do_avatar(r['permissions__avatar']),
            'operadora':  bool(r['e_da_operadora']),
            'agencia':    agencias.get(r['id'], ''),
        } for r in atual],
    })


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def user_lookup_cpf(request):
    """Consulta ANTES de cadastrar: este CPF já é de alguém?

    É o primeiro passo do "Novo usuário" — o e-mail não serve para essa
    pergunta (ele muda de dono quando alguém sai da vaga), então quem responde
    é o CPF. Três respostas possíveis:
      - livre                → pode cadastrar do zero
      - já existe, ativo     → é a mesma pessoa; edite o cadastro dela
      - já existe, excluído  → ela já trabalhou aqui; restaure em vez de duplicar

    Quem não pode gerenciar aquela conta recebe só o "existe", sem nome nem
    e-mail: a consulta não pode virar um jeito de descobrir quem trabalha na
    operadora digitando CPFs.
    """
    if not (has_any_perm(request.user, 'manage_users', 'users_edit') or agency_admin_ids(request.user)):
        return Response({'error': 'Sem permissão.'}, status=403)

    cpf, erro = parse_cpf(request.query_params.get('cpf'))
    if not cpf:
        return Response({'error': erro or 'Informe o CPF.'}, status=400)

    ativo, lixeira = dono_do_cpf(cpf)
    achado = ativo or lixeira
    if not achado:
        return Response({'found': False, 'cpf': format_cpf(cpf)})

    perms = get_user_permissions(achado)
    pode_ver = (has_any_perm(request.user, 'manage_users', 'users_edit')
                or can_manage_agency_user(request.user, achado))
    if not pode_ver:
        return Response({'found': True, 'visible': False, 'deleted': bool(lixeira),
                         'cpf': format_cpf(cpf)})
    return Response({
        'found': True, 'visible': True, 'deleted': bool(lixeira),
        'cpf': format_cpf(cpf),
        'user': serialize_user(achado, perms),
    })


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def user_create(request):
    is_internal_mgr = has_any_perm(request.user, 'manage_users', 'users_edit')
    actor_admin_ids = agency_admin_ids(request.user)
    if not (is_internal_mgr or actor_admin_ids):
        return Response({'error': 'Sem permissão.'}, status=403)
    # Admin de agência (não interno) cria só usuários DA agência dele: vira membro
    # automaticamente e recebe o perfil padrão de agência (não pode forjar permissões).
    is_agency_admin_create = bool(actor_admin_ids) and not is_internal_mgr
    data       = request.data
    email      = data.get('email', '').strip().lower()
    first_name = data.get('first_name', '').strip()
    last_name  = data.get('last_name', '').strip()

    if not email:
        return Response({'error': 'E-mail é obrigatório.'}, status=400)
    if User.objects.filter(email__iexact=email).exists():
        return Response({'error': 'E-mail já cadastrado.'}, status=400)

    # CPF é obrigatório em conta NOVA: é ele que diz quem é a pessoa. O e-mail,
    # na operadora, é do cargo — muda de dono quando alguém sai.
    cpf, erro_cpf = parse_cpf(data.get('cpf'))
    if not cpf:
        return Response({'error': erro_cpf or 'CPF é obrigatório.'}, status=400)
    conflito = erro_de_cpf_repetido(cpf)
    if conflito:
        return conflito

    user = User.objects.create_user(
        username=email, password=None, email=email,
        first_name=first_name, last_name=last_name,
    )
    if request.user.is_superuser and data.get('is_superuser'):
        user.is_superuser = True
        user.is_staff     = True
        user.save()
    if not user.is_superuser:
        from config_api.models import PermissionProfile
        can_perms = has_any_perm(request.user, 'manage_users', 'users_manage_permissions')
        want_agency_profile = bool(data.get('agency_user')) or is_agency_admin_create
        prof = None
        if want_agency_profile:
            # Usuário de AGÊNCIA: recebe automaticamente o perfil marcado como
            # "padrão de agência" nas Configurações (template controlado pelos admins).
            prof = PermissionProfile.objects.filter(is_agency_default=True, is_deleted=False).first()
        elif can_perms and data.get('profile_id'):
            # Usuário vinculado a um perfil escolhido no cadastro.
            prof = PermissionProfile.objects.filter(pk=data['profile_id'], is_deleted=False).first()
        if prof:
            # Vínculo VIVO: editar o perfil depois re-aplica a este usuário.
            # O perfil PADRÃO da agência é um template confiável (aplica pleno, dá o
            # baseline mesmo que o admin da agência não tenha). Já um perfil ESCOLHIDO
            # por gestor interno passa pelo filtro do ator — não-super não escala
            # atribuindo um perfil forte (A-01).
            apply_profile(user, prof, actor=None if want_agency_profile else request.user)
        elif not want_agency_profile:
            perm_data = dict(data)
            if not can_perms:
                perm_data.pop('permissions', None)
            _apply_permissions(user, perm_data, actor=request.user)

        # Admin de agência pode ajustar as permissões JÁ na criação: parte do
        # baseline (perfil padrão, aplicado acima) e sobrepõe com o que ele escolheu,
        # SEMPRE limitado às permissões que ele mesmo tem (actor=request.user). Se
        # customizou em relação ao perfil, desvincula (senão o link vivo sobrescreveria).
        if is_agency_admin_create and isinstance(data.get('permissions'), dict):
            sent = data['permissions']
            _apply_permissions(user, {'permissions': sent}, actor=request.user)
            base = prof.permissions if (prof and isinstance(prof.permissions, dict)) else {}
            actor_perms = get_user_permissions(request.user)
            customized = any(bool(sent.get(k)) != bool(base.get(k))
                             for k in PERMISSION_FIELDS if getattr(actor_perms, k, False))
            if customized:
                up = get_user_permissions(user)
                if up.profile_id is not None:
                    up.profile = None
                    up.save(update_fields=['profile'])

    # Admin de agência: vincula o novo usuário à agência dele (senão ficaria órfão
    # e invisível). Usa a agência informada, se for uma que ele administra, ou a
    # única que ele administra.
    if is_agency_admin_create:
        from agencies.models import AgencyMember
        req_ag = data.get('agency_id')
        try:
            req_ag = int(req_ag) if req_ag is not None else None
        except (TypeError, ValueError):
            req_ag = None
        target_agency = req_ag if req_ag in actor_admin_ids else actor_admin_ids[0]
        AgencyMember.objects.get_or_create(agency_id=target_agency, user=user, defaults={'role': 'operator'})

    # O CPF já foi validado lá em cima — grava junto com o resto do perfil.
    perms_cpf = get_user_permissions(user)
    perms_cpf.cpf = cpf
    perms_cpf.save(update_fields=['cpf'])

    if ('phone' in data or 'birth_date' in data or 'is_seller' in data or 'is_promoter' in data
            or 'seller_commission_percent' in data or 'job_role' in data
            or 'job_role_states' in data or 'team' in data or 'show_on_site' in data
            or any(c in data for c in MARCAS_DO_SITE)):
        perms = get_user_permissions(user)
        fields = []
        if 'phone' in data:
            perms.phone = (data.get('phone') or '').strip(); fields.append('phone')
        if 'birth_date' in data:
            perms.birth_date, _erro = _data_de_aniversario(data.get('birth_date'))
            fields.append('birth_date')
        if 'is_seller' in data:
            perms.is_seller = bool(data.get('is_seller')); fields.append('is_seller')
        if 'is_promoter' in data:
            perms.is_promoter = bool(data.get('is_promoter')); fields.append('is_promoter')
        if 'seller_commission_percent' in data:
            v = data.get('seller_commission_percent')
            perms.seller_commission_percent = None if v in (None, '') else v
            fields.append('seller_commission_percent')
        if 'job_role' in data:
            perms.job_role_id = _valid_job_role_id(data.get('job_role')); fields.append('job_role')
        if 'team' in data:
            perms.team_id = _valid_team_id(data.get('team')); fields.append('team')
        if 'job_role' in data or 'job_role_states' in data:
            bruto = data.get('job_role_states', perms.job_role_states)
            perms.job_role_states = _estados_do_cargo(perms.job_role_id, bruto)
            fields.append('job_role_states')
        if 'show_on_site' in data:
            perms.show_on_site = bool(data.get('show_on_site')); fields.append('show_on_site')
        for campo in MARCAS_DO_SITE:
            if campo in data:
                setattr(perms, campo, bool(data.get(campo))); fields.append(campo)
        perms.save(update_fields=fields)

    # Sempre envia convite por e-mail para o novo usuário definir a própria senha
    try:
        invite     = InviteToken.objects.create(
            email=user.email, first_name=user.first_name, last_name=user.last_name,
            is_staff=user.is_staff, created_by=request.user,
        )
        url        = f"{settings.FRONTEND_URL}/aceitar-convite?token={invite.token}"
        invited_by = request.user.get_full_name() or request.user.username
        send_invite(user.email, user.first_name, url, invited_by)
    except Exception:
        pass  # Falha no envio não cancela a criação do usuário

    return Response(serialize_user(user), status=201)


def _pode_ver_usuario(actor, alvo):
    """Quem enxerga UM usuário é quem enxerga a lista: gestor interno, ou admin
    de agência limitado às contas da agência dele (e nunca a contas internas)."""
    if has_any_perm(actor, 'manage_users', 'users_view', 'users_edit', 'users_block',
                    'users_delete', 'users_manage_permissions'):
        return True
    admin_ids = agency_admin_ids(actor)
    if not admin_ids:
        return False
    if alvo.is_superuser or alvo.is_staff:
        return False
    return alvo.agency_memberships.filter(agency_id__in=admin_ids).exists()


@api_view(['GET', 'PUT', 'PATCH'])
@permission_classes([IsAuthenticated])
def user_update(request, pk):
    try:
        user = User.objects.get(pk=pk)
    except User.DoesNotExist:
        return Response({'error': 'Usuário não encontrado.'}, status=404)

    # GET = ler UM usuário. Existe para a tela trocar só a linha que mudou quando
    # o WebSocket avisa (antes ela baixava as 2.100 linhas de novo, 1,5 MB, a
    # cada aviso — inclusive no aviso de um login qualquer). Mesmo formato da
    # listagem (`enxuto`), para a linha nova encaixar sem tradução.
    if request.method == 'GET':
        if not _pode_ver_usuario(request.user, user):
            return Response({'error': 'Sem permissão.'}, status=403)
        return Response(serialize_user(user, enxuto=True))
    # Fronteira de privilégio: um não-superusuário NUNCA edita uma conta
    # superusuária. Sem isso, quem tem users_edit poderia trocar o e-mail de um
    # superadmin, disparar forgot-password e assumir a conta (takeover / A-02).
    if not _can_target_user(request.user, user):
        return Response({'error': 'Você não tem permissão para editar esta conta.'}, status=403)
    # Admin de agência pode editar os usuários da agência dele (limitado às
    # permissões que ele mesmo tem; ver _apply_permissions/actor abaixo).
    is_agency_admin_edit = can_manage_agency_user(request.user, user)
    if not (has_any_perm(request.user, 'manage_users', 'users_edit', 'users_block', 'users_manage_permissions') or is_agency_admin_edit):
        return Response({'error': 'Sem permissão.'}, status=403)

    data = request.data
    if has_any_perm(request.user, 'manage_users', 'users_edit') or is_agency_admin_edit:
        # ── CPF ───────────────────────────────────────────────────────────────
        # É a IDENTIDADE da pessoa, então é campo FIXO: uma vez gravado, não
        # muda. Um CPF que se pode trocar não identifica ninguém — bastaria
        # editá-lo para uma conta virar outra pessoa, levando junto todo o
        # histórico dela.
        #
        # Só é COBRADO quando se edita o CADASTRO (nome, e-mail ou o próprio
        # CPF) — é assim que as contas antigas, que nasceram sem ele, vão
        # ficando identificadas, sem travar ninguém de uma vez. Uma ação pontual
        # (bloquear, trocar o cargo, mexer em permissão) passa direto: senão
        # bastaria um usuário sem CPF para o botão de bloquear parar de
        # funcionar.
        #
        # A única porta é o superusuário CORRIGIR um CPF digitado errado, e
        # ainda assim de propósito (`cpf_corrigir: true`) — sem isso, o erro de
        # digitação só se resolveria apagando a conta e perdendo o histórico.
        perms_atual = get_user_permissions(user)
        editando_cadastro = any(k in data for k in ('cpf', 'email', 'first_name', 'last_name'))
        if 'cpf' in data or (editando_cadastro and not perms_atual.cpf):
            cpf, erro_cpf = parse_cpf(data.get('cpf') if 'cpf' in data else perms_atual.cpf)
            if not cpf:
                return Response({'error': erro_cpf or 'CPF é obrigatório.'}, status=400)
            if cpf != perms_atual.cpf:
                if perms_atual.cpf:
                    if not (request.user.is_superuser and data.get('cpf_corrigir')):
                        return Response({'error': (
                            'O CPF identifica a pessoa e não pode ser alterado. '
                            'Se foi digitado errado, um superusuário corrige pela opção '
                            '“Corrigir CPF”.')}, status=400)
                    from audit.tracking import log_event
                    anterior = perms_atual.cpf
                    log_event('update', model_name='UserPermissions', model_label='Usuário',
                              object_id=user.id,
                              object_repr=f'{user.first_name} {user.last_name}'.strip() or user.email or user.username,
                              changes={'cpf': {'antes': format_cpf(anterior), 'depois': format_cpf(cpf)}},
                              user=request.user)
                conflito = erro_de_cpf_repetido(cpf, excluir_user_id=user.pk)
                if conflito:
                    return conflito
                perms_atual.cpf = cpf
                perms_atual.save(update_fields=['cpf'])

        if 'first_name' in data: user.first_name = data['first_name']
        if 'last_name'  in data: user.last_name  = data['last_name']
        if 'email' in data:
            new_email = (data['email'] or '').strip().lower()
            if not new_email:
                return Response({'error': 'E-mail é obrigatório.'}, status=400)
            if new_email != user.email:
                if User.objects.filter(email__iexact=new_email).exclude(pk=user.pk).exists():
                    return Response({'error': 'E-mail já está em uso por outra conta.'}, status=400)
                # username == email em todo o sistema; manter sincronizado para o login
                # (que busca por e-mail e autentica pelo username) não quebrar.
                user.email    = new_email
                user.username = new_email
    if has_any_perm(request.user, 'manage_users', 'users_edit', 'users_block') or is_agency_admin_edit:
        if 'is_active'  in data: user.is_active  = bool(data['is_active'])

    # Apenas superusuários existentes podem conceder/revogar superusuário
    if request.user.is_superuser and 'is_superuser' in data:
        new_is_superuser = bool(data['is_superuser'])
        if user.pk == request.user.pk and user.is_superuser and not new_is_superuser:
            return Response({'error': 'Não é possível remover sua própria permissão de superusuário.'}, status=400)
        user.is_superuser = new_is_superuser
        if new_is_superuser:
            user.is_staff = True

    user.save()
    if not user.is_superuser:
        from config_api.models import PermissionProfile
        # Gestor interno pode vincular perfil; admin de agência edita permissões,
        # mas SEMPRE limitado às que ele tem (actor=request.user filtra) e NUNCA
        # pode forjar um perfil (evita escalar concedendo um perfil forte).
        internal_perms = has_any_perm(request.user, 'manage_users', 'users_manage_permissions')
        can_perms = internal_perms or is_agency_admin_edit
        perm_data = dict(data)
        if not can_perms:
            perm_data.pop('permissions', None)
            perm_data.pop('profile_id', None)
        if not internal_perms:
            perm_data.pop('profile_id', None)   # só gestor interno linka perfil
        if internal_perms and perm_data.get('profile_id'):
            # Vincula a um perfil (link vivo). Editar o perfil depois re-aplica aqui.
            prof = PermissionProfile.objects.filter(pk=perm_data['profile_id'], is_deleted=False).first()
            if prof:
                apply_profile(user, prof, actor=request.user)
            else:
                _apply_permissions(user, perm_data, actor=request.user)
        else:
            _apply_permissions(user, perm_data, actor=request.user)
            # O front manda profile_id=null ao mexer numa permissão à mão: desvincula.
            if 'profile_id' in perm_data:
                perms = get_user_permissions(user)
                if perms.profile_id is not None:
                    perms.profile = None
                    perms.save(update_fields=['profile'])
    else:
        get_user_permissions(user).save()
    if (('phone' in data or 'birth_date' in data or 'is_seller' in data or 'is_promoter' in data or 'seller_commission_percent' in data or 'job_role' in data or 'team' in data
            or 'job_role_states' in data
            or 'show_on_site' in data or 'lock_photo' in data or 'lock_profile' in data
            or any(c in data for c in MARCAS_DO_SITE)
            or 'require_two_factor' in data)
            and (has_any_perm(request.user, 'manage_users', 'users_edit') or is_agency_admin_edit)):
        perms = get_user_permissions(user)
        fields = []
        if 'phone' in data:
            perms.phone = (data.get('phone') or '').strip(); fields.append('phone')
        if 'birth_date' in data:
            valor, erro = _data_de_aniversario(data.get('birth_date'))
            if erro:
                return Response({'error': erro}, status=400)
            perms.birth_date = valor; fields.append('birth_date')
        if 'is_seller' in data:
            perms.is_seller = bool(data.get('is_seller')); fields.append('is_seller')
        if 'is_promoter' in data:
            perms.is_promoter = bool(data.get('is_promoter')); fields.append('is_promoter')
        if 'seller_commission_percent' in data:
            v = data.get('seller_commission_percent')
            perms.seller_commission_percent = None if v in (None, '') else v
            fields.append('seller_commission_percent')
        if 'job_role' in data:
            perms.job_role_id = _valid_job_role_id(data.get('job_role')); fields.append('job_role')
        if 'team' in data:
            perms.team_id = _valid_team_id(data.get('team')); fields.append('team')
        if 'job_role' in data or 'job_role_states' in data:
            bruto = data.get('job_role_states', perms.job_role_states)
            perms.job_role_states = _estados_do_cargo(perms.job_role_id, bruto)
            fields.append('job_role_states')
        if 'show_on_site' in data:
            perms.show_on_site = bool(data.get('show_on_site')); fields.append('show_on_site')
        for campo in MARCAS_DO_SITE:
            if campo in data:
                setattr(perms, campo, bool(data.get(campo))); fields.append(campo)
        if 'lock_photo' in data:
            perms.lock_photo = bool(data.get('lock_photo')); fields.append('lock_photo')
        if 'lock_profile' in data:
            perms.lock_profile = bool(data.get('lock_profile')); fields.append('lock_profile')
        if 'require_two_factor' in data:
            novo_valor = bool(data.get('require_two_factor'))
            # A marca de tempo só se mexe quando o estado MUDA: religar depois de
            # desligar recomeça a contagem; salvar a tela de novo, com a exigência
            # já ligada, não pode reiniciá-la e derrubar quem está trabalhando.
            if novo_valor != perms.require_two_factor:
                perms.require_two_factor_since = timezone.now() if novo_valor else None
                fields.append('require_two_factor_since')
            perms.require_two_factor = novo_valor
            fields.append('require_two_factor')
        perms.save(update_fields=fields)
    # Se virou conta interna (staff/superusuário), deixa de ser usuário de agência →
    # remove os vínculos de agência (senão continuava aparecendo na agência).
    drop_agency_memberships_if_internal(user)
    return Response(serialize_user(user))


@api_view(['POST'])
@throttle_classes([PasswordResetRateThrottle])
@permission_classes([AllowAny])
def forgot_password(request):
    email = request.data.get('email', '').strip()
    if not email:
        return Response({'error': 'Informe o e-mail.'}, status=400)
    try:
        user = User.objects.get(email__iexact=email, is_active=True)
    except User.DoesNotExist:
        # Não revela se o e-mail existe ou não (segurança). Usuários desativados
        # (soft-delete) também caem aqui e não recebem link.
        return Response({'message': 'Se este e-mail estiver cadastrado, você receberá um link em breve.'})

    # Invalida links anteriores ainda não usados: só o mais recente vale (reduz a
    # janela de tokens válidos coexistindo).
    PasswordResetToken.objects.filter(user=user, used=False).update(used=True)
    token = PasswordResetToken.objects.create(user=user)
    url   = f"{settings.FRONTEND_URL}/redefinir-senha?token={token.token}"
    send_reset_password(user.email, user.first_name, url)
    return Response({'message': 'Se este e-mail estiver cadastrado, você receberá um link em breve.'})


@api_view(['POST'])
@throttle_classes([PasswordResetRateThrottle])
@permission_classes([AllowAny])
def reset_password(request):
    token_str = request.data.get('token', '').strip()
    password  = request.data.get('password', '')
    if not token_str or not password:
        return Response({'error': 'Token e nova senha são obrigatórios.'}, status=400)
    try:
        token = PasswordResetToken.objects.get(token=token_str)
    except PasswordResetToken.DoesNotExist:
        return Response({'error': 'Link inválido ou expirado.'}, status=400)
    if not token.is_valid:
        return Response({'error': 'Link inválido ou expirado.'}, status=400)
    # Conta desativada (soft-delete) não redefine senha — evita reativar acesso via
    # um token emitido antes da desativação (ou por admin_send_reset).
    if not token.user.is_active:
        return Response({'error': 'Conta desativada. Contate o administrador.'}, status=400)
    pw_err = _password_error(password, token.user)
    if pw_err:
        return Response({'error': pw_err}, status=400)
    token.user.set_password(password)
    token.user.save()
    token.used = True
    token.save()
    return Response({'message': 'Senha redefinida com sucesso.', 'email': token.user.email})


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def send_user_invite(request, pk):
    if not has_any_perm(request.user, 'manage_users', 'users_edit'):
        return Response({'error': 'Sem permissão.'}, status=403)
    try:
        user = User.objects.get(pk=pk)
    except User.DoesNotExist:
        return Response({'error': 'Usuário não encontrado.'}, status=404)
    # Fronteira de privilégio: não-superusuário não dispara convite de ativação
    # para conta superusuária (mesma classe de risco do admin_send_reset).
    if not _can_target_user(request.user, user):
        return Response({'error': 'Você não tem permissão para esta ação.'}, status=403)

    invite = InviteToken.objects.create(
        email=user.email, first_name=user.first_name, last_name=user.last_name,
        is_staff=user.is_staff, created_by=request.user,
    )
    url   = f"{settings.FRONTEND_URL}/aceitar-convite?token={invite.token}"
    invited_by = request.user.get_full_name() or request.user.username
    send_invite(user.email, user.first_name, url, invited_by)
    return Response({'message': f'Convite enviado para {user.email}.'})


@api_view(['GET', 'POST'])
# Conferir o convite roda ao ABRIR o link, sem ninguém pedir: escopo próprio,
# largo (ver core/throttling.py::TokenValidationRateThrottle). Na cota de
# "convidar" (10/hora por IP), recarregar a tela do convite bastava para a
# pessoa ver "convite inválido" e ficar sem caminho.
@throttle_classes([TokenValidationRateThrottle])
@permission_classes([AllowAny])
def validate_invite(request):
    # F-01: token vai no corpo (POST) para não vazar em URL/logs/histórico. O GET
    # com ?token= é mantido só como compatibilidade temporária (DEPRECATED) e não
    # é mais usado pelo frontend.
    token_str = (request.data.get('token') if request.method == 'POST'
                 else request.query_params.get('token', '')) or ''
    try:
        invite = InviteToken.objects.get(token=token_str)
    except InviteToken.DoesNotExist:
        return Response({'error': 'Convite inválido ou expirado.'}, status=400)
    if not invite.is_valid:
        return Response({'error': 'Convite inválido ou expirado.'}, status=400)
    return Response({'email': invite.email, 'first_name': invite.first_name, 'last_name': invite.last_name})


@api_view(['POST'])
@throttle_classes([TokenValidationRateThrottle])
@permission_classes([AllowAny])
def validate_reset_token(request):
    """F-07: valida o token de redefinição no CARREGAMENTO da página, para mostrar
    "link inválido/expirado" antes de o usuário digitar a senha. O submit
    (reset_password) continua validando também — esta checagem é só de UX."""
    token_str = (request.data.get('token') or '').strip()
    if not token_str:
        return Response({'error': 'Token ausente.'}, status=400)
    try:
        token = PasswordResetToken.objects.get(token=token_str)
    except PasswordResetToken.DoesNotExist:
        return Response({'error': 'Link inválido ou expirado.'}, status=400)
    if not token.is_valid:
        return Response({'error': 'Link inválido ou expirado.'}, status=400)
    return Response({'valid': True, 'email': token.user.email})


@api_view(['POST'])
@throttle_classes([InviteRateThrottle])
@permission_classes([AllowAny])
def accept_invite(request):
    from config_api.models import TermsAndConditions

    token_str = request.data.get('token', '').strip()
    password  = request.data.get('password', '')
    if not token_str or not password:
        return Response({'error': 'Token e senha são obrigatórios.'}, status=400)
    terms = TermsAndConditions.get()
    if _has_visible_text(terms.content) and not request.data.get('terms_accepted'):
        return Response({'error': 'É preciso concordar com os Termos e Condições.'}, status=400)
    try:
        invite = InviteToken.objects.get(token=token_str)
    except InviteToken.DoesNotExist:
        return Response({'error': 'Convite inválido ou expirado.'}, status=400)
    if not invite.is_valid:
        return Response({'error': 'Convite inválido ou expirado.'}, status=400)

    # Cria ou atualiza o usuário.
    # Obs.: não usar get_or_create(email__iexact=...) — o lookup "__iexact" não é
    # um campo do model e quebra o ramo de criação (TypeError/FieldError). Buscamos
    # por lookup e instanciamos manualmente quando não existe.
    user = User.objects.filter(email__iexact=invite.email).first()
    if user is None:
        user = User(username=invite.email.lower(), email=invite.email)
    user.email      = invite.email
    user.username   = invite.email.lower()
    user.first_name = invite.first_name
    user.last_name  = invite.last_name
    user.is_active  = True
    # Valida a política de senha já com os dados do usuário (similaridade) — F-03.
    pw_err = _password_error(password, user)
    if pw_err:
        return Response({'error': pw_err}, status=400)
    user.set_password(password)
    user.save()

    if _has_visible_text(terms.content):
        perms = get_user_permissions(user)
        perms.terms_accepted_at = timezone.now()
        perms.save(update_fields=['terms_accepted_at'])

    invite.used = True
    invite.save()

    return Response({'message': 'Conta ativada com sucesso.', 'email': user.email})


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def accept_terms(request):
    """Usuário já logado confirma que leu/concorda com os Termos e Condições
    vigentes — usado no gate pós-login (quem já tinha senha definida)."""
    perms = get_user_permissions(request.user)
    perms.terms_accepted_at = timezone.now()
    perms.save(update_fields=['terms_accepted_at'])
    return Response(serialize_user(request.user, perms))


@api_view(['DELETE'])
@permission_classes([IsAuthenticated])
def user_delete(request, pk):
    """Soft-delete — nunca remove o usuário do banco. Marca como excluído
    (vai pra aba "Excluídos") e desativa o login; só um superusuário pode
    restaurar ou remover de vez (ver user_restore/user_purge)."""
    try:
        user = User.objects.get(pk=pk)
    except User.DoesNotExist:
        return Response({'error': 'Usuário não encontrado.'}, status=404)
    if not (request.user.is_superuser or has_any_perm(request.user, 'users_delete')
            or can_manage_agency_user(request.user, user)):
        return Response({'error': 'Sem permissão para excluir usuários.'}, status=403)
    # Fronteira de privilégio: não-superusuário não exclui/desativa conta superusuária.
    if not _can_target_user(request.user, user):
        return Response({'error': 'Você não tem permissão para editar esta conta.'}, status=403)
    if user == request.user:
        return Response({'error': 'Não é possível excluir seu próprio usuário.'}, status=400)
    perms = get_user_permissions(user)
    perms.is_deleted = True
    perms.deleted_at = timezone.now()
    perms.save(update_fields=['is_deleted', 'deleted_at'])
    user.is_active = False
    user.save(update_fields=['is_active'])
    # O e-mail volta para a operadora: quem assumir a vaga usa o mesmo endereço.
    # Quem continua identificando esta conta é o CPF, que fica onde está.
    liberar_email(user, perms)
    _log_user_action(request.user, user, 'delete')
    return Response(status=204)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def user_unlink_agencies(request, pk):
    """Desvincula o usuário de TODAS as agências (remove os AgencyMember). Ele deixa
    de ser usuário de agência (some da página de agências), mas mantém a conta e as
    permissões atuais."""
    try:
        user = User.objects.get(pk=pk)
    except User.DoesNotExist:
        return Response({'error': 'Usuário não encontrado.'}, status=404)
    # Gestor interno ou admin de uma agência do usuário podem desvincular.
    if not (has_any_perm(request.user, 'manage_users', 'users_edit') or can_manage_agency_user(request.user, user)):
        return Response({'error': 'Sem permissão.'}, status=403)
    # Fronteira de privilégio: não-superusuário não manipula conta superusuária.
    if not _can_target_user(request.user, user):
        return Response({'error': 'Você não tem permissão para editar esta conta.'}, status=403)
    from agencies.models import AgencyMember
    from audit.tracking import log_bulk_delete
    members = list(AgencyMember.objects.filter(user=user))
    log_bulk_delete(members, model_name='AgencyMember', model_label='Membro de agência')
    AgencyMember.objects.filter(pk__in=[m.pk for m in members]).delete()
    return Response(serialize_user(user))


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def user_restore(request, pk):
    if not request.user.is_superuser:
        return Response({'error': 'Apenas superusuário pode restaurar.'}, status=403)
    try:
        user = User.objects.get(pk=pk)
    except User.DoesNotExist:
        return Response({'error': 'Usuário não encontrado.'}, status=404)
    perms = get_user_permissions(user)
    # Ao excluir, a conta devolveu o e-mail. Para voltar ela precisa de um: o
    # antigo, se ninguém o assumiu, ou um novo informado por quem restaura.
    if not user.email:
        alvo = (request.data.get('email') or perms.former_email or '').strip().lower()
        if not alvo:
            return Response({'error': 'Informe o e-mail para restaurar esta conta.'}, status=400)
        dono = User.objects.filter(email__iexact=alvo).exclude(pk=user.pk).first()
        if dono:
            nome = f'{dono.first_name} {dono.last_name}'.strip() or dono.email
            return Response({
                'error': (f'O e-mail {alvo} agora é de {nome}. '
                          f'Restaure informando outro e-mail para esta pessoa.'),
                'code': 'email_ocupado',
            }, status=409)
        user.email = alvo
        user.username = alvo
        user.save(update_fields=['email', 'username'])
        perms.former_email = ''
    # Voltar do zero: dois ativos não podem ser a mesma pessoa.
    if perms.cpf:
        ativo, _ = dono_do_cpf(perms.cpf, excluir_user_id=user.pk)
        if ativo:
            nome = f'{ativo.first_name} {ativo.last_name}'.strip() or ativo.email
            return Response({'error': f'Já existe um usuário ativo com este CPF ({nome}).'}, status=400)
    perms.is_deleted = False
    perms.deleted_at = None
    user.is_active = True
    user.save(update_fields=['is_active'])
    perms.save(update_fields=['is_deleted', 'deleted_at', 'former_email'])
    _log_user_action(request.user, user, 'restore')
    return Response(serialize_user(user, perms))


@api_view(['DELETE'])
@permission_classes([IsAuthenticated])
def user_purge(request, pk):
    if not request.user.is_superuser:
        return Response({'error': 'Apenas superusuário pode excluir definitivamente.'}, status=403)
    try:
        user = User.objects.get(pk=pk)
    except User.DoesNotExist:
        return Response({'error': 'Usuário não encontrado.'}, status=404)
    if user == request.user:
        return Response({'error': 'Não é possível excluir seu próprio usuário.'}, status=400)
    _log_user_action(request.user, user, 'purge')
    user.delete()
    return Response(status=204)


def _can_target_user(actor, target):
    """Fronteira de privilégio para ações sensíveis sobre OUTRA conta (redefinir
    senha / enviar reset). Um não-superusuário NUNCA pode mexer numa conta
    superusuário — senão bastaria ter users_set_password/manage_users para
    resetar a senha de um admin e assumir a conta (escalada de privilégio).
    Apenas superusuário age sobre superusuário."""
    if actor.is_superuser:
        return True
    return not target.is_superuser


def _log_user_action(actor, target_user, action):
    from audit.models import AuditLog
    from audit.middleware import get_current_ip
    from audit.tracking import user_display
    label = {'delete': 'Excluído', 'restore': 'Restaurado', 'purge': 'Removido definitivamente'}[action]
    AuditLog.objects.create(
        user=actor, user_display=user_display(actor), action=action,
        model_name='User', model_label='Usuário', object_id=str(target_user.pk),
        object_repr=f'{label}: {target_user.email}',
        ip_address=get_current_ip(),
    )


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def admin_send_reset(request, pk):
    try:
        user = User.objects.get(pk=pk)
    except User.DoesNotExist:
        return Response({'error': 'Usuário não encontrado.'}, status=404)
    if not (has_any_perm(request.user, 'manage_users', 'users_edit') or can_manage_agency_user(request.user, user)):
        return Response({'error': 'Sem permissão.'}, status=403)
    if not _can_target_user(request.user, user):
        return Response({'error': 'Você não tem permissão para esta ação.'}, status=403)
    PasswordResetToken.objects.filter(user=user, used=False).update(used=True)
    token = PasswordResetToken.objects.create(user=user)
    url   = f"{settings.FRONTEND_URL}/redefinir-senha?token={token.token}"
    send_reset_password(user.email, user.first_name, url)
    return Response({'message': f'E-mail de redefinição enviado para {user.email}.'})


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def admin_set_password(request, pk):
    try:
        user = User.objects.get(pk=pk)
    except User.DoesNotExist:
        return Response({'error': 'Usuário não encontrado.'}, status=404)
    if not (request.user.is_superuser or has_any_perm(request.user, 'manage_users', 'users_set_password')
            or can_manage_agency_user(request.user, user)):
        return Response({'error': 'Sem permissão.'}, status=403)
    if not _can_target_user(request.user, user):
        return Response({'error': 'Você não tem permissão para esta ação.'}, status=403)
    admin_password = request.data.get('admin_password', '')
    if not request.user.check_password(admin_password):
        return Response({'error': 'Sua senha está incorreta.'}, status=400)
    password = request.data.get('password', '')
    pw_err = _password_error(password, user)
    if pw_err:
        return Response({'error': pw_err}, status=400)
    user.set_password(password)
    user.save()
    return Response({'message': 'Senha definida com sucesso.'})


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def me_storage(request):
    """Uso de armazenamento do PRÓPRIO usuário (Meus Documentos)."""
    from drive.usage import storage_usage
    data = storage_usage(request.user)
    data['user_id'] = request.user.id
    return Response(data)


@api_view(['GET', 'PATCH'])
@permission_classes([IsAuthenticated])
def user_storage(request, pk):
    """GET: uso de armazenamento de um usuário (perm users_storage_view / próprio /
    admin da agência). PATCH {limit_gb: number|null}: define ou limpa o limite de
    armazenamento (perm users_storage_limit)."""
    from drive.usage import storage_usage
    try:
        user = User.objects.get(pk=pk)
    except User.DoesNotExist:
        return Response({'error': 'Usuário não encontrado.'}, status=404)

    is_self  = user.id == request.user.id
    can_view = (is_self or request.user.is_superuser
                or has_any_perm(request.user, 'manage_users', 'users_storage_view')
                or can_manage_agency_user(request.user, user))
    if not can_view:
        return Response({'error': 'Sem permissão.'}, status=403)

    if request.method == 'PATCH' and 'limit_gb' in request.data:
        can_limit = (request.user.is_superuser
                     or has_any_perm(request.user, 'manage_users', 'users_storage_limit')
                     or can_manage_agency_user(request.user, user))
        if not can_limit:
            return Response({'error': 'Sem permissão para definir limite.'}, status=403)
        perms = get_user_permissions(user)
        raw = request.data.get('limit_gb')
        if raw in (None, '', 'null'):
            perms.storage_limit_bytes = None
        else:
            try:
                gb = float(raw)
            except (TypeError, ValueError):
                return Response({'error': 'Limite inválido.'}, status=400)
            perms.storage_limit_bytes = int(round(gb * 1024 ** 3)) if gb > 0 else None
        perms.save(update_fields=['storage_limit_bytes'])
        from audit.tracking import log_event, user_display
        log_event('update', model_name='UserPermissions', model_label='Limite de armazenamento',
                  object_id=user.id, object_repr=f'Limite de armazenamento — {user_display(user)}', user=request.user)

    data = storage_usage(user)
    data['user_id'] = user.id
    return Response(data)
