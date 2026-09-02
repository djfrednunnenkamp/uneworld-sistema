"""O ônibus do roteiro rodoviário: qual veículo roda, de onde sai e para onde volta.

A aba Rodoviário escolhe um ônibus do cadastro (Configurações › Ônibus) ou cria
um só para aquele roteiro. Estes testes travam o contrato que a tela usa.
"""
from django.contrib.auth.models import User
from rest_framework.test import APITestCase

from config_api.models import BusMap, ConfigCity, ConfigState, ConfigContinent, ConfigCountry
from .models import Itinerary, ItineraryBus


class OnibusDoRoteiroTest(APITestCase):
    def setUp(self):
        self.user = User.objects.create_superuser('chefe', 'chefe@x.com', 'Senha!2345')
        self.client.force_authenticate(self.user)
        self.roteiro = Itinerary.objects.create(name='Serra Gaúcha de ônibus')
        self.onibus = BusMap.objects.create(key='spazzini', label='Spazzini DD', bus_class='Leito-cama')
        continente = ConfigContinent.objects.create(name='Américas')
        pais = ConfigCountry.objects.create(name='Brasil', continent=continente)
        estado = ConfigState.objects.create(name='São Paulo', country=pais)
        self.cidade = ConfigCity.objects.create(name='Porangaba', state=estado)
        self.outra  = ConfigCity.objects.create(name='Gramado', state=estado)

    def test_escolhe_um_onibus_do_cadastro(self):
        r = self.client.post('/api/itineraries/buses/', {
            'itinerary': self.roteiro.id, 'bus_map': self.onibus.id, 'name': self.onibus.label,
        }, format='json')
        self.assertEqual(r.status_code, 201, r.content[:300])
        corpo = r.json()
        # A ficha do ônibus vem junto — é ela que a aba mostra (classe, fotos…).
        self.assertEqual(corpo['bus_map_data']['label'], 'Spazzini DD')
        self.assertEqual(corpo['bus_map_data']['bus_class'], 'Leito-cama')

    def test_saida_e_volta_sao_dois_campos(self):
        bus = ItineraryBus.objects.create(itinerary=self.roteiro, bus_map=self.onibus, name='Spazzini DD')
        # A tela preenche as duas com a mesma cidade (o ônibus leva e traz)…
        r = self.client.patch(f'/api/itineraries/buses/{bus.id}/',
                              {'departure_city': self.cidade.id, 'return_city': self.cidade.id}, format='json')
        self.assertEqual(r.status_code, 200, r.content[:300])
        bus.refresh_from_db()
        self.assertEqual(bus.departure_city_id, bus.return_city_id)
        # …mas dá para mudar a volta sem mexer na saída.
        self.client.patch(f'/api/itineraries/buses/{bus.id}/', {'return_city': self.outra.id}, format='json')
        bus.refresh_from_db()
        self.assertEqual(bus.departure_city_id, self.cidade.id)
        self.assertEqual(bus.return_city_id, self.outra.id)

    def test_onibus_de_um_roteiro_so_nao_entra_no_catalogo(self):
        r = self.client.post('/api/config/bus-maps/',
                             {'key': 'so_deste', 'label': 'Fretado do grupo', 'is_global': False}, format='json')
        self.assertEqual(r.status_code, 201, r.content[:300])
        rotulos = [b['label'] for b in self.client.get('/api/config/bus-maps/').json()]
        self.assertNotIn('Fretado do grupo', rotulos, 'ônibus de um roteiro só não pode aparecer no cadastro geral')
        self.assertIn('Spazzini DD', rotulos)
        # `?todos=1` traz todos — é como o roteiro encontra o dele.
        todos = [b['label'] for b in self.client.get('/api/config/bus-maps/?todos=1').json()]
        self.assertIn('Fretado do grupo', todos)

    def test_lista_do_roteiro_so_traz_os_dele(self):
        outro = Itinerary.objects.create(name='Outro roteiro')
        ItineraryBus.objects.create(itinerary=self.roteiro, bus_map=self.onibus, name='Spazzini DD')
        ItineraryBus.objects.create(itinerary=outro, bus_map=self.onibus, name='Spazzini DD')
        dados = self.client.get(f'/api/itineraries/buses/?itinerary={self.roteiro.id}').json()
        self.assertEqual(len(dados), 1)

    def test_tirar_o_onibus_do_roteiro_nao_apaga_o_cadastro(self):
        bus = ItineraryBus.objects.create(itinerary=self.roteiro, bus_map=self.onibus, name='Spazzini DD')
        self.assertEqual(self.client.delete(f'/api/itineraries/buses/{bus.id}/').status_code, 204)
        self.assertTrue(BusMap.objects.filter(id=self.onibus.id).exists())

    def test_um_onibus_por_roteiro(self):
        """Um roteiro rodoviário tem UM ônibus — é um veículo que leva o grupo,
        não uma frota. A regra é do banco, não da tela."""
        from django.db import IntegrityError, transaction
        ItineraryBus.objects.create(itinerary=self.roteiro, bus_map=self.onibus, name='Spazzini DD')
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                ItineraryBus.objects.create(itinerary=self.roteiro, bus_map=self.onibus, name='Outro')

    def test_a_ficha_traz_o_mapa_de_assentos(self):
        """A aba desenha o mapa ali mesmo: as fileiras vêm junto da ficha."""
        from config_api.models import BusMapRow
        BusMapRow.objects.create(bus_map=self.onibus, deck=1, order=0, left_seats=2, right_seats=2,
                                 left_labels=['1', '2'], right_labels=['3', '4'])
        bus = ItineraryBus.objects.create(itinerary=self.roteiro, bus_map=self.onibus, name='Spazzini DD')
        corpo = self.client.get(f'/api/itineraries/buses/{bus.id}/').json()
        self.assertEqual(len(corpo['bus_map_data']['rows']), 1)
        self.assertEqual(corpo['bus_map_data']['rows'][0]['left_labels'], ['1', '2'])

    def test_a_cidade_de_saida_vira_saida_do_roteiro(self):
        """As saídas do roteiro (preço por saída, vouchers) passam a sair do
        ônibus: não há mais um segundo campo pedindo a mesma cidade."""
        from .models import ItineraryTerrestreDeparture
        r = self.client.post('/api/itineraries/buses/', {
            'itinerary': self.roteiro.id, 'bus_map': self.onibus.id, 'name': 'Spazzini DD',
            'departure_city': self.cidade.id,
        }, format='json')
        self.assertEqual(r.status_code, 201, r.content[:300])
        self.assertTrue(ItineraryTerrestreDeparture.objects
                        .filter(itinerary=self.roteiro, city=self.cidade).exists())

        # Trocar a cidade cria a nova e NÃO apaga a antiga (ela pode ter preço).
        self.client.patch(f'/api/itineraries/buses/{r.json()["id"]}/',
                          {'departure_city': self.outra.id}, format='json')
        cidades = set(ItineraryTerrestreDeparture.objects
                      .filter(itinerary=self.roteiro).values_list('city_id', flat=True))
        self.assertEqual(cidades, {self.cidade.id, self.outra.id})
