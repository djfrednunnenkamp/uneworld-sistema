"""Testes da autenticação em duas etapas.

O que estes testes protegem, em uma frase: **senha certa não é entrada** quando
a conta tem segundo fator. Tudo o mais aqui é consequência disso — o desafio não
abre endpoint, o código não serve duas vezes, o código de recuperação some ao
ser usado, e nada disso aparece em serializer ou resposta.

Os códigos são gerados com a MESMA biblioteca do servidor (pyotp), como manda a
especificação: nada de bypass no código de produção para o teste conseguir
entrar.
"""
import time
from datetime import timedelta
from unittest.mock import patch

import pyotp
from django.contrib.auth.models import User
from django.core.cache import cache
from django.conf import settings
from django.test import TestCase, override_settings
from django.utils import timezone
from django.urls import reverse
from rest_framework.test import APIClient

from . import twofa
from .models import TwoFactorConfig, TwoFactorRecoveryCode

SENHA = 'Senha-Muito-Forte-123'


class Base2FATest(TestCase):
    def setUp(self):
        cache.clear()          # desafios e rate-limit vivem no cache
        self.user = User.objects.create_user(
            username='fulano', email='fulano@exemplo.com', password=SENHA,
            first_name='Fulano', last_name='de Tal')
        self.client = APIClient()

    # ── Apoio ────────────────────────────────────────────────────────────────
    def login(self, senha=SENHA, email=None):
        return self.client.post(reverse('login'),
                                {'email': email or self.user.email, 'password': senha},
                                format='json')

    def codigo_novo(self, segredo, avanco=1):
        """Código de uma janela ADIANTE.

        Depois de ativar o 2FA, o código "de agora" é o mesmo que já foi usado
        para confirmar — e a trava de replay o recusa, corretamente. Na vida real
        passam-se 30 segundos entre configurar e entrar; aqui, adiantamos a
        janela (a tolerância de ±1 aceita) para simular esse tempo.
        """
        return pyotp.TOTP(segredo).at(time.time() + avanco * twofa.TOTP_INTERVALO)

    def iniciar_setup(self):
        r = self.client.post(reverse('2fa-setup'), {'password': SENHA}, format='json')
        self.assertEqual(r.status_code, 200, r.data)
        return r.data['secret']

    def ativar_2fa(self):
        """Deixa o usuário com 2FA ligado e devolve (segredo, códigos)."""
        self.client.force_authenticate(self.user)
        segredo = self.iniciar_setup()
        r = self.client.post(reverse('2fa-confirm'),
                             {'code': pyotp.TOTP(segredo).now()}, format='json')
        self.assertEqual(r.status_code, 200, r.data)
        codigos = r.data['recovery_codes']
        self.client.force_authenticate(None)
        self.client.logout()
        self.segredo_ativo = segredo
        return segredo, codigos


class LoginSem2FATest(Base2FATest):
    def test_1_login_normal_de_quem_nao_tem_2fa(self):
        r = self.login()
        self.assertEqual(r.status_code, 200)
        self.assertNotIn('two_factor_required', r.data)
        self.assertEqual(r.data['email'], self.user.email)
        # Sessão de verdade: já dá para chamar endpoint protegido.
        self.assertEqual(self.client.get(reverse('me')).status_code, 200)

    def test_senha_errada_continua_com_o_erro_de_sempre(self):
        r = self.login(senha='errada')
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.data['error'], 'E-mail ou senha inválidos.')
        self.assertNotIn('two_factor_required', r.data)


