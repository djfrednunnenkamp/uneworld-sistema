"""O contrato tem de FECHAR: entrada + parcelas = total, no centavo.

O total é calculado no servidor (a partir das acomodações), então o parcelamento
que chega do front é conferido contra ELE — não contra um total que o próprio
front mandou. Uma soma que não fecha vira cobrança a mais ou a menos e só
apareceria no financeiro, meses depois.
"""
from decimal import Decimal

from django.contrib.auth.models import User
from rest_framework.test import APITestCase

from agencies.models import Agency
from contracts.models import Contract, ContractInstallment
from users_api.models import UserPermissions


def operador():
    u = User.objects.create_user('op', 'op@x.com', 'Sx7!kdue92Lm')
    u.is_superuser = True
    u.is_staff = True
    u.save()
    UserPermissions.objects.get_or_create(user=u)
    return u


class SomaDoParcelamentoTest(APITestCase):
    def setUp(self):
        self.client.force_login(operador())
        self.agencia = Agency.objects.create(name='Agência', status='ativa')

    def _payload(self, parcelas, entrada=None, total_usd=Decimal('10000')):
        linhas = []
        if entrada is not None:
            linhas.append({'kind': 'entrada', 'value_brl': str(entrada)})
        for i, v in enumerate(parcelas, start=1):
            linhas.append({'kind': 'parcela', 'installment_number': i, 'value_brl': str(v)})
        return {
            'agency': self.agencia.id, 'payment_type': 'parcelado',
            'base_currency': 'USD', 'exchange_rate': '1.0000',
            'accommodation_lines': [{'accommodation_label': 'Duplo', 'quantity': 1,
                                     'value_per_person_usd': str(total_usd), 'taxes_usd': '0'}],
            'installments': linhas,
        }

    def test_soma_exata_e_aceita(self):
        r = self.client.post('/api/contracts/', self._payload([Decimal('4000'), Decimal('4000')],
                                                              entrada=Decimal('2000')), format='json')
        self.assertEqual(r.status_code, 201, r.content[:300])
        c = Contract.objects.get(pk=r.json()['id'])
        self.assertEqual(c.total_brl, Decimal('10000.00'))
        soma = sum(i.value_brl for i in c.installments.all())
        self.assertEqual(soma, c.total_brl)

    def test_soma_a_menos_e_recusada(self):
        r = self.client.post('/api/contracts/', self._payload([Decimal('4000'), Decimal('3000')],
                                                              entrada=Decimal('2000')), format='json')
        self.assertEqual(r.status_code, 400)
        self.assertIn('installments', r.json())
        self.assertIn('não fecha', str(r.json()['installments']))
        self.assertEqual(Contract.objects.count(), 0, 'contrato inconsistente não pode ficar gravado')

    def test_soma_a_mais_e_recusada(self):
        r = self.client.post('/api/contracts/', self._payload([Decimal('9000')], entrada=Decimal('2000')),
                             format='json')
        self.assertEqual(r.status_code, 400)
        self.assertEqual(Contract.objects.count(), 0)

    def test_sem_entrada_a_soma_das_parcelas_e_o_total(self):
        r = self.client.post('/api/contracts/',
                             self._payload([Decimal('3333.34'), Decimal('3333.33'), Decimal('3333.33')]),
                             format='json')
        self.assertEqual(r.status_code, 201, r.content[:300])
        c = Contract.objects.get(pk=r.json()['id'])
        self.assertEqual(sum(i.value_brl for i in c.installments.all()), c.total_brl)

    def test_contrato_assinado_fica_intocado(self):
        """Valor histórico manda. O contrato assinado já é barrado antes de
        chegar na conta (a edição exige reabrir, o que é uma decisão de quem
        opera), e os valores dele continuam exatamente como estavam — mesmo uma
        soma antiga que não fecharia pela regra nova."""
        c = Contract.objects.create(agency=self.agencia, payment_type='parcelado',
                                    stage='assinado', total_brl=Decimal('10000'),
                                    total_usd=Decimal('10000'), exchange_rate=Decimal('1'))
        ContractInstallment.objects.create(contract=c, kind='entrada', value_brl=Decimal('1000'), order=0)
        ContractInstallment.objects.create(contract=c, kind='parcela', installment_number=1,
                                           value_brl=Decimal('1000'), order=1)   # soma 2.000 ≠ 10.000
        r = self.client.patch(f'/api/contracts/{c.id}/', {'observations': 'anotação'}, format='json')
        self.assertEqual(r.status_code, 409, 'contrato assinado tem de exigir reabertura')
        c.refresh_from_db()
        self.assertEqual(c.total_brl, Decimal('10000.00'))
        self.assertEqual(sum(i.value_brl for i in c.installments.all()), Decimal('2000'))

    def test_a_vista_fica_fora_da_conferencia(self):
        """À vista pode ter desconto próprio: o valor pago não é o total bruto."""
        dados = self._payload([Decimal('9500')])
        dados['payment_type'] = 'a_vista'
        r = self.client.post('/api/contracts/', dados, format='json')
        self.assertEqual(r.status_code, 201, r.content[:300])


