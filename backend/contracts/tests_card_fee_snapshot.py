"""A taxa do cartão que vale numa venda é a do dia em que ela foi fechada.

A tabela das Configurações muda quando a operadora renegocia a adquirência. Sem
congelar, renegociar hoje reescreveria o líquido de todas as vendas antigas: o
Financeiro passaria a mostrar, para um contrato de meses atrás, uma taxa que ele
nunca teve — e o fluxo de caixa mudaria sozinho de um dia para o outro.
"""
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APITestCase

from config_api.models import CardBrand, ConfigPaymentMethod, GatewayFee, PaymentGateway
from contracts.card_payment import congelar_taxas, taxas_dos_contratos
from contracts.models import Contract, ContractInstallment


def _monta_tabela(gw, brands, parcelas, percent):
    for b in brands:
        GatewayFee.objects.update_or_create(gateway=gw, brand=b, installments=parcelas,
                                            defaults={'percent': Decimal(percent)})


class TaxaCongeladaTest(TestCase):
    def setUp(self):
        ConfigPaymentMethod.objects.create(name='Cartão de crédito', kind='cartao_credito')
        self.visa = CardBrand.objects.create(name='Visa')
        self.elo  = CardBrand.objects.create(name='Elo')
        self.gw = PaymentGateway.objects.create(name='Stone')
        # Ontem: Visa 3%, Elo 5% em 2x — a mais cara é a que vale no caixa.
        _monta_tabela(self.gw, [self.visa], 2, '3')
        _monta_tabela(self.gw, [self.elo],  2, '5')

    def _contrato(self, congelado=True):
        c = Contract.objects.create(status='ativo', stage='assinado', payment_gateway=self.gw)
        if congelado:
            c.card_fee_snapshot = congelar_taxas(c, self.gw)
            c.save(update_fields=['card_fee_snapshot'])
        for n in (1, 2):
            ContractInstallment.objects.create(contract=c, kind='parcela', installment_number=n,
                                               due_date=timezone.localdate(), value_brl=Decimal('1000'),
                                               payment_method='Cartão de crédito', order=n)
        return c

    def test_mudar_a_tabela_nao_mexe_no_contrato_de_ontem(self):
        ontem = self._contrato()
        self.assertEqual(taxas_dos_contratos([ontem.id])[ontem.id]['pct'], Decimal('5'))

        # Hoje a operadora renegociou: a mesma bandeira passou a custar 9%.
        _monta_tabela(self.gw, [self.elo], 2, '9')

        info = taxas_dos_contratos([ontem.id])[ontem.id]
        self.assertEqual(info['pct'], Decimal('5'), 'o contrato de ontem mudou de taxa sozinho')
        self.assertTrue(info['congelada'])

    def test_o_contrato_de_hoje_nasce_com_a_taxa_de_hoje(self):
        ontem = self._contrato()
        _monta_tabela(self.gw, [self.elo], 2, '9')
        hoje = self._contrato()

        taxas = taxas_dos_contratos([ontem.id, hoje.id])
        self.assertEqual(taxas[ontem.id]['pct'], Decimal('5'))
        self.assertEqual(taxas[hoje.id]['pct'], Decimal('9'))

    def test_a_foto_guarda_a_tabela_inteira_do_gateway(self):
        # Não só a taxa do plano contratado: o contrato ainda pode ser
        # reparcelado, e aí a parcela nova tem de sair da tabela daquele dia.
        _monta_tabela(self.gw, [self.visa, self.elo], 6, '7')
        c = self._contrato()
        self.assertIn('6', c.card_fee_snapshot['fees'])
        self.assertEqual(c.card_fee_snapshot['fees']['2'], {'Visa': '3.000', 'Elo': '5.000'})
        self.assertEqual(c.card_fee_snapshot['gateway_name'], 'Stone')
        self.assertTrue(c.card_fee_snapshot['frozen_at'])

    def test_sem_foto_ainda_vale_a_tabela_de_hoje(self):
        """Contrato anterior a este campo: continua funcionando, lendo a tabela viva."""
        antigo = self._contrato(congelado=False)
        _monta_tabela(self.gw, [self.elo], 2, '9')
        info = taxas_dos_contratos([antigo.id])[antigo.id]
        self.assertEqual(info['pct'], Decimal('9'))
        self.assertFalse(info['congelada'])

    def test_plano_fora_da_foto_cai_na_tabela_de_hoje(self):
        """Reparcelado depois de congelado, para um plano que a foto não cobre."""
        c = self._contrato()
        _monta_tabela(self.gw, [self.visa, self.elo], 3, '4')
        ContractInstallment.objects.create(contract=c, kind='parcela', installment_number=3,
                                           due_date=timezone.localdate(), value_brl=Decimal('1000'),
                                           payment_method='Cartão de crédito', order=3)
        info = taxas_dos_contratos([c.id])[c.id]
        self.assertEqual(info['installments'], 3)
        self.assertEqual(info['pct'], Decimal('4'))
        self.assertFalse(info['congelada'])

    def test_o_financeiro_usa_a_taxa_congelada_no_liquido(self):
        from financeiro.services import receivables_report
        user = User.objects.create_superuser('fin_snap', 'f@f.com', 'pw12345678')
        c = self._contrato()
        _monta_tabela(self.gw, [self.elo], 2, '9')     # renegociou depois
        linhas = receivables_report(user, {}, limit=50)['detail']
        self.assertTrue(linhas)
        for l in linhas:
            self.assertEqual(l['fee_pct'], '5.000', 'o Financeiro leu a tabela nova')
            self.assertEqual(l['fee_brl'], '50.00')   # 5% de 1000