class ConfiguracaoTest(Base2FATest):
    def setUp(self):
        super().setUp()
        self.client.force_authenticate(self.user)

    def test_2_inicio_da_configuracao_devolve_segredo_e_uri(self):
        r = self.client.post(reverse('2fa-setup'), {'password': SENHA}, format='json')
        self.assertEqual(r.status_code, 200)
        self.assertIn('secret', r.data)
        self.assertTrue(r.data['otpauth_uri'].startswith('otpauth://totp/'))
        from urllib.parse import unquote
        self.assertIn(self.user.email, unquote(r.data['otpauth_uri']))
        # Ainda NÃO está ativo: só existe segredo pendente.
        cfg = TwoFactorConfig.objects.get(user=self.user)
        self.assertFalse(cfg.is_enabled)
        self.assertTrue(cfg.pending_secret_encrypted)
        self.assertEqual(cfg.secret_encrypted, '')

    def test_inicio_exige_a_senha_atual(self):
        r = self.client.post(reverse('2fa-setup'), {'password': 'chute'}, format='json')
        self.assertEqual(r.status_code, 400)
        self.assertFalse(TwoFactorConfig.objects.filter(user=self.user).exclude(pending_secret_encrypted='').exists())

    def test_o_qr_nao_leva_dado_pessoal_alem_do_email(self):
        r = self.client.post(reverse('2fa-setup'), {'password': SENHA}, format='json')
        uri = r.data['otpauth_uri']
        for indesejado in (self.user.first_name, self.user.last_name, str(self.user.pk)):
            self.assertNotIn(indesejado, uri.split('?')[0].replace(self.user.email, ''))

    def test_3_nao_ativa_sem_confirmar_o_codigo(self):
        self.iniciar_setup()
        cfg = TwoFactorConfig.objects.get(user=self.user)
        self.assertFalse(cfg.is_enabled)
        # E o status conta a verdade para a tela.
        r = self.client.get(reverse('2fa-status'))
        self.assertFalse(r.data['enabled'])
        self.assertTrue(r.data['setup_pending'])

    def test_4_confirmacao_correta_ativa_e_entrega_os_codigos(self):
        segredo = self.iniciar_setup()
        r = self.client.post(reverse('2fa-confirm'), {'code': pyotp.TOTP(segredo).now()}, format='json')
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.data['enabled'])
        self.assertEqual(len(r.data['recovery_codes']), twofa.RECOVERY_QTD)
        cfg = TwoFactorConfig.objects.get(user=self.user)
        self.assertTrue(cfg.is_enabled)
        self.assertEqual(cfg.pending_secret_encrypted, '')
        self.assertIsNotNone(cfg.enabled_at)

    def test_5_codigo_errado_nao_ativa(self):
        self.iniciar_setup()
        r = self.client.post(reverse('2fa-confirm'), {'code': '000000'}, format='json')
        self.assertEqual(r.status_code, 400)
        self.assertFalse(TwoFactorConfig.objects.get(user=self.user).is_enabled)

    def test_6_codigo_fora_da_tolerancia_e_recusado(self):
        segredo = self.iniciar_setup()
        # Código de 5 minutos atrás: dentro do algoritmo, fora da janela aceita.
        antigo = pyotp.TOTP(segredo).at(time.time() - 300)
        r = self.client.post(reverse('2fa-confirm'), {'code': antigo}, format='json')
        self.assertEqual(r.status_code, 400)
        self.assertFalse(TwoFactorConfig.objects.get(user=self.user).is_enabled)

    def test_codigo_da_janela_vizinha_e_aceito(self):
        """Relógio 30s fora de sincronia ainda entra — é o caso comum de celular."""
        segredo = self.iniciar_setup()
        vizinho = pyotp.TOTP(segredo).at(time.time() - twofa.TOTP_INTERVALO)
        r = self.client.post(reverse('2fa-confirm'), {'code': vizinho}, format='json')
        self.assertEqual(r.status_code, 200)

    def test_10_segredo_pendente_expira(self):
        self.iniciar_setup()
        cfg = TwoFactorConfig.objects.get(user=self.user)
        from django.utils import timezone
        from datetime import timedelta
        cfg.pending_created_at = timezone.now() - timedelta(seconds=twofa.PENDENTE_TTL + 5)
        cfg.save(update_fields=['pending_created_at'])
        segredo = twofa.decifrar_segredo(cfg.pending_secret_encrypted)
        r = self.client.post(reverse('2fa-confirm'), {'code': pyotp.TOTP(segredo).now()}, format='json')
        self.assertEqual(r.status_code, 400)
        cfg.refresh_from_db()
        self.assertFalse(cfg.is_enabled)
        self.assertEqual(cfg.pending_secret_encrypted, '')

    def test_recomecar_a_configuracao_invalida_o_segredo_anterior(self):
        primeiro = self.iniciar_setup()
        segundo = self.iniciar_setup()
        self.assertNotEqual(primeiro, segundo)
        r = self.client.post(reverse('2fa-confirm'), {'code': pyotp.TOTP(primeiro).now()}, format='json')
        self.assertEqual(r.status_code, 400)

    def test_cancelar_a_configuracao_apaga_o_pendente(self):
        self.iniciar_setup()
        r = self.client.delete(reverse('2fa-setup'))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(TwoFactorConfig.objects.get(user=self.user).pending_secret_encrypted, '')

    def test_o_segredo_e_guardado_cifrado(self):
        segredo = self.iniciar_setup()
        cfg = TwoFactorConfig.objects.get(user=self.user)
        self.assertNotIn(segredo, cfg.pending_secret_encrypted)
        self.assertEqual(twofa.decifrar_segredo(cfg.pending_secret_encrypted), segredo)


