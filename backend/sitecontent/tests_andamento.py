"""A barra de progresso da publicação (29/09/2026) — `sitecontent/andamento.py`."""
from datetime import datetime, timedelta, timezone as tz
from unittest import mock

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from users_api.models import UserPermissions

CONF = dict(GITHUB_TOKEN='t', GITHUB_LP_REPO='PersonalizeIT/uneworld-lp')
URL = '/api/sitecontent/publish/status/'


def iso(delta_s):
    return (datetime.now(tz.utc) - timedelta(seconds=delta_s)).strftime('%Y-%m-%dT%H:%M:%SZ')


def run(status, conclusion=None, ha=0, durou=240):
    return {'id': 1, 'status': status, 'conclusion': conclusion,
            'run_started_at': iso(ha + durou if status == 'completed' else ha),
            'created_at': iso(ha), 'updated_at': iso(ha)}


def falso_github(runs, passo=None):
    def _get(caminho):
        if caminho.startswith('actions/workflows/'):
            return {'workflow_runs': runs}
        return {'jobs': [{'steps': [{'name': 'Checkout code', 'status': 'completed'},
                                    {'name': passo, 'status': 'in_progress'}]}]}
    return _get


@override_settings(**CONF)
class AndamentoTest(TestCase):
    def setUp(self):
        cache.clear()
        u = User.objects.create_user('op', password='x'); u.is_superuser = True; u.save()
        UserPermissions.objects.get_or_create(user=u)
        self.c = APIClient(); self.c.force_authenticate(u)
        self.historico = [run('completed', 'success', ha=600 + i * 900, durou=240) for i in range(5)]

    def pedir(self, runs, passo=None):
        with mock.patch('sitecontent.andamento._get', side_effect=falso_github(runs, passo)):
            r = self.c.get(URL)
        self.assertEqual(r.status_code, 200, r.data)
        return r.data

    def test_gerando_as_paginas(self):
        d = self.pedir([run('in_progress', ha=60)] + self.historico, 'Building Application')
        self.assertEqual(d['estado'], 'publicando')
        self.assertEqual(d['etapa'], 'Gerando as páginas do site')
        self.assertTrue(12 <= d['progresso'] <= 88)
        self.assertEqual(d['estimativa_s'], 240)
        self.assertAlmostEqual(d['restante_s'], 180, delta=5)

    def test_enviando_fica_perto_do_fim_mesmo_rapido(self):
        d = self.pedir([run('in_progress', ha=10)] + self.historico, 'Sync files to S3')
        self.assertGreaterEqual(d['progresso'], 90)
        self.assertLess(d['progresso'], 100)

    def test_na_fila(self):
        d = self.pedir([run('queued', ha=5)] + self.historico)
        self.assertEqual(d['estado'], 'na_fila')

    def test_no_ar_e_falhou(self):
        self.assertEqual(self.pedir(self.historico)['estado'], 'no_ar')
        cache.clear()
        self.assertEqual(self.pedir([run('completed', 'failure', ha=30)] + self.historico)['estado'], 'falhou')

    @override_settings(GITHUB_TOKEN='', GITHUB_LP_REPO='')
    def test_sem_configuracao_501(self):
        self.assertEqual(self.c.get(URL).status_code, 501)

    def test_sem_permissao_403(self):
        outro = User.objects.create_user('ag', password='x')
        UserPermissions.objects.get_or_create(user=outro)
        c = APIClient(); c.force_authenticate(outro)
        self.assertEqual(c.get(URL).status_code, 403)
