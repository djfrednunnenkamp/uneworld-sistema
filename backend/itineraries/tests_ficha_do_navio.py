"""A ficha do navio acompanha o navio — inclusive dentro do roteiro.

Descrição, ano, capacidade, decks e atrações são do VEÍCULO, não da viagem: dois
roteiros com o mesmo navio têm a mesma ficha. O pop-up de editar o navio dentro
do roteiro mostra e grava esses campos, e para isso eles precisam viajar no
payload do roteiro — sem isso a tela abria vazia e salvava por cima.
"""
from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APIClient

from config_api.models import ConfigBoat
from itineraries.models import Itinerary, ItineraryBoat
from users_api.models import UserPermissions


class FichaDoNavioTest(TestCase):
    def setUp(self):
        u = User.objects.create_user('op', 'op@x.com', 'pw12345678')
        u.is_superuser = True; u.is_staff = True; u.save()
        UserPermissions.objects.get_or_create(user=u)
        self.client = APIClient(); self.client.force_authenticate(u)
        self.rot = Itinerary.objects.create(name='Mediterrâneo')
        self.navio = ConfigBoat.objects.create(
            name='MSC Seaside', website='msccruzeiros.com.br', description='Classe Seaside.',
            attractions=['Piscina', 'Teatro'], built_year=2017, capacity=5179, decks=18)
        self.doRoteiro = ItineraryBoat.objects.create(
            itinerary=self.rot, config_boat=self.navio, name='MSC Seaside')

    def linhas(self, roteiro=None):
        r = self.client.get('/api/itineraries/boats/', {'itinerary': (roteiro or self.rot).id})
        self.assertEqual(r.status_code, 200, r.data)
        dados = r.json()
        return dados['results'] if isinstance(dados, dict) else dados

    def test_a_ficha_viaja_junto_do_navio_do_roteiro(self):
        ficha = self.linhas()[0]['config_boat_data']
        self.assertEqual(ficha['name'], 'MSC Seaside')
        self.assertEqual(ficha['attractions'], ['Piscina', 'Teatro'])
        self.assertEqual(ficha['built_year'], 2017)
        self.assertIsNone(ficha['refurbished_year'])
        self.assertEqual(ficha['capacity'], 5179)
        self.assertEqual(ficha['decks'], 18)

    def test_editar_a_ficha_pelo_roteiro_grava_no_cadastro(self):
        """É o mesmo endereço do catálogo: a tela do roteiro grava no navio."""
        r = self.client.patch(f'/api/config/boats/{self.navio.id}/', {
            'refurbished_year': 2023, 'built_year': None, 'capacity': 5200,
            'attractions': ['Piscina', 'Teatro', 'Spa'],
        }, format='json')
        self.assertEqual(r.status_code, 200, r.data)
        self.navio.refresh_from_db()
        self.assertEqual(self.navio.refurbished_year, 2023)
        self.assertIsNone(self.navio.built_year)
        self.assertEqual(self.navio.attractions, ['Piscina', 'Teatro', 'Spa'])

    def test_a_ficha_vale_para_todos_os_roteiros_que_usam_o_navio(self):
        outro = Itinerary.objects.create(name='Caribe')
        ItineraryBoat.objects.create(itinerary=outro, config_boat=self.navio, name='MSC Seaside')
        self.client.patch(f'/api/config/boats/{self.navio.id}/', {'capacity': 5300}, format='json')
        self.assertEqual(self.linhas(outro)[0]['config_boat_data']['capacity'], 5300)
