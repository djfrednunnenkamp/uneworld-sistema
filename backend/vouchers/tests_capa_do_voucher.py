"""A CAPA DO VOUCHER — o que o servidor precisa mandar para ela.

Fred (25/09/2026), sobre o modelo que ele desenhou: *"o iconezinho do trem sai
fora; só vão aparecer os ícones que o roteiro tem… as informações do guia, se
tiver guia, daí já puxa o telefone do cadastro dele"*.

O desenho é do navegador; aqui só se garante que os DADOS chegam: os
transportes que o roteiro realmente tem, o guia com telefone e o TIPO do
apartamento (e não a etiqueta do quarto).
"""
from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APIClient

from config_api.models import ConfigAccommodation
from itineraries.models import Itinerary, ItineraryBoat
from passengers.models import Passenger
from trips.models import ListEnrollment, PassengerList
from users_api.models import UserPermissions


class CapaDoVoucherTest(TestCase):
    def setUp(self):
        self.u = User.objects.create_user('op', 'op@x.com', 'pw12345678')
        p, _ = UserPermissions.objects.get_or_create(user=self.u)
        p.voucher_view = True
        p.voucher_past = True
        p.save()
        self.client = APIClient()
        self.client.force_authenticate(self.u)

        self.itin = Itinerary.objects.create(name='Minas ao Espírito Santo de trem')
        self.pl = PassengerList.objects.create(name='MINAS 2026', start_date='2026-11-17', end_date='2026-11-24')
        self.pl.roteiros.add(self.itin)

    def _voucher(self):
        r = self.client.get(f'/api/vouchers/{self.pl.id}/')
        self.assertEqual(r.status_code, 200, r.content)
        return r.json()

    def test_so_os_transportes_que_o_roteiro_tem(self):
        """Sem trem cadastrado, o ícone do trem não aparece."""
        self.assertEqual(self._voucher()['transportes'], [])
        ItineraryBoat.objects.create(itinerary=self.itin, kind='trem', name='Vale')
        self.assertEqual(self._voucher()['transportes'], ['trem'])
        ItineraryBoat.objects.create(itinerary=self.itin, kind='navio', name='MSC')
        self.assertEqual(self._voucher()['transportes'], ['navio', 'trem'])

    def test_o_guia_vem_com_o_telefone_do_cadastro_dele(self):
        guia = Passenger.objects.create(first_name='Leonardo', last_name='Costa',
                                        is_guide=True, mobile='+55 51 99771 8992')
        ListEnrollment.objects.create(passenger_list=self.pl, passenger=guia)
        # O nome sai MAIÚSCULO do cadastro (`full_name`), como no papel.
        self.assertEqual(self._voucher()['guides'],
                         [{'name': 'LEONARDO COSTA', 'phone': '+55 51 99771 8992'}])

    def test_guia_SO_DESTA_VIAGEM_tambem_conta(self):
        """A função "Guia" da Equipe Técnica vale para quem guia uma viagem sem
        ser guia de profissão — era o caso que deixava o voucher sem a linha."""
        from trips.models import CrewRole
        guia = CrewRole.objects.create(name='Guia')
        p = Passenger.objects.create(first_name='Fabian', last_name='Saraiva', mobile='51 98888-0000')
        e = ListEnrollment.objects.create(passenger_list=self.pl, passenger=p)
        e.crew_roles.add(guia)
        self.assertEqual(self._voucher()['guides'],
                         [{'name': 'FABIAN SARAIVA', 'phone': '51 98888-0000'}])

    def test_guia_cancelado_nao_entra(self):
        from trips.models import CrewRole
        guia = CrewRole.objects.create(name='Guia')
        p = Passenger.objects.create(first_name='Ex', last_name='Guia')
        e = ListEnrollment.objects.create(passenger_list=self.pl, passenger=p,
                                          enrollment_status='cancelado')
        e.crew_roles.add(guia)
        self.assertEqual(self._voucher()['guides'], [])

    def test_sem_guia_a_lista_vem_vazia(self):
        """A capa não desenha a linha — rótulo com valor em branco parece falta
        de preenchimento."""
        self.assertEqual(self._voucher()['guides'], [])

    def test_o_voucher_leva_o_TIPO_do_apartamento(self):
        """"Duplo Casal 2" é a etiqueta do quarto, assunto interno da lista; o
        passageiro lê "Duplo Matrimonial"."""
        ConfigAccommodation.objects.create(name='Duplo Matrimonial', capacity=2, is_couple=True)
        ana = Passenger.objects.create(first_name='Ana', last_name='Lima')
        ListEnrollment.objects.create(passenger_list=self.pl, passenger=ana,
                                      accommodation='Duplo Matrimonial 2')
        entry = self._voucher()['entries'][0]
        self.assertEqual(entry['accommodation'], 'Duplo Matrimonial 2')
        self.assertEqual(entry['accommodation_type'], 'Duplo Matrimonial')
