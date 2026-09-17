"""A TAXA PADRÃO ENTRANDO NO ROTEIRO NOVO.

Taxa de serviço, taxa de emissão, seguro: custos que todo roteiro tem e que
eram redigitados um por um na aba Valores — quem esquecia, vendia sem eles.
Cadastrados em Configurações › Taxas padrão do roteiro, eles entram sozinhos no
roteiro novo.

O que estes testes cobram é o que só se vê passando pela API:

  - entra a taxa que SERVE àquela modalidade e origem (a mesma regra dos
    modelos de pagamento, agora numa função só — core/classificacaoDoRoteiro);
  - a taxa desligada não entra, e mexer no cadastro depois NÃO mexe no roteiro
    já criado (o custo é o que foi cotado para aquela viagem);
  - o custo nasce como custo de verdade: entra no preço, não é a "Taxa" por
    fora (`is_fee`), e sem escopo nenhum — o roteiro recém-criado ainda não tem
    saída nem acomodação para prendê-lo.
"""
from decimal import Decimal

from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase

from config_api.models import ConfigItineraryFee
from itineraries.models import Itinerary


class TaxaPadraoNoRoteiroTest(APITestCase):
    def setUp(self):
        User = get_user_model()
        self.client.force_authenticate(User.objects.create_superuser('zz_taxa@teste.local', 'x'))

    def _taxa(self, nome, **kw):
        kw.setdefault('unit_value', Decimal('50'))
        kw.setdefault('category', 'Taxas')
        return ConfigItineraryFee.objects.create(name=nome, **kw)

    def _criar_roteiro(self, **kw):
        r = self.client.post('/api/itineraries/', {'name': 'ZZ Roteiro', **kw}, format='json')
        self.assertEqual(r.status_code, 201, r.data)
        return Itinerary.objects.get(pk=r.data['id'])

    def _custos(self, it):
        return sorted(c.description for c in it.cost_items.all())

    # ── quem entra ──
    def test_taxa_sem_classificacao_entra_em_qualquer_roteiro(self):
        self._taxa('ZZ Serviço')
        it = self._criar_roteiro(product_kind='bloqueios', product_origin='parceiros')
        self.assertEqual(self._custos(it), ['ZZ Serviço'])

    def test_entra_so_a_taxa_da_modalidade_e_da_origem(self):
        self._taxa('ZZ Só bloqueio parceiro', product_kinds=['bloqueios'], product_origins=['parceiros'])
        self._taxa('ZZ Só produto próprio', product_kinds=['proprio'])
        self._taxa('ZZ Vale para todos')
        it = self._criar_roteiro(product_kind='bloqueios', product_origin='parceiros')
        self.assertEqual(self._custos(it), ['ZZ Só bloqueio parceiro', 'ZZ Vale para todos'])
        outro = self._criar_roteiro(product_kind='proprio', product_origin='uneworld')
        self.assertEqual(self._custos(outro), ['ZZ Só produto próprio', 'ZZ Vale para todos'])

    def test_taxa_desligada_nao_entra(self):
        self._taxa('ZZ Suspensa', is_active=False)
        it = self._criar_roteiro()
        self.assertEqual(self._custos(it), [])

    # ── como o custo nasce ──
    def test_a_taxa_cai_na_ABA_TAXAS_e_e_cobrada_a_parte(self):
        """O padrão: taxa é taxa — vai para a aba Taxas (`is_fee`), fica fora do
        preço net e vira valor separado na coluna Taxas da acomodação. Nascendo
        como custo comum, ela caía na aba Terrestre, que não é o lugar dela."""
        self._taxa('ZZ Emissão', unit_value=Decimal('120.50'), currency='USD', cost_type='group',
                   rateio_rule='base', supplier='ZZ Fornecedor')
        it = self._criar_roteiro()
        c = it.cost_items.get()
        self.assertTrue(c.is_fee, 'a taxa padrão nasce na aba Taxas')
        self.assertEqual(c.fee_capacities, [], 'vale para todas as acomodações até alguém escolher no roteiro')
        self.assertEqual((c.unit_value, c.currency, c.cost_type, c.rateio_rule, c.supplier),
                         (Decimal('120.500000'), 'USD', 'group', 'base', 'ZZ Fornecedor'))
        self.assertEqual(c.category, 'Taxas')
        self.assertTrue(c.is_active)
        # Nada de escopo: o roteiro novo não tem saída, acomodação nem cabine.
        self.assertEqual((c.flight_departure_id, c.accommodation_type_id, c.ship_cabin_id), (None, None, None))

    def test_quem_quiser_dentro_do_preco_desliga_a_chave(self):
        self._taxa('ZZ Dentro do preço', is_fee=False, category='Seguro')
        it = self._criar_roteiro()
        c = it.cost_items.get()
        self.assertFalse(c.is_fee, 'desligada, ela é um custo comum')
        self.assertTrue(c.included_in_price, 'e entra no preço de venda')
        self.assertEqual(c.category, 'Seguro')

    def test_por_pessoa_nao_rateia(self):
        """'Por pessoa' já é por passageiro — rateio é coisa de custo do grupo."""
        self._taxa('ZZ Por pessoa', cost_type='per_person', rateio_rule='base')
        it = self._criar_roteiro()
        self.assertEqual(it.cost_items.get().rateio_rule, 'none')

    # ── o que NÃO acontece ──
    def test_mexer_no_cadastro_nao_mexe_no_roteiro_ja_criado(self):
        taxa = self._taxa('ZZ Serviço', unit_value=Decimal('50'))
        it = self._criar_roteiro()
        taxa.unit_value = Decimal('999')
        taxa.name = 'ZZ Serviço novo'
        taxa.save()
        c = it.cost_items.get()
        self.assertEqual((c.description, c.unit_value), ('ZZ Serviço', Decimal('50.000000')),
                         'o custo do roteiro é o que foi cotado para aquela viagem')

    def test_duplicar_roteiro_nao_soma_as_taxas_de_novo(self):
        self._taxa('ZZ Serviço')
        it = self._criar_roteiro()
        r = self.client.post(f'/api/itineraries/{it.id}/duplicate/', {'name': 'ZZ Cópia'}, format='json')
        self.assertIn(r.status_code, (200, 201), r.data)
        copia = Itinerary.objects.get(pk=r.data['id'])
        self.assertEqual(self._custos(copia), ['ZZ Serviço'], 'a cópia traz os custos da origem, sem repetir')


