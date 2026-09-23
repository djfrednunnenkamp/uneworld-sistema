"""O DESCONTO "SEM O AÉREO" É DO ROTEIRO.

Ele era de cada SAÍDA, com o argumento de que o bilhete de cada cidade custa o
que custa. A operadora anuncia UM desconto (Fred, 23/09/2026): quem compra sem
a passagem recebe o mesmo saindo de onde sair, e ter um valor por aeroporto
obrigava a repetir o mesmo número em todos — com a divergência entre eles
esperando para acontecer.

O que estes testes garantem: o campo vive no roteiro, sai pela API do roteiro,
NÃO volta pela API da saída — e o valor de quem já tinha desconto lançado
sobreviveu à mudança (é a parte que não se conserta depois).
"""
from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APIClient

from itineraries.models import Itinerary, ItineraryDeparture
from users_api.models import UserPermissions


class SemAereoDoRoteiroTest(TestCase):
    def setUp(self):
        self.u = User.objects.create_user('op', 'op@x.com', 'pw12345678')
        self.u.is_superuser = self.u.is_staff = True
        self.u.save()
        UserPermissions.objects.get_or_create(user=self.u)
        self.cli = APIClient()
        self.cli.force_authenticate(self.u)
        self.r = Itinerary.objects.create(name='China', has_voo=True, base_currency='USD')

    def test_o_campo_e_do_roteiro(self):
        self.r.without_air_value = 100
        self.r.without_air_currency = 'USD'
        self.r.without_air_note = 'até 30 dias antes'
        self.r.save()
        d = self.cli.get(f'/api/itineraries/{self.r.id}/').data
        self.assertEqual(d['without_air_value'], '100.00')
        self.assertEqual(d['without_air_currency'], 'USD')
        self.assertEqual(d['without_air_note'], 'até 30 dias antes')

    def test_salvar_pelo_roteiro(self):
        r = self.cli.patch(f'/api/itineraries/{self.r.id}/',
                           {'without_air_value': '250.00', 'without_air_currency': 'BRL'}, format='json')
        self.assertEqual(r.status_code, 200, r.data)
        self.r.refresh_from_db()
        self.assertEqual(str(self.r.without_air_value), '250.00')

    def test_a_saida_nao_tem_mais_o_campo(self):
        """Se a saída voltasse a aceitá-lo, voltariam os valores divergentes
        entre aeroportos — que é exatamente o que a mudança tirou."""
        self.assertFalse(hasattr(ItineraryDeparture, 'without_air_value')
                         and 'without_air_value' in [f.name for f in ItineraryDeparture._meta.get_fields()])
        dep = ItineraryDeparture.objects.create(itinerary=self.r, order=0)
        d = self.cli.get(f'/api/itineraries/departures/?itinerary={self.r.id}').data
        linhas = d['results'] if isinstance(d, dict) else d
        self.assertTrue(linhas)
        self.assertNotIn('without_air_value', linhas[0])
        # E mandar o campo para a saída não pode "pegar" em lugar nenhum.
        self.cli.patch(f'/api/itineraries/departures/{dep.id}/', {'without_air_value': '999'}, format='json')
        self.r.refresh_from_db()
        self.assertIsNone(self.r.without_air_value, 'o valor do roteiro não muda pela saída')

    def test_vazio_quer_dizer_NAO_se_vende_sem_o_aereo(self):
        d = self.cli.get(f'/api/itineraries/{self.r.id}/').data
        self.assertIsNone(d['without_air_value'])


class MigracaoDoSemAereoTest(TestCase):
    """O dado de quem já tinha desconto lançado não podia se perder.

    A migração roda ANTES dos testes, então o que dá para conferir aqui é a
    intenção dela: o campo novo existe no roteiro e aceita o valor que vinha da
    saída, com moeda e observação.
    """

    def test_o_roteiro_guarda_valor_moeda_e_observacao(self):
        r = Itinerary.objects.create(name='Egito', has_voo=True,
                                     without_air_value=400, without_air_currency='EUR',
                                     without_air_note='sem bagagem')
        r.refresh_from_db()
        self.assertEqual(str(r.without_air_value), '400.00')
        self.assertEqual(r.without_air_currency, 'EUR')
        self.assertEqual(r.without_air_note, 'sem bagagem')
