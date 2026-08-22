"""Cache de permissões por request e sessão deslizante — testes de segurança.

O `get_user_permissions` memoiza o registro de permissões na INSTÂNCIA do
usuário (`user._uw_perms_cache`) para não reler a linha de ~700 colunas em toda
checagem da mesma request. Estes testes fixam a fronteira desse cache: ele vale
DENTRO de uma request e nunca entre requests — senão uma permissão revogada
continuaria valendo enquanto a sessão durasse.

Também cobrem a troca de SESSION_SAVE_EVERY_REQUEST=True pelo
SlidingSessionMiddleware (renovação a cada 5 min em vez de a cada request).
"""
import time
from unittest import mock

from django.contrib.auth import get_user_model
from django.contrib.sessions.models import Session
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from agencies.models import Agency, AgencyMember
from users_api.models import UserPermissions
from users_api.permissions import (agency_admin_ids, agency_scope_ids,
                                   get_user_permissions, has_any_perm,
                                   is_operadora_user)

User = get_user_model()

SENHA = 'Senha-De-Teste-123'


def _login(client, user):
    ok = client.login(username=user.username, password=SENHA)
    assert ok, 'login falhou no setup do teste'


class PermCacheEscopoRequestTest(TestCase):
    """O cache dura UMA request — nunca sobrevive à seguinte."""

    def setUp(self):
        self.user = User.objects.create_user(username='cache@t.com', email='cache@t.com',
                                             password=SENHA)
        self.perms = get_user_permissions(self.user)
        self.perms.passengers_view_basic = True
        self.perms.save()

    def test_permissao_removida_no_meio_da_sessao_vale_na_request_seguinte(self):
        """Revogar permissão tem efeito imediato na PRÓXIMA request, com a
        MESMA sessão aberta (sem novo login)."""
        c = APIClient()
        _login(c, self.user)
        self.assertEqual(c.get('/api/passengers/').status_code, 200)

        # Outro administrador revoga a permissão enquanto a sessão segue aberta.
        UserPermissions.objects.filter(user=self.user).update(passengers_view_basic=False)

        self.assertEqual(c.get('/api/passengers/').status_code, 403,
                         'permissão revogada continuou valendo — cache vazou entre requests')

    def test_permissao_concedida_no_meio_da_sessao_vale_na_request_seguinte(self):
        c = APIClient()
        _login(c, self.user)
        UserPermissions.objects.filter(user=self.user).update(passengers_view_basic=False)
        self.assertEqual(c.get('/api/passengers/').status_code, 403)

        UserPermissions.objects.filter(user=self.user).update(passengers_view_basic=True)
        self.assertEqual(c.get('/api/passengers/').status_code, 200,
                         'permissão concedida não passou a valer')

    def test_usuario_desativado_perde_acesso_na_request_seguinte(self):
        c = APIClient()
        _login(c, self.user)
        self.assertEqual(c.get('/api/passengers/').status_code, 200)

        User.objects.filter(pk=self.user.pk).update(is_active=False)
        resp = c.get('/api/passengers/')
        self.assertIn(resp.status_code, (401, 403),
                      'usuário desativado continuou autenticado')

    def test_cache_e_por_instancia_e_nao_global(self):
        """Duas instâncias do MESMO usuário (o que acontece em duas requests
        simultâneas) não compartilham o cache."""
        u1 = User.objects.get(pk=self.user.pk)
        u2 = User.objects.get(pk=self.user.pk)
        p1 = get_user_permissions(u1)
        UserPermissions.objects.filter(user=self.user).update(passengers_view_basic=False)
        p2 = get_user_permissions(u2)

        self.assertTrue(p1.passengers_view_basic, 'a 1ª instância deve manter o valor lido')
        self.assertFalse(p2.passengers_view_basic,
                         'a 2ª instância tem de ler o valor NOVO do banco')
        self.assertIsNot(p1, p2)

    def test_cache_evita_releitura_dentro_da_mesma_request(self):
        """O ganho de desempenho existe de fato: N chamadas = 1 query."""
        u = User.objects.get(pk=self.user.pk)
        get_user_permissions(u)                       # aquece
        with self.assertNumQueries(0):
            for _ in range(20):
                has_any_perm(u, 'passengers_view_basic')

    def test_logout_e_novo_login_leem_permissao_atual(self):
        c = APIClient()
        _login(c, self.user)
        c.get('/api/passengers/')
        c.post('/api/auth/logout/')

        UserPermissions.objects.filter(user=self.user).update(passengers_view_basic=False)
        c2 = APIClient()
        _login(c2, self.user)
        self.assertEqual(c2.get('/api/passengers/').status_code, 403)

    def test_sem_registro_de_permissoes_o_registro_e_criado(self):
        """Comportamento antigo (get_or_create) preservado para conta sem linha."""
        u = User.objects.create_user(username='sem@t.com', email='sem@t.com', password=SENHA)
        UserPermissions.objects.filter(user=u).delete()
        u = User.objects.get(pk=u.pk)           # instância limpa, sem cache
        perms = get_user_permissions(u)
        self.assertIsNotNone(perms.pk)
        self.assertTrue(UserPermissions.objects.filter(user=u).exists())


