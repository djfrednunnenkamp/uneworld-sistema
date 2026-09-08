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
    def test_o_sistema_sabe_que_esta_em_teste_mesmo_lancado_de_outro_jeito(self):
        """`settings.TESTING` olha o `argv` e serve para o caso comum; a resposta
        que vale é a de `em_teste()`, que olha o AMBIENTE (o banco de teste e o
        outbox montado pelo runner). Foi por confiar só no argv que a primeira
        versão desta trava deixou 49 e-mails saírem numa execução lançada por um
        script."""
        from core.testing import em_teste
        self.assertTrue(em_teste())
        with patch.object(settings, 'TESTING', False):
            self.assertTrue(em_teste(), 'sem o argv, o ambiente ainda tem que denunciar o teste')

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


class SandboxFilhoTambemSabeTest(TestCase):
    """O sandbox dos scripts de câmbio nasce em outro PROCESSO (`spawn`): lá não
    existe o ambiente de teste do Django, e a trava do processo pai não alcança.
    Um script que buscasse cotação sairia para a internet de dentro da suíte."""

    def test_o_carimbo_de_teste_vale_no_processo_filho(self):
        import os
        from core.testing import em_teste, VARIAVEL_DE_TESTE
        from django.conf import settings as cfg
        from django.core import mail

        # Simula o filho: sem argv de teste, sem outbox, sem banco de teste e sem
        # o carimbo (que outro teste desta suíte pode ter deixado no ambiente).
        outbox = getattr(mail, 'outbox', None)
        carimbo = os.environ.pop(VARIAVEL_DE_TESTE, None)
        try:
            if outbox is not None:
                del mail.outbox
            with patch.object(cfg, 'TESTING', False), \
                 patch('django.db.connection.settings_dict', {'NAME': '/var/lib/db.sqlite3'}):
                self.assertFalse(em_teste(), 'sem nenhum sinal, o filho não teria como saber')
                os.environ[VARIAVEL_DE_TESTE] = '1'
                try:
                    self.assertTrue(em_teste(), 'com o carimbo, o filho sabe que está em teste')
                finally:
                    os.environ.pop(VARIAVEL_DE_TESTE, None)
        finally:
            if outbox is not None:
                mail.outbox = outbox
            if carimbo is not None:
                os.environ[VARIAVEL_DE_TESTE] = carimbo

    def test_o_sandbox_carimba_o_ambiente_antes_de_criar_o_filho(self):
        import os
        from core.testing import VARIAVEL_DE_TESTE
        from config_api.exchange_runner import run_script
        os.environ.pop(VARIAVEL_DE_TESTE, None)
        ok, payload, _ = run_script('result = 5.55')
        self.assertTrue(ok, payload)
        self.assertEqual(os.environ.get(VARIAVEL_DE_TESTE), '1',
                         'o sandbox tem que carimbar o ambiente antes de abrir o processo filho')
