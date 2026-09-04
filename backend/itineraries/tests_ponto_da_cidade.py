"""Cidade escolhida vira ponto no mapa — com o SERVIDOR resolvendo onde ela fica.

A tela manda o id da cidade; a coordenada sai do catálogo (e, na primeira vez,
de uma busca feita aqui, cujo resultado fica guardado). O navegador não fala com
serviço nenhum de fora: o limite de uso é por quem pergunta, e cinco cidades
seguidas falhavam quando quem perguntava era cada usuário.
"""
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APIClient

from config_api.models import ConfigCountry, ConfigState, ConfigCity
from itineraries.models import Itinerary
from users_api.models import UserPermissions


class PontoDaCidadeTest(TestCase):
    def setUp(self):
        u = User.objects.create_user('op', 'op@x.com', 'pw12345678')
        u.is_superuser = True; u.is_staff = True; u.save()
        UserPermissions.objects.get_or_create(user=u)
        self.client = APIClient(); self.client.force_authenticate(u)
        self.rot = Itinerary.objects.create(name='México e Cancún')
        pais = ConfigCountry.objects.create(name='México', code='MX')
        uf = ConfigState.objects.create(country=pais, name='Quintana Roo')
        self.cidade = ConfigCity.objects.create(state=uf, name='Cancún')

    def url(self):
        return f'/api/itineraries/{self.rot.id}/map-points/'

    def test_cidade_do_catalogo_vira_ponto_sem_perguntar_a_ninguem(self):
        self.cidade.latitude, self.cidade.longitude = 21.1619, -86.8515
        self.cidade.save()
        with patch('core.geocodificacao.buscar_lugar') as fora:
            r = self.client.post(self.url(), {'city': self.cidade.id, 'title': 'Cancún'}, format='json')
        self.assertEqual(r.status_code, 201)
        self.assertAlmostEqual(r.json()['latitude'], 21.1619, places=4)
        fora.assert_not_called()   # já se sabia onde fica

    def test_na_primeira_vez_o_servidor_descobre_e_o_catalogo_guarda(self):
        with patch('core.geocodificacao.buscar_lugar', return_value=(21.1619, -86.8515)) as fora:
            r = self.client.post(self.url(), {'city': self.cidade.id, 'title': 'Cancún'}, format='json')
        self.assertEqual(r.status_code, 201)
        fora.assert_called_once()
        self.cidade.refresh_from_db()
        self.assertAlmostEqual(self.cidade.latitude, 21.1619, places=4)

        # Da segunda vez ninguém mais pergunta lá fora.
        with patch('core.geocodificacao.buscar_lugar') as fora2:
            self.client.post(self.url(), {'city': self.cidade.id, 'title': 'Cancún de novo'}, format='json')
        fora2.assert_not_called()

    def test_cidade_que_ninguem_acha_devolve_recado_e_nao_ponto(self):
        with patch('core.geocodificacao.buscar_lugar', return_value=None):
            r = self.client.post(self.url(), {'city': self.cidade.id, 'title': 'Cancún'}, format='json')
        self.assertEqual(r.status_code, 400)
        self.assertIn('localizar', r.json()['detail'])
        self.assertEqual(self.rot.map_points.count(), 0)

    def test_coordenada_continua_valendo_quando_vem_pronta(self):
        r = self.client.post(self.url(), {'latitude': 1.5, 'longitude': 2.5, 'title': 'Um lugar'}, format='json')
        self.assertEqual(r.status_code, 201)
        self.assertEqual(self.rot.map_points.count(), 1)