class PermCacheEscopoAgenciaTest(TestCase):
    """Escopo de agência: o atalho pelo prefetch tem de dar o MESMO resultado
    que a consulta ao banco. Se divergir, um usuário veria dados de outra
    agência (ou deixaria de ver os da própria)."""

    def setUp(self):
        self.ag = Agency.objects.create(name='Agência Um', person_type='juridica')
        self.ag2 = Agency.objects.create(name='Agência Dois', person_type='juridica')
        self.oper = Agency.objects.create(name='Operadora X', person_type='juridica',
                                          agency_type='operadora')
        self.user = User.objects.create_user(username='ag@t.com', email='ag@t.com',
                                             password=SENHA)
        AgencyMember.objects.create(agency=self.ag, user=self.user, role='operator')

    def _com_prefetch(self):
        return (User.objects.filter(pk=self.user.pk)
                .prefetch_related('agency_memberships__agency').first())

    def test_escopo_igual_com_e_sem_prefetch(self):
        sem = User.objects.get(pk=self.user.pk)
        com = self._com_prefetch()
        self.assertEqual(sorted(agency_scope_ids(sem) or []),
                         sorted(agency_scope_ids(com) or []))
        self.assertEqual(agency_admin_ids(sem), agency_admin_ids(com))
        self.assertEqual(is_operadora_user(sem), is_operadora_user(com))

    def test_troca_de_agencia_reflete_na_request_seguinte(self):
        c = APIClient()
        _login(c, self.user)
        self.assertEqual(agency_scope_ids(User.objects.get(pk=self.user.pk)), [self.ag.id])

        AgencyMember.objects.filter(user=self.user).delete()
        AgencyMember.objects.create(agency=self.ag2, user=self.user, role='operator')
        self.assertEqual(agency_scope_ids(User.objects.get(pk=self.user.pk)), [self.ag2.id])

    def test_virar_admin_de_agencia_reflete_na_request_seguinte(self):
        self.assertEqual(agency_admin_ids(User.objects.get(pk=self.user.pk)), [])
        AgencyMember.objects.filter(user=self.user).update(role='admin')
        self.assertEqual(agency_admin_ids(User.objects.get(pk=self.user.pk)), [self.ag.id])

    def test_operadora_detectada_com_e_sem_prefetch(self):
        AgencyMember.objects.create(agency=self.oper, user=self.user, role='operator')
        self.assertTrue(is_operadora_user(User.objects.get(pk=self.user.pk)))
        self.assertTrue(is_operadora_user(self._com_prefetch()))

    def test_interno_nunca_tem_escopo_de_agencia(self):
        """Staff/superusuário continuam sem escopo mesmo sendo membros."""
        staff = User.objects.create_user(username='st@t.com', email='st@t.com',
                                         password=SENHA, is_staff=True)
        AgencyMember.objects.create(agency=self.ag, user=staff, role='admin')
        self.assertIsNone(agency_scope_ids(User.objects.get(pk=staff.pk)))
        self.assertEqual(agency_admin_ids(User.objects.get(pk=staff.pk)), [])
        self.assertFalse(is_operadora_user(User.objects.get(pk=staff.pk)))


