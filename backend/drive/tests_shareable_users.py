"""Com quem dá para compartilhar (`/api/drive/shareable_users/`).

A rota devolvia TODOS os usuários ativos com foto e o navegador filtrava — com
a base cheia, abrir o pop-up de compartilhar travava a tela. Agora ela busca no
servidor (`?q=`) e responde paginada.

O padrão continua em 200 por página de propósito (a tela ainda filtra no
navegador o que recebe); o que estes testes travam é que `q` filtra no servidor,
que o envelope tem `count`/`results` e que a permissão não afrouxou.
"""
from django.contrib.auth.models import User
from rest_framework.test import APITestCase

from users_api.models import UserPermissions

URL = '/api/drive/shareable_users/'


def criar(nome, **perms):
    u = User.objects.create_user(nome, f'{nome}@x.com', 'pw12345678',
                                 first_name=perms.pop('first_name', ''),
                                 last_name=perms.pop('last_name', ''))
    UserPermissions.objects.update_or_create(user=u, defaults=perms)
    return u


class ShareableUsersTests(APITestCase):
    def setUp(self):
        self.dono = criar('dono', documentos_view=True, documentos_share=True)
        self.andrea = criar('andrea', first_name='Ândrea', last_name='Gonçalves',
                            documentos_receive=True)
        self.bruno = criar('bruno', first_name='Bruno', last_name='Silva',
                           documentos_receive=True)
        self.client.force_authenticate(self.dono)

    def _corpo(self, **params):
        r = self.client.get(URL, params)
        self.assertEqual(r.status_code, 200, r.content[:300])
        return r.json()

    def test_a_resposta_e_paginada(self):
        corpo = self._corpo()
        self.assertEqual(set(corpo), {'count', 'next', 'previous', 'results'})
        self.assertEqual(corpo['count'], 2)

    def test_a_linha_continua_com_o_que_a_tela_desenha(self):
        linha = next(u for u in self._corpo()['results'] if u['id'] == self.andrea.id)
        self.assertEqual(set(linha), {'id', 'full_name', 'username', 'email', 'avatar_url'})
        self.assertEqual(linha['full_name'], 'Ândrea Gonçalves')

    def test_q_busca_no_servidor_ignorando_acento(self):
        corpo = self._corpo(q='andrea')
        self.assertEqual([u['id'] for u in corpo['results']], [self.andrea.id])
        self.assertEqual(corpo['count'], 1)

    def test_q_acha_por_email(self):
        self.assertEqual([u['id'] for u in self._corpo(q='bruno@x.com')['results']],
                         [self.bruno.id])

    def test_page_size_corta_a_pagina(self):
        corpo = self._corpo(page_size=1)
        self.assertEqual(len(corpo['results']), 1)
        self.assertEqual(corpo['count'], 2)

    def test_o_proprio_usuario_nunca_aparece(self):
        self.assertNotIn(self.dono.id, {u['id'] for u in self._corpo()['results']})

    def test_perm_view_lista_quem_usa_o_drive(self):
        """`?perm=view` é o seletor de TRANSFERIR a propriedade: quem pode usar
        o Drive, não quem pode receber compartilhamento."""
        usa = criar('usa', documentos_view=True)
        ids = {u['id'] for u in self._corpo(perm='view')['results']}
        self.assertEqual(ids, {usa.id})

    def test_quem_nao_compartilha_nao_lista(self):
        self.client.force_authenticate(criar('curioso', documentos_view=True))
        self.assertEqual(self.client.get(URL).status_code, 403)
