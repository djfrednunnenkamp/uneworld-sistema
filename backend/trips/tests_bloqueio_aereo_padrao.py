"""Numa lista AÉREA, o passageiro entra com bloqueio aéreo.

É o caso normal: o grupo viaja no bloco que a operadora comprou. O padrão do
campo era "Sem bloqueio", e isso obrigava a abrir o pop-up de passagem de cada
pessoa, uma por uma, para dizer o que já se sabia da lista inteira — a exceção
(quem comprou por fora) é que merece o clique.

O que este arquivo trava:

  · vale nas SEIS portas por onde alguém entra numa lista (tela, CSV, bloqueio,
    contrato e as duas da reserva) — é por isso que a regra mora no `save` do
    modelo, e não em cada chamada;
  · só na CRIAÇÃO: depois, quem manda é o pop-up, inclusive para voltar a "Sem
    bloqueio" — senão o campo se recusaria a ser desmarcado;
  · e só na lista aérea: numa lista rodoviária não há passagem aérea que
    bloquear, e gravar "bloqueio" ali seria dado errado à espera de confundir
    alguém.
"""
from datetime import timedelta

from django.contrib.auth.models import User
from django.utils import timezone
from rest_framework.test import APIClient, APITestCase

from agencies.models import Agency
from passengers.models import Passenger
from trips.models import ListEnrollment, PassengerList
from users_api.models import UserPermissions


class BloqueioAereoPadraoTest(APITestCase):
    def setUp(self):
        u = User.objects.create_user('op', 'op@x.com', 'pw12345678')
        u.is_superuser = u.is_staff = True
        u.save()
        UserPermissions.objects.get_or_create(user=u)
        self.client = APIClient()
        self.client.force_authenticate(u)
        self.ag = Agency.objects.create(name='Agência A')
        hoje = timezone.localdate()
        self.aerea = PassengerList.objects.create(name='Grupo China', list_type='aereo',
                                                  start_date=hoje, end_date=hoje + timedelta(days=10))
        self.rodoviaria = PassengerList.objects.create(name='Serra Gaúcha', list_type='terrestre',
                                                       start_date=hoje, end_date=hoje + timedelta(days=3))

    def _pax(self, nome='Ana'):
        p = Passenger.objects.create(first_name=nome, last_name='Souza')
        p.agencies.add(self.ag)
        return p

    # ── A regra ─────────────────────────────────────────────────────────────
    def test_na_lista_aerea_o_passageiro_nasce_com_bloqueio(self):
        e = ListEnrollment.objects.create(passenger_list=self.aerea, passenger=self._pax())
        self.assertEqual(e.ticket_status, 'via_bloqueio')

    def test_na_lista_rodoviaria_nao_ha_passagem_para_bloquear(self):
        e = ListEnrollment.objects.create(passenger_list=self.rodoviaria, passenger=self._pax('Beto'))
        self.assertEqual(e.ticket_status, 'nao_emitida')

    def test_a_conexao_continua_sem_bloqueio(self):
        """O bloqueio é do trecho comprado em bloco; a conexão é bilhete à parte."""
        e = ListEnrollment.objects.create(passenger_list=self.aerea, passenger=self._pax('Cida'))
        self.assertEqual(e.connection_ticket_status, 'nao_emitida')

    def test_quem_pede_outra_coisa_na_criacao_e_respeitado(self):
        e = ListEnrollment.objects.create(passenger_list=self.aerea, passenger=self._pax('Dora'),
                                          ticket_status='fora_bloqueio')
        self.assertEqual(e.ticket_status, 'fora_bloqueio')

    def test_depois_de_criado_da_para_voltar_para_sem_bloqueio(self):
        """A regra é do nascimento. Se ela valesse sempre, o pop-up não
        conseguiria desmarcar — o campo voltaria sozinho no save seguinte."""
        e = ListEnrollment.objects.create(passenger_list=self.aerea, passenger=self._pax('Elis'))
        e.ticket_status = 'nao_emitida'
        e.save()
        e.refresh_from_db()
        self.assertEqual(e.ticket_status, 'nao_emitida')

    def test_o_bloqueio_sem_passageiro_tambem_nasce_com_ele(self):
        """A linha de bloqueio (sem passageiro) é lugar guardado no voo — com
        mais razão ainda nasce dentro do bloco."""
        e = ListEnrollment.objects.create(passenger_list=self.aerea, passenger=None,
                                          is_block=True, block_agency='Agência X')
        self.assertEqual(e.ticket_status, 'via_bloqueio')

    # ── As portas de entrada ────────────────────────────────────────────────
    def test_entrando_pela_tela_da_lista(self):
        p = self._pax('Fábio')
        r = self.client.post(f'/api/trips/lists/{self.aerea.id}/passageiros/',
                             {'passenger': p.id}, format='json')
        self.assertIn(r.status_code, (200, 201), r.data)
        self.assertEqual(ListEnrollment.objects.get(passenger=p).ticket_status, 'via_bloqueio')

    def test_entrando_pelo_pop_up_de_bloqueio(self):
        r = self.client.post(f'/api/trips/lists/{self.aerea.id}/passageiros/',
                             {'is_block': True, 'block_quantity': 2, 'block_agency': 'Agência Y'}, format='json')
        self.assertIn(r.status_code, (200, 201), r.data)
        blocos = ListEnrollment.objects.filter(passenger_list=self.aerea, is_block=True)
        self.assertEqual(blocos.count(), 2)
        self.assertTrue(all(b.ticket_status == 'via_bloqueio' for b in blocos))
