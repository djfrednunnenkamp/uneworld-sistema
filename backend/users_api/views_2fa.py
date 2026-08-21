"""Endpoints da autenticação em duas etapas.

Três grupos:

1. Configuração pela própria pessoa (exige sessão): status, iniciar, confirmar,
   cancelar, regerar códigos, desativar.
2. Segunda etapa do login (público, com desafio): é o único caminho pelo qual
   uma conta com 2FA ativo consegue sessão.
3. Reset administrativo: desliga o 2FA de outra pessoa, sem nunca revelar nem
   gerar código no lugar dela.

Regras que atravessam o arquivo:

* Toda operação que mexe no segundo fator pede a SENHA ATUAL de novo. Sessão
  aberta em máquina alheia não pode virar "desligar o 2FA".
* Nenhuma resposta devolve segredo (fora o momento único da configuração),
  hash, código de recuperação já gerado, nem diz o que exatamente falhou na
  conferência ("o código estava expirado há pouco") — isso é informação para
  quem está tentando adivinhar.
* Tudo que altera o estado do 2FA vai para a auditoria, sem dado sensível.
"""
from django.contrib.auth import login as django_login
from django.contrib.auth.models import User
from django.db import transaction
from django.utils import timezone
from rest_framework.decorators import (api_view, permission_classes, throttle_classes)
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response

from core.throttling import TwoFactorManageRateThrottle, TwoFactorVerifyRateThrottle

from . import twofa
from .models import TwoFactorConfig
from .permissions import has_any_perm

# Mensagem única para qualquer código recusado: código errado, expirado,
# reutilizado e formato inválido respondem igual. Diferenciar seria dizer ao
# atacante o quanto ele chegou perto.
ERRO_CODIGO = 'Código inválido. Confira o aplicativo autenticador e tente de novo.'
ERRO_SENHA = 'Senha incorreta.'


# ══════════════════════════════════════════════════════════════════════════════
#  Apoio
# ══════════════════════════════════════════════════════════════════════════════

def _config(user, criar=False):
    if criar:
        cfg, _ = TwoFactorConfig.objects.get_or_create(user=user)
        return cfg
    return TwoFactorConfig.objects.filter(user=user).first()


def _auditar(user, acao, texto, alvo=None):
    """Registra o evento sem nada de sensível — nem código, nem segredo."""
    from audit.middleware import get_current_ip
    from audit.models import AuditLog
    from audit.tracking import user_display

    alvo = alvo or user
    AuditLog.objects.create(
        user=user, user_display=user_display(user), action=acao,
        model_name='TwoFactorConfig', model_label='Autenticação em duas etapas',
        object_id=str(alvo.pk), object_repr=texto, ip_address=get_current_ip(),
    )


def _status(cfg):
    """O que o front precisa saber — e nada além disso."""
    pendente = bool(cfg and cfg.pending_secret_encrypted and not cfg.is_enabled)
    if pendente and cfg.pending_created_at:
        idade = (timezone.now() - cfg.pending_created_at).total_seconds()
        pendente = idade < twofa.PENDENTE_TTL
    return {
        'enabled': bool(cfg and cfg.is_enabled),
        'enabled_at': cfg.enabled_at if cfg else None,
        'last_used_at': cfg.last_used_at if cfg else None,
        'recovery_remaining': cfg.recovery_remaining if cfg and cfg.is_enabled else 0,
        'recovery_total': twofa.RECOVERY_QTD,
        'setup_pending': pendente,
    }


def _confere_segundo_fator(cfg, codigo):
    """Aceita código do aplicativo OU de recuperação. Devolve (ok, tipo)."""
    segredo = twofa.decifrar_segredo(cfg.secret_encrypted)
    if segredo:
        ok, contador = twofa.conferir_totp(segredo, codigo, cfg.last_totp_counter)
        if ok:
            cfg.last_totp_counter = contador
            cfg.last_used_at = timezone.now()
            cfg.save(update_fields=['last_totp_counter', 'last_used_at'])
            return True, 'totp'
    if twofa.consumir_codigo_recuperacao(cfg, codigo):
        cfg.last_used_at = timezone.now()
        cfg.save(update_fields=['last_used_at'])
        return True, 'recuperacao'
    return False, None


