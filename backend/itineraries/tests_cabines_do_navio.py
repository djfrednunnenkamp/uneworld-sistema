"""As cabines que um roteiro recebe quando o navio entra nele.

São duas metades, e a divisão é o ponto: o SETOR vem do navio (existe no casco,
é igual em qualquer roteiro) e a CATEGORIA vem do modelo padrão de Configurações
(é decisão comercial). O roteiro recebe uma linha por cruzamento, congelada — o
que se mexer no navio depois não volta sozinho para cá.
"""
from django.test import TestCase

from config_api.models import ConfigBoat, ConfigBoatSector, ConfigShipCabin
from itineraries.models import Itinerary, ItineraryBoat
from itineraries.views import copiar_cabines_do_navio


class CabinesDoNavioNoRoteiroTest(TestCase):
    def setUp(self):
        self.navio = ConfigBoat.objects.create(name='MSC Teste')
        for nome in ('Balcão Juliet Inferior', 'Cabine Externa'):
            ConfigBoatSector.objects.create(boat=self.navio, name=nome)
        # O modelo padrão: só categorias, sem setor. (O banco de teste já nasce
        # com as categorias semeadas pela migração — aqui vale só o que o teste põe.)
        ConfigShipCabin.objects.filter(itinerary__isnull=True).delete()
        ConfigShipCabin.objects.create(name='Duplo Casal', capacity=2, is_couple=True)
        ConfigShipCabin.objects.create(name='Single', capacity=1)
        self.roteiro = Itinerary.objects.create(name='Roteiro de teste')

    def _vinculo(self):
        return ItineraryBoat.objects.create(itinerary=self.roteiro, config_boat=self.navio, name=self.navio.name)

    def test_cruza_setor_do_navio_com_categoria_do_modelo(self):
        criadas = copiar_cabines_do_navio(self._vinculo())
        self.assertEqual(criadas, 4)
        self.assertEqual(
            sorted(ConfigShipCabin.objects.filter(itinerary=self.roteiro).values_list('category', 'name')),
            [('Balcão Juliet Inferior', 'Duplo Casal'), ('Balcão Juliet Inferior', 'Single'),
             ('Cabine Externa', 'Duplo Casal'), ('Cabine Externa', 'Single')])
        # A capacidade vem junto da categoria.
        casal = ConfigShipCabin.objects.get(itinerary=self.roteiro, category='Cabine Externa', name='Duplo Casal')
        self.assertEqual((casal.capacity, casal.is_couple), (2, True))

    def test_navio_sem_setor_nao_traz_nada(self):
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

    def test_setor_repetido_no_mesmo_navio_nao_entra(self):
        from django.db.utils import IntegrityError
        with self.assertRaises(IntegrityError):
            ConfigBoatSector.objects.create(boat=self.navio, name='Cabine Externa')
