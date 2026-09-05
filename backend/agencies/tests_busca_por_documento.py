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