class MesmoTotalNaTabelaNoRelatorioENoContratoTest(APITestCase):
    """O preço que a tabela mostra é o que o relatório soma e o que o contrato
    cobra — sem arredondamento em ponto nenhum do caminho."""

    def setUp(self):
        self.client.force_login(operador())
        self.agencia = Agency.objects.create(name='Agência', status='ativa')

    def test_tabela_relatorio_e_contrato_batem(self):
        from itineraries import pricing
        from itineraries.models import Itinerary, ItineraryCostItem, ItineraryPricingConfig

        it = Itinerary.objects.create(name='Roteiro', base_currency='USD')
        # rounding_mode ligado de propósito: ele NÃO pode mudar nada.
        ItineraryPricingConfig.objects.create(itinerary=it, base_pax=10, free_pax=1,
                                              margin_mode='percent', margin_percent=Decimal('80'),
                                              rounding_mode='m100')
        ItineraryCostItem.objects.create(itinerary=it, description='Pacote', category='Outros',
                                         cost_type='per_person', unit_value=Decimal('1000.07'))

        res = pricing.compute(it)
        preco_tabela = Decimal(res['table'][0]['sale_price'])
        # 1.000,07 × 11/10 = 1.100,077 → ÷ 0,80 = 1.375,10 (só centavo)
        self.assertEqual(str(preco_tabela), '1375.10')
        self.assertEqual(str(res['summary']['min_sale_price']), str(preco_tabela))

        # O contrato leva esse mesmo valor por pessoa (2 pessoas).
        r = self.client.post('/api/contracts/', {
            'agency': self.agencia.id, 'itinerary': it.id, 'payment_type': 'parcelado',
            'base_currency': 'USD', 'exchange_rate': '1.0000',
            'accommodation_lines': [{'accommodation_label': 'Duplo', 'quantity': 2,
                                     'value_per_person_usd': str(preco_tabela), 'taxes_usd': '0'}],
            'installments': [
                {'kind': 'entrada', 'value_brl': '750.20'},
                {'kind': 'parcela', 'installment_number': 1, 'value_brl': '1000.00'},
                {'kind': 'parcela', 'installment_number': 2, 'value_brl': '1000.00'},
            ],
        }, format='json')
        self.assertEqual(r.status_code, 201, r.content[:300])
        c = Contract.objects.get(pk=r.json()['id'])
        # total = 1.375,10 × 2 = 2.750,20 — inteiro, sem arredondar para 2.700/2.800
        self.assertEqual(c.total_brl, Decimal('2750.20'))
        self.assertEqual(c.total_brl, preco_tabela * 2)
        self.assertEqual(sum(i.value_brl for i in c.installments.all()), c.total_brl)
