"""Autenticação em duas etapas (2FA) — segredo, TOTP, desafio e códigos de recuperação.

Aqui mora a mecânica; as views (`views_2fa.py`) só orquestram. A divisão existe
para que a parte delicada — cifrar o segredo, conferir o código, consumir um
código de recuperação — seja testável sozinha e não se misture com HTTP.

Decisões que valem explicação:

* O segredo TOTP é cifrado em repouso com Fernet, usando `TOTP_ENCRYPTION_KEY`
  (variável própria, separada da SECRET_KEY do Django). Chave separada porque
  trocar a SECRET_KEY invalida sessões e tokens de tudo; a chave do 2FA precisa
  poder girar sozinha, e quem cuida da infra não deveria ter de escolher entre
  derrubar as sessões e rodar a chave do segundo fator.

* O padrão é TOTP de 6 dígitos, janela de 30s, com tolerância de UMA janela para
  relógio fora de sincronia. Mais que isso alarga a porta: cada janela extra é
  meio minuto a mais em que um código roubado ainda serve.

* Contra reuso (replay) do mesmo código dentro da janela, guardamos o CONTADOR
  do último código aceito. O código só passa se o contador dele for maior que o
  último — o mesmo código não entra duas vezes, nem em duas abas ao mesmo tempo.

* Códigos de recuperação nunca são guardados em texto: só o hash (o mesmo hasher
  de senha do Django, que já compara em tempo constante). O consumo é atômico
  (UPDATE condicional), então dois pedidos simultâneos com o mesmo código só
  podem gastar um.

NADA aqui escreve segredo, código ou hash em log, exceção ou resposta.
"""
from __future__ import annotations

import secrets
import time

from django.conf import settings
from django.contrib.auth.hashers import check_password, make_password
from django.core.cache import cache
from django.core.exceptions import ImproperlyConfigured
from django.db import transaction
from django.utils import timezone

# ── Parâmetros do TOTP ────────────────────────────────────────────────────────
TOTP_DIGITOS = 6
TOTP_INTERVALO = 30          # segundos (RFC 6238, padrão dos aplicativos)
TOTP_TOLERANCIA = 1          # janelas para cada lado (±30s de relógio)

# ── Configuração pendente e desafio de login ──────────────────────────────────
PENDENTE_TTL = 10 * 60       # segredo ainda não confirmado morre em 10 min
DESAFIO_TTL = 5 * 60         # desafio do login morre em 5 min
DESAFIO_MAX_TENTATIVAS = 5   # depois disso o desafio é queimado

# ── Códigos de recuperação ────────────────────────────────────────────────────
RECOVERY_QTD = 10
RECOVERY_GRUPOS = 2          # "abcd-efgh"
RECOVERY_TAM_GRUPO = 4
# Alfabeto sem 0/O/1/I/l: o código é lido de um papel e digitado à mão.
RECOVERY_ALFABETO = '23456789abcdefghjkmnpqrstuvwxyz'


# ══════════════════════════════════════════════════════════════════════════════
#  Cifra do segredo
# ══════════════════════════════════════════════════════════════════════════════

def _fernet():
    """Fernet configurado com a chave da aplicação.

    A chave vem de `TOTP_ENCRYPTION_KEY`. Se ela não estiver configurada, isto
    ESTOURA em vez de cair num modo silencioso: guardar segredo de 2FA com uma
    chave improvisada é pior do que não ter 2FA — dá a sensação de proteção sem
    a proteção. A validação de startup (core/settings.py) evita que o servidor
    suba assim em produção; aqui é a segunda trava.
    """
    from cryptography.fernet import Fernet, MultiFernet

    chaves = getattr(settings, 'TOTP_ENCRYPTION_KEYS', None) or []
    if not chaves:
        raise ImproperlyConfigured(
            'TOTP_ENCRYPTION_KEY não está configurada — a autenticação em duas '
            'etapas não pode operar sem a chave de criptografia.'
        )
    # A PRIMEIRA chave cifra; as demais só decifram. É assim que a rotação
    # acontece sem parada: publica-se a chave nova na frente, o que já estava
    # cifrado continua legível pela antiga, e ela sai da lista quando tudo tiver
    # sido regravado (management command `rotate_totp_key`).
    return MultiFernet([Fernet(k) for k in chaves])


