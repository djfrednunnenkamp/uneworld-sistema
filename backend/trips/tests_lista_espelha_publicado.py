"""A LISTA DE PASSAGEIROS ESPELHA O ROTEIRO PUBLICADO, NÃO O RASCUNHO.

Acrescentar uma saída na aba Voo — sem salvar, sem publicar — punha o aeroporto
novo na lista de passageiros no mesmo segundo, com os passageiros já podendo
embarcar por ele. Vale para tudo o que a lista espelha do roteiro: nome, datas,
categoria, tipo de transporte, aeroportos de embarque e mapa de ônibus.

As duas armadilhas que estes testes seguram (a explicação está em
`itineraries/publicado.py`):

  · NUNCA PUBLICOU ≠ PUBLICOU VAZIO. Roteiro que nunca foi publicado não tem
    versão a respeitar e continua espelhando o vivo — senão a lista, que nasce
    junto com o roteiro, nasceria sem datas e sem aeroporto nenhum.

  · "A FOTO NÃO GUARDA ISSO" ≠ "PUBLICOU VAZIO". Publicação antiga (ou aquela
    em que a foto dos valores falhou) não tem as saídas guardadas; tratar isso
    como conjunto vazio APAGARIA os aeroportos de quem publicou antes.
"""
from datetime import date

from django.test import TestCase

from config_api.models import Airport, ConfigItineraryCategory
from itineraries.models import Itinerary, ItineraryDeparture
from itineraries.publicado import NAO_PUBLICADO
from trips.models import PassengerList
from trips.services import base_airport_ids, derive_list_type, sync_passenger_list_for_itinerary


def foto_de(itinerary, **extra):
    """A foto como a publicação a monta: campos do roteiro + `pricing_snapshot`."""
    saidas = [{'id': d.id, 'airport': d.airport_id, 'order': d.order}
              for d in itinerary.departures.order_by('order', 'id')]
    foto = {
        'name': itinerary.name,
        'start_date': itinerary.start_date.isoformat() if itinerary.start_date else None,
        'end_date': itinerary.end_date.isoformat() if itinerary.end_date else None,
        'category_name': itinerary.category.name if itinerary.category_id else None,
        'has_voo': itinerary.has_voo,
        'has_terrestre': itinerary.has_terrestre,
        'trip_type': itinerary.trip_type,
        'airports': list(itinerary.airports.values_list('id', flat=True)),
        'pricing_snapshot': {'departures': saidas, 'inventory_blocks': []},
    }
    foto.update(extra)
    return foto


