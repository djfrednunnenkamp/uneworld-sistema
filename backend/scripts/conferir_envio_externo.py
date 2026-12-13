"""CONFERE QUE A SUÍTE NÃO FALA COM NINGUÉM DE FORA.

    python scripts/conferir_envio_externo.py     (a partir de backend/)

Roda a suíte inteira com o Resend e o `requests` instrumentados e conta quantas
chamadas de verdade teriam saído. O número que importa é ZERO — nas duas linhas.

Ele é lançado como SCRIPT de propósito: assim o `sys.argv` não tem a palavra
"test", que é o caso em que a primeira versão da trava falhava calada (49
tentativas de envio numa execução que se dizia protegida). É esta conferência
que prova que a resposta de `core/testing.py::em_teste` não depende de como o
comando foi escrito.
"""
import os, sys, django

sys.path.insert(0, os.path.dirname(os.path.abspath('manage.py')))
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'core.settings')
django.setup()

tentativas = {'resend': [], 'http': []}

# 1) API do Resend (é por onde o e-mail sai de verdade)
import resend
def _resend_fake(payload, *a, **kw):
    tentativas['resend'].append(payload.get('to'))
    return {'id': 'fake'}
resend.Emails.send = staticmethod(_resend_fake)

# 2) Qualquer HTTP para fora (Autentique, câmbio, geoip…)
import requests
_post, _get = requests.post, requests.get
def _post_fake(url, *a, **kw):
    tentativas['http'].append(('POST', str(url)[:80]))
    raise RuntimeError('HTTP bloqueado na conferência')
def _get_fake(url, *a, **kw):
    tentativas['http'].append(('GET', str(url)[:80]))
    raise RuntimeError('HTTP bloqueado na conferência')
requests.post, requests.get = _post_fake, _get_fake

from django.test.utils import get_runner
from django.conf import settings

if __name__ == '__main__':      # o sandbox de câmbio usa `spawn` e reimporta este módulo
    runner = get_runner(settings)(verbosity=1, interactive=False)
    falhas = runner.run_tests([])

    print()
    print('=' * 60)
    print('TENTATIVAS DE ENVIO PELO RESEND :', len(tentativas['resend']), tentativas['resend'][:5])
    print('CHAMADAS HTTP PARA FORA         :', len(tentativas['http']), tentativas['http'][:5])
    print('testes com falha                :', falhas)
