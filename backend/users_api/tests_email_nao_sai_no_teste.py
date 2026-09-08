"""A suíte de testes não manda e-mail de verdade.

O runner do Django troca o backend de e-mail DELE por um de memória — e é por
isso que ninguém percebeu: o envio transacional deste sistema não passa por ali,
ele chama a API do Resend por HTTP. Com a chave de produção no `.env`, rodar
`manage.py test` mandava convite DE VERDADE para os endereços escritos nos
testes; um deles é real (`operacional02@uneworld.com.br`, do teste que prova que
o e-mail pertence ao CARGO e não à pessoa), e essa caixa recebeu um convite a
cada execução da suíte. No Log de E-mails não aparecia nada: a linha era gravada
no banco de TESTE, que é destruído no fim.
"""
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APITestCase

from agenda.models import EmailLog
from users_api.email_service import _send
from users_api.models import UserPermissions


class EnvioBloqueadoNoTesteTest(TestCase):
    def test_a_bandeira_de_teste_esta_ligada_aqui(self):
        self.assertTrue(settings.TESTING, 'settings.TESTING tem que ser True rodando a suíte')

    def test_nenhum_e_mail_sai_pelo_resend_durante_os_testes(self):
        with patch('users_api.email_service._send_via_resend') as resend, \
             patch('users_api.email_service._send_via_smtp') as smtp:
            ok = _send('operacional02@uneworld.com.br', 'Convite', '<p>oi</p>', 'invite')
        self.assertTrue(ok)
        resend.assert_not_called()
        smtp.assert_not_called()

    def test_o_registro_diz_que_foi_simulado(self):
        _send('alguem@uneworld.com.br', 'Convite', '<p>oi</p>', 'invite')
        log = EmailLog.objects.order_by('-id').first()
        self.assertIsNotNone(log)
        self.assertIn('[TESTE, não enviado]', log.subject)


class CriarUsuarioNaoEscreveParaNinguemTest(APITestCase):
    """O caminho real que disparava os convites: criar usuário sempre convida."""

    def setUp(self):
        admin = User.objects.create_user('adm', 'adm@x.com', 'Sx7!kdue92Lm')
        admin.is_superuser = admin.is_staff = True
        admin.save()
        UserPermissions.objects.get_or_create(user=admin)
        self.client.force_authenticate(admin)

    def test_criar_usuario_com_endereco_real_nao_manda_nada(self):
        with patch('users_api.email_service._send_via_resend') as resend:
            r = self.client.post('/api/users/create/',
                                 {'email': 'operacional02@uneworld.com.br',
                                  'first_name': 'Fulano', 'cpf': '529.982.247-25'}, format='json')
        self.assertEqual(r.status_code, 201, r.data)
        resend.assert_not_called()


class ServicoExternoBloqueadoTest(TestCase):
    """A mesma trava vale para o outro serviço externo com credencial de verdade
    no `.env`: a assinatura digital. Criar documento lá manda e-mail/WhatsApp
    para os signatários e consome cota do plano."""

    def test_autentique_recusa_falar_com_a_api_durante_os_testes(self):
        from contracts import autentique
        with self.assertRaises(autentique.AutentiqueError) as e:
            autentique._graphql('query { me { id } }', {})
        self.assertIn('bloqueada na suíte de testes', str(e.exception))

    def test_o_segundo_servico_de_email_tambem_esta_travado(self):
        from agenda import email_service as agenda_email
        with patch('agenda.email_service._send_via_resend') as resend, \
             patch('agenda.email_service._send_via_smtp') as smtp:
            ok = agenda_email._send('alguem@uneworld.com.br', 'Resumo do dia', '<p>oi</p>', 'digest')
        self.assertTrue(ok)
        resend.assert_not_called()
        smtp.assert_not_called()
