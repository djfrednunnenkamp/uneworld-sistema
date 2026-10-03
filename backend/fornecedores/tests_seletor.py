"""O seletor de fornecedor buscando no SERVIDOR (`?para=seletor`).

A listagem inteira manda dezoito colunas por fornecedor só para o pop-up
desenhar um nome. `?para=seletor` devolve o essencial (id, nome, identificador)
e aceita `?q=` além do `?search=` de sempre — é assim que o front deixa de
baixar o catálogo para filtrar no navegador.
"""
from django.contrib.auth.models import User
from rest_framework.test import APITestCase

from users_api.models import UserPermissions
from .models import Fornecedor

BASE = '/api/fornecedores/'


class SeletorDeFornecedorTests(APITestCase):
    def setUp(self):
        u = User.objects.create_user('op', password='pw12345678')
        UserPermissions.objects.update_or_create(user=u, defaults={'fornecedores_view': True})
        self.client.force_authenticate(user=u)
        self.hotel = Fornecedor.objects.create(name='Hotel Águia', category='hotel',
                                               company_name='Águia Hotelaria LTDA',
                                               cnpj='93553980000130', cost_category='Hospedagem')
        self.cia = Fornecedor.objects.create(name='Latam', category='aerea', airline_abbr='LA')

    def _linhas(self, **params):
        r = self.client.get(BASE, {'para': 'seletor', **params})
        self.assertEqual(r.status_code, 200, r.content[:300])
        return r.json()['results']

    def test_a_linha_do_seletor_e_enxuta(self):
        linha = next(f for f in self._linhas() if f['id'] == self.hotel.id)
        # `tipo` entrou em 02/10/2026: o LEAD aparece no seletor marcado, e quem
        # lança um custo precisa ver que aquele contato ainda não é fornecedor de
        # verdade sem ter de abrir o cadastro.
        self.assertEqual(set(linha), {'id', 'name', 'company_name', 'document_display',
                                      'airline_abbr', 'cost_category', 'tipo'})
        self.assertEqual(linha['name'], 'Hotel Águia')
        self.assertTrue(linha['document_display'])

    def test_o_seletor_nao_carrega_as_colunas_da_listagem(self):
        """Cidade, país, status e as datas de exclusão são da TELA de
        fornecedores; no seletor são peso puro."""
        linha = self._linhas()[0]
        for campo in ('city', 'country', 'status', 'is_deleted', 'deleted_at', 'category_label'):
            self.assertNotIn(campo, linha)

    def test_a_categoria_de_custo_continua_vindo(self):
        """O pop-up de custo do roteiro puxa dela a categoria ao escolher o
        fornecedor — trocar a listagem pelo seletor não pode perder isso."""
        linha = next(f for f in self._linhas() if f['id'] == self.hotel.id)
        self.assertEqual(linha['cost_category'], 'Hospedagem')

    def test_busca_por_q_ignorando_acento(self):
        ids = {f['id'] for f in self._linhas(q='aguia')}
        self.assertEqual(ids, {self.hotel.id})

    def test_q_acha_pela_razao_social(self):
        self.assertEqual({f['id'] for f in self._linhas(q='hotelaria')}, {self.hotel.id})

    def test_search_continua_valendo(self):
        self.assertEqual({f['id'] for f in self._linhas(search='latam')}, {self.cia.id})

    def test_q_tambem_vale_na_listagem_normal(self):
        """O `q` é do FILTRO, não do seletor: quem já usa a listagem cheia
        também pode buscar no servidor."""
        r = self.client.get(BASE, {'q': 'latam'})
        self.assertEqual(r.status_code, 200)
        self.assertEqual([f['id'] for f in r.json()['results']], [self.cia.id])

    def test_a_resposta_e_paginada(self):
        r = self.client.get(BASE, {'para': 'seletor', 'page_size': 1})
        corpo = r.json()
        self.assertEqual(corpo['count'], 2)
        self.assertEqual(len(corpo['results']), 1)

    def test_a_listagem_normal_continua_com_as_colunas_da_tela(self):
        """A regra de ouro: `?para=seletor` é um caminho NOVO, ninguém perde o
        que já recebia."""
        linha = self.client.get(BASE).json()['results'][0]
        for campo in ('city', 'country', 'status', 'category_label', 'is_deleted'):
            self.assertIn(campo, linha)

    def test_sem_permissao_nao_ve_nem_pelo_seletor(self):
        outro = User.objects.create_user('curioso', password='pw12345678')
        UserPermissions.objects.update_or_create(user=outro, defaults={})
        self.client.force_authenticate(user=outro)
        self.assertEqual(self.client.get(BASE, {'para': 'seletor'}).status_code, 403)
