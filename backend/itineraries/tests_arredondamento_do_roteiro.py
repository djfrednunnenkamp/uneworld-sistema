"""O arredondamento é do ROTEIRO, e o padrão vem das Configurações.

Ele morava em cada modelo de pagamento: mudar o jeito de arredondar exigia abrir
modelo por modelo, e dois modelos no mesmo roteiro podiam discordar. Agora o
roteiro tem o seu (herdado do padrão global enquanto ninguém mexe) e é ele que
sai carimbado nos modelos — o contrato, a lâmina e a simulação continuam lendo o
passo de dentro do plano, sem saber que a fonte mudou.
"""
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APIClient

from config_api.models import PaymentSettings
from itineraries.models import Itinerary
from users_api.models import UserPermissions

PLANOS = [{'name': 'Cartão', 'installments_count': 10, 'down_payment_rounding': '0.01', 'installment_rounding': '0.01'}]


class ArredondamentoDoRoteiroTest(TestCase):
    def setUp(self):
        u = User.objects.create_user('op', 'op@x.com', 'pw12345678')
        u.is_superuser = True; u.is_staff = True; u.save()
        UserPermissions.objects.get_or_create(user=u)
        self.client = APIClient(); self.client.force_authenticate(u)
        self.padrao = PaymentSettings.get()
        self.padrao.installment_rounding = Decimal('5.00')
        self.padrao.save()
        self.rot = Itinerary.objects.create(name='Roteiro', payment_plans=PLANOS)

    def plano(self):
        r = self.client.get(f'/api/itineraries/{self.rot.id}/')
        self.assertEqual(r.status_code, 200, r.data)
        return r.json()['payment_plans'][0]

    def test_sem_nada_definido_o_roteiro_segue_o_padrao_global(self):
        self.assertEqual(Decimal(self.plano()['installment_rounding']), Decimal('5.00'))

    def test_mudar_o_padrao_muda_quem_ainda_nao_mexeu(self):
        self.padrao.installment_rounding = Decimal('10.00')
        self.padrao.save()
        self.assertEqual(Decimal(self.plano()['installment_rounding']), Decimal('10.00'))

    def test_o_roteiro_que_tem_o_seu_nao_e_mexido_pelo_padrao(self):
        self.rot.installment_rounding = Decimal('1.00')
        self.rot.down_payment_rounding = Decimal('0.01')
        self.rot.save()
        self.padrao.installment_rounding = Decimal('50.00')
        self.padrao.save()
        self.assertEqual(Decimal(self.plano()['installment_rounding']), Decimal('1.00'))

    def test_o_passo_do_modelo_nao_manda_mais(self):
        # O modelo veio com centavos; quem vale é o do roteiro (aqui, o padrão).
        self.assertEqual(PLANOS[0]['installment_rounding'], '0.01')
        self.assertEqual(Decimal(self.plano()['installment_rounding']), Decimal('5.00'))

    def test_o_padrao_global_so_a_operadora_muda(self):
        r = self.client.patch('/api/config/payment-settings/', {'installment_rounding': '2.00'}, format='json')
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(PaymentSettings.get().installment_rounding, Decimal('2.00'))

        comum = User.objects.create_user('comum', 'c@x.com', 'pw12345678')
        UserPermissions.objects.get_or_create(user=comum)
        outro = APIClient(); outro.force_authenticate(comum)
        self.assertEqual(outro.get('/api/config/payment-settings/').status_code, 200)   # ler, sim
        self.assertEqual(outro.patch('/api/config/payment-settings/', {'installment_rounding': '9.00'},
                                     format='json').status_code, 403)                   # mudar, não