class LoginCom2FATest(Base2FATest):
    def setUp(self):
        super().setUp()
        self.segredo, self.codigos = self.ativar_2fa()

    def test_7_senha_certa_devolve_desafio_em_vez_de_sessao(self):
        r = self.login()
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.data['two_factor_required'])
        self.assertIn('challenge', r.data)
        # A resposta do desafio NÃO é um usuário serializado.
        self.assertNotIn('email', r.data)
        self.assertNotIn('permissions', r.data)

    def test_8_desafio_nao_da_acesso_a_endpoint_protegido(self):
        r = self.login()
        desafio = r.data['challenge']
        self.assertEqual(self.client.get(reverse('me')).status_code, 401)
        # Nem mandando o desafio como se fosse credencial.
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {desafio}')
        self.assertEqual(self.client.get(reverse('me')).status_code, 401)
        self.client.credentials()

    def test_22_sem_o_segundo_fator_nao_ha_sessao_nenhuma(self):
        self.login()
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_9_segunda_etapa_correta_conclui_o_login(self):
        desafio = self.login().data['challenge']
        r = self.client.post(reverse('login-2fa'),
                             {'challenge': desafio, 'code': self.codigo_novo(self.segredo)},
                             format='json')
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data['email'], self.user.email)
        self.assertEqual(self.client.get(reverse('me')).status_code, 200)

    def test_codigo_errado_na_segunda_etapa_nao_entra(self):
        desafio = self.login().data['challenge']
        r = self.client.post(reverse('login-2fa'), {'challenge': desafio, 'code': '000000'},
                             format='json')
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.client.get(reverse('me')).status_code, 401)

    def test_10_desafio_expirado_nao_serve(self):
        desafio = self.login().data['challenge']
        twofa.encerrar_desafio(desafio)      # mesmo efeito do TTL do cache
        r = self.client.post(reverse('login-2fa'),
                             {'challenge': desafio, 'code': pyotp.TOTP(self.segredo).now()},
                             format='json')
        self.assertEqual(r.status_code, 400)
        self.assertTrue(r.data.get('challenge_expired'))

    def test_desafio_nao_pode_ser_reutilizado(self):
        desafio = self.login().data['challenge']
        self.assertEqual(self.client.post(reverse('login-2fa'),
                                          {'challenge': desafio, 'code': self.codigo_novo(self.segredo)},
                                          format='json').status_code, 200)
        self.client.logout()
        # O mesmo desafio, agora, não vale mais nada.
        r = self.client.post(reverse('login-2fa'),
                             {'challenge': desafio, 'code': self.codigo_novo(self.segredo, 2)},
                             format='json')
        self.assertEqual(r.status_code, 400)

    def test_11_desafio_morre_depois_de_muitas_tentativas(self):
        desafio = self.login().data['challenge']
        for _ in range(twofa.DESAFIO_MAX_TENTATIVAS):
            self.client.post(reverse('login-2fa'), {'challenge': desafio, 'code': '000000'},
                             format='json')
        r = self.client.post(reverse('login-2fa'),
                             {'challenge': desafio, 'code': pyotp.TOTP(self.segredo).now()},
                             format='json')
        self.assertEqual(r.status_code, 400)
        self.assertTrue(r.data.get('challenge_expired'))
        self.assertEqual(self.client.get(reverse('me')).status_code, 401)

    def test_21_o_mesmo_codigo_nao_entra_duas_vezes(self):
        codigo = self.codigo_novo(self.segredo)
        d1 = self.login().data['challenge']
        self.assertEqual(self.client.post(reverse('login-2fa'), {'challenge': d1, 'code': codigo},
                                          format='json').status_code, 200)
        self.client.post(reverse('logout'))
        d2 = self.login().data['challenge']
        r = self.client.post(reverse('login-2fa'), {'challenge': d2, 'code': codigo}, format='json')
        self.assertEqual(r.status_code, 400)      # replay barrado
        self.assertEqual(self.client.get(reverse('me')).status_code, 401)

    def test_12_codigo_de_recuperacao_funciona(self):
        desafio = self.login().data['challenge']
        r = self.client.post(reverse('login-2fa'),
                             {'challenge': desafio, 'code': self.codigos[0]}, format='json')
        self.assertEqual(r.status_code, 200, r.data)
        self.assertTrue(r.data['used_recovery_code'])
        self.assertEqual(r.data['recovery_remaining'], twofa.RECOVERY_QTD - 1)

    def test_codigo_de_recuperacao_aceita_formato_bagunçado(self):
        desafio = self.login().data['challenge']
        bagunçado = f'  {self.codigos[0].replace("-", "").upper()} '
        r = self.client.post(reverse('login-2fa'), {'challenge': desafio, 'code': bagunçado},
                             format='json')
        self.assertEqual(r.status_code, 200, r.data)

    def test_13_codigo_de_recuperacao_nao_serve_duas_vezes(self):
        d1 = self.login().data['challenge']
        self.client.post(reverse('login-2fa'), {'challenge': d1, 'code': self.codigos[0]},
                         format='json')
        self.client.post(reverse('logout'))
        d2 = self.login().data['challenge']
        r = self.client.post(reverse('login-2fa'), {'challenge': d2, 'code': self.codigos[0]},
                             format='json')
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.client.get(reverse('me')).status_code, 401)

    def test_14_consumo_simultaneo_do_mesmo_codigo_gasta_uma_vez_so(self):
        cfg = TwoFactorConfig.objects.get(user=self.user)
        primeiro = twofa.consumir_codigo_recuperacao(cfg, self.codigos[1])
        segundo = twofa.consumir_codigo_recuperacao(cfg, self.codigos[1])
        self.assertTrue(primeiro)
        self.assertFalse(segundo)
        self.assertEqual(
            TwoFactorRecoveryCode.objects.filter(config=cfg, used_at__isnull=False).count(), 1)

    def test_codigos_de_recuperacao_nao_ficam_em_texto_no_banco(self):
        cfg = TwoFactorConfig.objects.get(user=self.user)
        guardados = list(cfg.recovery_codes.values_list('code_hash', flat=True))
        for codigo in self.codigos:
            self.assertNotIn(codigo, guardados)
        self.assertTrue(all(h.startswith(('pbkdf2', 'argon2', 'bcrypt', 'scrypt')) for h in guardados))


