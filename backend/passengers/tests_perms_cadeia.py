"""Exportar passageiros exige poder VER o que vai no arquivo.

  - `export` escreve o CSV direto do modelo, sem passar pelo
    SensitiveFieldsMixin: leva CPF, RG, nascimento, telefone e passaporte. Com
    só `passengers_export`, quem via o CPF mascarado na tela baixava o número
    inteiro no arquivo.
"""
from django.contrib.auth.models import User
from django.test import override_settings
from rest_framework.test import APITestCase

from users_api.permissions import get_user_permissions


def _usuario(nome, **perms):
    u = User.objects.create_user(nome, f'{nome}@x.com', 'Senha!2345')
    p = get_user_permissions(u)
    for k, v in perms.items():
        setattr(p, k, v)
    p.save()
    return u


@override_settings(RATELIMIT_ENABLE=False)
class CadeiaDePassageirosTest(APITestCase):
    def test_exportar_sem_ver_dados_completos_e_negado(self):
        self.client.force_authenticate(
            _usuario('so_export', passengers_view_basic=True, passengers_export=True))
        self.assertEqual(self.client.get('/api/passengers/export/').status_code, 403)

    def test_exportar_com_dados_completos_funciona(self):
        self.client.force_authenticate(
            _usuario('export_ok', passengers_view_basic=True,
                     passengers_view_full=True, passengers_export=True))
        self.assertEqual(self.client.get('/api/passengers/export/').status_code, 200)

    def test_superusuario_continua_passando(self):
        chefe = User.objects.create_superuser('chefe', 'chefe@x.com', 'Senha!2345')
        self.client.force_authenticate(chefe)
        self.assertEqual(self.client.get('/api/passengers/export/').status_code, 200)