# ══════════════════════════════════════════════════════════════════════════════
#  1. Configuração pela própria pessoa
# ══════════════════════════════════════════════════════════════════════════════

@api_view(['GET'])
@permission_classes([IsAuthenticated])
def twofa_status(request):
    return Response(_status(_config(request.user)))


@api_view(['POST', 'DELETE'])
@throttle_classes([TwoFactorManageRateThrottle])
@permission_classes([IsAuthenticated])
def twofa_setup(request):
    """POST: começa a configuração (senha atual) e devolve o segredo novo.
    DELETE: descarta a configuração pendente."""
    cfg = _config(request.user, criar=True)

    if request.method == 'DELETE':
        cfg.pending_secret_encrypted = ''
        cfg.pending_created_at = None
        cfg.save(update_fields=['pending_secret_encrypted', 'pending_created_at'])
        return Response(_status(cfg))

    if cfg.is_enabled:
        return Response({'error': 'A autenticação em duas etapas já está ativada.'}, status=400)
    if not request.user.check_password(request.data.get('password') or ''):
        _auditar(request.user, 'update', 'Senha incorreta ao iniciar a configuração do 2FA')
        return Response({'error': ERRO_SENHA}, status=400)

    # Começar de novo INVALIDA o segredo anterior: quem tem duas configurações
    # pendentes acaba confirmando uma e guardando a outra no aplicativo.
    segredo = twofa.gerar_segredo()
    cfg.pending_secret_encrypted = twofa.cifrar_segredo(segredo)
    cfg.pending_created_at = timezone.now()
    cfg.key_version = 1
    cfg.save(update_fields=['pending_secret_encrypted', 'pending_created_at', 'key_version'])

    conta = request.user.email or request.user.get_username()
    from django.conf import settings
    return Response({
        # Único momento em que o segredo sai daqui — depois de confirmado, nunca mais.
        'secret': segredo,
        'otpauth_uri': twofa.uri_otpauth(segredo, conta, settings.TOTP_ISSUER),
        'issuer': settings.TOTP_ISSUER,
        'account': conta,
        'expires_in': twofa.PENDENTE_TTL,
    })


@api_view(['POST'])
@throttle_classes([TwoFactorManageRateThrottle])
@permission_classes([IsAuthenticated])
@transaction.atomic
def twofa_confirm(request):
    """Confirma a configuração com um código do aplicativo e ativa o 2FA.

    É aqui que o 2FA passa a valer — e só aqui: sem um código correto, o segredo
    pendente morre sozinho e a conta continua como estava.
    """
    cfg = _config(request.user)
    if cfg is None or not cfg.pending_secret_encrypted:
        return Response({'error': 'Comece a configuração antes de confirmar.'}, status=400)
    if cfg.pending_created_at and (timezone.now() - cfg.pending_created_at).total_seconds() > twofa.PENDENTE_TTL:
        cfg.pending_secret_encrypted = ''
        cfg.pending_created_at = None
        cfg.save(update_fields=['pending_secret_encrypted', 'pending_created_at'])
        return Response({'error': 'A configuração expirou. Comece de novo.'}, status=400)

    segredo = twofa.decifrar_segredo(cfg.pending_secret_encrypted)
    if not segredo:
        return Response({'error': 'Não foi possível concluir. Comece a configuração de novo.'}, status=400)

    ok, contador = twofa.conferir_totp(segredo, request.data.get('code'))
    if not ok:
        _auditar(request.user, 'update', 'Código incorreto ao confirmar a ativação do 2FA')
        return Response({'error': ERRO_CODIGO}, status=400)

    cfg.secret_encrypted = cfg.pending_secret_encrypted
    cfg.pending_secret_encrypted = ''
    cfg.pending_created_at = None
    cfg.is_enabled = True
    cfg.enabled_at = timezone.now()
    cfg.last_used_at = cfg.enabled_at
    cfg.last_totp_counter = contador
    cfg.save()
    codigos = twofa.substituir_codigos_recuperacao(cfg)
    _auditar(request.user, 'update', 'Ativou a autenticação em duas etapas')
    return Response({**_status(cfg), 'recovery_codes': codigos})