def cifrar_segredo(segredo: str) -> str:
    return _fernet().encrypt(segredo.encode()).decode()


def decifrar_segredo(cifrado: str) -> str | None:
    """Devolve o segredo, ou None se a cifra não abre com nenhuma chave atual.

    None é tratado pelas views como "2FA quebrado para este usuário" — nunca
    como "código válido". Chave perdida ou girada errado não pode virar porta
    aberta.
    """
    from cryptography.fernet import InvalidToken

    if not cifrado:
        return None
    try:
        return _fernet().decrypt(cifrado.encode()).decode()
    except (InvalidToken, ValueError, TypeError):
        return None


def gerar_segredo() -> str:
    """Segredo base32 novo (160 bits), o formato que os aplicativos leem."""
    import pyotp
    return pyotp.random_base32()


def uri_otpauth(segredo: str, conta: str, emissor: str) -> str:
    """URI `otpauth://` do QR Code.

    Leva só o necessário para o aplicativo identificar a conta: emissor e um
    identificador legível (o e-mail). Nada de nome completo, telefone, cargo ou
    id interno — o QR é fotografado, aparece em captura de tela e vai parar em
    backup de nuvem.
    """
    import pyotp
    return pyotp.TOTP(segredo, digits=TOTP_DIGITOS, interval=TOTP_INTERVALO).provisioning_uri(
        name=conta, issuer_name=emissor,
    )


# ══════════════════════════════════════════════════════════════════════════════
#  Conferência do código
# ══════════════════════════════════════════════════════════════════════════════

def normalizar_codigo(bruto) -> str:
    """Só os dígitos. Aplicativo mostra "123 456", gente cola com espaço."""
    return ''.join(ch for ch in str(bruto or '') if ch.isdigit())