class SessaoDeslizanteTest(TestCase):
    """SESSION_SAVE_EVERY_REQUEST=False + SlidingSessionMiddleware: a sessão
    continua expirando por INATIVIDADE, mas sem 1 UPDATE por request."""

    def setUp(self):
        self.user = User.objects.create_user(username='ses@t.com', email='ses@t.com',
                                             password=SENHA)

    def _expira(self, client):
        return Session.objects.get(session_key=client.cookies['sessionid'].value).expire_date

    def test_requests_seguidas_nao_regravam_a_sessao(self):
        """O ganho principal: dentro da janela, nenhuma escrita em django_session
        (antes era 1 UPDATE por request, por causa de SESSION_SAVE_EVERY_REQUEST)."""
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        c = APIClient()
        _login(c, self.user)
        c.get('/api/users/me/')          # 1ª request: renova e grava _uw_renewed_at
        antes = self._expira(c)

        with CaptureQueriesContext(connection) as ctx:
            for _ in range(5):
                c.get('/api/users/me/')
        escritas = [q['sql'] for q in ctx.captured_queries
                    if 'django_session' in q['sql']
                    and q['sql'].lstrip().upper().startswith(('UPDATE', 'INSERT'))]

        self.assertEqual(escritas, [],
                         f'a sessão foi regravada dentro da janela de 5 min: {escritas}')
        self.assertEqual(self._expira(c), antes)

    def test_apos_a_janela_a_sessao_renova(self):
        c = APIClient()
        _login(c, self.user)
        antes = self._expira(c)

        # Finge que a última renovação foi há 10 min (a janela é de 5).
        s = Session.objects.get(session_key=c.cookies['sessionid'].value)
        data = s.get_decoded()
        data['_uw_renewed_at'] = int(time.time()) - 600
        from django.contrib.sessions.backends.db import SessionStore
        store = SessionStore(session_key=s.session_key)
        for k, v in data.items():
            store[k] = v
        store.save()

        c.get('/api/users/me/')
        self.assertGreater(self._expira(c), antes,
                           'a sessão não renovou depois da janela — expiraria com o usuário ativo')

    def test_sessao_expirada_nao_autentica(self):
        c = APIClient()
        _login(c, self.user)
        s = Session.objects.get(session_key=c.cookies['sessionid'].value)
        s.expire_date = timezone.now() - timezone.timedelta(seconds=1)
        s.save(update_fields=['expire_date'])
        resp = c.get('/api/users/me/')
        self.assertIn(resp.status_code, (401, 403))

    def test_logout_apaga_a_sessao(self):
        c = APIClient()
        _login(c, self.user)
        key = c.cookies['sessionid'].value
        c.post('/api/auth/logout/')
        self.assertFalse(Session.objects.filter(session_key=key).exists(),
                         'logout tem de apagar a sessão do banco (revogação)')

    def test_visitante_anonimo_nao_cria_sessao(self):
        """O middleware não pode passar a criar sessão para quem não logou."""
        antes = Session.objects.count()
        APIClient().get('/api/users/me/')
        self.assertEqual(Session.objects.count(), antes)

    def test_sessao_funciona_sem_cache_disponivel(self):
        """A sessão vive no BANCO: uma queda do Redis não pode derrubar o login.
        (Regressão: com SESSION_ENGINE=cached_db, gravar sessão levantava
        ConnectionError e o login parava de funcionar.)"""
        cache_morto = {'default': {
            'BACKEND': 'django.core.cache.backends.redis.RedisCache',
            'LOCATION': 'redis://127.0.0.1:6399/9',   # porta sem ninguém ouvindo
            'OPTIONS': {'socket_connect_timeout': 0.05, 'socket_timeout': 0.05},
        }}
        with override_settings(CACHES=cache_morto):
            c = APIClient()
            self.assertTrue(c.login(username=self.user.username, password=SENHA),
                            'login falhou com o cache indisponível')
            self.assertEqual(c.get('/api/users/me/').status_code, 200)


