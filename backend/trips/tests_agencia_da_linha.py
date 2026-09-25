"""A COLUNA AGÊNCIA DIZ A AGÊNCIA — não o nome de quem está na linha.

Relato do Fred (24/09/2026): ele criou uma reserva SEM agência, com uma pessoa
cujo nome foi digitado à mão ("bb"); a lista mostrou **bb** na coluna Agência.
Depois vinculou o passageiro de verdade e o "bb" continuou lá.

São duas coisas, e as duas vêm do mesmo lugar: `block_agency` é o rótulo do
LUGAR GUARDADO — o nome da agência que segurou a vaga ou, num nome digitado à
mão (`is_provisional`), a própria pessoa, porque não há outro campo para ela.
Quem lê esse campo como "a agência" precisa saber disso.
"""
from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APIClient

from agencies.models import Agency
from passengers.models import Passenger
from trips.models import ListEnrollment, PassengerList
from trips.serializers import ListEnrollmentSerializer
from users_api.models import UserPermissions


class AgenciaDaLinhaTest(TestCase):
    def setUp(self):
        self.u = User.objects.create_user('op', 'op@x.com', 'pw12345678')
        self.u.is_superuser = self.u.is_staff = True
        self.u.save()
        UserPermissions.objects.get_or_create(user=self.u)
        self.client = APIClient()
        self.client.force_authenticate(self.u)
        self.pl = PassengerList.objects.create(name='China · Março')
        self.ag = Agency.objects.create(name='PROMOTRIP VIAGENS')
        self.fred = Passenger.objects.create(first_name='Frederico', last_name='Nunnenkamp')

    def _serializado(self, e):
        return ListEnrollmentSerializer(e).data

    def test_nome_digitado_a_mao_nao_vira_agencia(self):
        """`is_provisional` quer dizer: o que está em `block_agency` é GENTE."""
        e = ListEnrollment.objects.create(passenger_list=self.pl, is_block=True,
                                          is_provisional=True, block_agency='bb')
        self.assertEqual(self._serializado(e)['agency_name'], '')

    def test_bloqueio_de_agencia_continua_dizendo_a_agencia(self):
        """O lugar guardado por uma agência (sem nome de pessoa) não muda."""
        e = ListEnrollment.objects.create(passenger_list=self.pl, is_block=True,
                                          is_provisional=False, block_agency='PROMOTRIP VIAGENS')
        self.assertEqual(self._serializado(e)['agency_name'], 'PROMOTRIP VIAGENS')

    def test_ao_vincular_o_passageiro_o_rotulo_do_bloqueio_morre(self):
        e = ListEnrollment.objects.create(passenger_list=self.pl, is_block=True,
                                          is_provisional=True, block_agency='bb')
        r = self.client.patch(f'/api/trips/lists/{self.pl.id}/passageiros/{e.id}/',
                              {'passenger': self.fred.id}, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        e.refresh_from_db()
        self.assertEqual(e.block_agency, '')
        self.assertFalse(e.is_block)
        self.assertFalse(e.is_provisional)
        # E a coluna passa a mostrar as agências do CADASTRO dele (nenhuma aqui).
        self.assertEqual(self._serializado(e)['agency_name'], '')

    def test_a_tela_recebe_as_agencias_do_cadastro_do_passageiro(self):
        """É com elas que a tela oferece o vínculo — e confere se a agência
        escrita na linha é mesmo dele."""
        self.fred.agencies.add(self.ag)
        e = ListEnrollment.objects.create(passenger_list=self.pl, passenger=self.fred)
        self.assertEqual(self._serializado(e)['passenger_agency_ids'], [self.ag.id])
        # Sem passageiro não há cadastro de onde tirar nada.
        vazia = ListEnrollment.objects.create(passenger_list=self.pl, is_block=True)
        self.assertEqual(self._serializado(vazia)['passenger_agency_ids'], [])
