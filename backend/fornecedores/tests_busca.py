"""Procurar fornecedor por QUALQUER dado do cadastro.

Pedido do Fred (30/09/2026): a busca das listas passou a varrer todo o cadastro
— "qualquer dado ali deles, que seja um dado mais individual". A tela filtra no
navegador, então o que importa lá é o payload; aqui o que se trava é a busca do
SERVIDOR (o seletor de fornecedor do pop-up de custo, o filtro do Log), que
precisa achar pelos mesmos campos. Quando as duas discordam, o sintoma é o pior
possível: o mesmo termo acha numa tela e não acha na outra.
"""
from django.contrib.auth.models import User
from rest_framework.test import APITestCase

from fornecedores import views as _views  # noqa: F401 — registra o unaccent do SQLite
from users_api.models import UserPermissions
from .models import Fornecedor

BASE = '/api/fornecedores/'


class BuscaDeFornecedor(APITestCase):
    def setUp(self):
        u = User.objects.create_user('op', password='pw12345678')
        UserPermissions.objects.update_or_create(user=u, defaults={'fornecedores_view': True})
        self.client.force_authenticate(user=u)
        self.cia = Fornecedor.objects.create(
            name='LATAM Airlines', company_name='LATAM Airlines Brasil S.A.',
            category='aerea', airline_abbr='LA', cnpj='02012862000160',
            supplier_network='Grupo LATAM', cost_category='Aéreo',
            city='São Paulo', country='Brasil')
        # `person_type='fisica'` não é detalhe: o modelo LIMPA o CPF de quem é
        # pessoa jurídica (o padrão), então sem isto o cadastro nasce sem
        # documento e o teste testaria o vazio.
        self.guia = Fornecedor.objects.create(
            name='José Guia Local', category='guia', person_type='fisica',
            cpf='11122233396', cost_category='Guia', city='Lisboa', country='Portugal')

    def _buscar(self, termo, param='search'):
        r = self.client.get(BASE, {param: termo})
        self.assertEqual(r.status_code, 200, r.content[:300])
        linhas = r.json()
        return [f['id'] for f in (linhas['results'] if isinstance(linhas, dict) else linhas)]

    def test_nome_e_razao_social(self):
        self.assertIn(self.cia.id, self._buscar('latam'))
        self.assertIn(self.cia.id, self._buscar('airlines brasil'))

    def test_cnpj_com_e_sem_pontuacao(self):
        """A coluna guarda só os dígitos; a tela mostra formatado. As duas formas
        têm de achar — ninguém sabe qual delas está no banco."""
        self.assertIn(self.cia.id, self._buscar('02012862000160'))
        self.assertIn(self.cia.id, self._buscar('02.012.862/0001-60'))
        self.assertIn(self.cia.id, self._buscar('02012862'))

    def test_cpf_do_fornecedor_pessoa_fisica(self):
        ids = self._buscar('111.222.333-96')
        self.assertIn(self.guia.id, ids)
        self.assertNotIn(self.cia.id, ids)

    def test_rede_do_fornecedor(self):
        ids = self._buscar('grupo latam')
        self.assertIn(self.cia.id, ids)
        self.assertNotIn(self.guia.id, ids)

    def test_categoria_de_custo(self):
        """"Aéreo" com acento é achado por "aereo" — é como se digita."""
        self.assertIn(self.cia.id, self._buscar('aereo'))

    def test_cidade_e_pais(self):
        self.assertIn(self.cia.id, self._buscar('sao paulo'))
        ids = self._buscar('portugal')
        self.assertIn(self.guia.id, ids)
        self.assertNotIn(self.cia.id, ids)

    def test_o_seletor_acha_pelos_mesmos_campos(self):
        """`?q=` é o parâmetro do seletor; a regra de busca é a mesma."""
        self.assertIn(self.cia.id, self._buscar('grupo latam', param='q'))
        self.assertIn(self.cia.id, self._buscar('02012862', param='q'))

    def test_quem_nao_casa_fica_de_fora(self):
        self.assertEqual(self._buscar('xilofone submarino'), [])

    def test_a_listagem_manda_os_campos_que_a_busca_da_tela_usa(self):
        """A busca da TELA é client-side: ela só acha pelo que chega no payload."""
        linha = next(f for f in self._buscar_linhas() if f['id'] == self.cia.id)
        for campo in ('name', 'company_name', 'document_display', 'cpf_display',
                      'cnpj_display', 'cpf', 'cnpj', 'category', 'category_label',
                      'cost_category', 'airline_abbr', 'supplier_network',
                      'city', 'country', 'status'):
            self.assertIn(campo, linha, f'a listagem de fornecedores parou de mandar "{campo}"')

    def _buscar_linhas(self):
        r = self.client.get(BASE)
        self.assertEqual(r.status_code, 200)
        linhas = r.json()
        return linhas['results'] if isinstance(linhas, dict) else linhas