def contador_atual(quando: float | None = None) -> int:
    """Número da janela TOTP. O relógio é sempre o do servidor, em UTC —
    `time.time()` é epoch, então não há fuso envolvido."""
    return int((quando if quando is not None else time.time()) // TOTP_INTERVALO)


def conferir_totp(segredo: str, codigo: str, ultimo_contador: int | None = None):
    """Confere o código e devolve (ok, contador_usado).

    `ultimo_contador` é o do último código aceito por este usuário: qualquer
    código de janela igual ou anterior é recusado, mesmo estando "certo". É o
    que impede reusar o código que acabou de passar (inclusive por quem o leu
    por cima do ombro nos segundos seguintes).
    """
    import pyotp

    codigo = normalizar_codigo(codigo)
    if len(codigo) != TOTP_DIGITOS or not segredo:
        return False, None

    totp = pyotp.TOTP(segredo, digits=TOTP_DIGITOS, interval=TOTP_INTERVALO)
    agora = time.time()
    # Percorre da janela mais nova para a mais velha: o caso comum é o código
    # atual, e assim o contador devolvido é sempre o maior que casou.
    for desvio in range(TOTP_TOLERANCIA, -TOTP_TOLERANCIA - 1, -1):
        momento = agora + desvio * TOTP_INTERVALO
        if not totp.verify(codigo, for_time=momento):
            continue
        contador = contador_atual(momento)
        if ultimo_contador is not None and contador <= ultimo_contador:
            return False, None      # já usado: replay
        return True, contador
    return False, None


# ══════════════════════════════════════════════════════════════════════════════
#  Códigos de recuperação
# ══════════════════════════════════════════════════════════════════════════════

def gerar_codigos_recuperacao(qtd: int = RECOVERY_QTD) -> list[str]:
    """Códigos aleatórios, no formato "abcd-efgh" (40 bits cada)."""
    codigos = []
    for _ in range(qtd):
        grupos = [
            ''.join(secrets.choice(RECOVERY_ALFABETO) for _ in range(RECOVERY_TAM_GRUPO))
            for _ in range(RECOVERY_GRUPOS)
        ]
        codigos.append('-'.join(grupos))
    return codigos


def normalizar_recuperacao(bruto) -> str:
    """Aceita como a pessoa digitar: maiúscula, sem traço, com espaço."""
    limpo = ''.join(ch for ch in str(bruto or '').lower() if ch.isalnum())
    if len(limpo) != RECOVERY_GRUPOS * RECOVERY_TAM_GRUPO:
        return limpo          # tamanho errado: deixa passar para falhar na conferência
    return '-'.join(limpo[i:i + RECOVERY_TAM_GRUPO]
                    for i in range(0, len(limpo), RECOVERY_TAM_GRUPO))


def hash_codigo(codigo: str) -> str:
    """Hash do código de recuperação (mesmo hasher das senhas do Django)."""
    return make_password(normalizar_recuperacao(codigo))


def consumir_codigo_recuperacao(config, codigo: str) -> bool:
    """Gasta um código de recuperação, se ele existir e ainda não tiver sido usado.

    O consumo é ATÔMICO: o UPDATE só acerta a linha que ainda está com
    `used_at IS NULL`, então dois pedidos simultâneos com o mesmo código gastam
    um só — o segundo vê 0 linhas afetadas e é recusado.
    """
    from .models import TwoFactorRecoveryCode

    codigo = normalizar_recuperacao(codigo)
    if not codigo:
        return False
    agora = timezone.now()
    for linha in TwoFactorRecoveryCode.objects.filter(config=config, used_at__isnull=True):
        if not check_password(codigo, linha.code_hash):
            continue
        gastos = (TwoFactorRecoveryCode.objects
                  .filter(pk=linha.pk, used_at__isnull=True)
                  .update(used_at=agora))
        return gastos == 1
    return False


@transaction.atomic
def substituir_codigos_recuperacao(config) -> list[str]:
    """Gera um conjunto novo e DESCARTA o anterior (usado ou não).

    Apagar em vez de marcar: um código antigo guardado é um código que ainda
    abriria a conta se a lista velha vazasse.
    """
    from .models import TwoFactorRecoveryCode

    TwoFactorRecoveryCode.objects.filter(config=config).delete()
    codigos = gerar_codigos_recuperacao()
    TwoFactorRecoveryCode.objects.bulk_create([
        TwoFactorRecoveryCode(config=config, code_hash=hash_codigo(c)) for c in codigos
    ])
    return codigos


# ══════════════════════════════════════════════════════════════════════════════
#  Desafio do login (2ª etapa)
# ══════════════════════════════════════════════════════════════════════════════
#  O desafio vive no CACHE (Redis em produção), nunca na sessão: enquanto ele
#  existe o usuário ainda NÃO está autenticado, e uma sessão criada agora seria
#  meio caminho andado para fixação de sessão. O login definitivo só acontece na
#  segunda etapa, com `django.contrib.auth.login`, que gira a chave da sessão.

def _chave_desafio(token: str) -> str:
    return f'2fa:desafio:{token}'


def criar_desafio(user) -> str:
    token = secrets.token_urlsafe(32)
    cache.set(_chave_desafio(token), {'user_id': user.pk, 'tentativas': 0}, DESAFIO_TTL)
    return token


def ler_desafio(token: str):
    if not token:
        return None
    return cache.get(_chave_desafio(token))


def registrar_tentativa(token: str) -> int:
    """Conta mais uma tentativa errada. Devolve quantas já foram; ao passar do
    limite o desafio é destruído — quem errou cinco vezes recomeça pelo login,
    e o desafio roubado deixa de valer."""
    chave = _chave_desafio(token)
    dado = cache.get(chave)
    if not dado:
        return DESAFIO_MAX_TENTATIVAS
    dado['tentativas'] = int(dado.get('tentativas', 0)) + 1
    if dado['tentativas'] >= DESAFIO_MAX_TENTATIVAS:
        cache.delete(chave)
    else:
        # `ttl` não é reiniciado a cada erro: o desafio continua com a validade
        # curta original, senão errar de propósito o manteria vivo para sempre.
        cache.set(chave, dado, DESAFIO_TTL)
    return dado['tentativas']


def encerrar_desafio(token: str) -> None:
    cache.delete(_chave_desafio(token))