class GerenciarTest(Base2FATest):
    def setUp(self):
        super().setUp()
        self.segredo, self.codigos = self.ativar_2fa()
        self.client.force_authenticate(self.user)

    def test_15_regerar_invalida_os_codigos_anteriores(self):
        r = self.client.post(reverse('2fa-recovery-codes'),
                             {'password': SENHA, 'code': self.codigo_novo(self.segredo)},
                             format='json')
        self.assertEqual(r.status_code, 200, r.data)
        novos = r.data['recovery_codes']
        self.assertEqual(len(novos), twofa.RECOVERY_QTD)
        self.assertFalse(set(novos) & set(self.codigos))
        cfg = TwoFactorConfig.objects.get(user=self.user)
        self.assertFalse(twofa.consumir_codigo_recuperacao(cfg, self.codigos[0]))
        self.assertTrue(twofa.consumir_codigo_recuperacao(cfg, novos[0]))

    def test_regerar_exige_senha_e_segundo_fator(self):
        self.assertEqual(self.client.post(reverse('2fa-recovery-codes'),
                                          {'password': 'errada', 'code': self.codigo_novo(self.segredo)},
                                          format='json').status_code, 400)
        self.assertEqual(self.client.post(reverse('2fa-recovery-codes'),
                                          {'password': SENHA, 'code': '000000'},
                                          format='json').status_code, 400)

    def test_16_desativar_com_senha_e_codigo(self):
        r = self.client.post(reverse('2fa-disable'),
                             {'password': SENHA, 'code': self.codigo_novo(self.segredo)},
                             format='json')
        self.assertEqual(r.status_code, 200, r.data)
        cfg = TwoFactorConfig.objects.get(user=self.user)
        self.assertFalse(cfg.is_enabled)
        self.assertEqual(cfg.secret_encrypted, '')
        self.assertEqual(cfg.recovery_codes.count(), 0)
        # E o login volta a ser em uma etapa.
        self.client.force_authenticate(None)
        self.client.logout()
        self.assertNotIn('two_factor_required', self.login().data)

    def test_17_desativar_sem_senha_ou_sem_codigo_e_recusado(self):
        self.assertEqual(self.client.post(reverse('2fa-disable'),
                                          {'code': self.codigo_novo(self.segredo)},
                                          format='json').status_code, 400)
        self.assertEqual(self.client.post(reverse('2fa-disable'), {'password': SENHA},
                                          format='json').status_code, 400)
        self.assertTrue(TwoFactorConfig.objects.get(user=self.user).is_enabled)

    def test_desativar_aceita_codigo_de_recuperacao(self):
        r = self.client.post(reverse('2fa-disable'),
                             {'password': SENHA, 'code': self.codigos[0]}, format='json')
        self.assertEqual(r.status_code, 200, r.data)
        self.assertFalse(TwoFactorConfig.objects.get(user=self.user).is_enabled)

    def test_18_o_segredo_nunca_volta_pela_api(self):
        self.client.force_authenticate(User.objects.get(pk=self.user.pk))
        alvos = [
            self.client.get(reverse('2fa-status')).data,
            self.client.get(reverse('me')).data,
        ]
        cfg = TwoFactorConfig.objects.get(user=self.user)
        for corpo in alvos:
            texto = str(corpo)
            self.assertNotIn(self.segredo, texto)
            self.assertNotIn(cfg.secret_encrypted, texto)
            self.assertNotIn('secret', corpo)
        # O /me diz apenas se está ligado.
        self.assertTrue(self.client.get(reverse('me')).data['two_factor_enabled'])

    def test_status_conta_quantos_codigos_restam(self):
        cfg = TwoFactorConfig.objects.get(user=self.user)
        twofa.consumir_codigo_recuperacao(cfg, self.codigos[0])
        r = self.client.get(reverse('2fa-status'))
        self.assertEqual(r.data['recovery_remaining'], twofa.RECOVERY_QTD - 1)
        self.assertEqual(r.data['recovery_total'], twofa.RECOVERY_QTD)


