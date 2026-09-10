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
    PADRAO_INTERVALO, PADRAO_PRIMEIRO_REPASSE, aplicar_repasse, base_do_repasse,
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

    def test_a_base_e_o_DIA_EM_QUE_O_FINANCEIRO_LIBEROU(self):
        """O cliente só passa o cartão depois do ok do financeiro — é aí que a
        venda chega à adquirente. A data da contratação pode estar semanas atrás,
        e usá-la antecipava todos os recebíveis."""
        from django.utils import timezone
        from datetime import datetime
        self.contract.finance_approved_at = timezone.make_aware(datetime(2026, 3, 2, 15, 0))
        self.assertEqual(base_do_repasse(self.contract), date(2026, 3, 2))

    def test_sem_a_liberacao_vale_a_data_da_contratacao(self):
        # Contratos liberados antes de o campo existir: é o que sempre valeu.
        self.assertEqual(base_do_repasse(self.contract), date(2026, 1, 10))
        sem_data = Contract.objects.create()
        self.assertEqual(base_do_repasse(sem_data), sem_data.created_at.date())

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

    def test_liberar_conta_do_dia_da_liberacao_e_nao_da_contratacao(self):
        """O contrato foi montado em 10/01, mas o cliente só paga depois do ok —
        então os 45 dias da adquirente contam do dia da liberação, hoje."""
        from datetime import timedelta
        from django.utils import timezone
        r = self.client.post(f'/api/contracts/{self.contract.id}/finance-approve/',
                             data={'payment_gateway': self.gw.id,
                                   'payment_url': 'https://pagar.stone.com.br/abc'},
                             content_type='application/json')
        self.assertEqual(r.status_code, 200, r.content[:400])
        self.contract.refresh_from_db()
        self.assertIsNotNone(self.contract.finance_approved_at, 'a liberação tem de ficar marcada')
        hoje = timezone.localtime(self.contract.finance_approved_at).date()
        datas = [i.due_date for i in self.contract.installments.order_by('order')]
        self.assertEqual(datas, [hoje + timedelta(days=45), hoje + timedelta(days=60), hoje + timedelta(days=75)])
        # E não a partir da data da contratação (10/01), como era antes.
        self.assertNotEqual(datas[0], date(2026, 1, 10) + timedelta(days=45))

    def test_sem_gateway_cadastrado_a_liberacao_ainda_data_as_parcelas(self):
        """Operadora sem adquirente cadastrada: a liberação não pede gateway,
        mas as parcelas não podem ficar com a data provisória do contrato."""
        from datetime import timedelta
        from django.utils import timezone
        from config_api.models import PaymentGateway
        PaymentGateway.objects.all().delete()
        r = self.client.post(f'/api/contracts/{self.contract.id}/finance-approve/',
                             data={}, content_type='application/json')
        self.assertEqual(r.status_code, 200, r.content[:400])
        self.contract.refresh_from_db()
        hoje = timezone.localtime(self.contract.finance_approved_at).date()
        primeira = self.contract.installments.order_by('order').first()
        self.assertEqual(primeira.due_date, hoje + timedelta(days=30))

    def test_a_escolha_do_gateway_mostra_o_prazo_de_cada_um(self):
        from contracts.card_payment import dados_do_cartao
        opcao = dados_do_cartao(self.contract)['options'][0]
        self.assertEqual(opcao['first_settlement_days'], 45)
        self.assertEqual(opcao['settlement_interval_days'], 15)


class ParcelaDizQueEDoCartaoTests(TestCase):
    """Quem mostra a parcela para o CLIENTE não pode imprimir uma data que não é
    dele. A API marca a linha, e o PDF/tela escrevem "na fatura do cartão"."""

    def setUp(self):
        ConfigPaymentMethod.objects.create(name='Crédito Visa', kind='cartao_credito')
        ConfigPaymentMethod.objects.create(name='Boleto', kind='boleto')
        self.contract = Contract.objects.create(contract_date=date(2026, 1, 10))

    def _serializa(self, forma):
        from contracts.serializers import ContractInstallmentSerializer
        linha = ContractInstallment.objects.create(contract=self.contract, kind='parcela',
                                                   installment_number=1, order=1,
                                                   payment_method=forma, due_date=date(2026, 2, 9),
                                                   value_brl=Decimal('100.00'))
        return ContractInstallmentSerializer(linha).data

    def test_a_linha_de_cartao_vem_marcada(self):
        self.assertTrue(self._serializa('Crédito Visa')['by_card_invoice'])

    def test_a_linha_de_boleto_nao(self):
        self.assertFalse(self._serializa('Boleto')['by_card_invoice'])

    def test_forma_sem_tipo_declarado_nao_vira_cartao(self):
        ConfigPaymentMethod.objects.create(name='Cartão da loja', kind='')
        self.assertFalse(self._serializa('Cartão da loja')['by_card_invoice'])
