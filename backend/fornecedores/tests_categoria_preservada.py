"""O "tipo" do fornecedor saiu do formulário — mas não pode sumir do cadastro.

A tela de fornecedor passou a ter UMA categoria só, a de custo (é ela que diz
onde o dinheiro entra no roteiro). O campo antigo (`category`: Hotel, Operadora,
Cia Aérea) continua no banco, guardando o que já foi preenchido e servindo de
palpite para quem ainda não tem categoria de custo. Como a tela salva com PUT,
este teste trava o que isso significa: salvar sem mandar o campo NÃO o apaga.
"""
from django.contrib.auth.models import User
from rest_framework.test import APITestCase

from .models import Fornecedor


class CategoriaAntigaPreservadaTest(APITestCase):
    def setUp(self):
        self.user = User.objects.create_superuser('chefe', 'chefe@x.com', 'Senha!2345')
        self.client.force_authenticate(self.user)
        self.forn = Fornecedor.objects.create(name='Hotel Alfa', category='hotel', cost_category='Hospedagem')

    def test_put_sem_a_categoria_antiga_nao_apaga(self):
        r = self.client.put(f'/api/fornecedores/{self.forn.id}/',
                            {'name': 'Hotel Alfa', 'status': 'ativo', 'cost_category': 'Hospedagem'},
                            format='json')
        self.assertEqual(r.status_code, 200, r.content[:300])
        self.forn.refresh_from_db()
        self.assertEqual(self.forn.category, 'hotel', 'o tipo antigo tem de sobreviver ao salvar pela tela nova')
        self.assertEqual(self.forn.cost_category, 'Hospedagem')

    def test_a_categoria_de_custo_continua_editavel(self):
        r = self.client.put(f'/api/fornecedores/{self.forn.id}/',
                            {'name': 'Hotel Alfa', 'status': 'ativo', 'cost_category': 'Operação'},
                            format='json')
        self.assertEqual(r.status_code, 200, r.content[:300])
        self.forn.refresh_from_db()
        self.assertEqual(self.forn.cost_category, 'Operação')

    def test_cadastro_novo_nasce_sem_o_tipo_antigo(self):
        r = self.client.post('/api/fornecedores/',
                             {'name': 'Receptivo Beta', 'status': 'ativo', 'cost_category': 'Receptivo'},
                             format='json')
        self.assertEqual(r.status_code, 201, r.content[:300])
        novo = Fornecedor.objects.get(name='Receptivo Beta')
        self.assertEqual(novo.category, '')
        self.assertEqual(novo.cost_category, 'Receptivo')
