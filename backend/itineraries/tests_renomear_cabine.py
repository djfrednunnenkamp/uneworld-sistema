"""Renomear a cabine no pop-up de correlação RENOMEIA a linha do roteiro.

Era o bug: a linha do roteiro só se reconhecia pelo NOME, e nome muda. Renomeada
a cabine no catálogo, a linha ficava com o nome velho e a cópia seguinte criava
outra com o novo — duas linhas para a mesma cabine no seletor de custo, e o
valor lançado preso na velha. Vale igual para navio e trem.
"""
from django.test import TestCase

from config_api.models import ConfigAccommodation, ConfigBoat, ConfigBoatSector, ConfigShipCabin
from itineraries.models import Itinerary, ItineraryBoat, ItineraryCostItem
from itineraries.views import copiar_cabines_do_navio, reconciliar_cabines_do_roteiro


class RenomearCabineTest(TestCase):
    def setUp(self):
        ConfigAccommodation.objects.all().delete()
        ConfigAccommodation.objects.create(name='Single', capacity=1)
        ConfigAccommodation.objects.create(name='Duplo Casal', capacity=2, is_couple=True)

    def _cenario(self, kind='navio'):
        rot = Itinerary.objects.create(name='Roteiro', has_barco=True, has_trem=True)
        veiculo = ConfigBoat.objects.create(name='Veículo', kind=kind)
        catalogo = ConfigShipCabin.objects.create(kind=kind, name='Varanda eeeee')
        setor = ConfigBoatSector.objects.create(boat=veiculo, name='aaaaa', equivalent=catalogo)
        vinculo = ItineraryBoat.objects.create(itinerary=rot, config_boat=veiculo, name='Veículo', kind=kind)
        copiar_cabines_do_navio(vinculo, forcar=True)
        return rot, catalogo, vinculo, kind

    def categorias(self, rot, kind):
        return sorted(set(ConfigShipCabin.objects.filter(itinerary=rot, kind=kind)
                          .values_list('category', flat=True)))

    def test_renomear_no_catalogo_renomeia_a_linha_do_roteiro(self):
        for kind in ('navio', 'trem'):
            with self.subTest(kind=kind):
                rot, catalogo, vinculo, kind = self._cenario(kind)
                self.assertEqual(self.categorias(rot, kind), ['Varanda eeeee'])
                linha = ConfigShipCabin.objects.get(itinerary=rot, kind=kind, name='Duplo Casal')
                custo = ItineraryCostItem.objects.create(itinerary=rot, description='Cabine', unit_value=900,
                                                         ship_cabin=linha)

                catalogo.name = 'Varanda hhhh'
                catalogo.save()
                renomeadas, fundidas = reconciliar_cabines_do_roteiro(rot.id, kind)
                copiar_cabines_do_navio(vinculo, forcar=True)

                # UMA cabine, com o nome novo — e não duas
                self.assertEqual(self.categorias(rot, kind), ['Varanda hhhh'])
                self.assertEqual(renomeadas, 2)      # as duas ocupações da cabine
                self.assertEqual(fundidas, 0)
                # e o custo continua na MESMA linha, agora com o nome novo
                custo.refresh_from_db()
                self.assertEqual(custo.ship_cabin_id, linha.id)
                self.assertEqual(ConfigShipCabin.objects.get(pk=linha.pk).category, 'Varanda hhhh')

    def test_duas_cabines_que_viram_a_mesma_se_fundem_sem_perder_o_custo(self):
        rot, catalogo, vinculo, _ = self._cenario()
        outro = ConfigBoat.objects.create(name='Navio B')
        setorB = ConfigBoatSector.objects.create(boat=outro, name='bbbb')
        vinculoB = ItineraryBoat.objects.create(itinerary=rot, config_boat=outro, name='Navio B')
        copiar_cabines_do_navio(vinculoB, forcar=True)
        self.assertEqual(self.categorias(rot, 'navio'), ['Varanda eeeee', 'bbbb'])
        daB = ConfigShipCabin.objects.get(itinerary=rot, category='bbbb', name='Single')
        custo = ItineraryCostItem.objects.create(itinerary=rot, description='Cabine B', unit_value=100, ship_cabin=daB)

        # dizer que a cabine do navio B é a mesma do catálogo funde as duas listas
        setorB.equivalent = catalogo
        setorB.save()
        reconciliar_cabines_do_roteiro(rot.id, 'navio')
        copiar_cabines_do_navio(vinculoB, forcar=True)

        self.assertEqual(self.categorias(rot, 'navio'), ['Varanda eeeee'])
        custo.refresh_from_db()
        fica = ConfigShipCabin.objects.get(itinerary=rot, category='Varanda eeeee', name='Single')
        self.assertEqual(custo.ship_cabin_id, fica.id)     # o custo foi repontado, não perdido
