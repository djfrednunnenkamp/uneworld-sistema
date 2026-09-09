"""CARGO POR REGIÃO — o promotor é promotor DE ALGUM LUGAR.

Alguns cargos existem por estado: o promotor não é "promotor" e pronto, ele é
promotor do Rio Grande do Sul e de Santa Catarina. A maioria não é assim, então
a marca fica no CARGO (`ConfigJobRole.por_regiao`) e só os cargos marcados fazem
o cadastro do usuário pedir os estados.

O que estes testes travam é a regra que evita dado órfão: a lista de estados é
calculada a partir do cargo FINAL, nunca só aceita. Trocar para um cargo que não
é por região apaga os estados sozinho — senão fica no banco uma informação que
nenhuma tela mostra e da qual ninguém mais lembra.
"""
from django.contrib.auth.models import User
from django.test import override_settings
from rest_framework.test import APITestCase

from audit.models import AuditLog
from config_api.models import ConfigJobRole
from core.estados import limpar_estados, SIGLAS
from users_api.permissions import get_user_permissions


@override_settings(RATELIMIT_ENABLE=False)
class CargoPorRegiaoTest(APITestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser('chefe', 'chefe@x.com', 'Senha!2345')
        self.promotor = ConfigJobRole.objects.create(name='Promotor', por_regiao=True)
        self.gerencia = ConfigJobRole.objects.create(name='Gerência')
        self.pessoa = User.objects.create_user('ana', 'ana@x.com', 'Senha!2345')
        get_user_permissions(self.pessoa)
        self.client.force_authenticate(self.admin)

    def _salvar(self, **campos):
        return self.client.patch(f'/api/users/{self.pessoa.id}/', campos, format='json')

    def _estados(self):
        return get_user_permissions(User.objects.get(pk=self.pessoa.pk)).job_role_states

    # ── o cargo ────────────────────────────────────────────────────────────
    def test_o_cargo_diz_se_e_por_regiao(self):
        r = self.client.get('/api/config/job-roles/')
        self.assertEqual(r.status_code, 200)
        por_nome = {c['name']: c['por_regiao'] for c in r.data}
        self.assertTrue(por_nome['Promotor'])
        self.assertFalse(por_nome['Gerência'])

    def test_marca_e_desmarca_o_cargo(self):
        r = self.client.patch(f'/api/config/job-roles/{self.gerencia.id}/',
                              {'por_regiao': True}, format='json')
        self.assertEqual(r.status_code, 200)
        self.gerencia.refresh_from_db()
        self.assertTrue(self.gerencia.por_regiao)

    # ── os estados da pessoa ───────────────────────────────────────────────
    def test_grava_os_estados_de_um_cargo_por_regiao(self):
        r = self._salvar(job_role=self.promotor.id, job_role_states=['SC', 'RS'])
        self.assertEqual(r.status_code, 200)
        # Sempre na ordem oficial: "SC, RS" e "RS, SC" são a mesma coisa.
        self.assertEqual(self._estados(), ['RS', 'SC'])
        self.assertEqual(r.data['job_role_states'], ['RS', 'SC'])
        self.assertTrue(r.data['job_role_por_regiao'])

    def test_cargo_que_nao_e_por_regiao_nao_guarda_estado(self):
        r = self._salvar(job_role=self.gerencia.id, job_role_states=['RS'])
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self._estados(), [])
        self.assertFalse(r.data['job_role_por_regiao'])

    def test_trocar_para_um_cargo_sem_regiao_apaga_os_estados(self):
        """O caso que deixa lixo no banco se a regra não olhar o cargo final."""
        self._salvar(job_role=self.promotor.id, job_role_states=['RS', 'SC'])
        self.assertEqual(self._estados(), ['RS', 'SC'])
        self._salvar(job_role=self.gerencia.id)          # sem mandar os estados
        self.assertEqual(self._estados(), [])

    def test_tirar_o_cargo_apaga_os_estados(self):
        self._salvar(job_role=self.promotor.id, job_role_states=['PR'])
        self._salvar(job_role=None)
        self.assertEqual(self._estados(), [])

    def test_estado_inventado_e_ignorado(self):
        self._salvar(job_role=self.promotor.id, job_role_states=['RS', 'XX', '', None, 'sc'])
        self.assertEqual(self._estados(), ['RS', 'SC'])   # 'sc' minúsculo vale

    def test_mexer_so_nos_estados_mantem_o_cargo(self):
        self._salvar(job_role=self.promotor.id, job_role_states=['RS'])
        self._salvar(job_role_states=['RS', 'SC', 'PR'])
        self.assertEqual(self._estados(), ['PR', 'RS', 'SC'])
        perms = get_user_permissions(User.objects.get(pk=self.pessoa.pk))
        self.assertEqual(perms.job_role_id, self.promotor.id)

    def test_a_lista_de_usuarios_mostra_os_estados(self):
        self._salvar(job_role=self.promotor.id, job_role_states=['RS', 'SC'])
        r = self.client.get('/api/users/')
        linhas = r.data['results'] if isinstance(r.data, dict) else r.data
        linha = next(u for u in linhas if u['id'] == self.pessoa.id)
        self.assertEqual(linha['job_role_name'], 'Promotor')
        self.assertEqual(linha['job_role_states'], ['RS', 'SC'])

    def test_a_mudanca_fica_no_log_em_portugues(self):
        self._salvar(job_role=self.promotor.id, job_role_states=['RS', 'SC'])
        log = (AuditLog.objects.filter(model_name='UserPermissions')
               .order_by('-timestamp').first())
        self.assertIsNotNone(log)
        mudanca = log.changes.get('Estados do cargo')
        self.assertIsNotNone(mudanca, f'o log não registrou os estados: {log.changes}')
        # Legível: "RS, SC", não "['RS', 'SC']".
        self.assertEqual(mudanca['depois'], 'RS, SC')
        self.assertEqual(mudanca['antes'], '—')

    def test_criar_usuario_ja_com_estados(self):
        r = self.client.post('/api/users/create/', {
            'first_name': 'Novo', 'last_name': 'Promotor', 'email': 'novo.promotor@x.com',
            'cpf': '111.444.777-35',
            'job_role': self.promotor.id, 'job_role_states': ['SC'],
        }, format='json')
        self.assertIn(r.status_code, (200, 201), r.data)
        novo = User.objects.get(email='novo.promotor@x.com')
        self.assertEqual(get_user_permissions(novo).job_role_states, ['SC'])


class ListaDeEstadosTest(APITestCase):
    """A lista oficial: 27 estados, e a limpeza que todo mundo usa."""

    def test_sao_os_27_estados(self):
        self.assertEqual(len(SIGLAS), 27)
        self.assertEqual(len(set(SIGLAS)), 27)
        for uf in ('RS', 'SC', 'PR', 'SP', 'DF'):
            self.assertIn(uf, SIGLAS)

    def test_limpar_aceita_texto_e_lista(self):
        self.assertEqual(limpar_estados('RS, SC'), ['RS', 'SC'])
        self.assertEqual(limpar_estados(['SC', 'RS']), ['RS', 'SC'])
        self.assertEqual(limpar_estados(None), [])
        self.assertEqual(limpar_estados('nada'), [])

    def test_nao_repete(self):
        self.assertEqual(limpar_estados(['RS', 'RS', 'rs']), ['RS'])