class ResetDeSenhaTest(Base2FATest):
    def test_19_redefinir_a_senha_nao_desliga_o_2fa(self):
        segredo, _ = self.ativar_2fa()
        from .models import PasswordResetToken
        from django.utils import timezone
        from datetime import timedelta
        token = PasswordResetToken.objects.create(
            user=self.user, expires_at=timezone.now() + timedelta(hours=1))
        nova = 'Outra-Senha-Muito-Forte-456'
        r = self.client.post(reverse('reset-password'),
                             {'token': str(token.token), 'password': nova}, format='json')
        self.assertEqual(r.status_code, 200, r.data)
        self.assertTrue(TwoFactorConfig.objects.get(user=self.user).is_enabled)
        # E o login com a senha nova continua parando no segundo fator.
        r = self.login(senha=nova)
        self.assertTrue(r.data.get('two_factor_required'))


class ResetAdministrativoTest(Base2FATest):
    def setUp(self):
        super().setUp()
        self.segredo, _ = self.ativar_2fa()
        self.admin = User.objects.create_superuser(
            username='chefe', email='chefe@exemplo.com', password=SENHA)
        self.comum = User.objects.create_user(
            username='outro', email='outro@exemplo.com', password=SENHA)

    def url(self):
        return reverse('2fa-admin-reset', args=[self.user.pk])

    def test_20_usuario_sem_permissao_nao_reseta(self):
        self.client.force_authenticate(self.comum)
        r = self.client.post(self.url(), {'confirm': True, 'password': SENHA}, format='json')
        self.assertEqual(r.status_code, 403)
        self.assertTrue(TwoFactorConfig.objects.get(user=self.user).is_enabled)

    def test_20_admin_reseta_com_senha_e_confirmacao(self):
        self.client.force_authenticate(self.admin)
        r = self.client.post(self.url(), {'confirm': True, 'password': SENHA}, format='json')
        self.assertEqual(r.status_code, 200, r.data)
        cfg = TwoFactorConfig.objects.get(user=self.user)
        self.assertFalse(cfg.is_enabled)
        self.assertEqual(cfg.secret_encrypted, '')
        self.assertEqual(cfg.recovery_codes.count(), 0)

    def test_reset_exige_confirmacao_explicita_e_senha_do_admin(self):
        self.client.force_authenticate(self.admin)
        self.assertEqual(self.client.post(self.url(), {'password': SENHA},
                                          format='json').status_code, 400)
        self.assertEqual(self.client.post(self.url(), {'confirm': True, 'password': 'chute'},
                                          format='json').status_code, 400)
        self.assertTrue(TwoFactorConfig.objects.get(user=self.user).is_enabled)

    def test_reset_e_registrado_na_auditoria_sem_dado_sensivel(self):
        from audit.models import AuditLog
        self.client.force_authenticate(self.admin)
        self.client.post(self.url(), {'confirm': True, 'password': SENHA}, format='json')
        log = AuditLog.objects.filter(model_name='TwoFactorConfig').order_by('-id').first()
        self.assertIsNotNone(log)
        self.assertEqual(log.user, self.admin)
        self.assertIn('Reset administrativo', log.object_repr)
        self.assertNotIn(self.segredo, str(log.object_repr) + str(log.changes))

    def test_o_admin_nao_tem_como_obter_o_codigo_do_usuario(self):
        """Não existe endpoint que devolva segredo/QR de outra pessoa."""
        self.client.force_authenticate(self.admin)
        r = self.client.get(reverse('2fa-status'))
        # O status é sempre o de QUEM PEDE — o admin vê o dele, não o do outro.
        self.assertFalse(r.data['enabled'])


