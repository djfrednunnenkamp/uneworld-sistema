"""Cada AÇÃO EM LOTE da lista de roteiros tem a SUA permissão.

A barra de seleção mudou de "criar lâmina e excluir" para também mudar a
visibilidade, o selo, a bagagem, as reservas, o arredondamento e as formas de
pagamento de vários roteiros de uma vez. Isso é poder de escala: um clique
errado atinge dez roteiros, não um. Por isso são seis chaves separadas — quem
libera a troca de bagagem não libera tornar dez roteiros públicos.

São permissões de FERRAMENTA: dizem quem vê o botão. O que cada gravação exige
continua sendo conferido normalmente pela API do roteiro.
"""
from django.contrib.auth.models import User
from django.test import TestCase

from users_api.models import UserPermissions
from users_api.permissions import PERMISSION_FIELDS, STAFF_PERMISSION_FIELDS

CHAVES = [
    'roteiros_lote_visibilidade', 'roteiros_lote_selo', 'roteiros_lote_bagagem',
    'roteiros_lote_reservas', 'roteiros_lote_arredondamento', 'roteiros_lote_pagamentos',
]


class PermissoesEmLoteTest(TestCase):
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
        for chave in CHAVES:
            self.assertNotIn(chave, STAFF_PERMISSION_FIELDS)

    def test_uma_nao_liga_a_outra(self):
        u = User.objects.create_user('bag', 'bag@x.com', 'pw12345678')
        p = UserPermissions.objects.create(user=u, roteiros_lote_bagagem=True)
        p.refresh_from_db()
        self.assertTrue(p.roteiros_lote_bagagem)
        for chave in CHAVES:
            if chave != 'roteiros_lote_bagagem':
                self.assertFalse(getattr(p, chave), f'{chave} veio junto sem ninguém pedir')

    def test_a_api_devolve_as_chaves_do_usuario(self):
        u = User.objects.create_user('vis', 'vis@x.com', 'pw12345678')
        UserPermissions.objects.create(user=u, roteiros_lote_visibilidade=True)
        from rest_framework.test import APIClient
        c = APIClient()
        c.force_authenticate(u)
        r = c.get('/api/users/me/')
        self.assertEqual(r.status_code, 200, r.data)
        perms = r.data.get('permissions') or {}
        self.assertTrue(perms.get('roteiros_lote_visibilidade'))
        self.assertFalse(perms.get('roteiros_lote_selo'))
