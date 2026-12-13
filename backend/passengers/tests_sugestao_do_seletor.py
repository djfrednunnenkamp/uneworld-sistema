"""A SUGESTÃO DO SELETOR: quem mais viajou primeiro, e sem quem já está na lista.

Relato do Fred (01/10/2026), com o pop-up aberto e a sugestão VAZIA: *"todos os
nomes que aparecem de sugestão já estão na lista de passageiros"*. E o pedido
junto: *"a lista de sugestões vai da pessoa que mais viajou com a gente para a
que menos viajou"*.

Eram duas coisas no mesmo lugar:
  · a ORDEM era alfabética, então a sugestão abria com quem nunca viajou;
  · o recorte de "quem já está na lista" era só no navegador, então o servidor
    mandava 25 nomes que a tela escondia inteiros — e sobrava uma lista vazia.

Os dois passaram a ser do servidor: `?ordem=viagens` e `?excluir=`.
"""
from datetime import timedelta

from django.contrib.auth.models import User
from django.utils import timezone
from rest_framework.test import APITestCase

from passengers.models import Passenger
from trips.models import ListEnrollment, PassengerList
from users_api.models import UserPermissions


class SugestaoDoSeletorTest(APITestCase):
    def setUp(self):
        u = User.objects.create_user('op', 'op@x.com', 'pw12345678', is_staff=True, is_superuser=True)
        UserPermissions.objects.get_or_create(user=u)
        self.client.force_authenticate(u)
        hoje = timezone.localdate()
        self.veterana = Passenger.objects.create(first_name='VERA', last_name='VETERANA')
        self.meio = Passenger.objects.create(first_name='MARIA', last_name='MEIO')
        self.novata = Passenger.objects.create(first_name='ANA', last_name='NOVATA')
        # 3 viagens, 1 viagem, nenhuma.
        for i, (p, quantas) in enumerate([(self.veterana, 3), (self.meio, 1), (self.novata, 0)]):
            for n in range(quantas):
                pl = PassengerList.objects.create(name=f'Grupo {i}{n}', list_type='aereo',
                                                  start_date=hoje, end_date=hoje + timedelta(days=3))
                ListEnrollment.objects.create(passenger_list=pl, passenger=p)

    def _nomes(self, **params):
        r = self.client.get('/api/passengers/', {'page_size': 50, **params})
        self.assertEqual(r.status_code, 200, r.content[:300])
        linhas = r.data['results'] if 'results' in r.data else r.data
        return [x['full_name'] for x in linhas]

    def test_quem_mais_viajou_vem_primeiro(self):
        self.assertEqual(self._nomes(ordem='viagens')[:3],
                         ['VERA VETERANA', 'MARIA MEIO', 'ANA NOVATA'])

    def test_sem_pedir_a_ordem_a_listagem_continua_como_era(self):
        """Quem não pede `?ordem=viagens` recebe a ordem de sempre (alfabética,
        o `ordering` do modelo) — nenhuma outra tela muda de comportamento."""
        self.assertEqual(self._nomes()[:3], ['ANA NOVATA', 'MARIA MEIO', 'VERA VETERANA'])

    def test_viagem_cancelada_nao_conta(self):
        """Inscrição cancelada é a viagem que não aconteceu."""
        for e in ListEnrollment.objects.filter(passenger=self.veterana):
            e.enrollment_status = 'cancelado'
            e.save(update_fields=['enrollment_status'])
        self.assertEqual(self._nomes(ordem='viagens')[0], 'MARIA MEIO')

    def test_excluir_tira_quem_nao_pode_ser_oferecido(self):
        nomes = self._nomes(ordem='viagens', excluir=f'{self.veterana.id},{self.meio.id}')
        self.assertNotIn('VERA VETERANA', nomes)
        self.assertNotIn('MARIA MEIO', nomes)
        self.assertIn('ANA NOVATA', nomes)

    def test_excluir_so_aceita_numero(self):
        """Lixo no parâmetro não pode derrubar a listagem nem virar consulta."""
        self.assertEqual(len(self._nomes(excluir='abc,,;drop')), 3)

    def test_o_excluir_nao_vaza_para_a_ficha(self):
        """`get_queryset` recortado vale para a LISTAGEM; abrir a ficha de quem
        foi excluído continua funcionando (a lição do 404 que o recorte causava)."""
        r = self.client.get(f'/api/passengers/{self.veterana.id}/', {'excluir': str(self.veterana.id)})
        self.assertEqual(r.status_code, 200)
