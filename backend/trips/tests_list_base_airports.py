"""Aeroportos base da lista = as saídas que o roteiro declara.

O pop-up "Local de embarque" oferece esses aeroportos como escolha rápida por
passageiro. Eles vêm da aba Voo do roteiro (`departures`) — era só o campo
`airports` que chegava à lista, e roteiro que usa a aba Voo (o caso comum)
deixava o pop-up sem opção nenhuma.
"""
from django.test import TestCase

from config_api.models import Airport
from itineraries.models import Itinerary, ItineraryDeparture
from trips.models import PassengerList
from trips.services import base_airport_ids, sync_passenger_list_for_itinerary


class BaseAirportsFromItineraryTest(TestCase):
    def setUp(self):
        self.cwb = Airport.objects.create(iata_code='CWB', name='Afonso Pena')
        self.poa = Airport.objects.create(iata_code='POA', name='Salgado Filho')
        self.gru = Airport.objects.create(iata_code='GRU', name='Guarulhos')
        self.rot = Itinerary.objects.create(name='ROTEIRO AÉREO', has_voo=True)

    def _saida(self, aeroporto, order=0):
        return ItineraryDeparture.objects.create(itinerary=self.rot, airport=aeroporto, order=order)

    def _lista(self, **kw):
        pl = PassengerList.objects.create(name='LISTA', list_type='aereo', **kw)
        pl.roteiros.add(self.rot)
        return pl

    def test_saidas_da_aba_voo_viram_aeroportos_base(self):
        self._saida(self.cwb, 0)
        self._saida(self.poa, 1)
        pl = self._lista()
        sync_passenger_list_for_itinerary(self.rot)
        self.assertEqual(list(pl.default_airports.values_list('id', flat=True)),
                         [self.cwb.id, self.poa.id])

    def test_ordem_das_saidas_e_respeitada(self):
        self._saida(self.poa, 1)
        self._saida(self.cwb, 0)
        self.assertEqual(base_airport_ids(self.rot), [self.cwb.id, self.poa.id])

    def test_campo_airports_do_roteiro_entra_sem_duplicar(self):
        self._saida(self.cwb, 0)
        self.rot.airports.set([self.cwb, self.gru])
        self.assertEqual(base_airport_ids(self.rot), [self.cwb.id, self.gru.id])

    def test_saida_sem_aeroporto_escolhido_e_ignorada(self):
        ItineraryDeparture.objects.create(itinerary=self.rot, airport=None, order=0)
        self._saida(self.cwb, 1)
        self.assertEqual(base_airport_ids(self.rot), [self.cwb.id])

    def test_uma_saida_so_vira_o_padrao_da_lista(self):
        self._saida(self.cwb, 0)
        pl = sync_passenger_list_for_itinerary(self.rot, allow_create=True)
        self.assertEqual(pl.default_airport_id, self.cwb.id)

    def test_varias_saidas_nao_carimbam_um_padrao(self):
        """Com mais de uma saída, o embarque é escolhido passageiro a passageiro."""
        self._saida(self.cwb, 0)
        self._saida(self.poa, 1)
        pl = sync_passenger_list_for_itinerary(self.rot, allow_create=True)
        self.assertIsNone(pl.default_airport_id)

    def test_padrao_escolhido_a_mao_e_mantido_se_ainda_for_do_roteiro(self):
        self._saida(self.cwb, 0)
        self._saida(self.poa, 1)
        pl = self._lista(default_airport=self.poa)
        sync_passenger_list_for_itinerary(self.rot)
        pl.refresh_from_db()
        self.assertEqual(pl.default_airport_id, self.poa.id)

    def test_padrao_fora_do_roteiro_e_descartado(self):
        self._saida(self.cwb, 0)
        self._saida(self.poa, 1)
        pl = self._lista(default_airport=self.gru)
        sync_passenger_list_for_itinerary(self.rot)
        pl.refresh_from_db()
        self.assertIsNone(pl.default_airport_id)

    def test_roteiro_sem_saidas_deixa_a_lista_sem_base(self):
        pl = self._lista()
        sync_passenger_list_for_itinerary(self.rot)
        self.assertEqual(list(pl.default_airports.all()), [])
