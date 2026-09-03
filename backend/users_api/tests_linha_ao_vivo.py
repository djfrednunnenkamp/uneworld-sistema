"""A tela de Usuários se atualiza sozinha — e por linha, não pela lista inteira.

O aviso do WebSocket passou a levar o id de quem mudou, e a tela pede só aquele
usuário. Estes testes travam as duas metades: o endpoint que devolve UM usuário
(no mesmo formato da listagem) e quem pode chamá-lo.
"""
from django.contrib.auth.models import User
from django.test import TestCase

from users_api.permissions import get_user_permissions


class UsuarioUmSoTest(TestCase):
    def setUp(self):
        self.gestor = User.objects.create_user('gestor', 'gestor@x.com', 'Sx7!kdue92Lm')
        p = get_user_permissions(self.gestor)
        p.users_view = True
        p.save()
        self.alvo = User.objects.create_user('alvo', 'alvo@x.com', 'Sx7!kdue92Lm',
                                             first_name='Alvo', last_name='Teste')
        ap = get_user_permissions(self.alvo)
        ap.agencies_view = True
        ap.save()

    def test_devolve_o_usuario_no_formato_da_listagem(self):
        self.client.force_login(self.gestor)
        r = self.client.get(f'/api/users/{self.alvo.pk}/')
        self.assertEqual(r.status_code, 200)
        dados = r.json()
        self.assertEqual(dados['id'], self.alvo.pk)
        # Formato enxuto, igual ao da lista: `perms_on` no lugar das 465 chaves.
        self.assertIn('perms_on', dados)
        self.assertNotIn('permissions', dados)
        self.assertIn('agencies_view', dados['perms_on'])

    def test_diz_quando_o_usuario_esta_na_lixeira(self):
        """É por este campo que a tela sabe TIRAR a linha da lista."""
        p = get_user_permissions(self.alvo)
        p.is_deleted = True
        p.save()
        self.client.force_login(self.gestor)
        self.assertTrue(self.client.get(f'/api/users/{self.alvo.pk}/').json()['is_deleted'])

    def test_quem_nao_enxerga_a_lista_nao_enxerga_a_linha(self):
        joao = User.objects.create_user('joao', 'joao@x.com', 'Sx7!kdue92Lm')
        self.client.force_login(joao)
        self.assertEqual(self.client.get(f'/api/users/{self.alvo.pk}/').status_code, 403)

    def test_usuario_que_nao_existe(self):
        self.client.force_login(self.gestor)
        self.assertEqual(self.client.get('/api/users/99999999/').status_code, 404)

    def test_sem_login_nao_passa(self):
        self.assertIn(self.client.get(f'/api/users/{self.alvo.pk}/').status_code, (401, 403))
