"""Gratuidades: 15 pagantes + 1 gratuito = 16 viajantes, financiados pelos 15.

A regra e os números são os MESMOS do front (`Uni_Front/src/utils/gratuidades.test.js`);
os dois lados precisam bater, senão a tela mostra um preço e o contrato leva outro.
"""
from decimal import Decimal

from django.test import TestCase

from . import pricing
from .models import Itinerary, ItineraryCostItem, ItineraryCurrencyRate, ItineraryPricingConfig


def roteiro(**cfg_kwargs):
    it = Itinerary.objects.create(name='Gratuidade', base_currency='EUR')
    cfg = dict(base_pax=15, free_pax=1, free_mode='absorbed', margin_mode='percent',
               margin_percent=Decimal('100'))          # fator 1,00 = venda == net
    cfg.update(cfg_kwargs)
    ItineraryPricingConfig.objects.create(itinerary=it, **cfg)
    return it


def custo(it, **kwargs):
    dados = dict(description='Custo', category='Outros', cost_type='per_person', unit_value=Decimal('100'))
    dados.update(kwargs)
    return ItineraryCostItem.objects.create(itinerary=it, **dados)


class SplitDePassageirosTest(TestCase):
    def test_quinze_pagantes_um_gratuito_dezesseis_viajantes(self):
        cfg = roteiro().pricing
        self.assertEqual(pricing.split_pax(cfg, 15), (15, 1, 16))

    def test_sem_gratuito_o_split_e_neutro(self):
        cfg = roteiro(free_pax=0).pricing
        self.assertEqual(pricing.split_pax(cfg, 15), (15, 0, 15))
        self.assertEqual(pricing.fator_gratuidade(15, 15), Decimal('1'))

    def test_cortesia_do_fornecedor_zera_a_gratuidade(self):
        cfg = roteiro(free_pax=1, free_mode='excluded').pricing
        self.assertEqual(pricing.split_pax(cfg, 15), (15, 0, 15))

    def test_varios_gratuitos(self):
        cfg = roteiro(free_pax=3).pricing
        self.assertEqual(pricing.split_pax(cfg, 15), (15, 3, 18))


class CustoPorViajanteTest(TestCase):
    def test_custo_por_viajante_e_dividido_entre_os_pagantes(self):
        it = roteiro()
        custo(it, unit_value=Decimal('100'))
        res = pricing.compute(it)
        # 100 × 16 ÷ 15 = 106,666… → 106,67
        self.assertEqual(str(res['summary']['common_per_person']), '106.67')
        self.assertEqual(res['traveling_pax'], 16)
        self.assertEqual(res['paying_pax'], 15)

    def test_custo_do_grupo_divide_so_pelos_pagantes(self):
        it = roteiro()
        custo(it, description='Ônibus', cost_type='group', unit_value=Decimal('1500'))
        res = pricing.compute(it)
        self.assertEqual(str(res['summary']['common_per_person']), '100.00')   # 1500 ÷ 15

    def test_grupo_sem_divisao_e_valor_por_pessoa(self):
        it = roteiro()
        custo(it, cost_type='group', rateio_rule='none', unit_value=Decimal('100'))
        res = pricing.compute(it)
        self.assertEqual(str(res['summary']['common_per_person']), '106.67')

    def test_total_do_bloqueio_divide_entre_os_pagantes(self):
        it = roteiro()
        custo(it, basis='block_total', unit_value=Decimal('1500'))
        res = pricing.compute(it)
        self.assertEqual(str(res['summary']['common_per_person']), '100.00')

    def test_moeda_diferente_converte_antes_de_repartir(self):
        it = Itinerary.objects.create(name='Câmbio', base_currency='BRL')
        ItineraryPricingConfig.objects.create(itinerary=it, base_pax=15, free_pax=1,
                                              margin_mode='percent', margin_percent=Decimal('100'))
        ItineraryCurrencyRate.objects.create(itinerary=it, currency='USD', rate=Decimal('5'))
        custo(it, currency='USD', unit_value=Decimal('100'))       # 500 na base
        res = pricing.compute(it)
        self.assertEqual(str(res['summary']['common_per_person']), '533.33')   # 500 × 16/15

    def test_gratuidade_entra_no_net_antes_do_markup(self):
        it = roteiro(margin_percent=Decimal('80'))
        custo(it, unit_value=Decimal('100'))
        res = pricing.compute(it)
        # net 106,666… ÷ 0,80 = 133,33
        self.assertEqual(str(res['table'][0]['cost_per_person']), '106.67')
        self.assertEqual(str(res['table'][0]['sale_price']), '133.33')

    def test_memoria_de_calculo_mostra_a_conta_da_gratuidade(self):
        """A prévia tem de mostrar TODAS as contas — inclusive esta."""
        it = roteiro()
        custo(it, unit_value=Decimal('100'))
        res = pricing.compute(it)
        memoria = ' | '.join(res['items'][0]['memory'])
        self.assertIn('16 viajantes', memoria)
        self.assertIn('15 pagantes', memoria)


class SimuladorTest(TestCase):
    def test_simulacao_mantem_a_gratuidade_e_fatura_os_pagantes(self):
        it = roteiro()
        custo(it, unit_value=Decimal('100'))
        linha = pricing.simulate(it, [20])[0]
        # 20 pagantes + 1 gratuito = 21 viajantes → 100 × 21/20 = 105
        self.assertEqual(str(linha['cost_per_person']), '105.00')
        self.assertEqual(str(linha['revenue']), '2100.00')      # venda × 20 pagantes