@api_view(['POST'])
@throttle_classes([TwoFactorManageRateThrottle])
@permission_classes([IsAuthenticated])
def twofa_recovery_codes(request):
    """Gera um conjunto novo (senha + segundo fator). O anterior deixa de valer."""
    cfg = _config(request.user)
    if cfg is None or not cfg.is_enabled:
        return Response({'error': 'A autenticação em duas etapas não está ativada.'}, status=400)
    if not request.user.check_password(request.data.get('password') or ''):
        return Response({'error': ERRO_SENHA}, status=400)
    ok, _tipo = _confere_segundo_fator(cfg, request.data.get('code'))
    if not ok:
        _auditar(request.user, 'update', 'Código incorreto ao regerar códigos de recuperação')
        return Response({'error': ERRO_CODIGO}, status=400)

    codigos = twofa.substituir_codigos_recuperacao(cfg)
    _auditar(request.user, 'update', 'Gerou novos códigos de recuperação do 2FA')
    return Response({**_status(cfg), 'recovery_codes': codigos})


@api_view(['POST'])
@throttle_classes([TwoFactorManageRateThrottle])
@permission_classes([IsAuthenticated])
@transaction.atomic
def twofa_disable(request):
    """Desliga o 2FA. Exige senha atual E segundo fator — desligar a proteção
    não pode ser mais fácil do que usá-la."""
    cfg = _config(request.user)
    if cfg is None or not cfg.is_enabled:
        return Response({'error': 'A autenticação em duas etapas não está ativada.'}, status=400)
    if not request.user.check_password(request.data.get('password') or ''):
        return Response({'error': ERRO_SENHA}, status=400)
    ok, _tipo = _confere_segundo_fator(cfg, request.data.get('code'))
    if not ok:
        _auditar(request.user, 'update', 'Código incorreto ao tentar desativar o 2FA')
        return Response({'error': ERRO_CODIGO}, status=400)

    cfg.recovery_codes.all().delete()
    cfg.is_enabled = False
    cfg.secret_encrypted = ''
    cfg.pending_secret_encrypted = ''
    cfg.pending_created_at = None
    cfg.enabled_at = None
    cfg.last_totp_counter = None
    cfg.save()
    _auditar(request.user, 'update', 'Desativou a autenticação em duas etapas')
    return Response(_status(cfg))


# ══════════════════════════════════════════════════════════════════════════════
#  2. Segunda etapa do login
# ══════════════════════════════════════════════════════════════════════════════