class ApiDaTaxaPadraoTest(APITestCase):
    """O cadastro em si: a API recusa classificação que o roteiro não conhece —
    guardada, ela viraria um filtro que nunca casa e a taxa sumiria sem aviso."""

    def setUp(self):
        User = get_user_model()
        self.client.force_authenticate(User.objects.create_superuser('zz_taxa2@teste.local', 'x'))

    def test_cria_e_lista(self):
        r = self.client.post('/api/config/itinerary-fees/',
                             {'name': 'ZZ Taxa de serviço', 'unit_value': '80', 'category': 'Taxas',
                              'product_kinds': ['proprio'], 'product_origins': []}, format='json')
        self.assertEqual(r.status_code, 201, r.data)
        r = self.client.get('/api/config/itinerary-fees/')
        self.assertEqual([t['name'] for t in r.data], ['ZZ Taxa de serviço'])

    def test_modalidade_desconhecida_e_recusada(self):
        r = self.client.post('/api/config/itinerary-fees/',
                             {'name': 'ZZ X', 'unit_value': '1', 'product_kinds': ['produto_unico']}, format='json')
        self.assertEqual(r.status_code, 400, r.data)

    def test_nome_em_branco_e_recusado(self):
        r = self.client.post('/api/config/itinerary-fees/', {'name': '   ', 'unit_value': '1'}, format='json')
        self.assertEqual(r.status_code, 400, r.data)
