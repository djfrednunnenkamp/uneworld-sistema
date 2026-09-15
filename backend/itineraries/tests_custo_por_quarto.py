"""POR QUARTO: o hotel cota o quarto inteiro e cada pessoa paga a parte dela.

O custo de Terrestre · Duplo com a regra "Por quarto" divide o valor pela
ocupação (2); o de Triplo, por 3. O "Por pessoa" continua sem dividir — os
custos que já existem com ele não mudam de preço.
"""
from decimal import Decimal

from django.test import TestCase

from .models import Itinerary, ItineraryPricingConfig, ItineraryCostItem
from . import pricing


class CustoPorQuartoTest(TestCase):
    def setUp(self):
        self.it = Itinerary.objects.create(name='ZZ Por quarto', base_currency='BRL')
        ItineraryPricingConfig.objects.create(itinerary=self.it, base_pax=10, free_pax=0,
                                              margin_mode='percent', margin_percent=Decimal('100'))

    def _custo(self, **k):
        base = dict(itinerary=self.it, category='Hospedagem', cost_type='group', basis='per_person')
        base.update(k)
        return ItineraryCostItem.objects.create(**base)

    def _pp(self, custo):
        res = pricing.compute(self.it)
        return next(i for i in res['items'] if i['id'] == custo.id)

    def test_duplo_divide_por_dois_e_mostra_a_conta(self):
        c = self._custo(description='Hotel duplo', unit_value=1000, rateio_rule='room', accommodation_capacity=2)
        linha = self._pp(c)
        self.assertEqual(str(linha['per_person']), '500.00')
        self.assertTrue(any('÷ 2 pessoas' in m for m in linha['memory']), linha['memory'])

    def test_triplo_divide_por_tres(self):
        c = self._custo(description='Hotel triplo', unit_value=1200, rateio_rule='room', accommodation_capacity=3)
        self.assertEqual(str(self._pp(c)['per_person']), '400.00')

    def test_por_pessoa_continua_sem_dividir(self):
        c = self._custo(description='Hotel duplo pp', unit_value=1000, rateio_rule='none', accommodation_capacity=2)
        self.assertEqual(str(self._pp(c)['per_person']), '1000.00')

    def test_a_api_aceita_a_regra(self):
        from django.contrib.auth import get_user_model
        from rest_framework.test import APIClient
        u = get_user_model().objects.create_superuser('zz_quarto', 'zz_quarto@teste.local', 'x')
        cli = APIClient(); cli.force_authenticate(u)
        r = cli.post('/api/itineraries/cost-items/', {
            'itinerary': self.it.id, 'description': 'Quarto', 'category': 'Hospedagem', 'cost_type': 'group',
            'unit_value': '900', 'rateio_rule': 'room', 'accommodation_capacity': 3,
        }, format='json')
        self.assertIn(r.status_code, (200, 201), r.data)
        self.assertEqual(ItineraryCostItem.objects.get(pk=r.data['id']).rateio_rule, 'room')
