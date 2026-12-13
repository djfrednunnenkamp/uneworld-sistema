"""Avisos de AMBIENTE — o que está configurado errado no servidor, não no código.

Aparecem no `manage.py check` e na subida do servidor. São `Warning` de
propósito: aviso não impede o sistema de subir. Já derrubamos um servidor
inteiro por uma variável que só o 2FA precisava, e ninguém conseguiu nem abrir a
tela de login para descobrir o motivo.
"""
from django.conf import settings
from django.core.checks import Warning as CheckWarning


def check_totp_key(app_configs=None, **kwargs):
    """A chave do 2FA está publicada no ambiente?

    Sem ela o sistema funciona com uma chave derivada da SECRET_KEY — o 2FA
    continua de pé, mas amarrado a ela: trocar a SECRET_KEY (ou restaurar o
    sistema em outro servidor com outra) deixa todo mundo com 2FA sem conseguir
    entrar. Em desenvolvimento isso é conveniência; em produção é dívida.
    """
    if getattr(settings, 'TOTP_KEY_CONFIGURADA', False) or settings.DEBUG:
        return []
    return [CheckWarning(
        'TOTP_ENCRYPTION_KEY não está no ambiente: o 2FA está usando uma chave '
        'derivada da SECRET_KEY.',
        hint='Gere com: python -c "from cryptography.fernet import Fernet; '
             'print(Fernet.generate_key().decode())" e publique no .env. '
             'Depois rode `python manage.py rotate_totp_key` para regravar os '
             'segredos já existentes com ela.',
        id='core.W900',
    )]
