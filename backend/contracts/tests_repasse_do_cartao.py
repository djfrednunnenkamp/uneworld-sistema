"""A data da parcela no cartão é do REPASSE da adquirente, não do vendedor.

Quem vende no cartão não escolhe quando recebe: a adquirente repassa a 1ª
parcela ~30 dias depois da compra e as seguintes de 30 em 30, e cada contrato de
adquirência tem o seu prazo. O contrato pedia essa data ao vendedor — que
chutava —, e o Financeiro passava a mostrar o recebível num dia que não é o dia
em que o dinheiro entra.
"""
from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase

from config_api.models import ConfigPaymentMethod, PaymentGateway, CardBrand, GatewayFee
from contracts.models import Contract, ContractInstallment
from contracts.repasseDoCartao import (
    PADRAO_INTERVALO, PADRAO_PRIMEIRO_REPASSE, aplicar_repasse, base_da_compra,
    datas_do_repasse, dias_do_repasse,
)


class RegraDoRepasseTests(TestCase):
    def test_sem_gateway_vale_o_padrao(self):
        self.assertEqual(dias_do_repasse(None), (PADRAO_PRIMEIRO_REPASSE, PADRAO_INTERVALO))
        self.assertEqual(dias_do_repasse(None), (30, 30))

    def test_cada_adquirente_tem_o_seu_prazo(self):
        gw = PaymentGateway(name='Stone', first_settlement_days=45, settlement_interval_days=15)
        self.assertEqual(dias_do_repasse(gw), (45, 15))

    def test_as_datas_saem_da_data_da_compra(self):
        base = date(2026, 1, 10)
        datas = datas_do_repasse(base, 3)
        self.assertEqual(datas, [date(2026, 2, 9), date(2026, 3, 11), date(2026, 4, 10)])
        # 30 dias, não "um mês": é assim que a adquirente conta.
        self.assertEqual((datas[0] - base).days, 30)

    def test_prazo_do_gateway_manda_nas_datas(self):
        gw = PaymentGateway(name='Cielo', first_settlement_days=45, settlement_interval_days=15)
        datas = datas_do_repasse(date(2026, 1, 1), 2, gw)
        self.assertEqual(datas, [date(2026, 2, 15), date(2026, 3, 2)])

    def test_sem_base_ou_sem_parcelas_nao_inventa_data(self):
        self.assertEqual(datas_do_repasse(None, 3), [])
        self.assertEqual(datas_do_repasse(date(2026, 1, 1), 0), [])


class RepasseNoContratoTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_superuser('rep', 'rep@x.com', 'x')
        ConfigPaymentMethod.objects.create(name='Crédito Visa', kind='cartao_credito')
        ConfigPaymentMethod.objects.create(name='Boleto', kind='boleto')
        self.gw = PaymentGateway.objects.create(name='Stone', first_settlement_days=45,
                                                settlement_interval_days=15)
        self.contract = Contract.objects.create(contract_date=date(2026, 1, 10))

    def _parcela(self, n, forma, data=None):
        return ContractInstallment.objects.create(
            contract=self.contract, kind='parcela', installment_number=n, order=n,
            payment_method=forma, due_date=data, value_brl=Decimal('100.00'))

    def test_as_parcelas_de_cartao_ganham_a_data_do_gateway(self):
        for n in (1, 2, 3):
            self._parcela(n, 'Crédito Visa', date(2026, 6, 1))   # data chutada pelo vendedor
        mudou = aplicar_repasse(self.contract, self.gw)
        self.assertEqual(mudou, 3)
        datas = [i.due_date for i in self.contract.installments.order_by('order')]
        self.assertEqual(datas, [date(2026, 2, 24), date(2026, 3, 11), date(2026, 3, 26)])

    def test_o_que_nao_e_cartao_continua_sendo_da_agencia(self):
        boleto = self._parcela(1, 'Boleto', date(2026, 3, 3))
        cartao = self._parcela(2, 'Crédito Visa', None)
        aplicar_repasse(self.contract, self.gw)
        boleto.refresh_from_db(); cartao.refresh_from_db()
        self.assertEqual(boleto.due_date, date(2026, 3, 3), 'a data do boleto é escolhida pela agência')
        self.assertEqual(cartao.due_date, date(2026, 2, 24))

    def test_toda_parcela_de_cartao_fica_COM_data(self):
        """O Financeiro só enxerga recebível com data (`due_date__isnull=False`):
        deixar a parcela do cartão sem data a apagaria do fluxo de caixa."""
        for n in (1, 2):
            self._parcela(n, 'Crédito Visa', None)
        aplicar_repasse(self.contract, self.gw)
        self.assertTrue(all(i.due_date for i in self.contract.installments.all()))

    def test_sem_gateway_escolhido_as_datas_saem_pelo_padrao(self):
        self._parcela(1, 'Crédito Visa', None)
        aplicar_repasse(self.contract, None)
        self.assertEqual(self.contract.installments.first().due_date, date(2026, 2, 9))

    def test_a_base_e_a_data_da_contratacao(self):
        self.assertEqual(base_da_compra(self.contract), date(2026, 1, 10))
        sem_data = Contract.objects.create()
        self.assertEqual(base_da_compra(sem_data), sem_data.created_at.date())

    def test_reaplicar_com_o_mesmo_gateway_nao_mexe_em_nada(self):
        self._parcela(1, 'Crédito Visa', None)
        aplicar_repasse(self.contract, self.gw)
        self.assertEqual(aplicar_repasse(self.contract, self.gw), 0)


class LiberarEscolheOGatewayTests(TestCase):
    """Ponta a ponta: é ao escolher a adquirente que as datas viram as dela."""

    def setUp(self):
        self.user = get_user_model().objects.create_superuser('fin', 'fin@x.com', 'x')
        self.client.force_login(self.user)
        ConfigPaymentMethod.objects.create(name='Cartão de crédito', kind='cartao_credito')
        self.gw = PaymentGateway.objects.create(name='Stone', first_settlement_days=45,
                                                settlement_interval_days=15)
        visa = CardBrand.objects.create(name='Visa')
        for n in (1, 2, 3):
            GatewayFee.objects.create(gateway=self.gw, brand=visa, installments=n, percent=Decimal('2.5'))
        self.contract = Contract.objects.create(contract_date=date(2026, 1, 10), stage='a_faturar')
        for n in (1, 2, 3):
            ContractInstallment.objects.create(contract=self.contract, kind='parcela',
                                               installment_number=n, order=n,
                                               payment_method='Cartão de crédito',
                                               due_date=date(2026, 2, 9),   # padrão, de quando não havia gateway
                                               value_brl=Decimal('100.00'))

    def test_liberar_reescreve_as_datas_com_o_prazo_da_adquirente(self):
        r = self.client.post(f'/api/contracts/{self.contract.id}/finance-approve/',
                             data={'payment_gateway': self.gw.id,
                                   'payment_url': 'https://pagar.stone.com.br/abc'},
                             content_type='application/json')
        self.assertEqual(r.status_code, 200, r.content[:400])
        datas = [i.due_date for i in self.contract.installments.order_by('order')]
        self.assertEqual(datas, [date(2026, 2, 24), date(2026, 3, 11), date(2026, 3, 26)])

    def test_a_escolha_do_gateway_mostra_o_prazo_de_cada_um(self):
        from contracts.card_payment import dados_do_cartao
        opcao = dados_do_cartao(self.contract)['options'][0]
        self.assertEqual(opcao['first_settlement_days'], 45)
        self.assertEqual(opcao['settlement_interval_days'], 15)
