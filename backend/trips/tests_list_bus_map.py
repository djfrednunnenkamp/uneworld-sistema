"""O mapa de ônibus da lista vem da Disponibilidade do roteiro.

Quem monta o roteiro escolhe o ônibus uma vez (Valores › Disponibilidade); a
lista de passageiros trabalha com esse mesmo mapa. Estes testes fixam as duas
metades da regra: o roteiro PUXA o mapa para a lista, mas não desfaz a escolha
de quem organiza quando ela é um dos ônibus do próprio roteiro.
"""
from django.test import TestCase

from config_api.models import BusMap
from itineraries.models import Itinerary, ItineraryInventoryBlock
from trips.models import PassengerList
from trips.services import sync_passenger_list_for_itinerary, bus_maps_of_itinerary


class BusMapFromItineraryTest(TestCase):
    def setUp(self):
        self.mapa1 = BusMap.objects.create(key='onibus-1', label='Ônibus 1 - 42 lugares')
        self.mapa2 = BusMap.objects.create(key='onibus-2', label='Ônibus 2 - 46 lugares')
        self.outro = BusMap.objects.create(key='avulso',   label='Fretado avulso')
        self.rot = Itinerary.objects.create(name='ROTEIRO RODOVIÁRIO', has_terrestre=True)

    def _bloco(self, mapa, **kw):
        return ItineraryInventoryBlock.objects.create(
            itinerary=self.rot, kind='rodoviario', bus_map=mapa,
            quantity=kw.pop('quantity', 40), **kw)

    def _lista(self, **kw):
        pl = PassengerList.objects.create(name='LISTA', list_type='terrestre', **kw)
        pl.roteiros.add(self.rot)
        return pl

    def test_lista_nova_nasce_com_o_onibus_do_roteiro(self):
        self._bloco(self.mapa1)
        pl = sync_passenger_list_for_itinerary(self.rot, allow_create=True)
        self.assertEqual(pl.bus_map_id, self.mapa1.id)

    def test_lista_existente_sem_mapa_recebe_o_do_roteiro(self):
        self._bloco(self.mapa1)
        pl = self._lista()
        sync_passenger_list_for_itinerary(self.rot)
        pl.refresh_from_db()
        self.assertEqual(pl.bus_map_id, self.mapa1.id)

    def test_escolha_entre_os_onibus_do_roteiro_e_respeitada(self):
        """Roteiro com dois ônibus: quem organiza pode pôr a lista no segundo."""
        self._bloco(self.mapa1, order=0)
        self._bloco(self.mapa2, order=1)
        pl = self._lista(bus_map=self.mapa2)
        sync_passenger_list_for_itinerary(self.rot)
        pl.refresh_from_db()
        self.assertEqual(pl.bus_map_id, self.mapa2.id)

    def test_mapa_de_fora_volta_para_o_do_roteiro(self):
        self._bloco(self.mapa1)
        pl = self._lista(bus_map=self.outro)
        sync_passenger_list_for_itinerary(self.rot)
        pl.refresh_from_db()
        self.assertEqual(pl.bus_map_id, self.mapa1.id)

    def test_roteiro_sem_bloqueio_de_onibus_nao_mexe_na_lista(self):
        """Lista antiga (ou viagem sem ônibus) fica com o que já tinha."""
        pl = self._lista(bus_map=self.outro)
        sync_passenger_list_for_itinerary(self.rot)
        pl.refresh_from_db()
        self.assertEqual(pl.bus_map_id, self.outro.id)

    def test_bloqueio_inativo_ou_sem_mapa_nao_conta(self):
        self._bloco(self.mapa1, is_active=False)
        ItineraryInventoryBlock.objects.create(itinerary=self.rot, kind='rodoviario', quantity=10)
        self.assertEqual(bus_maps_of_itinerary(self.rot), [])
        pl = self._lista()
        sync_passenger_list_for_itinerary(self.rot)
        pl.refresh_from_db()
        self.assertIsNone(pl.bus_map_id)

    def test_ordem_dos_bloqueios_define_o_onibus_principal(self):
        self._bloco(self.mapa2, order=1)
        self._bloco(self.mapa1, order=0)
        self.assertEqual(bus_maps_of_itinerary(self.rot), [self.mapa1.id, self.mapa2.id])

    def test_bloco_de_quarto_nao_e_onibus(self):
        """'terrestre' é hospedagem, 'rodoviario' é o ônibus — não confundir."""
        ItineraryInventoryBlock.objects.create(itinerary=self.rot, kind='terrestre', quantity=10)
        self.assertEqual(bus_maps_of_itinerary(self.rot), [])
