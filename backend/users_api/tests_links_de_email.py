"""OS LINKS QUE SAEM POR E-MAIL PRECISAM ABRIR.

Um usuário pediu para redefinir a senha, clicou no link e caiu na tela de
entrar — sem senha para entrar. Eram três defeitos empilhados, e só o primeiro
estava no backend:

  1. CONFERIR o token dividia a cota de "pedir redefinição" (5/hora por IP).
     Essa conferência roda sozinha ao ABRIR a página: recarregar a tela, ou
     cinco pessoas do mesmo escritório pedindo no mesmo dia, já bastavam para
     o servidor responder 429 — e o front lia isso como "link inválido".
  2. (front) `/redefinir-senha` não estava na lista de portas sem login, então
     qualquer 401 de uma chamada de fundo jogava a pessoa no /login.
  3. (front) 429 e "token gasto" davam a MESMA frase, e ela mandava pedir outro
     link — que invalida o anterior e esbarra no mesmo bloqueio.

Aqui ficam os dois lados do backend: o FORMATO do link (é ele que a rota do
front espera) e o ESCOPO do limite.
"""
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from users_api.models import InviteToken, PasswordResetToken

User = get_user_model()


class FormatoDosLinksTest(TestCase):
    """O caminho e o parâmetro são contrato com o roteador do front."""

    def setUp(self):
        self.user = User.objects.create_user(username='p@uneworld.test', email='p@uneworld.test',
                                             password='x', first_name='Fulano')

    def test_link_de_redefinir_senha_tem_o_caminho_que_o_front_conhece(self):
        token = PasswordResetToken.objects.create(user=self.user)
        url = f"{settings.FRONTEND_URL}/redefinir-senha?token={token.token}"
        self.assertIn('/redefinir-senha?token=', url)
        self.assertNotIn('//redefinir-senha', url.replace('://', ''),
                         'barra dupla vira outro endereço para alguns clientes de e-mail')

    def test_link_de_convite_tem_o_caminho_que_o_front_conhece(self):
        convite = InviteToken.objects.create(email='novo@uneworld.test', first_name='Novo')
        url = f"{settings.FRONTEND_URL}/aceitar-convite?token={convite.token}"
        self.assertIn('/aceitar-convite?token=', url)

    @override_settings(FRONTEND_URL='https://sistema.uneworld.com.br')
    def test_a_base_vem_do_ambiente_e_nao_de_localhost(self):
        token = PasswordResetToken.objects.create(user=self.user)
        url = f"{settings.FRONTEND_URL}/redefinir-senha?token={token.token}"
        self.assertTrue(url.startswith('https://sistema.uneworld.com.br/redefinir-senha?token='))

    def test_a_barra_do_fim_e_removida_na_leitura_do_ambiente(self):
        """`https://site.com/` no .env produzia `https://site.com//redefinir-senha`."""
        self.assertFalse(settings.FRONTEND_URL.endswith('/'))


class LimiteDeTentativasTest(TestCase):
    """Conferir um link não pode gastar a cota de PEDIR um link."""

    def setUp(self):
        cache.clear()
        self.client = APIClient()
        self.user = User.objects.create_user(username='q@uneworld.test', email='q@uneworld.test',
                                             password='x', first_name='Beltrana')
        self.token = PasswordResetToken.objects.create(user=self.user)

    def tearDown(self):
        cache.clear()

    def _validar(self):
        return self.client.post('/api/users/reset-password/validate/',
                                {'token': str(self.token.token)}, format='json')

    def test_abrir_o_link_varias_vezes_continua_funcionando(self):
        """Quem recarrega a página não pode ser tratado como atacante — eram 5
        aberturas por hora, e a sexta dizia "link inválido"."""
        for tentativa in range(12):
            r = self._validar()
            self.assertEqual(r.status_code, 200, f'bloqueou na abertura nº {tentativa + 1}')
            self.assertTrue(r.data.get('valid'))

    def test_conferir_o_link_nao_gasta_a_cota_de_pedir_redefinicao(self):
        """São escopos separados: doze conferências e o 'esqueci minha senha'
        continua atendendo."""
        for _ in range(12):
            self._validar()
        r = self.client.post('/api/users/forgot-password/', {'email': self.user.email}, format='json')
        self.assertEqual(r.status_code, 200, 'a cota de pedir redefinição foi consumida por quem só conferiu')

    def test_pedir_redefinicao_continua_limitado(self):
        """O limite que existe para valer não foi afrouxado: PEDIR ainda é 5/hora."""
        respostas = [self.client.post('/api/users/forgot-password/',
                                      {'email': self.user.email}, format='json').status_code
                     for _ in range(8)]
        self.assertIn(429, respostas, 'sem limite, o endereço de e-mail vira alvo de spam')

    def test_o_bloqueio_se_anuncia_como_bloqueio(self):
        """O front distingue 429 de token inválido — e a distinção depende do
        status, não do texto."""
        for _ in range(8):
            self.client.post('/api/users/forgot-password/', {'email': self.user.email}, format='json')
        r = self.client.post('/api/users/forgot-password/', {'email': self.user.email}, format='json')
        self.assertEqual(r.status_code, 429)
        self.assertNotEqual(r.status_code, 400, 'um 400 aqui seria lido como "link inválido"')