@api_view(['POST'])
@throttle_classes([TwoFactorVerifyRateThrottle])
@permission_classes([AllowAny])
def twofa_login_verify(request):
    """Fecha o login: só aqui a sessão definitiva é criada.

    O desafio veio do login por senha e vive no cache, ligado ao usuário. Ele
    não é uma sessão: não abre nenhum endpoint, vale poucos minutos e morre no
    primeiro sucesso ou no quinto erro.
    """
    from .views import serialize_user

    token = (request.data.get('challenge') or '').strip()
    dado = twofa.ler_desafio(token)
    if not dado:
        return Response({'error': 'Sessão de verificação expirada. Entre novamente.',
                         'challenge_expired': True}, status=400)

    user = User.objects.filter(pk=dado.get('user_id'), is_active=True).first()
    cfg = _config(user) if user else None
    if user is None or cfg is None or not cfg.is_enabled:
        twofa.encerrar_desafio(token)
        return Response({'error': 'Sessão de verificação expirada. Entre novamente.',
                         'challenge_expired': True}, status=400)

    ok, tipo = _confere_segundo_fator(cfg, request.data.get('code'))
    if not ok:
        tentativas = twofa.registrar_tentativa(token)
        restantes = max(0, twofa.DESAFIO_MAX_TENTATIVAS - tentativas)
        _auditar(user, 'update', 'Código incorreto na verificação em duas etapas')
        if restantes == 0:
            return Response({'error': 'Muitas tentativas. Entre novamente.',
                             'challenge_expired': True}, status=400)
        return Response({'error': ERRO_CODIGO, 'attempts_left': restantes}, status=400)

    twofa.encerrar_desafio(token)
    # `login()` gira a chave da sessão (anti-fixação) e só agora a pessoa passa a
    # existir como autenticada para o resto da API.
    django_login(request, user)
    from .views import _marcar_hora_do_login
    _marcar_hora_do_login(request)

    from audit.middleware import get_current_ip
    from audit.models import AuditLog
    from audit.tracking import user_display
    AuditLog.objects.create(
        user=user, user_display=user_display(user), action='login',
        model_name='User', model_label='Login', object_id=str(user.pk),
        object_repr=('Entrou no sistema (verificação em duas etapas)' if tipo == 'totp'
                     else 'Entrou no sistema (código de recuperação)'),
        ip_address=get_current_ip(),
    )
    if tipo == 'recuperacao':
        _auditar(user, 'update',
                 f'Usou um código de recuperação — restam {cfg.recovery_remaining}')

    from .views import estado_do_2fa
    resposta = {**serialize_user(user), **estado_do_2fa(user, request.session)}
    resposta['used_recovery_code'] = (tipo == 'recuperacao')
    resposta['recovery_remaining'] = cfg.recovery_remaining
    return Response(resposta)


# ══════════════════════════════════════════════════════════════════════════════
#  3. Reset administrativo
# ══════════════════════════════════════════════════════════════════════════════

@api_view(['POST'])
@throttle_classes([TwoFactorManageRateThrottle])
@permission_classes([IsAuthenticated])
@transaction.atomic
def twofa_admin_reset(request, pk):
    """Desliga o 2FA de OUTRA pessoa (perdeu o celular e os códigos).

    O administrador desliga — não entra no lugar dela: não há como ver o
    segredo, gerar um código ou reaproveitar o autenticador antigo. A pessoa
    configura um aplicativo novo no próximo acesso.
    """
    if not (request.user.is_superuser or has_any_perm(request.user, 'manage_users')):
        return Response({'error': 'Sem permissão.'}, status=403)
    alvo = User.objects.filter(pk=pk).first()
    if alvo is None:
        return Response({'error': 'Usuário não encontrado.'}, status=404)
    # Confirmação explícita: um clique errado na lista de usuários não pode
    # derrubar o segundo fator de ninguém.
    if str(request.data.get('confirm')).lower() not in ('true', '1', 'sim'):
        return Response({'error': 'Confirmação obrigatória.'}, status=400)
    if not request.user.check_password(request.data.get('password') or ''):
        return Response({'error': ERRO_SENHA}, status=400)

    cfg = _config(alvo)
    if cfg is None or not cfg.is_enabled:
        return Response({'error': 'Este usuário não tem a autenticação em duas etapas ativada.'},
                        status=400)

    cfg.recovery_codes.all().delete()
    cfg.is_enabled = False
    cfg.secret_encrypted = ''
    cfg.pending_secret_encrypted = ''
    cfg.pending_created_at = None
    cfg.enabled_at = None
    cfg.last_totp_counter = None
    cfg.save()
    _auditar(request.user, 'update',
             f'Reset administrativo do 2FA de {alvo.get_full_name() or alvo.username}',
             alvo=alvo)
    return Response({'ok': True, **_status(cfg)})
