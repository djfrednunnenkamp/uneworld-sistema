"""Regrava os segredos do 2FA com a PRIMEIRA chave de TOTP_ENCRYPTION_KEY.

Rotação sem derrubar ninguém:

1. Gere a chave nova:
   python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
2. Publique as duas no .env, a NOVA na frente:
   TOTP_ENCRYPTION_KEY=<nova>,<antiga>
   (a partir daqui tudo continua funcionando: o que está cifrado com a antiga
   ainda abre, e o que for gravado já sai com a nova)
3. Reinicie o serviço e rode:
   python manage.py rotate_totp_key
4. Confirme que não sobrou nada com a chave velha e remova-a do .env.

O comando não decifra para a tela e não imprime segredo nenhum: ele só passa o
valor de uma chave para a outra dentro do processo.
"""
from django.core.management.base import BaseCommand
from django.db import transaction

from users_api import twofa
from users_api.models import TwoFactorConfig


class Command(BaseCommand):
    help = 'Regrava os segredos do 2FA com a chave de criptografia mais recente.'

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true',
                            help='Só conta o que seria regravado, sem gravar.')

    def handle(self, *args, **opts):
        seco = opts['dry_run']
        total = regravados = falhas = 0

        for cfg in TwoFactorConfig.objects.exclude(secret_encrypted=''):
            total += 1
            segredo = twofa.decifrar_segredo(cfg.secret_encrypted)
            if not segredo:
                # Nenhuma chave configurada abre este registro: avisar é tudo o
                # que dá para fazer — o usuário terá de reconfigurar o aplicativo.
                falhas += 1
                self.stderr.write(f'  usuário {cfg.user_id}: segredo ilegível com as chaves atuais')
                continue
            if seco:
                regravados += 1
                continue
            with transaction.atomic():
                cfg.secret_encrypted = twofa.cifrar_segredo(segredo)
                cfg.key_version = (cfg.key_version or 1) + 1
                cfg.save(update_fields=['secret_encrypted', 'key_version'])
            regravados += 1

        verbo = 'seriam regravados' if seco else 'regravados'
        self.stdout.write(self.style.SUCCESS(f'{regravados} de {total} segredos {verbo}.'))
        if falhas:
            self.stdout.write(self.style.WARNING(
                f'{falhas} não abriram com as chaves atuais — esses usuários precisam '
                'reconfigurar o aplicativo autenticador (reset administrativo do 2FA).'))
