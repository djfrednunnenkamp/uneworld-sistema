"""Tirar um aeroporto de saída leva os voos dele junto — então a tela pergunta.

Para perguntar SÓ quando há o que perder, a listagem das saídas diz quantos voos
cada uma tem. Sem isso o pop-up teria de buscar os voos de cada saída (uma
chamada por aeroporto) ou perguntar sempre, inclusive na saída vazia.
"""
from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APIClient

from config_api.models import Airport
from itineraries.models import Itinerary, ItineraryDeparture, ItineraryFlight
from users_api.models import UserPermissions


class SaidasDoRoteiroTest(TestCase):
    def setUp(self):
        u = User.objects.create_user('op', 'op@x.com', 'pw12345678')
        u.is_superuser = True; u.is_staff = True; u.save()
        UserPermissions.objects.get_or_create(user=u)
        self.client = APIClient(); self.client.force_authenticate(u)

        self.rot = Itinerary.objects.create(name='Primavera na Europa')
        poa = Airport.objects.create(name='Salgado Filho', iata_code='POA', city='Porto Alegre')
        gru = Airport.objects.create(name='Guarulhos', iata_code='GRU', city='São Paulo')
        self.comVoos = ItineraryDeparture.objects.create(itinerary=self.rot, airport=poa)
        self.vazia   = ItineraryDeparture.objects.create(itinerary=self.rot, airport=gru)
        for n in ('LA1234', 'LA4321'):
            ItineraryFlight.objects.create(departure=self.comVoos, flight_number=n)

    def saidas(self):
        r = self.client.get('/api/itineraries/departures/', {'itinerary': self.rot.id})
        self.assertEqual(r.status_code, 200, r.data)
        dados = r.json()
        linhas = dados['results'] if isinstance(dados, dict) else dados
        return {l['id']: l for l in linhas}

    def test_a_listagem_diz_quantos_voos_cada_saida_tem(self):
        s = self.saidas()
        self.assertEqual(s[self.comVoos.id]['flights_count'], 2)
        self.assertEqual(s[self.vazia.id]['flights_count'], 0)

    def test_a_contagem_nao_custa_uma_consulta_por_saida(self):
        # Anotada no queryset: o número de saídas não muda o número de consultas.
        with self.assertNumQueries(1):
            self.client.get('/api/itineraries/departures/', {'itinerary': self.rot.id})

    def test_excluir_a_saida_leva_os_voos_dela(self):
        r = self.client.delete(f'/api/itineraries/departures/{self.comVoos.id}/')
        self.assertIn(r.status_code, (200, 204), r.data)
        self.assertFalse(ItineraryFlight.objects.filter(departure_id=self.comVoos.id).exists())
        self.assertEqual(list(self.saidas()), [self.vazia.id])
