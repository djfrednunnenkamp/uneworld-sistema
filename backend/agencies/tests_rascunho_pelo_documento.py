"""VOLTAR PARA O RASCUNHO DE AGÊNCIA QUE EU MESMO DEIXEI PELA METADE.

O gêmeo de `passengers/tests_rascunho_pelo_cpf.py`, pelo mesmo relato do Fred
(01/10/2026): o cadastro novo salva sozinho como rascunho, e quem fechava a aba
no meio voltava pelo "Nova agência", digitava o mesmo documento e começava do
ZERO — deixando um cadastro pela metade preso na aba Rascunhos para sempre.

Dois defeitos no mesmo lugar:
  · a conferência ignorava rascunhos (eles ficam de fora de propósito, porque
    meio cadastro não pode travar o cadastro de verdade);
  · ela só olhava a coluna `cnpj`, então a agência PESSOA FÍSICA — cujo
    documento mora em `cpf` — passava batida pela conferência inteira.

E o limite: o rascunho é privado de quem o criou. Quem não é o dono cadastra do
zero, e nem o id do rascunho alheio escapa.
"""
from django.contrib.auth.models import User
from rest_framework.test import APITestCase

from agencies.models import Agency
from users_api.models import UserPermissions

CNPJ = '12.345.678/0001-95'
CPF = '069.309.480-04'


def operador(username):
    u = User.objects.create_user(username, f'{username}@x.com', 'pw12345678',
                                 is_staff=True, is_superuser=True)
    UserPermissions.objects.get_or_create(user=u)
    return u


class MeuRascunhoDeAgenciaVoltaTest(APITestCase):
    def setUp(self):
        self.eu = operador('eu')
        self.client.force_authenticate(self.eu)

    def checar(self, doc):
        r = self.client.get('/api/agencies/check-cnpj/', {'cnpj': doc})
        self.assertEqual(r.status_code, 200, r.content[:300])
        return r.data

    def test_o_meu_rascunho_e_oferecido_para_continuar(self):
        a = Agency.objects.create(name='MINHA', cnpj=CNPJ, status='rascunho', created_by=self.eu)
        d = self.checar(CNPJ)
        self.assertTrue(d['exists'])
        self.assertTrue(d['draft'], 'sem a marca, a tela abre um cadastro novo')
        self.assertEqual(d['id'], a.id)

    def test_a_agencia_PESSOA_FISICA_tambem_e_encontrada(self):
        """O documento dela mora em `cpf`; procurar só no `cnpj` a escondia."""
        a = Agency.objects.create(name='EU MESMO', person_type='fisica', cpf=CPF,
                                  status='rascunho', created_by=self.eu)
        self.assertEqual(self.checar(CPF)['id'], a.id)

    def test_a_grafia_do_documento_nao_esconde_o_rascunho(self):
        a = Agency.objects.create(name='MINHA', cnpj='12345678000195',
                                  status='rascunho', created_by=self.eu)
        self.assertEqual(self.checar(CNPJ)['id'], a.id)

    def test_rascunho_de_OUTRA_pessoa_nao_aparece(self):
        colega = operador('colega')
        Agency.objects.create(name='DELE', cnpj=CNPJ, status='rascunho', created_by=colega)
        d = self.checar(CNPJ)
        self.assertFalse(d['exists'])
        self.assertNotIn('id', d, 'o rascunho do colega não pode nem vazar o id')

    def test_a_agencia_VIVA_vence_o_meu_rascunho(self):
        viva = Agency.objects.create(name='DE VERDADE', cnpj=CNPJ, status='active')
        Agency.objects.create(name='MINHA', cnpj=CNPJ, status='rascunho', created_by=self.eu)
        d = self.checar(CNPJ)
        self.assertEqual(d['id'], viva.id)
        self.assertNotIn('draft', d)

    def test_agencia_viva_PESSOA_FISICA_tambem_e_duplicata(self):
        """O defeito antigo em cheio: o mesmo CPF entrava duas vezes, calado."""
        viva = Agency.objects.create(name='EU MESMO', person_type='fisica', cpf=CPF, status='active')
        d = self.checar(CPF)
        self.assertTrue(d['exists'])
        self.assertEqual(d['id'], viva.id)

    def test_documento_que_nao_e_de_ninguem_continua_livre(self):
        self.assertFalse(self.checar(CNPJ)['exists'])

    def test_sem_documento_a_porta_recusa(self):
        r = self.client.get('/api/agencies/check-cnpj/', {'cnpj': '  '})
        self.assertEqual(r.status_code, 400)
