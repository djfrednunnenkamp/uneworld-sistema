"""A CONFERÊNCIA COMPARA O CONTRATO COM A REFERÊNCIA QUE ELE GUARDOU.

O aviso "valor por pessoa difere do roteiro" existe para pegar quem mexeu no
preço à mão. Só que ele comparava com a tabela `ItineraryAccommodationLine` do
roteiro — e o contrato NÃO puxa dali: ele calcula da precificação viva, com a
matemática dos "Preços finais" (margem, taxa final, price_overrides). Aquela
tabela é outra projeção, materializada só quando alguém abre a sub-aba
"Acomodações (contrato)", quase sempre velha. O resultado era o aviso aparecendo
em contrato que ninguém tocou.

Agora a linha do contrato guarda o número que o roteiro ofereceu, e a comparação
é entre duas coisas do próprio contrato: o que veio e o que está.
"""
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APIClient

from agencies.models import Agency
from contracts.models import Contract
from contracts.review import build_review_data
from config_api.models import ConfigAccommodation
from itineraries.models import Itinerary, ItineraryAccommodationLine
from passengers.models import Passenger
from users_api.models import UserPermissions


class ReferenciaDoValorTest(TestCase):
    def setUp(self):
        u = User.objects.create_user('rev', 'rev@x.com', 'pw12345678')
        u.is_superuser = True; u.is_staff = True; u.save()
        UserPermissions.objects.get_or_create(user=u)
        self.client = APIClient()
        self.client.force_authenticate(u)
        self.ag = Agency.objects.create(name='Agência R')
        self.p1 = Passenger.objects.create(full_name='Fred')
        self.it = Itinerary.objects.create(name='Roteiro', base_currency='USD')
        self.acc = ConfigAccommodation.objects.create(name='Single', capacity=1)
        # A projeção do roteiro está VELHA (7.473,37); a precificação viva, que é
        # de onde o contrato puxa, dá 7.611,36.
        ItineraryAccommodationLine.objects.create(
            itinerary=self.it, accommodation_type=self.acc, capacity=1,
            value_per_person=Decimal('7473.37'), taxes=Decimal('100.00'))

    def _contrato(self, **linha):
        r = self.client.post('/api/contracts/', {
            'agency': self.ag.id, 'contratante': self.p1.id, 'package_name': 'P',
            'itinerary': self.it.id, 'base_currency': 'USD', 'exchange_rate': '5.27',
            'accommodation_lines': [{'accommodation_type': self.acc.id, 'capacity': 1, 'quantity': 1,
                                     'taxes_usd': '100.00', **linha}],
        }, format='json')
        self.assertEqual(r.status_code, 201, r.data)
        return Contract.objects.get(pk=r.data['id'])

    def test_valor_puxado_do_roteiro_nao_acusa_divergencia(self):
        c = self._contrato(value_per_person_usd='7611.36',
                           itinerary_value_per_person_usd='7611.36', itinerary_taxes_usd='100.00')
        rev = build_review_data(c)
        self.assertFalse(rev['accommodation_lines'][0]['changed_from_itinerary'])
        self.assertNotIn('accom_changed', [f['code'] for f in rev['flags']])

    def test_valor_mexido_a_mao_continua_acusando(self):
        c = self._contrato(value_per_person_usd='9000.00',
                           itinerary_value_per_person_usd='7611.36', itinerary_taxes_usd='100.00')
        rev = build_review_data(c)
        item = rev['accommodation_lines'][0]
        self.assertTrue(item['changed_from_itinerary'])
        self.assertEqual(Decimal(item['itinerary_value_per_person']), Decimal('7611.36'))
        self.assertIn('accom_changed', [f['code'] for f in rev['flags']])

    def test_linha_sem_referencia_cai_na_projecao_do_roteiro(self):
        # Contrato antigo (ou linha escrita à mão): o comportamento de antes.
        c = self._contrato(value_per_person_usd='7473.37')
        rev = build_review_data(c)
        self.assertFalse(rev['accommodation_lines'][0]['changed_from_itinerary'])
        c2 = self._contrato(value_per_person_usd='8000.00')
        self.assertTrue(build_review_data(c2)['accommodation_lines'][0]['changed_from_itinerary'])
