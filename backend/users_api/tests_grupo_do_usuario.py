"""O GRUPO da pessoa — o que separa a equipe em seções na página do site.

Até 10/09/2026 o grupo era o DEPARTAMENTO do cadastro de Contatos, uma tela
paralela em que cada pessoa existia uma segunda vez. Era o único dado que
aquela tela guardava e que nenhuma outra tinha — e por isso ela não podia sair.

Agora o grupo é `UserPermissions.team`, escolhido no cadastro do usuário, com o
catálogo em Configurações › Grupos (`ConfigTeam`). Estes testes travam o
caminho que a tela usa: o catálogo, a gravação e o nome do grupo nas duas
respostas (a lista enxuta e o cadastro inteiro), que é o que a coluna "Grupo"
desenha.
"""
from django.contrib.auth.models import User
from django.test import override_settings
from rest_framework.test import APITestCase

from config_api.models import ConfigTeam
from users_api.permissions import get_user_permissions


@override_settings(RATELIMIT_ENABLE=False)
class GrupoDoUsuarioTest(APITestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser('chefe', 'chefe@x.com', 'Senha!2345')
        self.fit = ConfigTeam.objects.create(name='TIME DE FIT', order=0)
        self.comercial = ConfigTeam.objects.create(name='TIME DE COMERCIAL', order=1)
        self.pessoa = User.objects.create_user('ana', 'ana@x.com', 'Senha!2345')
        get_user_permissions(self.pessoa)
        self.client.force_authenticate(self.admin)

    def _grupo(self):
        return get_user_permissions(User.objects.get(pk=self.pessoa.pk)).team

    # ── o catálogo ─────────────────────────────────────────────────────────
    def test_o_catalogo_sai_na_ordem_escolhida(self):
        """A ordem do catálogo é a ordem das seções na página do site — por isso
        ela não é alfabética: FIT (0) vem antes de Comercial (1)."""
        r = self.client.get('/api/config/teams/')
        self.assertEqual(r.status_code, 200)
        self.assertEqual([t['name'] for t in r.data], ['TIME DE FIT', 'TIME DE COMERCIAL'])

    def test_cria_e_renomeia_um_grupo(self):
        r = self.client.post('/api/config/teams/', {'name': 'TIME CRUZEIROS', 'order': 2}, format='json')
        self.assertEqual(r.status_code, 201)
        novo = r.data['id']
        r = self.client.patch(f'/api/config/teams/{novo}/', {'name': 'CRUZEIROS'}, format='json')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(ConfigTeam.objects.get(pk=novo).name, 'CRUZEIROS')

    def test_a_ordem_e_gravavel(self):
        """As setas de subir/descer da tela renumeram a ordem — sem isso a
        página do site não teria como mostrar os times na ordem que a UneWorld
        escolheu."""
        r = self.client.patch(f'/api/config/teams/{self.comercial.id}/', {'order': 0}, format='json')
        self.assertEqual(r.status_code, 200)
        self.comercial.refresh_from_db()
        self.assertEqual(self.comercial.order, 0)

    # ── o grupo da pessoa ──────────────────────────────────────────────────
    def test_grava_o_grupo_no_cadastro_do_usuario(self):
        r = self.client.patch(f'/api/users/{self.pessoa.id}/', {'team': self.fit.id}, format='json')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self._grupo(), self.fit)
        self.assertEqual(r.data['team'], self.fit.id)
        self.assertEqual(r.data['team_name'], 'TIME DE FIT')

    def test_tira_a_pessoa_do_grupo(self):
        self.client.patch(f'/api/users/{self.pessoa.id}/', {'team': self.fit.id}, format='json')
        r = self.client.patch(f'/api/users/{self.pessoa.id}/', {'team': None}, format='json')
        self.assertEqual(r.status_code, 200)
        self.assertIsNone(self._grupo())
        # `None`, como o `job_role_name` do cargo: a tela desenha o travessão.
        self.assertIsNone(r.data['team_name'])

    def test_grupo_inexistente_nao_derruba_a_gravacao(self):
        """Id inválido é ignorado (o campo fica como estava), no mesmo espírito
        do resto do cadastro: um número errado não pode impedir de salvar o
        telefone que veio junto."""
        r = self.client.patch(f'/api/users/{self.pessoa.id}/',
                              {'team': 999999, 'phone': '+55 51 99630-1670'}, format='json')
        self.assertEqual(r.status_code, 200)
        self.assertIsNone(self._grupo())

    def test_o_grupo_apagado_solta_a_pessoa(self):
        """Excluir o grupo não pode apagar o usuário — a pessoa só fica sem
        grupo (e sai da página do site até escolherem outro)."""
        self.client.patch(f'/api/users/{self.pessoa.id}/', {'team': self.fit.id}, format='json')
        self.client.delete(f'/api/config/teams/{self.fit.id}/')
        self.assertTrue(User.objects.filter(pk=self.pessoa.pk).exists())
        self.assertIsNone(self._grupo())

    # ── o que a tela desenha ───────────────────────────────────────────────
    def test_o_nome_do_grupo_vem_na_lista_enxuta(self):
        """A coluna "Grupo" da lista de usuários lê `team_name`. A lista vem
        enxuta de propósito (ver tests_lista_enxuta) — o nome tem de estar
        nela, senão a coluna sai vazia até alguém abrir o cadastro."""
        self.client.patch(f'/api/users/{self.pessoa.id}/', {'team': self.comercial.id}, format='json')
        r = self.client.get('/api/users/')
        self.assertEqual(r.status_code, 200)
        linhas = r.data['results'] if isinstance(r.data, dict) else r.data
        ana = next(u for u in linhas if u['id'] == self.pessoa.id)
        self.assertEqual(ana['team_name'], 'TIME DE COMERCIAL')

    def test_o_cadastro_inteiro_traz_o_id_e_o_nome(self):
        self.client.patch(f'/api/users/{self.pessoa.id}/', {'team': self.fit.id}, format='json')
        r = self.client.get(f'/api/users/{self.pessoa.id}/')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.data['team'], self.fit.id)
        self.assertEqual(r.data['team_name'], 'TIME DE FIT')

    def test_usuario_novo_ja_nasce_no_grupo(self):
        r = self.client.post('/api/users/create/', {
            'email': 'novo@x.com', 'first_name': 'Novo', 'last_name': 'Alguem',
            'cpf': '11144477735', 'team': self.fit.id,
        }, format='json')
        self.assertIn(r.status_code, (200, 201))
        criado = User.objects.get(email='novo@x.com')
        self.assertEqual(get_user_permissions(criado).team, self.fit)
