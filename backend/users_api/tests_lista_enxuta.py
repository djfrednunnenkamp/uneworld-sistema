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
from .models import UserPermissions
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


class ListaEmUmaConsultaTest(APITestCase):
    """A listagem lê as permissões de TODO MUNDO de uma vez.

    Perguntando por usuário, o Django montava um objeto de 465 colunas
    booleanas por linha — mais de um segundo de processador com a lista cheia,
    e nada disso é banco. O teste trava as duas coisas que fazem a diferença:
    o conteúdo continua igual e o número de consultas não cresce com o número
    de usuários (senão volta o problema, calado).
    """

    def setUp(self):
        self.admin = User.objects.create_superuser('chefe', 'chefe@x.com', 'x')
        self.client.force_login(self.admin)

    contador = 0

    def _criar(self, quantos):
        for _ in range(quantos):
            i = ListaEmUmaConsultaTest.contador = ListaEmUmaConsultaTest.contador + 1
            u = User.objects.create_user(f'pessoa{i}', f'p{i}@x.com', 'x')
            perms = get_user_permissions(u)
            perms.users_view = True
            perms.passengers_view_basic = True
            perms.save(update_fields=['users_view', 'passengers_view_basic'])

    def test_consultas_nao_crescem_com_a_lista(self):
        self._criar(3)
        # Uma chamada antes de medir: a primeira esquenta o que é por sessão
        # (termos, permissões de quem pediu) e mediria coisa que não é da lista.
        self.client.get('/api/users/')
        with CaptureQueriesContext(connection) as poucos:
            self.client.get('/api/users/')
        self._criar(12)
        with CaptureQueriesContext(connection) as muitos:
            r = self.client.get('/api/users/')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(len(r.json()), 16)          # 15 + o superusuário
        self.assertEqual(len(muitos), len(poucos))

    def test_perms_on_continua_certo(self):
        self._criar(1)
        dados = {u['username']: u for u in self.client.get('/api/users/').json()}
        linha = next(v for k, v in dados.items() if k.startswith('pessoa'))
        # As ligadas (o servidor pode acender outras por cascata; nenhuma a mais
        # do que isso, e nunca uma que não foi concedida).
        self.assertIn('users_view', linha['perms_on'])
        self.assertIn('passengers_view_basic', linha['perms_on'])
        self.assertNotIn('users_delete', linha['perms_on'])
        # Superusuário: tudo, por definição — não por linha no banco.
        self.assertEqual(len(dados['chefe']['perms_on']), len(PERMISSION_FIELDS))


