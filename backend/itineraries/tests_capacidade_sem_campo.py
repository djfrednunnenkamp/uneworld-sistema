"""A CAPACIDADE NÃO É MAIS UM CAMPO — é a soma dos bloqueios de assento.

Havia dois números para a mesma pergunta: um `capacity` digitado no pop-up do
roteiro e a soma dos bloqueios (`itineraries/capacity.py`). Só o segundo mandava
em alguma coisa — é ele que limita reserva e contrato. O primeiro aparecia na
LÂMINA que a agência lê, e podia prometer 40 lugares enquanto o sistema só
deixava vender 30.

O campo saiu do banco. O que este arquivo trava é o caminho de volta:

  · o campo não pode reaparecer no modelo nem ser aceito de novo pela API —
    voltar a gravá-lo é recriar a segunda fonte, e ela venceria na lâmina;
  · `capacity_seats` é SÓ LEITURA e vem da mesma função que limita a reserva —
    duas contas parecidas seriam a mesma divergência com outro nome;
  · sem bloqueio de assento a resposta é `None`, não zero: num cruzeiro só de
    cabines não existe número de assentos, e "0 pessoas" na lâmina seria uma
    viagem que não vende nada.
"""
from datetime import date

from django.contrib.auth.models import User
from rest_framework.test import APITestCase

from itineraries.models import Itinerary, ItineraryInventoryBlock
from users_api.models import UserPermissions


class CapacidadeNaoEhCampoTest(APITestCase):

    def setUp(self):
        u = User.objects.create_user('op', 'op@x.com', 'pw12345678')
        u.is_superuser = u.is_staff = True
        u.save()
        UserPermissions.objects.get_or_create(user=u)
        self.client.force_authenticate(user=u)
        self.it = Itinerary.objects.create(
            name='ZZ Capacidade', start_date=date(2027, 5, 1), end_date=date(2027, 5, 10))

    def _bloco(self, kind, quantity, **extra):
        return ItineraryInventoryBlock.objects.create(
            itinerary=self.it, kind=kind, quantity=quantity, **extra)

    def test_o_campo_saiu_do_modelo(self):
        nomes = {f.name for f in Itinerary._meta.get_fields()}
        self.assertNotIn('capacity', nomes,
                         'o campo digitado voltou — e com ele a segunda fonte da mesma resposta')

    def test_a_api_nao_aceita_mais_gravar_capacidade(self):
        """Mandar o campo antigo não pode ressuscitá-lo em lugar nenhum."""
        r = self.client.patch(f'/api/itineraries/{self.it.id}/', {'capacity': 40}, format='json')
        self.assertEqual(r.status_code, 200)
        self.assertNotIn('capacity', r.data)
        self.it.refresh_from_db()
        self.assertFalse(hasattr(self.it, 'capacity'))

    def test_a_capacidade_vem_dos_bloqueios_de_assento(self):
        self._bloco('aereo', 30)
        r = self.client.get(f'/api/itineraries/{self.it.id}/')
        self.assertEqual(r.data['capacity_seats'], 30)

    def test_quarto_e_cabine_nao_viram_gente(self):
        """10 duplos são 10 quartos e 20 pessoas — somar as duas grandezas daria
        um número que não responde pergunta nenhuma."""
        self._bloco('terrestre', 10)
        self._bloco('navio', 4)
        r = self.client.get(f'/api/itineraries/{self.it.id}/')
        self.assertIsNone(r.data['capacity_seats'],
                          'sem bloqueio de ASSENTO não há número de assentos')

    def test_sem_bloqueio_nenhum_e_None_e_nao_zero(self):
        r = self.client.get(f'/api/itineraries/{self.it.id}/')
        self.assertIsNone(r.data['capacity_seats'],
                          '"0 pessoas" na lâmina seria uma viagem que não vende nada')

    def test_e_a_MESMA_conta_que_limita_a_reserva(self):
        """Se estas duas divergirem, a lâmina volta a prometer o que o sistema
        não vende — que é exatamente o defeito que tirou o campo do banco."""
        from itineraries.capacity import seats_for_itinerary
        self._bloco('aereo', 12)
        self._bloco('rodoviario', 8)
        r = self.client.get(f'/api/itineraries/{self.it.id}/')
        self.assertEqual(r.data['capacity_seats'], seats_for_itinerary(self.it))
        self.assertEqual(r.data['capacity_seats'], 20)

    def test_a_foto_publicada_congela_o_numero_derivado(self):
        """A lâmina de um roteiro publicado é lida da foto: o número que a
        agência vê tem de ser o do dia da publicação, não o de agora."""
        self._bloco('aereo', 25)
        r = self.client.post(f'/api/itineraries/{self.it.id}/publish/', {}, format='json')
        self.assertIn(r.status_code, (200, 201), getattr(r, 'data', None))
        self.it.refresh_from_db()
        self.assertEqual((self.it.published_data or {}).get('capacity_seats'), 25)

        # muda o bloqueio: o vivo muda, a foto não
        ItineraryInventoryBlock.objects.filter(itinerary=self.it).update(quantity=99)
        self.it.refresh_from_db()
        self.assertEqual((self.it.published_data or {}).get('capacity_seats'), 25)
        vivo = self.client.get(f'/api/itineraries/{self.it.id}/')
        self.assertEqual(vivo.data['capacity_seats'], 99)
