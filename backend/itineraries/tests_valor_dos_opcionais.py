"""O valor por pessoa dos OPCIONAIS que vai para o site (pricing.optional_values
e o campo `optionals_pricing` do roteiro).

O opcional é vendido à parte: não entra no preço do pacote e não leva fator de
gratuidade — quem leva, paga o seu. Estes testes fixam as três coisas que a
primeira versão errava e que o site mostraria ao visitante como preço:

  · custo DESATIVADO somava assim mesmo;
  · custo em outra moeda sem câmbio manual era somado 1:1, ignorando a cotação
    travada do roteiro;
  · rateio personalizado sem quantidade dava zero — o passeio saía de graça.
"""
from decimal import Decimal

from django.test import TestCase

from . import pricing
from .models import (
    Itinerary, ItineraryCostItem, ItineraryCurrencyRate, ItineraryPricingConfig,
)
from .serializers import ItinerarySerializer


class ValorDosOpcionaisTest(TestCase):
    def setUp(self):
        self.it = Itinerary.objects.create(name='Turquia', base_currency='USD')
        # Gratuidade ligada de propósito: ela NÃO pode aparecer no opcional.
        ItineraryPricingConfig.objects.create(itinerary=self.it, base_pax=10, free_pax=1,
                                              margin_mode='percent', margin_percent=80)

    def opcional(self, oid='balao', **k):
        base = dict(itinerary=self.it, description='Passeio', category='Passeios',
                    optional_id=oid, optional_label='Passeio de balão',
                    included_in_price=False, unit_value=100)
        base.update(k)
        return ItineraryCostItem.objects.create(**base)

    def valores(self):
        return pricing.optional_values(self.it)[0]

    def test_por_pessoa_na_moeda_base_sem_gratuidade(self):
        self.opcional(unit_value=150, tax_kind='percent', tax_value=10)
        self.assertEqual(self.valores()['balao'], Decimal('165'))

    def test_varios_custos_do_mesmo_opcional_somam(self):
        self.opcional(unit_value=150)
        self.opcional(unit_value=30, description='Traslado até o balão')
        self.opcional('hamam', unit_value=40, optional_label='Hamam')
        v = self.valores()
        self.assertEqual(v['balao'], Decimal('180'))
        self.assertEqual(v['hamam'], Decimal('40'))

    def test_custo_desativado_nao_entra(self):
        self.opcional(unit_value=150)
        self.opcional(unit_value=30, description='Traslado antigo', is_active=False)
        self.assertEqual(self.valores()['balao'], Decimal('150'))

    def test_opcional_so_com_custo_desativado_nao_aparece(self):
        self.opcional(is_active=False)
        self.assertNotIn('balao', self.valores())

    def test_included_in_price_nao_esconde_o_opcional(self):
        """Todo opcional nasce com `included_in_price` desligado — é o que ele é."""
        self.opcional(unit_value=80, included_in_price=False)
        self.assertEqual(self.valores()['balao'], Decimal('80'))

    def test_outra_moeda_usa_a_cotacao_travada_do_roteiro(self):
        ItineraryCurrencyRate.objects.create(itinerary=self.it, currency='EUR', rate=Decimal('1.10'))
        self.opcional(unit_value=100, currency='EUR')
        self.assertEqual(self.valores()['balao'], Decimal('110'))

    def test_cambio_manual_do_item_vence_a_cotacao_do_roteiro(self):
        ItineraryCurrencyRate.objects.create(itinerary=self.it, currency='EUR', rate=Decimal('1.10'))
        self.opcional(unit_value=100, currency='EUR', exchange_rate=Decimal('1.20'))
        self.assertEqual(self.valores()['balao'], Decimal('120'))

    def test_moeda_sem_cotacao_nenhuma_fica_1_para_1(self):
        """Sem câmbio manual e sem cotação travada não há o que usar; a aba
        Valores já avisa dessa moeda nos `warnings` do cálculo."""
        self.opcional(unit_value=100, currency='TRY')
        self.assertEqual(self.valores()['balao'], Decimal('100'))

    def test_custo_de_grupo_divide_pela_quantidade_base(self):
        self.opcional(unit_value=1000, cost_type='group', rateio_rule='base')
        self.assertEqual(self.valores()['balao'], Decimal('100'))

    def test_rateio_personalizado_usa_a_quantidade_do_rateio(self):
        self.opcional(unit_value=1000, cost_type='group', rateio_rule='custom', rateio_qty=4)
        self.assertEqual(self.valores()['balao'], Decimal('250'))

    def test_rateio_personalizado_sem_quantidade_cai_na_base(self):
        """Antes dava ZERO — o site mostraria o passeio de graça. O front já caía
        na quantidade-base (`Number(it.rateio_qty) || pagantes`)."""
        self.opcional(unit_value=1000, cost_type='group', rateio_rule='custom', rateio_qty=None)
        self.assertEqual(self.valores()['balao'], Decimal('100'))

    def test_grupo_sem_divisao_ja_e_por_pessoa(self):
        self.opcional(unit_value=70, cost_type='group', rateio_rule='none')
        self.assertEqual(self.valores()['balao'], Decimal('70'))

    def test_opcional_nao_entra_no_preco_do_pacote(self):
        self.opcional(unit_value=999)
        res = pricing.compute(self.it)
        self.assertEqual(res['items'], [])

    def test_campo_optionals_pricing_do_roteiro(self):
        ItineraryCurrencyRate.objects.create(itinerary=self.it, currency='EUR', rate=Decimal('1.10'))
        self.opcional(unit_value=Decimal('33.333'), currency='EUR')
        self.opcional('hamam', unit_value=40, optional_label='Hamam', is_active=False)
        campo = ItinerarySerializer(self.it).fields['optionals_pricing']
        self.assertEqual(campo.to_representation(self.it), [
            {'optional_id': 'balao', 'optional_label': 'Passeio de balão',
             'value_per_person': '36.67', 'currency': 'USD'},
        ])
