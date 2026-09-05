"""Cada botão de IA do roteiro tem a SUA permissão.

Antes era tudo ou nada: quem podia editar o roteiro podia usar todos os
importadores com IA. Agora dá para dar a IA dos VOOS a quem cuida do aéreo sem
dar a do roteiro inteiro.

São permissões de FERRAMENTA: elas dizem quem pode ABRIR o pop-up. O que a
importação grava continua passando pelas permissões de sempre — por isso
nenhuma delas transforma a pessoa em administrador.
"""
from django.contrib.auth.models import User
from django.test import TestCase

from users_api.models import UserPermissions
from users_api.permissions import PERMISSION_FIELDS, STAFF_PERMISSION_FIELDS

CHAVES = [
    'roteiros_ia_roteiro', 'roteiros_ia_diaadia', 'roteiros_ia_info',
    'roteiros_ia_voos', 'roteiros_ia_hoteis', 'roteiros_ia_veiculos',
    'roteiros_ia_pontos', 'roteiros_ia_slides',
]


class PermissoesDeIATest(TestCase):
    def test_existem_no_modelo_e_na_lista_da_api(self):
        campos = {f.name for f in UserPermissions._meta.get_fields()}
        for chave in CHAVES:
            self.assertIn(chave, campos, f'{chave} não existe no modelo')
            self.assertIn(chave, PERMISSION_FIELDS, f'{chave} não vai para a API')

    def test_nascem_desligadas(self):
        u = User.objects.create_user('op', 'op@x.com', 'pw12345678')
        p = UserPermissions.objects.create(user=u)
        for chave in CHAVES:
            self.assertFalse(getattr(p, chave), f'{chave} deveria nascer desligada')

    def test_nenhuma_delas_faz_a_pessoa_virar_administrador(self):
        # Usar a IA dos hotéis não é motivo para abrir /usuarios e /configurações.
        for chave in CHAVES:
            self.assertNotIn(chave, STAFF_PERMISSION_FIELDS)

    def test_uma_nao_liga_a_outra(self):
        u = User.objects.create_user('aereo', 'aereo@x.com', 'pw12345678')
        p = UserPermissions.objects.create(user=u, roteiros_ia_voos=True)
        p.refresh_from_db()
        self.assertTrue(p.roteiros_ia_voos)
        for chave in CHAVES:
            if chave != 'roteiros_ia_voos':
                self.assertFalse(getattr(p, chave), f'{chave} veio junto sem ninguém pedir')
