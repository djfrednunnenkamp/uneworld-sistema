"""Prévia do roteiro no site (29/09/2026) — `itineraries/previa_no_site.py`."""
from django.contrib.auth.models import User
from django.core import signing
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from itineraries.models import Itinerary
from itineraries.previa_no_site import SAL, gerar_link
from users_api.models import UserPermissions

SITE = 'https://d1c8czizd18mlr.cloudfront.net'


class PreviaNoSiteTest(TestCase):
    def setUp(self):
        self.u = User.objects.create_user('op', password='x'); self.u.is_superuser = True; self.u.save()
        UserPermissions.objects.get_or_create(user=self.u)
        self.logado = APIClient(); self.logado.force_authenticate(self.u)
        self.rot = Itinerary.objects.create(name='Roteiro vivo', info_general='<p>Texto NOVO</p>',
                                            published_data={'name': 'Nome antigo', 'info_general': '<p>velho</p>'},
                                            is_published=True)

    def link(self):
        r = self.logado.post(f'/api/itineraries/{self.rot.id}/site-preview/')
        self.assertEqual(r.status_code, 200, r.data)
        return r.data

    def test_link_aponta_para_a_pagina_de_previa_do_site(self):
        d = self.link()
        self.assertTrue(d['url'].startswith(SITE + '/previa/?t='))

    def test_dados_sao_os_vivos_e_sem_a_foto_publicada(self):
        t = self.link()['token']
        r = APIClient().get('/api/itineraries/site-preview-data/', {'t': t}, HTTP_ORIGIN=SITE)
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data['detalhe']['name'].upper(), 'ROTEIRO VIVO')
        self.assertIn('NOVO', r.data['detalhe']['info_general'])
        self.assertNotIn('published_data', r.data['detalhe'])
        for chave in ('hoteis', 'saidas', 'voosPorSaida', 'documentos', 'barcos', 'terrestres', 'pernasPorSaida', 'cambio', 'site'):
            self.assertIn(chave, r.data)
        self.assertEqual(r['Access-Control-Allow-Origin'], SITE)

    @override_settings(ALLOWED_HOSTS=['api.exemplo.com'])
    def test_chamadas_internas_usam_o_host_de_verdade(self):
        """Em produção o `ALLOWED_HOSTS` não tem o `testserver` do
        APIRequestFactory: as chamadas internas estouravam DisallowedHost e a
        prévia voltava 400 (29/09)."""
        t = gerar_link(self.rot.id, self.u)['token']
        r = APIClient().get('/api/itineraries/site-preview-data/', {'t': t},
                            HTTP_HOST='api.exemplo.com', HTTP_ORIGIN=SITE, secure=True)
        self.assertEqual(r.status_code, 200, getattr(r, 'data', r.content[:200]))
        self.assertEqual(r.data['detalhe']['name'].upper(), 'ROTEIRO VIVO')

    def test_sem_token_adulterado_ou_vencido_nao_sai_nada(self):
        c = APIClient()
        self.assertEqual(c.get('/api/itineraries/site-preview-data/').status_code, 403)
        self.assertEqual(c.get('/api/itineraries/site-preview-data/', {'t': self.link()['token'] + 'x'}).status_code, 403)
        vencido = signing.dumps({'i': self.rot.id, 'u': self.u.pk}, salt='outro-sal')
        self.assertEqual(c.get('/api/itineraries/site-preview-data/', {'t': vencido}).status_code, 403)

    def test_quem_nao_esta_logado_nao_gera_link(self):
        self.assertIn(APIClient().post(f'/api/itineraries/{self.rot.id}/site-preview/').status_code, (401, 403))
