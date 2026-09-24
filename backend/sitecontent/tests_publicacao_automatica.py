"""Publicar ou despublicar um roteiro atualiza o site sozinho (24/09/2026).

O site é estático: só lê a intranet no build. Antes, publicar o roteiro só
gravava a foto no banco, e o roteiro ficava fora do site até alguém clicar em
"Publicar no site". Agora os dois endpoints disparam o build — em segundo plano
e depois do commit, sem nunca derrubar a publicação.
"""
from unittest import mock

import requests
from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from itineraries.models import Itinerary
from users_api.models import UserPermissions

CONFIGURADO = dict(GITHUB_TOKEN='tok', GITHUB_LP_REPO='PersonalizeIT/uneworld-lp',
                   GITHUB_LP_WORKFLOW='frontend-build-deploy.yml', GITHUB_LP_BRANCH='master')


class ThreadNaHora:
    """Troca a thread do disparo por uma execução imediata — o teste vê o
    efeito sem esperar nem depender de agendamento."""

    def __init__(self, target, args=(), daemon=None):
        self.target, self.args = target, args

    def start(self):
        self.target(*self.args)


def resposta(status):
    r = mock.Mock()
    r.status_code = status
    r.text = ''
    return r


@mock.patch('sitecontent.publicacao.Thread', ThreadNaHora)
class PublicarRoteiroDisparaOSiteTest(TestCase):
    def setUp(self):
        u = User.objects.create_user('op', 'op@x.com', 'pw12345678')
        u.is_superuser = True; u.is_staff = True; u.save()
        UserPermissions.objects.get_or_create(user=u)
        self.client = APIClient(); self.client.force_authenticate(u)
        self.rot = Itinerary.objects.create(name='Roteiro')

    def publicar(self, acao='publish'):
        with self.captureOnCommitCallbacks(execute=True):
            r = self.client.post(f'/api/itineraries/{self.rot.id}/{acao}/')
        self.assertEqual(r.status_code, 200, getattr(r, 'data', r))
        return r

    @override_settings(**CONFIGURADO)
    def test_publicar_dispara_o_build(self):
        with mock.patch('sitecontent.publicacao.requests.post', return_value=resposta(204)) as post:
            self.publicar()
        post.assert_called_once()
        url = post.call_args.args[0]
        self.assertIn('PersonalizeIT/uneworld-lp/actions/workflows/frontend-build-deploy.yml/dispatches', url)
        self.assertEqual(post.call_args.kwargs['json'], {'ref': 'master'})

    @override_settings(**CONFIGURADO)
    def test_despublicar_tambem_dispara(self):
        with mock.patch('sitecontent.publicacao.requests.post', return_value=resposta(204)) as post:
            self.publicar('unpublish')
        post.assert_called_once()

    @override_settings(GITHUB_TOKEN='', GITHUB_LP_REPO='')
    def test_sem_configuracao_publica_sem_disparar(self):
        with mock.patch('sitecontent.publicacao.requests.post') as post:
            self.publicar()
        post.assert_not_called()
        self.rot.refresh_from_db()
        self.assertTrue(self.rot.is_published)

    @override_settings(**CONFIGURADO)
    def test_github_fora_do_ar_nao_desfaz_a_publicacao(self):
        with mock.patch('sitecontent.publicacao.requests.post', side_effect=requests.ConnectionError('fora')):
            self.publicar()
        self.rot.refresh_from_db()
        self.assertTrue(self.rot.is_published)

    @override_settings(**CONFIGURADO)
    def test_github_recusando_nao_desfaz_a_publicacao(self):
        with mock.patch('sitecontent.publicacao.requests.post', return_value=resposta(422)):
            self.publicar()
        self.rot.refresh_from_db()
        self.assertTrue(self.rot.is_published)


@mock.patch('sitecontent.publicacao.Thread', ThreadNaHora)
class BotaoManualContinuaFuncionandoTest(TestCase):
    """O "Publicar no site" manual passou a usar a mesma função — as respostas
    que a tela já sabe mostrar (200, 501, 502) não podem mudar."""

    def setUp(self):
        u = User.objects.create_user('op', 'op@x.com', 'pw12345678')
        u.is_superuser = True; u.is_staff = True; u.save()
        UserPermissions.objects.get_or_create(user=u)
        self.client = APIClient(); self.client.force_authenticate(u)

    @override_settings(**CONFIGURADO)
    def test_dispara(self):
        with mock.patch('sitecontent.publicacao.requests.post', return_value=resposta(204)):
            r = self.client.post('/api/sitecontent/publish/')
        self.assertEqual(r.status_code, 200)

    @override_settings(GITHUB_TOKEN='', GITHUB_LP_REPO='')
    def test_sem_configuracao_501(self):
        r = self.client.post('/api/sitecontent/publish/')
        self.assertEqual(r.status_code, 501)

    @override_settings(**CONFIGURADO)
    def test_github_recusando_502(self):
        with mock.patch('sitecontent.publicacao.requests.post', return_value=resposta(401)):
            r = self.client.post('/api/sitecontent/publish/')
        self.assertEqual(r.status_code, 502)


@mock.patch('sitecontent.publicacao.Thread', ThreadNaHora)
class AgendaDosAnexosDisparaOSiteTest(TestCase):
    """Salvar a agenda de lâminas/vídeos atualiza o site (24/09): o site lê a
    agenda do roteiro vivo, sem republicar — mas só se o roteiro está no site."""

    def setUp(self):
        u = User.objects.create_user('op', 'op@x.com', 'pw12345678')
        u.is_superuser = True; u.is_staff = True; u.save()
        UserPermissions.objects.get_or_create(user=u)
        self.client = APIClient(); self.client.force_authenticate(u)
        self.rot = Itinerary.objects.create(name='Roteiro')

    def salvar_agenda(self):
        with self.captureOnCommitCallbacks(execute=True):
            r = self.client.put(f'/api/itineraries/{self.rot.id}/promotions/agenda/',
                                {'promotions': [], 'anexos': {}}, format='json')
        self.assertEqual(r.status_code, 200, getattr(r, 'data', r))

    @override_settings(**CONFIGURADO)
    def test_roteiro_publicado_dispara(self):
        self.rot.is_published = True; self.rot.save(update_fields=['is_published'])
        with mock.patch('sitecontent.publicacao.requests.post', return_value=resposta(204)) as post:
            self.salvar_agenda()
        post.assert_called_once()

    @override_settings(**CONFIGURADO)
    def test_roteiro_fora_do_site_nao_dispara(self):
        with mock.patch('sitecontent.publicacao.requests.post') as post:
            self.salvar_agenda()
        post.assert_not_called()
