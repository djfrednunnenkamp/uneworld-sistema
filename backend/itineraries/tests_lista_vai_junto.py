"""A LISTA VINCULADA VAI JUNTO QUANDO O ROTEIRO SOME.

Fred, 25/09/2026: *"tu tava criando roteiros e ele cria a lista automática e os
vouchers; daí tu apagou os roteiros, só que não apagou os vouchers nem a lista
de passageiros"*.

Excluir pela tela já levava a lista junto para a lixeira. O que faltava era o
caminho de apagar DE VEZ (purge, `delete()` num script): o vínculo é M2M, e
apagar o roteiro só apaga a linha da ligação — a lista ficava viva e sem
roteiro, e o voucher dela junto.
"""
from django.test import TestCase

from itineraries.models import Itinerary
from trips.models import PassengerList


class ListaVaiJuntoTest(TestCase):
    def setUp(self):
        self.itin = Itinerary.objects.create(name='ZZ Roteiro de teste')
        self.pl = PassengerList.objects.create(name='ZZ Roteiro de teste')
        self.pl.roteiros.add(self.itin)

    def test_apagar_de_vez_o_roteiro_manda_a_lista_para_a_lixeira(self):
        self.itin.delete()
        self.pl.refresh_from_db()
        self.assertTrue(self.pl.is_deleted)
        self.assertIsNotNone(self.pl.deleted_at)

    def test_a_lista_vai_para_a_LIXEIRA_e_nao_e_apagada(self):
        """Ela pode ter passageiros; cascata definitiva disparada por um
        `delete()` é o tipo de coisa que ninguém desfaz."""
        self.itin.delete()
        self.assertTrue(PassengerList.objects.filter(pk=self.pl.pk).exists())

    def test_lista_sem_roteiro_nao_e_tocada(self):
        solta = PassengerList.objects.create(name='Lista avulsa da casa')
        self.itin.delete()
        solta.refresh_from_db()
        self.assertFalse(solta.is_deleted)

    def test_lista_de_OUTRO_roteiro_nao_e_tocada(self):
        outro = Itinerary.objects.create(name='ZZ Outro')
        daOutra = PassengerList.objects.create(name='ZZ Outro')
        daOutra.roteiros.add(outro)
        self.itin.delete()
        daOutra.refresh_from_db()
        self.assertFalse(daOutra.is_deleted)