class CongelaAoEscolherOGatewayTest(APITestCase):
    """A foto é tirada quando o financeiro escolhe a adquirente — é o momento em
    que a taxa passa a existir para a venda."""

    def setUp(self):
        ConfigPaymentMethod.objects.create(name='Cartão de crédito', kind='cartao_credito')
        self.visa = CardBrand.objects.create(name='Visa')
        self.stone = PaymentGateway.objects.create(name='Stone')
        self.outra = PaymentGateway.objects.create(name='Getnet')
        _monta_tabela(self.stone, [self.visa], 1, '3')
        _monta_tabela(self.outra, [self.visa], 1, '8')
        self.chefe = User.objects.create_superuser('chefe_gw', 'c@c.com', 'pw12345678')
        self.client.force_authenticate(self.chefe)
        self.ct = Contract.objects.create(status='ativo', stage='a_faturar')
        ContractInstallment.objects.create(contract=self.ct, kind='parcela', installment_number=1,
                                           due_date=timezone.localdate(), value_brl=Decimal('500'),
                                           payment_method='Cartão de crédito', order=1)

    def _liberar(self, gateway):
        # 'finance-approve': Verificação do financeiro → Assinatura.
        return self.client.post(f'/api/contracts/{self.ct.id}/finance-approve/',
                                {'payment_gateway': gateway.id,
                                 'payment_url': 'https://pagar.stone.com.br/abc'}, format='json')

    def test_liberar_para_assinatura_congela_a_tabela(self):
        self.assertEqual(self._liberar(self.stone).status_code, 200)
        self.ct.refresh_from_db()
        self.assertEqual(self.ct.card_fee_snapshot['gateway_name'], 'Stone')
        self.assertEqual(self.ct.card_fee_snapshot['fees']['1'], {'Visa': '3.000'})

    def test_trocar_de_gateway_tira_uma_foto_nova(self):
        # Trocar é uma decisão nova, tomada com a tabela de agora.
        self._liberar(self.stone)
        self.ct.stage = 'a_faturar'
        self.ct.save(update_fields=['stage'])
        self.assertEqual(self._liberar(self.outra).status_code, 200)
        self.ct.refresh_from_db()
        self.assertEqual(self.ct.card_fee_snapshot['gateway_name'], 'Getnet')
        self.assertEqual(self.ct.card_fee_snapshot['fees']['1'], {'Visa': '8.000'})