@override_settings(RATELIMIT_ENABLE=False)
class ListaSoComOQueATelaDesenhaTest(APITestCase):
    """A listagem manda os campos da TELA; o resto chega ao abrir o pop-up.

    Cinquenta campos por linha × 2.100 usuários eram 3,3 MB e ~1s de
    processador por abertura da página, para desenhar vinte colunas. Estes
    testes travam os dois lados: o que a lista precisa continua vindo, e o que
    só o cadastro usa não volta a passear pela rede.
    """

    # O que a tela de Usuários mostra, filtra, ordena ou exporta.
    DA_TELA = {
        'id', 'username', 'email', 'first_name', 'last_name', 'full_name', 'phone',
        'cpf', 'birth_date', 'former_email', 'avatar_url', 'is_agency_user', 'agency_ids',
        'agencies', 'is_seller', 'is_promoter', 'job_role_name', 'job_role_states',
        'is_staff', 'is_superuser',
        'is_active', 'has_account', 'date_joined', 'last_login', 'updated_at', 'perms_on',
        'profile_id', 'profile_name', 'is_deleted', 'deleted_at',
    }
    # O que SÓ o pop-up de um usuário usa — vem de `GET /api/users/<id>/`.
    DO_CADASTRO = {
        'avatar_original_url', 'avatar_crop', 'lock_photo', 'lock_profile',
        'storage_limit_bytes', 'require_two_factor', 'show_on_site', 'job_role',
        # O que, dentro do "aparece no site", o site mostra desta pessoa.
        'site_show_phone', 'site_show_email', 'site_show_photo',
        'job_role_por_regiao',
        'seller_commission_percent', 'two_factor_enabled', 'needs_terms_acceptance',
        'permissions',
    }

    def setUp(self):
        self.admin = User.objects.create_superuser('chefe', 'chefe@x.com', 'Senha!2345')
        self.client.force_authenticate(self.admin)
        ag = Agency.objects.create(name='Agência Teste')
        self.membro = User.objects.create_user('ana', 'ana@x.com', 'Senha!2345')
        AgencyMember.objects.create(user=self.membro, agency=ag)

    def _linha(self, params=''):
        r = self.client.get(f'/api/users/{params}')
        self.assertEqual(r.status_code, 200)
        return next(u for u in r.json() if u['id'] == self.membro.id)

    def test_a_lista_traz_tudo_o_que_a_tela_desenha(self):
        faltando = self.DA_TELA - set(self._linha())
        self.assertEqual(faltando, set(), f'a lista deixou de mandar: {sorted(faltando)}')

    def test_a_lista_nao_carrega_o_que_so_o_popup_usa(self):
        sobrando = self.DO_CADASTRO & set(self._linha())
        self.assertEqual(sobrando, set(), f'voltou para a lista o que é do cadastro: {sorted(sobrando)}')

    def test_o_hash_da_senha_nunca_sai_na_resposta(self):
        """A senha é LIDA (para dizer se a conta já existe), mas não sai daqui."""
        self.assertNotIn('password', self._linha())
        self.assertTrue(self._linha()['has_account'])

    def test_seletor_manda_so_o_nome_e_a_foto(self):
        linha = self._linha('?para=seletor')
        self.assertEqual(set(linha), {
            'id', 'username', 'email', 'full_name', 'avatar_url',
            'is_staff', 'is_superuser', 'is_active', 'is_deleted', 'is_agency_user'})

    def test_o_cadastro_inteiro_continua_em_um_usuario(self):
        """O pop-up pede o usuário por id — é de lá que vêm os campos que a
        lista deixou de mandar."""
        r = self.client.get(f'/api/users/{self.membro.id}/')
        self.assertEqual(r.status_code, 200)
        corpo = r.json()
        # As permissões vêm igual à listagem (`perms_on`, que o front reexpande);
        # o resto do cadastro, que a lista não manda, tem de estar aqui.
        self.assertIn('perms_on', corpo)
        faltando = (self.DO_CADASTRO - {'permissions'}) - set(corpo)
        self.assertEqual(faltando, set(), f'o cadastro não devolve: {sorted(faltando)}')


@override_settings(RATELIMIT_ENABLE=False)
class OPayloadDaBuscaDaTelaTest(APITestCase):
    """A busca da TELA de Usuários é client-side (`utils/camposDeBusca.js`): ela
    só acha pelo que chega no payload. Se um destes campos sair da listagem, a
    busca do navegador emudece para ele sem ninguém perceber.

    Do lado do front, `camposDeBusca.test.js` cobra o par: que a busca leia cada
    campo do catálogo de atributos do usuário.
    """

    def setUp(self):
        self.admin = User.objects.create_user('adm', 'adm@x.com', 'Senha!2345',
                                              is_staff=True, is_superuser=True)
        UserPermissions.objects.update_or_create(
            user=self.admin, defaults={'cpf': '06930948004', 'phone': '(51) 99876-5432'})
        self.client.force_authenticate(self.admin)

    def test_a_listagem_manda_os_campos_que_a_busca_da_tela_usa(self):
        r = self.client.get('/api/users/')
        self.assertEqual(r.status_code, 200, r.content[:300])
        linha = next(u for u in r.json() if u['id'] == self.admin.id)
        for campo in ('full_name', 'first_name', 'last_name', 'username', 'email',
                      'former_email', 'phone', 'cpf', 'birth_date',
                      'job_role_name', 'job_role_states', 'team_name', 'profile_name',
                      'agencies', 'is_agency_user', 'is_seller', 'is_promoter',
                      'is_active', 'has_account', 'date_joined', 'last_login'):
            self.assertIn(campo, linha, f'a listagem de usuários parou de mandar "{campo}"')

    def test_o_cpf_sai_formatado_como_a_tela_mostra(self):
        """A busca casa o documento com OU sem pontuação, mas o payload é o que a
        coluna desenha: formatado."""
        r = self.client.get('/api/users/')
        linha = next(u for u in r.json() if u['id'] == self.admin.id)
        self.assertEqual(linha['cpf'], '069.309.480-04')
