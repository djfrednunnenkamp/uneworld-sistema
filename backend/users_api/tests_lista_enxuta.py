"""A listagem de usuários não pode crescer com o número de usuários.

Ela já foi de 35 MB e 2.127 consultas neste sistema — abrir a tela de Usuários
levava segundos e salvar uma permissão parecia recarregar a página. Duas causas,
as duas travadas aqui:

  1. `serialize_user` montava as agências com `select_related` à mão, o que
     DESCARTA o prefetch da listagem: uma consulta por usuário;
  2. cada linha levava o dicionário das 465 permissões (17 KB) para dizer
     quais ~22 estavam ligadas.
"""
from django.contrib.auth.models import User
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.db import connection
from rest_framework.test import APITestCase

from agencies.models import Agency, AgencyMember
from .permissions import PERMISSION_FIELDS, get_user_permissions


@override_settings(RATELIMIT_ENABLE=False)
class ListaDeUsuariosEnxutaTest(APITestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser('chefe', 'chefe@x.com', 'Senha!2345')
        self.client.force_authenticate(self.admin)

    def _povoar(self, quantos):
        """Usuários de agência — o caso que fazia o N+1 (só eles listam agências)."""
        de = User.objects.count()
        for i in range(de, de + quantos):
            ag = Agency.objects.create(name=f'Agência {i}')
            u = User.objects.create_user(f'user{i}', f'user{i}@x.com', 'Senha!2345')
            AgencyMember.objects.create(user=u, agency=ag)
            self.ultimo = u

    def test_numero_de_consultas_nao_cresce_com_o_numero_de_usuarios(self):
        self._povoar(3)
        self.client.get('/api/users/')   # assenta o que só se cria na 1ª visita
        with CaptureQueriesContext(connection) as poucos:
            self.assertEqual(self.client.get('/api/users/').status_code, 200)
        self._povoar(12)
        self.client.get('/api/users/')
        with CaptureQueriesContext(connection) as muitos:
            self.assertEqual(self.client.get('/api/users/').status_code, 200)
        self.assertEqual(len(muitos), len(poucos),
                         f'a listagem voltou a consultar o banco por usuário: {len(poucos)} → {len(muitos)}')

    def test_lista_manda_so_as_permissoes_ligadas(self):
        self._povoar(1)
        dados = self.client.get('/api/users/').json()
        comum = next(u for u in dados if u['id'] == self.ultimo.id)
        self.assertNotIn('permissions', comum, 'a lista voltou a mandar as 465 chaves')
        self.assertIsInstance(comum['perms_on'], list)
        self.assertLess(len(comum['perms_on']), len(PERMISSION_FIELDS))

    def test_perms_on_traz_exatamente_as_ligadas(self):
        self._povoar(1)
        alvo = self.ultimo
        perms = get_user_permissions(alvo)
        perms.agencies_view = True
        perms.save()
        comum = next(u for u in self.client.get('/api/users/').json() if u['id'] == alvo.id)
        self.assertIn('agencies_view', comum['perms_on'])
        ligadas = {k for k in PERMISSION_FIELDS if getattr(perms, k)}
        self.assertEqual(set(comum['perms_on']), ligadas)

    def test_superusuario_lista_todas(self):
        dados = self.client.get('/api/users/').json()
        chefe = next(u for u in dados if u['username'] == 'chefe')
        self.assertEqual(set(chefe['perms_on']), set(PERMISSION_FIELDS))

    def test_usuario_avulso_continua_com_o_dicionario_completo(self):
        """Só a LISTAGEM é enxuta: o PATCH devolve o formato de sempre, que é o
        que a tela usa para trocar a linha sem recarregar tudo."""
        self._povoar(1)
        alvo = self.ultimo
        r = self.client.patch(f'/api/users/{alvo.id}/',
                              {'first_name': 'Ana', 'cpf': '390.533.447-05'}, format='json')
        self.assertEqual(r.status_code, 200, r.content[:300])
        self.assertEqual(len(r.json()['permissions']), len(PERMISSION_FIELDS))
        self.assertNotIn('perms_on', r.json())

    def test_agencias_do_usuario_continuam_certas(self):
        """A correção do N+1 trocou a consulta pelo prefetch — o conteúdo tem de
        ser o mesmo."""
        self._povoar(2)
        alvo = self.ultimo
        dados = next(u for u in self.client.get('/api/users/').json() if u['id'] == alvo.id)
        self.assertEqual([a['id'] for a in dados['agencies']],
                         list(alvo.agency_memberships.values_list('agency_id', flat=True)))
        self.assertTrue(dados['agencies'][0]['name'])