class MecanicaTest(TestCase):
    """Peças puras de users_api/twofa.py."""

    def test_normalizacao_do_codigo_do_aplicativo(self):
        self.assertEqual(twofa.normalizar_codigo(' 123 456 '), '123456')
        self.assertEqual(twofa.normalizar_codigo('12a3-45b6'), '123456')

    def test_normalizacao_do_codigo_de_recuperacao(self):
        self.assertEqual(twofa.normalizar_recuperacao('ABCD-EFGH'), 'abcd-efgh')
        self.assertEqual(twofa.normalizar_recuperacao('abcdefgh'), 'abcd-efgh')
        self.assertEqual(twofa.normalizar_recuperacao(' abcd efgh '), 'abcd-efgh')

    def test_codigos_de_recuperacao_sao_unicos_e_do_tamanho_certo(self):
        codigos = twofa.gerar_codigos_recuperacao()
        self.assertEqual(len(codigos), twofa.RECOVERY_QTD)
        self.assertEqual(len(set(codigos)), twofa.RECOVERY_QTD)
        for c in codigos:
            self.assertRegex(c, r'^[2-9a-z]{4}-[2-9a-z]{4}$')

    def test_cifra_ida_e_volta(self):
        segredo = twofa.gerar_segredo()
        cifrado = twofa.cifrar_segredo(segredo)
        self.assertNotEqual(cifrado, segredo)
        self.assertEqual(twofa.decifrar_segredo(cifrado), segredo)

    def test_cifra_com_chave_errada_nao_abre(self):
        from cryptography.fernet import Fernet
        cifrado = twofa.cifrar_segredo(twofa.gerar_segredo())
        with patch.object(twofa.settings, 'TOTP_ENCRYPTION_KEYS', [Fernet.generate_key().decode()]):
            self.assertIsNone(twofa.decifrar_segredo(cifrado))

    def test_rotacao_de_chave_mantem_o_segredo_legivel(self):
        from cryptography.fernet import Fernet
        antiga = twofa.settings.TOTP_ENCRYPTION_KEYS[0]
        cifrado = twofa.cifrar_segredo('JBSWY3DPEHPK3PXP')
        nova = Fernet.generate_key().decode()
        with patch.object(twofa.settings, 'TOTP_ENCRYPTION_KEYS', [nova, antiga]):
            self.assertEqual(twofa.decifrar_segredo(cifrado), 'JBSWY3DPEHPK3PXP')
            regravado = twofa.cifrar_segredo('JBSWY3DPEHPK3PXP')
        # Regravado com a nova, some da antiga sozinha.
        with patch.object(twofa.settings, 'TOTP_ENCRYPTION_KEYS', [nova]):
            self.assertEqual(twofa.decifrar_segredo(regravado), 'JBSWY3DPEHPK3PXP')

    def test_sem_chave_configurada_o_2fa_para_em_vez_de_improvisar(self):
        from django.core.exceptions import ImproperlyConfigured
        with patch.object(twofa.settings, 'TOTP_ENCRYPTION_KEYS', []):
            with self.assertRaises(ImproperlyConfigured):
                twofa.cifrar_segredo('X')

    def test_conferencia_recusa_codigo_de_tamanho_errado(self):
        segredo = twofa.gerar_segredo()
        for ruim in ('', '12345', '1234567', 'abcdef', None):
            ok, _ = twofa.conferir_totp(segredo, ruim)
            self.assertFalse(ok)


class CacheForaDoArTest(Base2FATest):
    """Cache caído não pode virar 2FA desligado."""

    def test_sem_cache_o_login_recusa_em_vez_de_liberar(self):
        self.ativar_2fa()
        with patch('users_api.twofa.criar_desafio', side_effect=RuntimeError('redis fora')):
            r = self.login()
        self.assertEqual(r.status_code, 503)
        self.assertNotIn('_auth_user_id', self.client.session)
        self.assertEqual(self.client.get(reverse('me')).status_code, 401)


