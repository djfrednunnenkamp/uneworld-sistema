"""O modelo de pagamento e o roteiro: quem entra, e quem muda junto.

Duas coisas que só se veem passando pela API:

  - o roteiro NOVO traz os modelos que servem à modalidade e à origem dele. Um
    bloqueio de parceiro não se paga como um produto próprio, e antes todo
    favorito caía em todo roteiro novo;
  - salvar o modelo nas Configurações desce a mudança para os roteiros que o
    seguem — menos onde alguém editou aquela forma à mão, que é o caso em que o
    roteiro passa a ter a versão dele.
"""
from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase

from config_api.models import ConfigPaymentPlan
from itineraries.models import Itinerary


class ModeloDePagamentoNoRoteiroTest(APITestCase):
    def setUp(self):
        User = get_user_model()
        self.client.force_authenticate(User.objects.create_superuser('zz_pag@teste.local', 'x'))

    def _modelo(self, nome, **kw):
        return ConfigPaymentPlan.objects.create(
            name=nome, is_favorite=True, has_down_payment=True, down_payment_mode='percent',
            down_payment_value=20, installments_count=10, **kw)

    def _criar_roteiro(self, **kw):
        r = self.client.post('/api/itineraries/', {'name': 'ZZ Roteiro', **kw}, format='json')
        self.assertEqual(r.status_code, 201, r.data)
        return Itinerary.objects.get(pk=r.data['id'])

    # ── quem entra no roteiro novo ──
    def test_modelo_sem_classificacao_entra_em_qualquer_roteiro(self):
        self._modelo('Geral')
        it = self._criar_roteiro(product_kind='bloqueios', product_origin='parceiros')
        self.assertEqual([p['name'] for p in it.payment_plans], ['Geral'])

    def test_entra_so_o_modelo_da_modalidade_e_da_origem(self):
        self._modelo('Só bloqueio parceiro', product_kinds=['bloqueios'], product_origins=['parceiros'])
        self._modelo('Só produto próprio', product_kinds=['proprio'])
        it = self._criar_roteiro(product_kind='bloqueios', product_origin='parceiros')
        self.assertEqual([p['name'] for p in it.payment_plans], ['Só bloqueio parceiro'])

        outro = self._criar_roteiro(product_kind='proprio', product_origin='uneworld')
        self.assertEqual([p['name'] for p in outro.payment_plans], ['Só produto próprio'])

    def test_nao_favorito_continua_fora(self):
        """A classificação diz PARA QUEM serve; o favorito diz se entra sozinho.
        As duas coisas somam, não se substituem."""
        ConfigPaymentPlan.objects.create(name='Não favorito', product_kinds=['proprio'])
        it = self._criar_roteiro(product_kind='proprio')
        self.assertEqual(it.payment_plans, [])

    def test_classificacao_invalida_e_recusada(self):
        """Valor fora das opções do roteiro viraria um filtro que nunca casa — o
        modelo desapareceria dos roteiros sem explicação."""
        m = self._modelo('Qualquer')
        r = self.client.patch(f'/api/config/payment-plans/{m.id}/', {'product_kinds': ['inventado']}, format='json')
        self.assertEqual(r.status_code, 400)
        self.assertIn('product_kinds', r.data)

    # ── quem muda junto ──
    def test_mudar_o_modelo_muda_o_roteiro_que_o_segue(self):
        m = self._modelo('Entrada 20% + 10x')
        it = self._criar_roteiro(product_kind='proprio')
        self.assertEqual(it.payment_plans[0]['installments_count'], 10)

        r = self.client.patch(f'/api/config/payment-plans/{m.id}/', {'installments_count': 6}, format='json')
        self.assertEqual(r.status_code, 200, r.data)
        it.refresh_from_db()
        self.assertEqual(it.payment_plans[0]['installments_count'], 6)
        self.assertEqual(it.payment_plan['installments_count'], 6, 'o contrato lê `payment_plan`')

    def test_o_que_o_roteiro_editou_a_mao_nao_muda_mais(self):
        m = self._modelo('Entrada 20% + 10x')
        it = self._criar_roteiro(product_kind='proprio')
        # a tela marca `_vinculado: False` ao editar a forma dentro do roteiro
        planos = it.payment_plans
        planos[0] = {**planos[0], 'installments_count': 4, '_vinculado': False}
        it.payment_plans = planos
        it.save(update_fields=['payment_plans'])

        self.client.patch(f'/api/config/payment-plans/{m.id}/', {'installments_count': 6}, format='json')
        it.refresh_from_db()
        self.assertEqual(it.payment_plans[0]['installments_count'], 4)

    def test_o_arredondamento_do_roteiro_sobrevive(self):
        """Arredondamento é do ROTEIRO (aba Pagamentos), não do modelo: descer o
        modelo não pode reescrever essa escolha."""
        m = self._modelo('Entrada 20% + 10x')
        it = self._criar_roteiro(product_kind='proprio')
        planos = it.payment_plans
        planos[0] = {**planos[0], 'installment_rounding': 10.0}
        it.payment_plans = planos
        it.save(update_fields=['payment_plans'])

        self.client.patch(f'/api/config/payment-plans/{m.id}/', {'installments_count': 6}, format='json')
        it.refresh_from_db()
        self.assertEqual(it.payment_plans[0]['installment_rounding'], 10.0)
        self.assertEqual(it.payment_plans[0]['installments_count'], 6)

    def test_forma_criada_no_roteiro_nao_e_tocada(self):
        m = self._modelo('Do sistema')
        it = self._criar_roteiro(product_kind='proprio')
        it.payment_plans = [*it.payment_plans, {'name': 'Só deste roteiro', 'installments_count': 3}]
        it.save(update_fields=['payment_plans'])

        self.client.patch(f'/api/config/payment-plans/{m.id}/', {'installments_count': 6}, format='json')
        it.refresh_from_db()
        soDaqui = [p for p in it.payment_plans if p['name'] == 'Só deste roteiro'][0]
        self.assertEqual(soDaqui['installments_count'], 3)
