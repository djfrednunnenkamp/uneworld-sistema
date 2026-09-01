"""As cabines que um roteiro recebe quando o navio entra nele.

São duas metades, e a divisão é o ponto: a CABINE vem do navio (os setores dele,
que existem no casco) e a OCUPAÇÃO vem das acomodações (Single, Duplo Casal,
Duplo Twin — o que se vende). O roteiro recebe uma linha por cruzamento,
congelada: o que se mexer no navio depois não volta sozinho para cá.
"""
from django.test import TestCase

from config_api.models import ConfigAccommodation, ConfigBoat, ConfigBoatSector, ConfigShipCabin
from itineraries.models import Itinerary, ItineraryAccommodationLine, ItineraryBoat
from itineraries.views import copiar_cabines_do_navio, reconciliar_cabines_do_roteiro


class CabinesDoNavioNoRoteiroTest(TestCase):
    def setUp(self):
        self.navio = ConfigBoat.objects.create(name='MSC Teste')
        for nome in ('Balcão Juliet Inferior', 'Cabine Externa'):
            ConfigBoatSector.objects.create(boat=self.navio, name=nome)
        # A ocupação vem das acomodações. (O banco de teste já nasce com as
        # semeadas pela migração — aqui vale só o que o teste põe.)
        ConfigAccommodation.objects.filter(itinerary__isnull=True).delete()
        ConfigAccommodation.objects.create(name='Duplo Casal', capacity=2, is_couple=True)
        ConfigAccommodation.objects.create(name='Single', capacity=1)
        self.roteiro = Itinerary.objects.create(name='Roteiro de teste')

    def _vinculo(self):
        return ItineraryBoat.objects.create(itinerary=self.roteiro, config_boat=self.navio, name=self.navio.name)

    def test_cruza_cabine_do_navio_com_acomodacao(self):
        criadas = copiar_cabines_do_navio(self._vinculo())
        self.assertEqual(criadas, 4)
        self.assertEqual(
            sorted(ConfigShipCabin.objects.filter(itinerary=self.roteiro).values_list('category', 'name')),
            [('Balcão Juliet Inferior', 'Duplo Casal'), ('Balcão Juliet Inferior', 'Single'),
             ('Cabine Externa', 'Duplo Casal'), ('Cabine Externa', 'Single')])
        # A capacidade vem junto da acomodação.
        casal = ConfigShipCabin.objects.get(itinerary=self.roteiro, category='Cabine Externa', name='Duplo Casal')
        self.assertEqual((casal.capacity, casal.is_couple), (2, True))

    def test_navio_sem_cabine_nao_traz_nada(self):
        ConfigBoatSector.objects.filter(boat=self.navio).delete()
        self.assertEqual(copiar_cabines_do_navio(self._vinculo()), 0)
        self.assertFalse(ConfigShipCabin.objects.filter(itinerary=self.roteiro).exists())

    def test_roteiro_que_ja_tem_cabine_so_muda_se_forcar(self):
        ConfigShipCabin.objects.create(itinerary=self.roteiro, category='Suíte', name='Master', capacity=2)
        vinculo = self._vinculo()
        # Sem forçar, roteiro já montado não ganha cabine pelas costas.
        self.assertEqual(copiar_cabines_do_navio(vinculo), 0)
        self.assertEqual(ConfigShipCabin.objects.filter(itinerary=self.roteiro).count(), 1)
        # O botão "Atualizar do navio" traz o que falta e não duplica.
        self.assertEqual(copiar_cabines_do_navio(vinculo, forcar=True), 4)
        self.assertEqual(copiar_cabines_do_navio(vinculo, forcar=True), 0)
        self.assertEqual(ConfigShipCabin.objects.filter(itinerary=self.roteiro).count(), 5)

    def test_acomodacao_do_roteiro_manda_na_global(self):
        ConfigAccommodation.objects.create(itinerary=self.roteiro, name='Cabine Individual', capacity=1)
        self.assertEqual(copiar_cabines_do_navio(self._vinculo()), 2)
        self.assertEqual(sorted(set(ConfigShipCabin.objects.filter(itinerary=self.roteiro)
                                    .values_list('name', flat=True))), ['Cabine Individual'])

    def test_navios_com_nomes_diferentes_caem_na_mesma_linha(self):
        """Dois navios, mesma cabine com nomes diferentes: no roteiro é uma só."""
        catalogo = ConfigShipCabin.objects.create(name='Varanda')
        ConfigBoatSector.objects.filter(boat=self.navio, name='Cabine Externa').update(equivalent=catalogo)
        outro = ConfigBoat.objects.create(name='MSC Outro')
        ConfigBoatSector.objects.create(boat=outro, name='Balcão Panorâmico', equivalent=catalogo)

        self.assertEqual(copiar_cabines_do_navio(self._vinculo()), 4)
        vinculo2 = ItineraryBoat.objects.create(itinerary=self.roteiro, config_boat=outro, name=outro.name)
        # O segundo navio não acrescenta nada: a cabine dele já está lá, com o
        # nome do catálogo.
        self.assertEqual(copiar_cabines_do_navio(vinculo2, forcar=True), 0)
        self.assertEqual(sorted(set(ConfigShipCabin.objects.filter(itinerary=self.roteiro)
                                    .values_list('category', flat=True))),
                         ['Balcão Juliet Inferior', 'Varanda'])

    def test_correlacionar_depois_junta_o_que_ja_estava_no_roteiro(self):
        """Correlacionar DEPOIS de o navio já estar no roteiro acerta o que está lá."""
        outro = ConfigBoat.objects.create(name='MSC Outro')
        ConfigBoatSector.objects.create(boat=outro, name='Balcão Panorâmico')
        copiar_cabines_do_navio(self._vinculo(), forcar=True)
        vinculo2 = ItineraryBoat.objects.create(itinerary=self.roteiro, config_boat=outro, name=outro.name)
        copiar_cabines_do_navio(vinculo2, forcar=True)
        # Três cabines diferentes × 2 acomodações: nada junto ainda.
        self.assertEqual(ConfigShipCabin.objects.filter(itinerary=self.roteiro).count(), 6)

        # Uma linha de preço aponta para a cabine que vai ser fundida — não pode se perder.
        catalogo = ConfigShipCabin.objects.create(name='Varanda')
        alvo = ConfigShipCabin.objects.get(itinerary=self.roteiro, category='Balcão Panorâmico', name='Single')
        linha = ItineraryAccommodationLine.objects.create(itinerary=self.roteiro, ship_cabin=alvo,
                                                         accommodation_label='Balcão Panorâmico — Single')

        ConfigBoatSector.objects.filter(boat=self.navio, name='Cabine Externa').update(equivalent=catalogo)
        ConfigBoatSector.objects.filter(boat=outro, name='Balcão Panorâmico').update(equivalent=catalogo)
        renomeadas, fundidas = reconciliar_cabines_do_roteiro(self.roteiro.id)

        self.assertEqual((renomeadas, fundidas), (2, 2))
        self.assertEqual(sorted(set(ConfigShipCabin.objects.filter(itinerary=self.roteiro)
                                    .values_list('category', flat=True))),
                         ['Balcão Juliet Inferior', 'Varanda'])
        self.assertEqual(ConfigShipCabin.objects.filter(itinerary=self.roteiro).count(), 4)
        linha.refresh_from_db()
        self.assertIsNotNone(linha.ship_cabin_id)
        self.assertEqual(linha.ship_cabin.category, 'Varanda')

    def test_cabine_repetida_no_mesmo_navio_nao_entra(self):
        from django.db.utils import IntegrityError
        with self.assertRaises(IntegrityError):
            ConfigBoatSector.objects.create(boat=self.navio, name='Cabine Externa')