class ObrigatoriedadeTest(Base2FATest):
    """2FA exigido pelo administrador: entra, mas não usa nada até configurar."""

    def travado(self, resposta):
        """A recusa veio do GATE do 2FA (e não de falta de permissão)?

        Distinguir importa: as duas dão 403, e um teste que só olhasse o número
        passaria mesmo se o gate não existisse.
        """
        try:
            return bool(resposta.json().get('two_factor_setup_required'))
        except Exception:
            return False

    def setUp(self):
        super().setUp()
        from .models import UserPermissions
        self.perms, _ = UserPermissions.objects.get_or_create(user=self.user)
        self.perms.require_two_factor = True
        # Exigência antiga (marcada no passado): qualquer login novo já entra travado.
        self.perms.require_two_factor_since = timezone.now() - timedelta(days=1)
        self.perms.save(update_fields=['require_two_factor', 'require_two_factor_since'])

    def test_login_funciona_mas_o_sistema_fica_travado(self):
        r = self.login()
        self.assertEqual(r.status_code, 200)
        # Entrou (sem 2FA ativo ainda, o login é de uma etapa)...
        self.assertNotIn('challenge', r.data)
        self.assertTrue(r.data['require_two_factor'])
        # ...mas qualquer endpoint do sistema está barrado — pelo GATE, não por
        # falta de permissão.
        bloqueado = self.client.get(reverse('user-list'))
        self.assertEqual(bloqueado.status_code, 403)
        self.assertTrue(self.travado(bloqueado))

    def test_exigir_2fa_nao_pode_virar_desafio_no_login(self):
        """Exigir a configuração não é o mesmo que ter segundo fator.

        Os dois estados moram em campos com nomes parecidos, e confundi-los fez
        a tela de login pedir um código de aplicativo a quem ainda nem tinha
        aplicativo — um beco sem saída.
        """
        r = self.login()
        self.assertEqual(r.status_code, 200)
        self.assertNotIn('two_factor_required', r.data)   # nada de desafio
        self.assertNotIn('challenge', r.data)
        self.assertTrue(r.data['require_two_factor'])     # mas a exigência está lá
        self.assertFalse(r.data['two_factor_enabled'])

    def test_o_caminho_para_cumprir_a_exigencia_continua_aberto(self):
        self.login()
        # Precisa poder se ver, configurar, confirmar e sair.
        self.assertEqual(self.client.get(reverse('me')).status_code, 200)
        self.assertEqual(self.client.get(reverse('2fa-status')).status_code, 200)
        segredo = self.iniciar_setup()
        r = self.client.post(reverse('2fa-confirm'), {'code': pyotp.TOTP(segredo).now()}, format='json')
        self.assertEqual(r.status_code, 200, r.data)
        # Cumprida a exigência, o gate sai da frente (o que sobra é a permissão
        # normal daquela conta, que este usuário de teste não tem para a lista).
        self.assertFalse(self.travado(self.client.get(reverse('user-list'))))

    def test_quem_ja_tem_2fa_nao_e_incomodado(self):
        self.ativar_2fa()
        desafio = self.login().data['challenge']
        self.client.post(reverse('login-2fa'),
                         {'challenge': desafio, 'code': self.codigo_novo(self.segredo_ativo)},
                         format='json')
        self.assertEqual(self.client.get(reverse('me')).status_code, 200)

    def test_sem_exigencia_ninguem_e_travado(self):
        self.perms.require_two_factor = False
        self.perms.save(update_fields=['require_two_factor'])
        self.login()
        self.assertEqual(self.client.get(reverse('me')).status_code, 200)
        self.assertFalse(self.travado(self.client.get(reverse('user-list'))))

    def test_logout_nunca_fica_preso(self):
        self.login()
        self.assertEqual(self.client.post(reverse('logout')).status_code, 200)

    def test_a_exigencia_aparece_no_me_para_o_front_saber(self):
        self.login()
        me = self.client.get(reverse('me')).data
        self.assertTrue(me['require_two_factor'])
        self.assertFalse(me['two_factor_enabled'])


class ExigenciaValeDoProximoLoginTest(Base2FATest):
    """Ligar a exigência não derruba quem está com a conta aberta.

    A pessoa é avisada e continua trabalhando; a trava passa a valer na próxima
    vez que ela entrar. Sem isto, um clique do administrador expulsava alguém do
    meio de um contrato — e o sistema ficava com fama de instável, não de seguro.
    """

    def travado(self, resposta):
        try:
            return bool(resposta.json().get('two_factor_setup_required'))
        except Exception:
            return False

    def exigir(self):
        from django.utils import timezone
        from .models import UserPermissions
        perms, _ = UserPermissions.objects.get_or_create(user=self.user)
        perms.require_two_factor = True
        perms.require_two_factor_since = timezone.now()
        perms.save(update_fields=['require_two_factor', 'require_two_factor_since'])

    def test_sessao_ja_aberta_continua_trabalhando(self):
        self.login()                       # entrou ANTES da exigência
        self.exigir()
        self.assertFalse(self.travado(self.client.get(reverse('user-list'))))
        me = self.client.get(reverse('me'))
        self.assertEqual(me.status_code, 200)
        self.assertTrue(me.data['require_two_factor'])     # a tela avisa…
        self.assertFalse(me.data['two_factor_blocked'])    # …mas não trava

    def test_no_proximo_login_a_trava_vale(self):
        self.login()
        self.exigir()
        self.client.post(reverse('logout'))
        r = self.login()                   # entrou DEPOIS da exigência
        self.assertTrue(r.data['two_factor_blocked'])
        self.assertTrue(self.travado(self.client.get(reverse('user-list'))))

    def test_desligar_e_religar_recomeça_a_contagem(self):
        from .models import UserPermissions
        self.exigir()
        self.login()                       # travado
        self.assertTrue(self.travado(self.client.get(reverse('user-list'))))
        # Admin desliga: a marca some e a sessão volta a valer.
        perms = UserPermissions.objects.get(user=self.user)
        perms.require_two_factor = False
        perms.require_two_factor_since = None
        perms.save(update_fields=['require_two_factor', 'require_two_factor_since'])
        self.assertFalse(self.travado(self.client.get(reverse('user-list'))))

    def test_quem_configura_no_aviso_deixa_de_ser_cobrado(self):
        self.login()
        self.exigir()
        segredo = self.iniciar_setup()
        r = self.client.post(reverse('2fa-confirm'), {'code': pyotp.TOTP(segredo).now()}, format='json')
        self.assertEqual(r.status_code, 200, r.data)
        me = self.client.get(reverse('me'))
        self.assertTrue(me.data['two_factor_enabled'])
        self.assertFalse(me.data['two_factor_blocked'])


