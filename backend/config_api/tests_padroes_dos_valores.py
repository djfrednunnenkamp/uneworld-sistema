"""OS PADRÕES DO CÁLCULO SÃO DA CASA, NÃO DO CÓDIGO.

Quantidade-base, gratuidades, markup e taxa final vinham escritos no código (15
pagantes, markup 80, taxa 0): a operadora que trabalha com outro número corrigia
isso em TODO roteiro novo, na mão — e bastava esquecer uma vez para o preço sair
errado.

Agora o padrão fica em Configurações e o roteiro NOVO nasce com ele. Mudar o
padrão depois não mexe em roteiro que já existe: o cálculo dele é decisão de
quem o montou, não efeito colateral de uma configuração.
"""
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase

from config_api.models import PricingSettings
from itineraries.models import Itinerary, ItineraryPricingConfig


class PadraoNoRoteiroNovoTests(TestCase):
    def setUp(self):
        self.padrao = PricingSettings.get()
        self.padrao.base_pax = 25
        self.padrao.free_pax = 2
        self.padrao.free_mode = 'excluded'
        self.padrao.margin_mode = 'decimal'
        self.padrao.margin_percent = Decimal('0.75')
        self.padrao.final_fee_percent = Decimal('1.5')
        self.padrao.min_pax = 10
        self.padrao.max_pax = 40
        self.padrao.min_margin_percent = Decimal('12')
        self.padrao.save()

    def test_roteiro_novo_nasce_com_o_padrao_da_casa(self):
        it = Itinerary.objects.create(name='ZZ Padrão')
        cfg, criado = ItineraryPricingConfig.garantir(it)
        self.assertTrue(criado)
        self.assertEqual(cfg.base_pax, 25)
        self.assertEqual(cfg.free_pax, 2)
        self.assertEqual(cfg.free_mode, 'excluded')
        self.assertEqual(cfg.margin_mode, 'decimal')
        self.assertEqual(cfg.margin_percent, Decimal('0.7500'))
        self.assertEqual(cfg.final_fee_percent, Decimal('1.5000'))
        self.assertEqual((cfg.min_pax, cfg.max_pax), (10, 40))
        self.assertEqual(cfg.min_margin_percent, Decimal('12'))

    def test_mudar_o_padrao_NAO_mexe_em_roteiro_que_ja_existe(self):
        it = Itinerary.objects.create(name='ZZ Antigo')
        cfg, _ = ItineraryPricingConfig.garantir(it)
        self.padrao.margin_percent = Decimal('90')
        self.padrao.save()
        cfg2, criado = ItineraryPricingConfig.garantir(it)
        self.assertFalse(criado)
        self.assertEqual(cfg2.pk, cfg.pk)
        self.assertEqual(cfg2.margin_percent, Decimal('0.7500'), 'o cálculo do roteiro é de quem o montou')

    def test_todos_os_caminhos_de_criacao_usam_o_mesmo_padrao(self):
        """O roteiro nasce por caminhos diferentes (abrir a aba Valores, calcular
        preço, duplicar): nascer com markup diferente conforme o caminho seria
        impossível de explicar."""
        from itineraries import views as itviews, pricing as itpricing
        for modulo in (itviews, itpricing):
            fonte = open(modulo.__file__.replace('.pyc', '.py'), encoding='utf-8').read()
            self.assertNotIn('ItineraryPricingConfig.objects.get_or_create', fonte,
                             f'{modulo.__name__}: criar a config fora de `garantir` pula os padrões')
            self.assertNotIn('ItineraryPricingConfig.objects.create(', fonte, modulo.__name__)


class ApiDosPadroesTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.admin = User.objects.create_superuser('pv', 'pv@x.com', 'x')
        self.comum = User.objects.create_user('comum', 'c@x.com', 'x')

    def test_todo_mundo_LE_o_padrao(self):
        """A tela do roteiro mostra o que está herdando — quem não é operadora
        também precisa ler."""
        self.client.force_login(self.comum)
        r = self.client.get('/api/config/pricing-settings/')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()['base_pax'], 15)

    def test_so_a_operadora_MUDA(self):
        self.client.force_login(self.comum)
        self.assertEqual(self.client.patch('/api/config/pricing-settings/', data={'base_pax': 30},
                                           content_type='application/json').status_code, 403)
        self.client.force_login(self.admin)
        r = self.client.patch('/api/config/pricing-settings/', data={'base_pax': 30},
                              content_type='application/json')
        self.assertEqual(r.status_code, 200, r.content[:200])
        self.assertEqual(PricingSettings.get().base_pax, 30)

    def test_limites_em_branco_continuam_em_branco(self):
        self.client.force_login(self.admin)
        r = self.client.patch('/api/config/pricing-settings/', data={'min_pax': None, 'max_pax': None},
                              content_type='application/json')
        self.assertEqual(r.status_code, 200)
        it = Itinerary.objects.create(name='ZZ Sem limites')
        cfg, _ = ItineraryPricingConfig.garantir(it)
        self.assertIsNone(cfg.min_pax)
        self.assertIsNone(cfg.max_pax)