class PromocaoContratosLockTest(TestCase):
    """A trava de frequência da promoção 'Em pagamento' → 'Pagos' vale só para a
    listagem; o cron (force=True) nunca pode ser pulado."""

    def test_cron_roda_mesmo_com_a_trava_tomada(self):
        from contracts.views import _promote_paid_contracts
        from django.core.cache import cache
        cache.add('contracts_promote_paid_lock', 1, timeout=60)   # simula a listagem
        with mock.patch('contracts.views.Contract') as mcontract:
            mcontract.objects.filter.return_value.annotate.return_value.filter.return_value \
                .values_list.return_value = []
            _promote_paid_contracts(force=True)
            self.assertTrue(mcontract.objects.filter.called,
                            'o cron foi silenciado pela trava da listagem')

    def test_listagem_respeita_a_trava(self):
        from contracts.views import _promote_paid_contracts
        from django.core.cache import cache
        cache.delete('contracts_promote_paid_lock')
        _promote_paid_contracts()                      # toma a trava
        with mock.patch('contracts.views.Contract') as mcontract:
            _promote_paid_contracts()                  # deve sair cedo
            self.assertFalse(mcontract.objects.filter.called)

    def test_promocao_roda_com_cache_indisponivel(self):
        """Cache fora do ar não pode derrubar a listagem de contratos."""
        from contracts.views import _promote_paid_contracts
        cache_morto = {'default': {
            'BACKEND': 'django.core.cache.backends.redis.RedisCache',
            'LOCATION': 'redis://127.0.0.1:6399/9',
            'OPTIONS': {'socket_connect_timeout': 0.05, 'socket_timeout': 0.05},
        }}
        with override_settings(CACHES=cache_morto):
            self.assertEqual(_promote_paid_contracts(), [])   # não levanta exceção


class GZipConteudoTest(TestCase):
    """A compressão só pode valer para conteúdo textual."""

    def test_json_e_comprimido_e_binario_nao(self):
        import io
        from django.http import FileResponse, HttpResponse
        from django.test import RequestFactory
        from core.middleware import TextOnlyGZipMiddleware

        req = RequestFactory().get('/x', HTTP_ACCEPT_ENCODING='gzip')

        grande = b'{"itens": [' + b'{"nome": "Passageiro de teste"},' * 300 + b'{}]}'
        js = HttpResponse(grande, content_type='application/json')
        out = TextOnlyGZipMiddleware(lambda r: js)(req)
        self.assertEqual(out.headers.get('Content-Encoding'), 'gzip')
        self.assertLess(len(out.content), len(grande))

        binario = bytes(range(256)) * 1200
        fr = FileResponse(io.BytesIO(binario), content_type='video/mp4')
        out2 = TextOnlyGZipMiddleware(lambda r: fr)(req)
        self.assertIsNone(out2.headers.get('Content-Encoding'),
                          'vídeo não deve ser comprimido (gasta CPU e remove Content-Length)')

        pdf = FileResponse(io.BytesIO(binario), content_type='application/pdf')
        out3 = TextOnlyGZipMiddleware(lambda r: pdf)(req)
        self.assertIsNone(out3.headers.get('Content-Encoding'))


class AuditoriaSinaisCoberturaTest(TestCase):
    """Os sinais de auditoria passaram a ser conectados POR MODELO (antes eram
    globais). Este guarda-corpo falha se algum modelo rastreado ficar de fora —
    o que apagaria o histórico daquele modelo sem nenhum aviso."""

    def test_todo_modelo_rastreado_tem_os_tres_sinais(self):
        from django.apps import apps
        from django.db.models.signals import post_delete, post_save, pre_save
        from audit.tracking import TRACKED_MODELS

        sem_sinal = []
        for model in apps.get_models():
            if model.__name__ not in TRACKED_MODELS:
                continue
            faltando = [nome for nome, sig in (('pre_save', pre_save),
                                               ('post_save', post_save),
                                               ('post_delete', post_delete))
                        if not sig.has_listeners(model)]
            if faltando:
                sem_sinal.append(f'{model._meta.label}: {faltando}')
        self.assertEqual(sem_sinal, [], f'modelos rastreados sem auditoria: {sem_sinal}')

    def test_data_invalida_no_log_devolve_400_e_nao_ignora_o_filtro(self):
        """Antes o filtro de data malformada dava erro; passar a ignorá-lo faria
        a consulta devolver MAIS registros do que o pedido, em silêncio."""
        su = User.objects.create_superuser(username='su@t.com', email='su@t.com',
                                           password=SENHA)
        c = APIClient()
        c.force_authenticate(su)
        self.assertEqual(c.get('/api/audit/logs/?date_from=abc').status_code, 400)
        self.assertEqual(c.get('/api/audit/logs/?date_to=2026-13-45').status_code, 400)
        self.assertEqual(c.get('/api/audit/logs/?date_from=2026-08-01').status_code, 200)
