"""VOLTAR PARA O RASCUNHO QUE EU MESMO DEIXEI PELA METADE.

Relato do Fred (01/10/2026): *"eu crio uma pessoa, não termino o cadastro, ele
vai pro meu rascunho; aí eu clico para adicionar uma nova, boto o CPF dele e
ele me deixa criar um novo. Ele tem que me deixar entrar de volta no meu
rascunho e continuar o cadastro daí"*.

POR QUE ACONTECIA: o cadastro novo salva sozinho como rascunho, e a conferência
de CPF ignora rascunhos DE PROPÓSITO — eles ficam de fora do índice único
porque meio cadastro não pode travar o cadastro de verdade. Então o mesmo CPF
passava batido e nascia o segundo registro da mesma pessoa, com o primeiro
preso na aba Rascunhos para sempre.

E O LIMITE, que é a outra metade do pedido: *"se uma pessoa criar o rascunho e
outra pessoa for fazer o cadastro de fato, o rascunho não passa pro outro"*.
Rascunho é privado de quem o criou — listar, abrir, editar e descartar já eram.
"""
from django.contrib.auth.models import User
from rest_framework.test import APITestCase

from agencies.models import Agency
from passengers.models import Passenger
from users_api.models import UserPermissions

CPF = '069.309.480-04'
SO_DIGITOS = '06930948004'


def operador(username):
    u = User.objects.create_user(username, f'{username}@x.com', 'pw12345678',
                                 is_staff=True, is_superuser=True)
    UserPermissions.objects.get_or_create(user=u)
    return u


class MeuRascunhoVoltaTest(APITestCase):
    def setUp(self):
        self.eu = operador('eu')
        self.client.force_authenticate(self.eu)

    def checar(self, cpf=CPF, claim=True):
        params = {'cpf': cpf}
        if claim:
            params['claim'] = 1
        r = self.client.get('/api/passengers/check-cpf/', params)
        self.assertEqual(r.status_code, 200, r.content[:300])
        return r.data

    def test_o_meu_rascunho_e_oferecido_para_continuar(self):
        p = Passenger.objects.create(first_name='ANA', cpf=CPF, status='rascunho', created_by=self.eu)
        d = self.checar()
        self.assertTrue(d['exists'])
        self.assertTrue(d['draft'], 'sem a marca, a tela abre um cadastro novo')
        self.assertEqual(d['id'], p.id)

    def test_a_grafia_do_CPF_nao_esconde_o_rascunho(self):
        """O campo guarda o que foi digitado, e ninguém digita igual duas vezes."""
        p = Passenger.objects.create(first_name='ANA', cpf=SO_DIGITOS, status='rascunho', created_by=self.eu)
        self.assertEqual(self.checar(cpf=CPF)['id'], p.id)
        q = Passenger.objects.create(first_name='BIA', cpf='111.222.333-96', status='rascunho', created_by=self.eu)
        self.assertEqual(self.checar(cpf='11122233396')['id'], q.id)

    def test_rascunho_de_OUTRA_pessoa_nao_aparece(self):
        """O pedido explícito do Fred: quem não é o dono cadastra do zero."""
        colega = operador('colega')
        Passenger.objects.create(first_name='ANA', cpf=CPF, status='rascunho', created_by=colega)
        d = self.checar()
        self.assertFalse(d['exists'])
        self.assertNotIn('id', d, 'o rascunho do colega não pode nem vazar o id')

    def test_rascunho_sem_dono_nao_e_de_ninguem(self):
        """Importação e migração criam linha sem `created_by`."""
        Passenger.objects.create(first_name='ANA', cpf=CPF, status='rascunho')
        self.assertFalse(self.checar()['exists'])

    def test_a_ficha_VIVA_vence_o_meu_rascunho(self):
        """Cadastro de verdade tem histórico; o rascunho é só o que não terminei."""
        viva = Passenger.objects.create(first_name='ANA', last_name='SILVA', cpf=CPF, status='active')
        Passenger.objects.create(first_name='ANA', cpf=CPF, status='rascunho', created_by=self.eu)
        d = self.checar()
        self.assertEqual(d['id'], viva.id)
        self.assertNotIn('draft', d)

    def test_a_ficha_NA_LIXEIRA_tambem_vence(self):
        """Reativar quem já existe traz documentos, viagens e histórico de volta."""
        morta = Passenger.objects.create(first_name='ANA', cpf=CPF, status='active', is_deleted=True)
        Passenger.objects.create(first_name='ANA', cpf=CPF, status='rascunho', created_by=self.eu)
        d = self.checar()
        self.assertEqual(d['id'], morta.id)
        self.assertTrue(d['deleted'])
        self.assertNotIn('draft', d)

    def test_sem_rascunho_nenhum_a_resposta_continua_sendo_nao_existe(self):
        self.assertFalse(self.checar()['exists'])


class RascunhoDeAgenciaNaoAtrapalhaOClaimTest(APITestCase):
    """Usuário de agência: o cadastro de OUTRA agência continua vindo primeiro.

    Associar a ficha que já existe é melhor do que continuar um rascunho: ela
    tem histórico, e o rascunho continua na aba Rascunhos para ser descartado.
    """

    def setUp(self):
        from agencies.models import AgencyMember
        self.ag = Agency.objects.create(name='Minha', status='active')
        self.eu = User.objects.create_user('ag', 'ag@x.com', 'pw12345678')
        perms, _ = UserPermissions.objects.get_or_create(user=self.eu)
        perms.passengers_view = True
        perms.passengers_edit = True
        perms.save()
        AgencyMember.objects.create(agency=self.ag, user=self.eu)
        self.client.force_authenticate(self.eu)

    def test_a_ficha_de_outra_agencia_vence_o_meu_rascunho(self):
        outra = Agency.objects.create(name='Outra', status='active')
        viva = Passenger.objects.create(first_name='ANA', cpf=CPF, status='active')
        viva.agencies.add(outra)
        Passenger.objects.create(first_name='ANA', cpf=CPF, status='rascunho', created_by=self.eu)
        r = self.client.get('/api/passengers/check-cpf/', {'cpf': CPF, 'claim': 1})
        self.assertEqual(r.status_code, 200, r.content[:300])
        self.assertEqual(r.data['id'], viva.id)
        self.assertTrue(r.data.get('can_claim'))

    def test_sem_ficha_nenhuma_o_meu_rascunho_volta(self):
        p = Passenger.objects.create(first_name='ANA', cpf=CPF, status='rascunho', created_by=self.eu)
        r = self.client.get('/api/passengers/check-cpf/', {'cpf': CPF, 'claim': 1})
        self.assertEqual(r.status_code, 200, r.content[:300])
        self.assertTrue(r.data.get('draft'))
        self.assertEqual(r.data['id'], p.id)
