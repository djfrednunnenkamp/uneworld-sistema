"""A coordenada da cidade: o catálogo aprende onde ela fica.

O mapa do roteiro põe a cidade escolhida como ponto. Sem coordenada no
catálogo, a posição vinha de um serviço de fora a cada vez — que tem limite por
segundo e depende da CSP do servidor. Guardada aqui, custa isso uma vez só.
"""
from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APIClient

from config_api.models import ConfigCountry, ConfigState, ConfigCity
from users_api.models import UserPermissions


class CoordenadaDaCidadeTest(TestCase):
    def setUp(self):
        u = User.objects.create_user('op', 'op@x.com', 'pw12345678')
        UserPermissions.objects.get_or_create(user=u)
        self.client = APIClient(); self.client.force_authenticate(u)
        pais = ConfigCountry.objects.create(name='México', code='MX')
        uf = ConfigState.objects.create(country=pais, name='Quintana Roo')
        self.cidade = ConfigCity.objects.create(state=uf, name='Cancún')

    def url(self, cidade=None):
        return f'/api/config/cities/{(cidade or self.cidade).id}/coordenada/'

    def test_a_cidade_aprende_onde_fica(self):
        r = self.client.post(self.url(), {'latitude': 21.1619, 'longitude': -86.8515}, format='json')
        self.assertEqual(r.status_code, 200)
        self.cidade.refresh_from_db()
        self.assertAlmostEqual(self.cidade.latitude, 21.1619, places=4)
        self.assertAlmostEqual(self.cidade.longitude, -86.8515, places=4)
        # E a coordenada volta na listagem, que é de onde o roteiro a lê.
        lista = self.client.get('/api/config/cities/', {'q': 'cancun'}).json()
        linhas = lista['results'] if isinstance(lista, dict) else lista   # a rota não pagina
        achada = [c for c in linhas if c['id'] == self.cidade.id][0]
        self.assertAlmostEqual(achada['latitude'], 21.1619, places=4)

    def test_quem_ja_tem_coordenada_nao_e_sobrescrito(self):
        """Corrigir o catálogo é trabalho da tela de Configurações, com a
        permissão dela — aqui só se PREENCHE o que está vazio."""
        self.cidade.latitude, self.cidade.longitude = 1.0, 2.0
        self.cidade.save()
        self.client.post(self.url(), {'latitude': 50.0, 'longitude': 60.0}, format='json')
        self.cidade.refresh_from_db()
        self.assertEqual((self.cidade.latitude, self.cidade.longitude), (1.0, 2.0))

    def test_coordenada_impossivel_nao_entra(self):
        for corpo in ({'latitude': 91, 'longitude': 0}, {'latitude': 0, 'longitude': 181},
                      {'latitude': 'aqui', 'longitude': 'ali'}, {}):
            self.assertEqual(self.client.post(self.url(), corpo, format='json').status_code, 400)
        self.cidade.refresh_from_db()
        self.assertIsNone(self.cidade.latitude)

    def test_sem_login_ninguem_escreve_no_catalogo(self):
        anon = APIClient()
        self.assertIn(anon.post(self.url(), {'latitude': 1, 'longitude': 2}, format='json').status_code,
                      (401, 403))
