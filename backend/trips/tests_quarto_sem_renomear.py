"""O QUARTO NÃO SE RENOMEIA MAIS POR AQUI.

O pop-up "Gerenciar acomodações" saiu da lista de passageiros (23/09/2026, a
pedido do Fred) e com ele o único chamador do rename. Trocar o nome de um
quarto hoje se faz na própria faixa dele, por outro caminho: os ocupantes são
MOVIDOS para o quarto novo (a `accommodation` de cada inscrição), que é o que a
tela mostra acontecendo. Havia dois caminhos para o mesmo efeito, e o daqui
ficou sem tela.

O que ESTES testes garantem é que a retirada não levou junto o que passava pela
mesma porta: confirmar o aviso de "mesmo sexo" continua sendo um PATCH, criar
quarto continua sendo um POST (é assim que a RESERVA cria o dela) e excluir
continua sendo um DELETE. E que um PATCH com `name` não some em silêncio — ele
recusa dizendo o que fazer, em vez de responder 200 sem ter feito nada.
"""
from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APIClient

from trips.models import ListEnrollment, PassengerList, Room
from passengers.models import Passenger
from users_api.models import UserPermissions


class QuartoSemRenomearTest(TestCase):
    def setUp(self):
        self.u = User.objects.create_user('op', 'op@x.com', 'pw12345678')
        self.u.is_superuser = self.u.is_staff = True
        self.u.save()
        UserPermissions.objects.get_or_create(user=self.u)
        self.client = APIClient()
        self.client.force_authenticate(self.u)
        self.pl = PassengerList.objects.create(name='Cancún · Outubro')
        self.quarto = Room.objects.create(passenger_list=self.pl, name='Duplo 1')
        self.ana = Passenger.objects.create(first_name='Ana', last_name='Lima')
        self.inscricao = ListEnrollment.objects.create(
            passenger_list=self.pl, passenger=self.ana, accommodation='Duplo 1')

    def _url(self, rid=None):
        base = f'/api/trips/lists/{self.pl.id}/rooms/'
        return base if rid is None else f'{base}{rid}/'

    # ── O que saiu ──────────────────────────────────────────────────────────
    def test_patch_com_nome_e_recusado_e_diz_o_que_fazer(self):
        r = self.client.patch(self._url(self.quarto.id), {'name': 'Duplo 2'}, format='json')
        self.assertEqual(r.status_code, 400)
        self.assertIn('mesmo sexo', r.data['error'])
        self.quarto.refresh_from_db()
        self.assertEqual(self.quarto.name, 'Duplo 1', 'o nome não pode mudar por aqui')
        self.inscricao.refresh_from_db()
        self.assertEqual(self.inscricao.accommodation, 'Duplo 1')

    def test_patch_vazio_tambem_e_recusado(self):
        """Antes, PATCH sem nada caía no rename e respondia 'nome é obrigatório'
        — uma mensagem sobre um campo que não existe mais."""
        r = self.client.patch(self._url(self.quarto.id), {}, format='json')
        self.assertEqual(r.status_code, 400)

    # ── O que continua ──────────────────────────────────────────────────────
    def test_confirmar_mesmo_sexo_continua_funcionando(self):
        r = self.client.patch(self._url(self.quarto.id), {'same_sex_ack': True}, format='json')
        self.assertEqual(r.status_code, 200, r.data)
        self.quarto.refresh_from_db()
        self.assertTrue(self.quarto.same_sex_ack)
        # E desfazer também.
        self.client.patch(self._url(self.quarto.id), {'same_sex_ack': False}, format='json')
        self.quarto.refresh_from_db()
        self.assertFalse(self.quarto.same_sex_ack)

    def test_criar_quarto_continua_funcionando(self):
        """É por aqui que a RESERVA cria o quarto dela (reservations/enrollment)."""
        r = self.client.post(self._url(), {'name': 'Single 9'}, format='json')
        self.assertEqual(r.status_code, 201, r.data)
        self.assertTrue(Room.objects.filter(passenger_list=self.pl, name='Single 9').exists())

    def test_excluir_quarto_continua_funcionando(self):
        """É o lixo da faixa do quarto — o caminho que sobrou para tirar um."""
        vazio = Room.objects.create(passenger_list=self.pl, name='Triplo 3')
        r = self.client.delete(self._url(vazio.id))
        self.assertEqual(r.status_code, 204)
        self.assertFalse(Room.objects.filter(pk=vazio.pk).exists())

    def test_trocar_alguem_de_quarto_continua_sendo_pela_INSCRICAO(self):
        """O caminho que substituiu o rename: a pessoa muda de acomodação, e o
        quarto novo passa a existir na listagem (o GET faz o backfill)."""
        r = self.client.patch(f'/api/trips/lists/{self.pl.id}/passageiros/{self.inscricao.id}/',
                              {'accommodation': 'Duplo 2'}, format='json')
        self.assertEqual(r.status_code, 200, r.data)
        self.inscricao.refresh_from_db()
        self.assertEqual(self.inscricao.accommodation, 'Duplo 2')
        nomes = [q['name'] for q in self.client.get(self._url()).data]
        self.assertIn('Duplo 2', nomes)
