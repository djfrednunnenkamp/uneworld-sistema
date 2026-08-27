"""Data de aniversário do usuário — o campo que fica ao lado do CPF.

Os dois são dado da PESSOA (quem ela é), diferente do e-mail, que é do cargo.
"""
from datetime import date

from django.contrib.auth.models import User
from rest_framework.test import APITestCase

from users_api.models import UserPermissions
from users_api.permissions import get_user_permissions


def do_banco(user):
    """Relê do banco. `get_user_permissions` memoiza na instância do usuário
    (para não reler a cada checagem dentro de uma request), então usá-la aqui
    devolveria a cópia velha e o teste mediria o cache, não o que foi gravado."""
    return UserPermissions.objects.get(user=user)


def gestor():
    u = User.objects.create_user('gestor', 'gestor@x.com', 'Sx7!kdue92Lm')
    u.is_superuser = True
    u.is_staff = True
    u.save()
    UserPermissions.objects.get_or_create(user=u)
    return u


class AniversarioTest(APITestCase):
    def setUp(self):
        self.client.force_login(gestor())
        self.alvo = User.objects.create_user('alvo', 'alvo@x.com', 'Sx7!kdue92Lm',
                                             first_name='Alvo', last_name='Teste')
        p = get_user_permissions(self.alvo)
        p.cpf = '39053344705'
        p.save()

    def test_grava_e_devolve_a_data(self):
        r = self.client.patch(f'/api/users/{self.alvo.pk}/', {'birth_date': '1990-04-17'}, format='json')
        self.assertEqual(r.status_code, 200, r.content[:200])
        self.assertEqual(r.json()['birth_date'], '1990-04-17')
        self.assertEqual(do_banco(self.alvo).birth_date, date(1990, 4, 17))

    def test_apagar_a_data_e_permitido(self):
        p = get_user_permissions(self.alvo)
        p.birth_date = date(1990, 4, 17)
        p.save()
        r = self.client.patch(f'/api/users/{self.alvo.pk}/', {'birth_date': ''}, format='json')
        self.assertEqual(r.status_code, 200)
        self.assertIsNone(r.json()['birth_date'])
        self.assertIsNone(do_banco(self.alvo).birth_date)

    def test_data_invalida_e_recusada_em_vez_de_virar_vazio(self):
        """Salvar em silêncio um valor que não é data faria a pessoa achar que
        gravou — e o campo aparecer vazio na próxima abertura."""
        r = self.client.patch(f'/api/users/{self.alvo.pk}/', {'birth_date': '17/04/1990'}, format='json')
        self.assertEqual(r.status_code, 400)
        self.assertIn('Data de aniversário', r.json()['error'])

    def test_usuario_sem_data_devolve_nulo(self):
        r = self.client.get(f'/api/users/{self.alvo.pk}/')
        self.assertIsNone(r.json()['birth_date'])

    def test_criar_usuario_ja_com_a_data(self):
        r = self.client.post('/api/users/create/', {
            'first_name': 'Novo', 'last_name': 'Usuário', 'email': 'novo@x.com',
            'cpf': '15350946056', 'birth_date': '1985-12-01', 'permissions': {},
        }, format='json')
        self.assertEqual(r.status_code, 201, r.content[:300])
        self.assertEqual(r.json()['birth_date'], '1985-12-01')