class BloqueioNaoQuebraATelaTest(Base2FATest):
    """A tela de bloqueio precisa da marca para não parecer página quebrada."""

    def setUp(self):
        super().setUp()
        from .models import UserPermissions
        perms, _ = UserPermissions.objects.get_or_create(user=self.user)
        perms.require_two_factor = True
        perms.require_two_factor_since = timezone.now() - timedelta(days=1)
        perms.save(update_fields=['require_two_factor', 'require_two_factor_since'])
        self.login()

    def test_a_marca_e_o_tema_continuam_carregando(self):
        for rota in ('/api/config/branding/', '/api/agenda/preferences/'):
            r = self.client.get(rota)
            self.assertNotEqual(r.status_code, 403, f'{rota} não pode ser barrada')

    def test_mas_só_para_ler(self):
        """Ler a identidade visual não é usar o sistema; gravar seria."""
        r = self.client.patch('/api/agenda/preferences/', {'theme': 'dark'}, format='json')
        self.assertEqual(r.status_code, 403)
        self.assertTrue(r.json().get('two_factor_setup_required'))

    def test_o_resto_do_sistema_segue_barrado(self):
        r = self.client.get(reverse('user-list'))
        self.assertEqual(r.status_code, 403)
        self.assertTrue(r.json().get('two_factor_setup_required'))


class ChaveDeCriptografiaTest(TestCase):
    """A falta da chave no ambiente não pode derrubar o sistema.

    Foi o que aconteceu no servidor de teste: `TOTP_ENCRYPTION_KEY` não estava
    no `.env` (nem no `.env.example`), as configurações levantavam
    ImproperlyConfigured, o `migrate` do entrypoint morria com `set -e` e o
    container ficava reiniciando. O 2FA é UMA funcionalidade; ela não pode levar
    o sistema inteiro junto.
    """

    def test_sobe_sem_a_variavel_usando_chave_derivada(self):
        from core.settings import _chave_derivada_da_secret_key

        self.assertIn(_chave_derivada_da_secret_key(), settings.TOTP_ENCRYPTION_KEYS)
        # E cifrar/decifrar continua funcionando com ela.
        segredo = twofa.gerar_segredo()
        self.assertEqual(twofa.decifrar_segredo(twofa.cifrar_segredo(segredo)), segredo)

    def test_segredo_de_antes_continua_abrindo_quando_a_chave_chega(self):
        """Quem configurou o 2FA com a chave derivada não pode ficar trancado
        para fora no dia em que o servidor ganhar a chave de verdade."""
        from cryptography.fernet import Fernet
        from core.settings import _chave_derivada_da_secret_key

        derivada = _chave_derivada_da_secret_key()
        with override_settings(TOTP_ENCRYPTION_KEYS=[derivada]):
            guardado = twofa.cifrar_segredo('JBSWY3DPEHPK3PXP')

        # Agora o servidor ganhou a chave publicada — ela cifra, a derivada
        # (que fica no fim da lista) ainda decifra o que já estava gravado.
        nova = Fernet.generate_key().decode()
        with override_settings(TOTP_ENCRYPTION_KEYS=[nova, derivada]):
            self.assertEqual(twofa.decifrar_segredo(guardado), 'JBSWY3DPEHPK3PXP')

    def test_aviso_so_aparece_em_producao_sem_a_chave(self):
        from core.checks import check_totp_key

        with override_settings(DEBUG=False, TOTP_KEY_CONFIGURADA=False):
            self.assertEqual([a.id for a in check_totp_key()], ['core.W900'])
        with override_settings(DEBUG=False, TOTP_KEY_CONFIGURADA=True):
            self.assertEqual(check_totp_key(), [])
        with override_settings(DEBUG=True, TOTP_KEY_CONFIGURADA=False):
            self.assertEqual(check_totp_key(), [])
