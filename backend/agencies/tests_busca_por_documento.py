"""Procurar agência pelo CNPJ digitado só com números.

O cadastro guarda o CNPJ formatado ("93.553.980/0001-30"), mas ninguém digita
os pontos numa caixa de busca. Sem a regra de `search_number_fields` a tela
respondia "nenhuma agência encontrada" para o documento certo.
"""
from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase

from agencies import views as _views  # noqa: F401 — importa core.search (registra unaccent no SQLite antes do banco de teste abrir)
from agencies.models import Agency


class BuscaDeAgenciaPorDocumento(APITestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.user = User.objects.create_user(username='op', password='x', is_superuser=True, is_staff=True)
        cls.uneworld = Agency.objects.create(
            name='uu', company_name='UNEWORLD VIAGENS E TURISMO LTDA',
            cnpj='93.553.980/0001-30', phone='(41) 99999-1234', status='ativa')
        cls.outra = Agency.objects.create(
            name='MILVIAGENS', company_name='MILENA FRASSON RONCATO', status='ativa')

    def setUp(self):
        self.client.force_authenticate(self.user)

    def _buscar(self, termo):
        r = self.client.get('/api/agencies/', {'search': termo, 'para': 'seletor'})
        self.assertEqual(r.status_code, 200)
        return [a['id'] for a in (r.data.get('results') if isinstance(r.data, dict) else r.data)]

    def test_cnpj_com_pontuacao(self):
        self.assertIn(self.uneworld.id, self._buscar('93.553.980/0001-30'))

    def test_cnpj_so_numeros(self):
        self.assertIn(self.uneworld.id, self._buscar('93553980000130'))

    def test_pedaco_do_cnpj_so_numeros(self):
        ids = self._buscar('93553980')
        self.assertIn(self.uneworld.id, ids)
        self.assertNotIn(self.outra.id, ids)

    def test_razao_social(self):
        """Quem procura "Milena" está procurando a MILVIAGENS — é a razão social."""
        self.assertIn(self.outra.id, self._buscar('milena'))

    def test_nome_fantasia(self):
        self.assertIn(self.outra.id, self._buscar('milviagens'))

    def test_telefone_so_numeros(self):
        """Vale para todo campo com máscara, não só o CNPJ: o telefone guardado
        como "(41) 99999-1234" é achado por "4199999"."""
        self.assertIn(self.uneworld.id, self._buscar('4199999'))

    # ── O resto do cadastro, a partir de 30/09/2026 ──────────────────────────
    # Pedido do Fred: procurar agência por "qualquer dado ali deles, que seja um
    # dado mais individual". A tela passou a varrer todo o cadastro; o servidor
    # tem de varrer os mesmos campos, senão o mesmo termo acha na lista de
    # Agências e não acha no seletor da reserva.
    def test_responsavel_e_o_dado_individual_da_empresa(self):
        """O nome da PESSOA com quem se fala — é por ele que se procura quando o
        nome da agência não vem à cabeça."""
        self.uneworld.responsible = 'Carlos Eduardo Prado'
        self.uneworld.save(update_fields=['responsible'])
        ids = self._buscar('carlos eduardo')
        self.assertIn(self.uneworld.id, ids)
        self.assertNotIn(self.outra.id, ids)

    def test_cidade_e_estado(self):
        self.uneworld.city, self.uneworld.state = 'Caxias do Sul', 'RS'
        self.uneworld.save(update_fields=['city', 'state'])
        self.assertIn(self.uneworld.id, self._buscar('caxias do sul'))
        # sem acento também, que é como se digita
        self.assertIn(self.uneworld.id, self._buscar('CAXIAS'))

    def test_site(self):
        self.uneworld.website = 'www.uneworld.com.br'
        self.uneworld.save(update_fields=['website'])
        self.assertIn(self.uneworld.id, self._buscar('uneworld.com.br'))

    def test_agencia_pessoa_fisica_acha_pelo_cpf_e_pelo_sobrenome(self):
        """Agência pessoa física é uma PESSOA: tem CPF e sobrenome."""
        pf = Agency.objects.create(name='Joana', last_name='Lima', person_type='fisica',
                                   cpf='069.309.480-04', status='ativa')
        self.assertIn(pf.id, self._buscar('lima'))
        self.assertIn(pf.id, self._buscar('06930948004'))
        self.assertIn(pf.id, self._buscar('069.309.480-04'))

    def test_a_listagem_manda_os_campos_que_a_busca_da_tela_usa(self):
        """A busca da TELA é client-side: ela só acha pelo que chega no payload.
        Se um destes campos sair da listagem, a busca do navegador emudece para
        ele sem ninguém perceber."""
        r = self.client.get('/api/agencies/')
        self.assertEqual(r.status_code, 200)
        linha = (r.data.get('results') if isinstance(r.data, dict) else r.data)[0]
        for campo in ('name', 'last_name', 'company_name', 'display_name', 'email',
                      'cnpj', 'cpf', 'phone', 'mobile', 'responsible', 'website',
                      'city', 'state', 'status', 'commission_rate', 'person_type',
                      'agency_type', 'promoter_name'):
            self.assertIn(campo, linha, f'a listagem de agências parou de mandar "{campo}"')
