"""O NOME da taxa do custo (IOF, ISS, taxa de serviço…).

O valor sozinho não diz nada a quem lê depois: "4%" de quê? O nome anda junto do
valor na memória de cálculo do preço e na conta a pagar do financeiro.
"""
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase

from financeiro.services import payables_rows
from .models import Itinerary, ItineraryCostItem, ItineraryPricingConfig
from . import pricing


class MemoriaDeCalculoTests(TestCase):
    def _item(self, **k):
        it = Itinerary.objects.create(name='Portugal', base_currency='EUR')
        ItineraryPricingConfig.objects.create(itinerary=it, base_pax=15)
        return ItineraryCostItem.objects.create(
            itinerary=it, description='Parte terrestre', cost_type='group',
            unit_value=Decimal('1000'), **k)

    def _memoria(self, item):
        return pricing._item_calc(item, 'EUR', {})['memory']

    def test_a_taxa_diz_o_nome_na_memoria(self):
        item = self._item(tax_kind='percent', tax_value=Decimal('4'), tax_name='IOF')
        linha = next(l for l in self._memoria(item) if l.startswith('Taxa'))
        self.assertIn('IOF', linha)
        self.assertIn('4', linha)

    def test_sem_nome_continua_como_era(self):
        item = self._item(tax_kind='percent', tax_value=Decimal('4'))
        linha = next(l for l in self._memoria(item) if l.startswith('Taxa'))
        self.assertTrue(linha.startswith('Taxa ('), linha)

    def test_taxa_fixa_tambem_leva_o_nome(self):
        item = self._item(tax_kind='fixed', tax_value=Decimal('30'), tax_name='Taxa de emissão')
        linha = next(l for l in self._memoria(item) if l.startswith('Taxa'))
        self.assertIn('Taxa de emissão fixa', linha)


class ContasAPagarTests(TestCase):
    def setUp(self):
        self.u = User.objects.create_user('fin', password='pw12345678')
        self.u.is_superuser = self.u.is_staff = True
        self.u.save()
        self.it = Itinerary.objects.create(name='Portugal', base_currency='EUR')

    def _linha(self, **k):
        ItineraryCostItem.objects.create(
            itinerary=self.it, description='Parte terrestre', cost_type='group',
            unit_value=Decimal('1000'), is_active=True,
            payment_schedule=[{'due_date': '2027-04-01', 'percent': 100, 'note': ''}], **k)
        return payables_rows(self.u, {})[0]

    def test_o_financeiro_ve_o_nome_e_quanto(self):
        self.assertEqual(self._linha(tax_kind='percent', tax_value=Decimal('4'), tax_name='IOF')['tax_label'], 'IOF · 4%')

    def test_sem_taxa_nao_inventa_rotulo(self):
        self.assertEqual(self._linha(tax_kind='percent', tax_value=Decimal('0'), tax_name='IOF')['tax_label'], '')

    def test_sem_nome_mostra_so_quanto(self):
        self.assertEqual(self._linha(tax_kind='percent', tax_value=Decimal('4'))['tax_label'], '4%')