class ListaEspelhaOPublicadoTest(TestCase):
    def setUp(self):
        self.cwb = Airport.objects.create(iata_code='CWB', name='Afonso Pena')
        self.gru = Airport.objects.create(iata_code='GRU', name='Guarulhos')
        self.poa = Airport.objects.create(iata_code='POA', name='Salgado Filho')
        self.rot = Itinerary.objects.create(
            name='CHINA', has_voo=True,
            start_date=date(2027, 3, 22), end_date=date(2027, 4, 11))
        self.saida_gru = ItineraryDeparture.objects.create(itinerary=self.rot, airport=self.gru, order=0)
        self.lista = PassengerList.objects.create(name='CHINA', list_type='aereo',
                                                  start_date=self.rot.start_date, end_date=self.rot.end_date)
        self.lista.roteiros.add(self.rot)

    def publicar(self, **extra):
        """O que o `publish` faz: congela a foto e liga o publicado."""
        self.rot.published_data = foto_de(self.rot, **extra)
        self.rot.is_published = True
        self.rot.save(update_fields=['published_data', 'is_published'])
        sync_passenger_list_for_itinerary(self.rot)

    # ── o defeito relatado ──
    def test_saida_nova_sem_publicar_nao_chega_na_lista(self):
        self.publicar()
        self.assertEqual(list(self.lista.default_airports.values_list('id', flat=True)), [self.gru.id])

        ItineraryDeparture.objects.create(itinerary=self.rot, airport=self.cwb, order=1)
        sync_passenger_list_for_itinerary(self.rot)   # o que os gatilhos do roteiro chamam

        self.assertEqual(list(self.lista.default_airports.values_list('id', flat=True)), [self.gru.id],
                         'o aeroporto só acrescentado no roteiro não pode aparecer na lista')

    def test_publicar_leva_a_saida_nova_para_a_lista(self):
        self.publicar()
        ItineraryDeparture.objects.create(itinerary=self.rot, airport=self.cwb, order=1)
        sync_passenger_list_for_itinerary(self.rot)

        self.publicar()   # agora sim

        self.assertEqual(set(self.lista.default_airports.values_list('id', flat=True)),
                         {self.gru.id, self.cwb.id})

    def test_saida_removida_so_sai_da_lista_ao_publicar(self):
        self.publicar()
        self.saida_gru.delete()
        sync_passenger_list_for_itinerary(self.rot)
        self.assertEqual(list(self.lista.default_airports.values_list('id', flat=True)), [self.gru.id],
                         'enquanto não publica, a lista continua com o que estava no ar')

        self.publicar()
        self.assertEqual(list(self.lista.default_airports.values_list('id', flat=True)), [])

    # ── o resto do que a lista espelha ──
    def test_nome_datas_e_categoria_so_mudam_ao_publicar(self):
        self.publicar()
        nova, _ = ConfigItineraryCategory.objects.get_or_create(name='Nacional')
        self.rot.name = 'CHINA RENOMEADA'
        self.rot.start_date = date(2028, 1, 5)
        self.rot.end_date = date(2028, 1, 20)
        self.rot.category = nova
        self.rot.save()
        sync_passenger_list_for_itinerary(self.rot)

        self.lista.refresh_from_db()
        self.assertEqual(self.lista.name, 'CHINA')
        self.assertEqual(self.lista.start_date, date(2027, 3, 22))
        self.assertEqual(self.lista.end_date, date(2027, 4, 11))

        self.publicar()
        self.lista.refresh_from_db()
        self.assertEqual(self.lista.name, 'CHINA RENOMEADA')
        self.assertEqual(self.lista.start_date, date(2028, 1, 5))
        self.assertEqual(self.lista.category, 'Nacional')

    def test_tipo_de_transporte_vem_do_publicado(self):
        self.publicar()
        self.rot.has_voo, self.rot.has_terrestre = False, True
        self.rot.save(update_fields=['has_voo', 'has_terrestre'])

        self.assertEqual(derive_list_type(self.rot), 'aereo',
                         'virar o transporte sem publicar viraria a lista do avesso')
        sync_passenger_list_for_itinerary(self.rot)
        self.lista.refresh_from_db()
        self.assertEqual(self.lista.list_type, 'aereo')

        self.publicar()
        self.lista.refresh_from_db()
        self.assertEqual(self.lista.list_type, 'terrestre')

    def test_a_data_da_foto_e_texto_e_nao_conta_como_mudanca(self):
        """A foto guarda ISO ('2027-03-22'); a lista guarda `date`. Comparar os
        dois sem converter diria "mudou" em toda sincronização."""
        self.publicar()
        self.lista.refresh_from_db()
        antes = self.lista.updated_at if hasattr(self.lista, 'updated_at') else None
        sync_passenger_list_for_itinerary(self.rot)
        self.lista.refresh_from_db()
        self.assertEqual(self.lista.start_date, date(2027, 3, 22))
        if antes is not None:
            self.assertEqual(self.lista.updated_at, antes, 'sincronizar de novo não pode reescrever a lista')

    # ── armadilha 1: nunca publicou ≠ publicou vazio ──
    def test_roteiro_que_nunca_foi_publicado_continua_espelhando_o_vivo(self):
        ItineraryDeparture.objects.create(itinerary=self.rot, airport=self.cwb, order=1)
        sync_passenger_list_for_itinerary(self.rot)
        self.assertEqual(set(self.lista.default_airports.values_list('id', flat=True)),
                         {self.gru.id, self.cwb.id},
                         'sem versão publicada não há o que respeitar — a lista nasceria vazia')

    def test_publicado_sem_saida_nenhuma_esvazia_a_lista(self):
        """Vazio publicado é uma resposta, não uma lacuna."""
        self.lista.default_airports.set([self.gru.id])
        self.saida_gru.delete()
        self.publicar()
        self.assertEqual(list(self.lista.default_airports.values_list('id', flat=True)), [])

    def test_despublicar_devolve_a_lista_ao_vivo(self):
        self.publicar()
        ItineraryDeparture.objects.create(itinerary=self.rot, airport=self.cwb, order=1)
        self.rot.is_published = False
        self.rot.save(update_fields=['is_published'])
        sync_passenger_list_for_itinerary(self.rot)
        self.assertEqual(set(self.lista.default_airports.values_list('id', flat=True)),
                         {self.gru.id, self.cwb.id},
                         'fora do ar não há versão publicada a respeitar')

    # ── armadilha 2: a foto não guarda isso ──
    def test_foto_antiga_sem_valores_nao_apaga_os_aeroportos_da_lista(self):
        self.publicar()
        self.lista.default_airports.set([self.gru.id, self.poa.id])
        foto = dict(self.rot.published_data)
        foto.pop('pricing_snapshot')          # publicação anterior à foto de valores
        self.rot.published_data = foto
        self.rot.save(update_fields=['published_data'])

        self.assertIs(base_airport_ids(self.rot), NAO_PUBLICADO,
                      'sem a foto dos valores não há resposta — nem lista vazia')
        sync_passenger_list_for_itinerary(self.rot)

        self.assertEqual(set(self.lista.default_airports.values_list('id', flat=True)),
                         {self.gru.id, self.poa.id},
                         'não saber o que foi publicado não é motivo para apagar o que a lista tem')

    def test_foto_sem_a_chave_das_saidas_tambem_nao_apaga(self):
        self.publicar()
        self.lista.default_airports.set([self.gru.id])
        foto = dict(self.rot.published_data)
        foto['pricing_snapshot'] = {'inventory_blocks': []}   # sem 'departures'
        self.rot.published_data = foto
        self.rot.save(update_fields=['published_data'])

        sync_passenger_list_for_itinerary(self.rot)
        self.assertEqual(list(self.lista.default_airports.values_list('id', flat=True)), [self.gru.id])
