"""O CONJUNTO DE AEROPORTOS É DO ROTEIRO; O PADRÃO É DA LISTA.

O roteiro diz DE ONDE o grupo pode sair (as saídas da aba Voo). Qual dessas
saídas o próximo passageiro herda ao entrar na lista é outra pergunta, e a
resposta é de quem monta o grupo — era impossível de mudar: a estrela do pop-up
"Editar lista de passageiros" ficava inerte em toda lista vinculada a roteiro, e
o servidor descartava o campo junto com os outros herdados.

É a mesma regra que o MAPA DE ÔNIBUS já seguia: o roteiro define o conjunto (os
ônibus que fretou), a lista escolhe dentro dele.
"""
from datetime import date

from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase

from config_api.models import Airport
from itineraries.models import Itinerary, ItineraryDeparture
from trips.models import PassengerList
from trips.services import sync_passenger_list_for_itinerary


class AeroportoPadraoDaListaTest(APITestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_superuser(
            username='op@uneworld.test', email='op@uneworld.test', password='x')
        self.client.force_authenticate(self.user)
        self.cwb = Airport.objects.create(iata_code='CWB', name='Afonso Pena')
        self.gru = Airport.objects.create(iata_code='GRU', name='Guarulhos')
        self.sdu = Airport.objects.create(iata_code='SDU', name='Santos Dumont')
        self.rot = Itinerary.objects.create(name='CHINA', has_voo=True,
                                            start_date=date(2027, 3, 22), end_date=date(2027, 4, 11))
        for i, ap in enumerate((self.cwb, self.gru)):
            ItineraryDeparture.objects.create(itinerary=self.rot, airport=ap, order=i)
        self.lista = PassengerList.objects.create(name='CHINA', list_type='aereo')
        self.lista.roteiros.add(self.rot)
        sync_passenger_list_for_itinerary(self.rot)
        self.url = f'/api/trips/lists/{self.lista.id}/'

    def test_roteiro_com_varias_saidas_nao_carimba_um_padrao(self):
        self.lista.refresh_from_db()
        self.assertIsNone(self.lista.default_airport_id,
                          'com várias saídas não existe "o" aeroporto da lista')

    def test_escolher_o_padrao_entre_os_aeroportos_do_roteiro(self):
        r = self.client.patch(self.url, {'default_airport': self.gru.id}, format='json')
        self.assertEqual(r.status_code, 200, r.data)
        self.lista.refresh_from_db()
        self.assertEqual(self.lista.default_airport_id, self.gru.id)

    def test_padrao_escolhido_sobrevive_a_sincronizacao_do_roteiro(self):
        self.client.patch(self.url, {'default_airport': self.gru.id}, format='json')
        sync_passenger_list_for_itinerary(self.rot)   # qualquer save do roteiro
        self.lista.refresh_from_db()
        self.assertEqual(self.lista.default_airport_id, self.gru.id,
                         'a escolha de quem monta o grupo não pode ser desfeita a cada save')

    def test_desmarcar_a_estrela_deixa_a_lista_sem_padrao(self):
        self.client.patch(self.url, {'default_airport': self.gru.id}, format='json')
        r = self.client.patch(self.url, {'default_airport': None}, format='json')
        self.assertEqual(r.status_code, 200, r.data)
        self.lista.refresh_from_db()
        self.assertIsNone(self.lista.default_airport_id,
                          'lista sem padrão é estado legítimo: cada um embarca de onde combinou')

    def test_aeroporto_de_fora_do_roteiro_e_recusado(self):
        r = self.client.patch(self.url, {'default_airport': self.sdu.id}, format='json')
        self.assertEqual(r.status_code, 400)
        self.assertIn('default_airport', r.data)
        self.lista.refresh_from_db()
        self.assertIsNone(self.lista.default_airport_id)

    def test_o_conjunto_continua_travado_pelo_roteiro(self):
        r = self.client.patch(self.url, {'default_airports': [self.sdu.id]}, format='json')
        self.assertEqual(r.status_code, 200)
        self.lista.refresh_from_db()
        self.assertEqual(set(self.lista.default_airports.values_list('id', flat=True)),
                         {self.cwb.id, self.gru.id},
                         'de onde o grupo sai é decisão do roteiro, não da lista')

    def test_padrao_que_saiu_do_roteiro_e_descartado(self):
        self.client.patch(self.url, {'default_airport': self.gru.id}, format='json')
        ItineraryDeparture.objects.filter(itinerary=self.rot, airport=self.gru).delete()
        sync_passenger_list_for_itinerary(self.rot)
        self.lista.refresh_from_db()
        self.assertEqual(self.lista.default_airport_id, self.cwb.id,
                         'sobrando uma saída só, ela vira o padrão')
