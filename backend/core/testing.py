"""ESTAMOS RODANDO A SUÍTE? — a pergunta que impede um teste de falar com o mundo.

A primeira versão desta trava perguntava `'test' in sys.argv`. Funciona para
`manage.py test` e falha em silêncio para todo o resto: rodar a suíte por um
script, pelo runner do editor, pelo pytest ou de dentro de outro programa deixa
o `argv` sem a palavra — e aí o e-mail volta a sair de verdade. Foi o que
aconteceu na PRIMEIRA conferência deste conserto: 49 tentativas de envio pelo
Resend numa execução que se dizia protegida.

Então a resposta não vem de como o comando foi escrito, e sim de dois sinais que
só existem quando a suíte está de pé:

  · `django.core.mail.outbox` — criado por `setup_test_environment()`, que todo
    runner do Django chama antes de rodar qualquer coisa;
  · o banco em uso é o de TESTE — o runner cria com o prefixo `test_` (ou em
    memória), e nenhum ambiente de verdade usa esse nome.

`settings.TESTING` continua valendo como atalho (é o caso comum e não custa nada).
"""
import os

from django.conf import settings


# Processo FILHO (o sandbox dos scripts de câmbio nasce com `spawn`) não tem o
# ambiente de teste do Django montado nem o banco de teste: quem cria o filho
# carimba esta variável para a resposta continuar valendo lá dentro.
VARIAVEL_DE_TESTE = 'UNEWORLD_EM_TESTE'


def em_teste() -> bool:
    if os.environ.get(VARIAVEL_DE_TESTE) == '1':
        return True
    if getattr(settings, 'TESTING', False):
        return True
    try:
        from django.core import mail
        if hasattr(mail, 'outbox'):
            return True
    except Exception:
        pass
    try:
        from django.db import connection
        nome = str(connection.settings_dict.get('NAME') or '')
        if nome in (':memory:',) or 'memorydb' in nome:
            return True
        if os.path.basename(nome).startswith('test_'):
            return True
    except Exception:
        pass
    return False
