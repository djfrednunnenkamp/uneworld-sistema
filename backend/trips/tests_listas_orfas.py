"""O comando que recolhe as listas que ficaram sem roteiro."""
from io import StringIO

from django.core.management import call_command
from django.test import TestCase

from itineraries.models import Itinerary
from passengers.models import Passenger
from trips.models import ListEnrollment, PassengerList


class ListasOrfasTest(TestCase):
    def setUp(self):
        self.orfa = PassengerList.objects.create(name='ZZ Teste do Claude')
        self.comRoteiro = PassengerList.objects.create(name='ZZ Com roteiro')
        self.comRoteiro.roteiros.add(Itinerary.objects.create(name='ZZ Roteiro'))
        self.daCasa = PassengerList.objects.create(name='China 2027')

    def _rodar(self, **kw):
        saida = StringIO()
        call_command('listas_orfas', stdout=saida, **kw)
        return saida.getvalue()

    def test_o_padrao_e_ENSAIO(self):
        """Uma varredura que mexe em dezenas de listas merece ser lida antes."""
        texto = self._rodar()
        self.orfa.refresh_from_db()
        self.assertFalse(self.orfa.is_deleted)
        self.assertIn('Ensaio', texto)

    def test_lista_com_roteiro_nunca_entra(self):
        self.assertNotIn('ZZ Com roteiro', self._rodar())

    def test_o_prefixo_recorta(self):
        texto = self._rodar(prefixo='ZZ')
        self.assertIn('ZZ Teste do Claude', texto)
        self.assertNotIn('China 2027', texto)

    def test_vazias_deixa_de_fora_quem_tem_passageiro(self):
        p = Passenger.objects.create(first_name='Ana', last_name='Lima')
        ListEnrollment.objects.create(passenger_list=self.orfa, passenger=p)
        self.assertNotIn('ZZ Teste do Claude', self._rodar(vazias=True))

    def test_aplicar_manda_para_a_LIXEIRA_e_nao_apaga(self):
        self._rodar(prefixo='ZZ', aplicar=True)
        self.orfa.refresh_from_db()
        self.assertTrue(self.orfa.is_deleted)
        self.assertTrue(PassengerList.objects.filter(pk=self.orfa.pk).exists())
        self.daCasa.refresh_from_db()
        self.assertFalse(self.daCasa.is_deleted, 'a lista da casa não é tocada pelo recorte ZZ')
