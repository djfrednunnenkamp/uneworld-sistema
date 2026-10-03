"""A-13 — serializers com lista explícita de campos e auditoria/soft-delete só
leitura. Alterar is_deleted/created_at direto pelo payload deve ser ignorado.
A-08 — cadastro de membro de agência não anexa conta privilegiada por user_id."""
from django.contrib.auth.models import User
from django.test import TestCase, TransactionTestCase, override_settings
from rest_framework.test import APIClient, APITestCase

from agencies.documento_unico import canonico
from agencies.models import Agency
from agencies.serializers import AgencySerializer
from trips.models import Destination, Trip
from trips.serializers import TripSerializer
from users_api.models import UserPermissions


def _make_user(username, superuser=False, staff=False, **perms):
    u = User.objects.create_user(username=username, email=f'{username}@x.com', password='pw12345678')
    if superuser:
        u.is_superuser = True; u.is_staff = True; u.save()
    elif staff:
        u.is_staff = True; u.save()
    p, _ = UserPermissions.objects.get_or_create(user=u)
    for k, v in perms.items():
        setattr(p, k, v)
    p.save()
    return u


class AgencyMemberAddTest(APITestCase):
    """A-08 — quem tem só agencies_edit não pode anexar conta staff/superuser."""
    def setUp(self):
        self.agency = Agency.objects.create(name='Ag', person_type='juridica')
        self.editor = _make_user('editor', agencies_edit=True)
        self.regular = _make_user('regular')
        self.privileged = _make_user('adminacct', staff=True)

    def _post(self, target):
        return self.client.post(f'/api/agencies/{self.agency.id}/members/',
                                {'user_id': target.id, 'role': 'operator'}, format='json')

    def test_editor_cannot_attach_staff_account(self):
        self.client.force_authenticate(self.editor)
        self.assertEqual(self._post(self.privileged).status_code, 403)
        self.assertFalse(self.agency.members.filter(user=self.privileged).exists())

    def test_editor_can_attach_regular_user(self):
        self.client.force_authenticate(self.editor)
        self.assertEqual(self._post(self.regular).status_code, 201)

    def test_superuser_can_attach_staff_account(self):
        self.client.force_authenticate(_make_user('root', superuser=True))
        self.assertEqual(self._post(self.privileged).status_code, 201)


class SerializerReadOnlyFieldsTest(TestCase):
    def test_agency_no_wildcard_and_audit_read_only(self):
        # Não usa '__all__'.
        self.assertNotEqual(AgencySerializer.Meta.fields, '__all__')
        self.assertIn('is_deleted', AgencySerializer.Meta.read_only_fields)

        a = Agency.objects.create(name='Ag', person_type='juridica')
        ser = AgencySerializer(a, data={'name': 'Novo', 'is_deleted': True}, partial=True)
        ser.is_valid(raise_exception=True)
        ser.save()
        a.refresh_from_db()
        self.assertEqual(a.name, 'Novo')       # campo editável mudou
        self.assertFalse(a.is_deleted)          # campo read_only foi ignorado

    def test_trip_created_at_read_only(self):
        self.assertNotEqual(TripSerializer.Meta.fields, '__all__')
        dest = Destination.objects.create(name='Paris', country='França')
        trip = Trip.objects.create(
            title='T1', destination=dest, departure_date='2027-01-01',
            return_date='2027-01-10', price_per_person='1000.00', max_passengers=30)
        original = trip.created_at
        ser = TripSerializer(trip, data={'created_at': '2000-01-01T00:00:00Z'}, partial=True)
        ser.is_valid(raise_exception=True)
        ser.save()
        trip.refresh_from_db()
        self.assertEqual(trip.created_at, original)  # read_only: não muda


class AttachAppliesAgencyProfileTest(APITestCase):
    """Anexar usuário existente com apply_agency_profile assume o perfil padrão de agência."""
    def setUp(self):
        self.agency = Agency.objects.create(name='Ag', person_type='juridica')
        self.editor = _make_user('editor2', agencies_edit=True)
        self.target = _make_user('target2')   # usuário comum, sem permissões
        from config_api.models import PermissionProfile
        PermissionProfile.objects.create(name='Agência', is_agency_default=True,
                                         permissions={'passengers_view_basic': True})

    def test_apply_agency_profile_on_attach(self):
        self.client.force_authenticate(self.editor)
        r = self.client.post(f'/api/agencies/{self.agency.id}/members/',
                             {'user_id': self.target.id, 'role': 'operator', 'apply_agency_profile': True}, format='json')
        self.assertEqual(r.status_code, 201, r.data)
        self.target.permissions.refresh_from_db()
        self.assertTrue(self.target.permissions.passengers_view_basic)   # assumiu o perfil de agência


class AttachableUsersEndpointTest(APITestCase):
    """O picker de anexar usa /attachable-users/ (liberado por agencies_edit),
    sem exigir permissão de gerência de usuários."""
    def setUp(self):
        self.agency = Agency.objects.create(name='Ag', person_type='juridica')
        self.editor = _make_user('ed3', agencies_edit=True)   # NÃO tem users_view
        self.regular = _make_user('reg3')
        self.superu = _make_user('root3', superuser=True)
        from agencies.models import AgencyMember
        AgencyMember.objects.create(agency=self.agency, user=_make_user('memberx'))

    def test_agencies_edit_can_list_without_user_mgmt_perm(self):
        self.client.force_authenticate(self.editor)
        r = self.client.get(f'/api/agencies/{self.agency.id}/attachable-users/')
        self.assertEqual(r.status_code, 200, r.data)
        emails = [u['email'] for u in r.data['results']]
        self.assertIn(self.regular.email, emails)
        self.assertNotIn(self.superu.email, emails)          # superadmin nunca aparece
        self.assertNotIn('memberx@x.com', emails)            # já é membro → fora

    def test_busca_e_pagina_no_servidor(self):
        """A lista não vem inteira: o servidor busca e corta, e diz quantas casam.

        É o que tira do navegador o trabalho de baixar (e redesenhar) milhares de
        contas a cada tecla."""
        for i in range(35):
            _make_user(f'zbusca{i}')
        self.client.force_authenticate(self.editor)
        r = self.client.get(f'/api/agencies/{self.agency.id}/attachable-users/', {'limit': 10})
        self.assertEqual(len(r.data['results']), 10)
        self.assertGreaterEqual(r.data['total'], 36)

        alvo = _make_user('mariana_teste')
        r = self.client.get(f'/api/agencies/{self.agency.id}/attachable-users/', {'q': 'mariana_teste'})
        self.assertEqual([u['email'] for u in r.data['results']], [alvo.email])
        self.assertEqual(r.data['total'], 1)

    def test_busca_por_varias_palavras(self):
        u = _make_user('anasilva')
        u.first_name, u.last_name = 'Ana', 'Silva'
        u.save(update_fields=['first_name', 'last_name'])
        self.client.force_authenticate(self.editor)
        r = self.client.get(f'/api/agencies/{self.agency.id}/attachable-users/', {'q': 'ana silva'})
        self.assertIn(u.email, [x['email'] for x in r.data['results']])

    def test_superadmin_so_com_o_filtro_pedindo(self):
        self.client.force_authenticate(self.superu)
        semSuper = self.client.get(f'/api/agencies/{self.agency.id}/attachable-users/', {'limit': 100})
        comSuper = self.client.get(f'/api/agencies/{self.agency.id}/attachable-users/',
                                   {'type': 'super', 'limit': 100})
        self.assertNotIn(self.superu.email, [u['email'] for u in semSuper.data['results']])
        # (o próprio ator é superusuário; com o filtro 'super' ele aparece na lista)
        self.assertIn(self.superu.email, [u['email'] for u in comSuper.data['results']])


class AttachDemotesInternalTest(APITestCase):
    """Anexar (com apply_agency_profile) uma conta interna/super REBAIXA para usuário
    de agência e aplica o perfil padrão. Só um superusuário consegue (A-08)."""
    def setUp(self):
        self.agency = Agency.objects.create(name='Ag', person_type='juridica')
        self.root = _make_user('root8', superuser=True)
        self.leo = _make_user('leo8', superuser=True)   # o "Léo" superadmin
        from config_api.models import PermissionProfile
        PermissionProfile.objects.create(name='Ag', is_agency_default=True,
                                         permissions={'passengers_view_basic': True})

    def test_super_is_demoted_and_gets_agency_profile(self):
        self.client.force_authenticate(self.root)
        r = self.client.post(f'/api/agencies/{self.agency.id}/members/',
                             {'user_id': self.leo.id, 'role': 'operator', 'apply_agency_profile': True}, format='json')
        self.assertEqual(r.status_code, 201, r.data)
        self.leo.refresh_from_db(); self.leo.permissions.refresh_from_db()
        self.assertFalse(self.leo.is_superuser)   # rebaixado
        self.assertFalse(self.leo.is_staff)
        self.assertTrue(self.leo.permissions.passengers_view_basic)  # assumiu o perfil de agência
        self.assertTrue(self.agency.members.filter(user=self.leo).exists())

    def test_does_not_demote_self(self):
        # o próprio superusuário não é rebaixado ao se anexar (evita se trancar fora)
        self.client.force_authenticate(self.root)
        r = self.client.post(f'/api/agencies/{self.agency.id}/members/',
                             {'user_id': self.root.id, 'role': 'operator', 'apply_agency_profile': True}, format='json')
        self.assertEqual(r.status_code, 201, r.data)
        self.root.refresh_from_db()
        self.assertTrue(self.root.is_superuser)   # continua superusuário


class MembersExcludeSoftDeletedTest(APITestCase):
    """Membro excluído (soft-delete) some da lista de membros da agência."""
    def setUp(self):
        self.agency = Agency.objects.create(name='Ag', person_type='juridica')
        self.viewer = _make_user('viewer4', agencies_view=True)
        self.member = _make_user('member4')
        from agencies.models import AgencyMember
        AgencyMember.objects.create(agency=self.agency, user=self.member, role='operator')

    def test_soft_deleted_member_hidden(self):
        self.client.force_authenticate(self.viewer)
        emails = [m['email'] for m in self.client.get(f'/api/agencies/{self.agency.id}/members/').data]
        self.assertIn(self.member.email, emails)
        # soft-delete o usuário
        self.member.permissions.is_deleted = True; self.member.permissions.save()
        emails2 = [m['email'] for m in self.client.get(f'/api/agencies/{self.agency.id}/members/').data]
        self.assertNotIn(self.member.email, emails2)


class PromoterTransferTest(APITestCase):
    """Transferência de agências entre promotores (pop-up na página de Usuários)."""
    def setUp(self):
        self.editor = _make_user('opeditor', agencies_edit=True)
        self.p_out = _make_user('promoter_out', is_promoter=True)
        self.p_in  = _make_user('promoter_in',  is_promoter=True)
        self.not_promoter = _make_user('regular2')
        self.a_rj = Agency.objects.create(name='Ag RJ', person_type='juridica',
                                          promoter=self.p_out, state='RJ', city='Rio de Janeiro')
        self.a_sp = Agency.objects.create(name='Ag SP', person_type='juridica',
                                          promoter=self.p_out, state='SP', city='São Paulo')

    def test_by_promoter_lists_source_agencies(self):
        self.client.force_authenticate(self.editor)
        r = self.client.get('/api/agencies/by-promoter/', {'promoters': str(self.p_out.id)})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(len(r.data), 2)

    def test_transfer_moves_only_selected_agencies(self):
        self.client.force_authenticate(self.editor)
        r = self.client.post('/api/agencies/transfer-promoter/',
                             {'target_id': self.p_in.id, 'agency_ids': [self.a_rj.id]}, format='json')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.data['moved'], 1)
        self.a_rj.refresh_from_db(); self.a_sp.refresh_from_db()
        self.assertEqual(self.a_rj.promoter_id, self.p_in.id)     # movida
        self.assertEqual(self.a_sp.promoter_id, self.p_out.id)    # intacta

    def test_target_must_be_promoter(self):
        self.client.force_authenticate(self.editor)
        r = self.client.post('/api/agencies/transfer-promoter/',
                             {'target_id': self.not_promoter.id, 'agency_ids': [self.a_rj.id]}, format='json')
        self.assertEqual(r.status_code, 400)
        self.a_rj.refresh_from_db()
        self.assertEqual(self.a_rj.promoter_id, self.p_out.id)    # nada mudou

    def test_requires_agencies_edit_permission(self):
        self.client.force_authenticate(self.not_promoter)
        r = self.client.post('/api/agencies/transfer-promoter/',
                             {'target_id': self.p_in.id, 'agency_ids': [self.a_rj.id]}, format='json')
        self.assertEqual(r.status_code, 403)


# ── Importação/Exportação CSV (mesmo fluxo dos fornecedores) ──────────────────
from fornecedores.normalize import only_digits

VALID_CNPJ = '11222333000181'


def _esperar(condicao, limite=10.0, passo=0.1):
    """Espera o job (que roda em thread) terminar. Sem isto o teste checaria o
    banco antes de a thread ter feito o trabalho."""
    import time
    fim = time.time() + limite
    while time.time() < fim:
        if condicao():
            return True
        time.sleep(passo)
    return False


def _import_csv(rows, header=('Nome;Razão Social;Email;CNPJ;CPF;Comissão;Ativo?;'
                              'Cidade;Estado;Promotor;Unidade Categoria'), bom=True):
    text = header + '\n' + '\n'.join(rows) + '\n'
    data = text.encode('utf-8')
    if bom:
        data = b'\xef\xbb\xbf' + data
    return data


class AgencyCsvImportTest(APITestCase):
    def setUp(self):
        self.importer = _make_user('imp', agencies_view=True, agencies_import=True)
        self.viewer = _make_user('vw', agencies_view=True)
        self.promoter = _make_user('luciano', agencies_view=True, is_promoter=True)
        self.promoter.first_name = 'Luciano'; self.promoter.save()

    def _analyze(self, data, name='agencias.csv'):
        from django.core.files.uploadedfile import SimpleUploadedFile
        f = SimpleUploadedFile(name, data, content_type='text/csv')
        return self.client.post('/api/agencies/import/analyze/', {'file': f}, format='multipart')

    def test_import_requires_permission(self):
        self.client.force_authenticate(self.viewer)
        r = self._analyze(_import_csv(['A;A Ltda;a@x.com;;;12%;Sim;POA;RS;;'])) 
        self.assertEqual(r.status_code, 403)

    def test_analyze_infotravel_format(self):
        self.client.force_authenticate(self.importer)
        rows = [
            f'Ag Um;Um Ltda;um@x.com;{VALID_CNPJ};;12%;Sim;Porto Alegre;RS;Luciano - Promotor;AGÊNCIAS',
            'Ag Dois;Dois Ltda;dois@x.com;1,85299E+13;;13%;Sim;Canoas;RS;;Desativado',
            ';;;semnome@x.com;;;Sim;;;;',
        ]
        r = self._analyze(_import_csv(rows))
        self.assertEqual(r.status_code, 200)
        out = {x['line']: x for x in r.data['rows']}
        self.assertEqual(r.data['summary']['total'], 3)
        # linha 2: promotor resolvido, comissão 12, ativa
        n = out[2]['normalized']
        self.assertEqual(out[2]['action'], 'new')
        self.assertEqual(n['cnpj'], VALID_CNPJ)
        self.assertEqual(n['commission_rate'], '12')
        self.assertEqual(n['promoter_id'], self.promoter.id)
        self.assertEqual(n['status'], 'active')
        # linha 3: CNPJ corrompido vira aviso (não erro); Desativado → inativa
        self.assertEqual(out[3]['action'], 'new')
        self.assertEqual(out[3]['normalized']['cnpj'], '')
        self.assertEqual(out[3]['normalized']['status'], 'inactive')
        self.assertTrue(any('notação científica' in w for w in out[3]['warnings']))
        # linha 4: sem nome/razão → erro
        self.assertEqual(out[4]['action'], 'error')

    def _aplicar(self, rows, mode='create'):
        from django.core.files.uploadedfile import SimpleUploadedFile
        f = SimpleUploadedFile('a.csv', _import_csv(rows), content_type='text/csv')
        return self.client.post('/api/agencies/import/apply/', {'file': f, 'mode': mode},
                                format='multipart')

    def test_resposta_nao_vaza_a_lista_interna_de_convites(self):
        self.client.force_authenticate(self.importer)
        r = self._aplicar(['Ag Quatro;Quatro Ltda;quatro@x.com;;;12%;Sim;POA;RS;;'])
        self.assertNotIn('_admins_novos', r.data)

    # ── Ação em massa como job do servidor ────────────────────────────────
    # O trabalho roda no servidor justamente para não depender da aba aberta.
    # O que se garante aqui são as REGRAS: quem pode disparar, o que a ação faz
    # e o que acontece com quem falha no meio.

    def test_modos_destrutivos_da_importacao_exigem_permissao_de_excluir(self):
        """Sem isso, quem só pode importar esvaziaria a base por um CSV."""
        from django.core.files.uploadedfile import SimpleUploadedFile
        so_importa = _make_user('soimp', agencies_view=True, agencies_import=True)
        self.client.force_authenticate(so_importa)
        for modo in ('all', 'delete'):
            f = SimpleUploadedFile('a.csv', _import_csv(['A;A Ltda;a@x.com;;;12%;Sim;POA;RS;;']),
                                   content_type='text/csv')
            r = self.client.post('/api/agencies/import/apply/', {'file': f, 'mode': modo},
                                 format='multipart')
            self.assertEqual(r.status_code, 403, modo)

    def test_bulk_exige_a_mesma_permissao_de_excluir_um(self):
        self.client.force_authenticate(self.viewer)   # só agencies_view
        a = Agency.objects.create(name='Ag', cnpj=VALID_CNPJ)
        r = self.client.post('/api/agencies/bulk/', {'ids': [a.id], 'action': 'delete'}, format='json')
        self.assertEqual(r.status_code, 403)
        a.refresh_from_db()
        self.assertFalse(a.is_deleted)

    def test_bulk_restaurar_e_apagar_de_vez_sao_de_superusuario(self):
        deleter = _make_user('del2', agencies_view=True, agencies_delete=True)
        self.client.force_authenticate(deleter)
        a = Agency.objects.create(name='Ag', is_deleted=True)
        for acao in ('restore', 'purge'):
            r = self.client.post('/api/agencies/bulk/', {'ids': [a.id], 'action': acao}, format='json')
            self.assertEqual(r.status_code, 403, acao)

    @override_settings(ALLOW_HARD_DELETE=False)
    def test_bulk_purge_respeita_a_chave_do_env(self):
        chefe = User.objects.create_superuser(username='chefe2', email='c2@x.com', password='x')
        self.client.force_authenticate(chefe)
        a = Agency.objects.create(name='Ag', is_deleted=True)
        r = self.client.post('/api/agencies/bulk/', {'ids': [a.id], 'action': 'purge'}, format='json')
        self.assertEqual(r.status_code, 403)
        self.assertTrue(Agency.objects.filter(pk=a.id).exists())

    def test_bulk_recusa_acao_desconhecida_e_lista_vazia(self):
        deleter = _make_user('del3', agencies_view=True, agencies_delete=True)
        self.client.force_authenticate(deleter)
        a = Agency.objects.create(name='Ag')
        self.assertEqual(self.client.post('/api/agencies/bulk/',
                         {'ids': [a.id], 'action': 'sumir'}, format='json').status_code, 400)
        self.assertEqual(self.client.post('/api/agencies/bulk/',
                         {'ids': [], 'action': 'delete'}, format='json').status_code, 400)

    def test_export_requires_permission_and_roundtrips(self):
        Agency.objects.create(name='Ag Um', cnpj=VALID_CNPJ, email='um@x.com',
                              city='Porto Alegre', state='RS')
        self.client.force_authenticate(self.importer)   # sem agencies_export
        self.assertEqual(self.client.get('/api/agencies/export/').status_code, 403)
        exporter = _make_user('exp', agencies_view=True, agencies_export=True,
                              agencies_import=True)
        self.client.force_authenticate(exporter)
        r = self.client.get('/api/agencies/export/')
        self.assertEqual(r.status_code, 200)
        text = r.content.decode('utf-8-sig')
        self.assertIn('Nome Fantasia', text.splitlines()[0])
        self.assertIn('Ag Um', text)
        # o export é reimportável pela análise
        r2 = self._analyze(r.content, name='export.csv')
        self.assertEqual(r2.status_code, 200)
        row = r2.data['rows'][0]
        self.assertEqual(row['action'], 'update')       # casa por CNPJ
        self.assertEqual(row['matched_by'], 'CNPJ')     # o motivo vai num campo próprio…
        self.assertEqual(row['warnings'], [])           # …e não polui os avisos da linha

    def test_template_available_to_viewer(self):
        self.client.force_authenticate(self.viewer)
        r = self.client.get('/api/agencies/template/')
        self.assertEqual(r.status_code, 200)
        self.assertIn('Nome Fantasia', r.content.decode('utf-8-sig'))

    # ── E-mail compartilhado ────────────────────────────────────────────────
    # Uma pessoa registra várias agências com o mesmo e-mail, e matriz/filial
    # também dividem o contato. E-mail sozinho, portanto, NÃO identifica
    # agência: só vale como identificador junto com o nome.

    def test_same_email_different_name_are_two_agencies(self):
        self.client.force_authenticate(self.importer)
        rows = ['Kayser Viagens - Unidade Feliz;;kayser@x.com;;;12%;Sim;Feliz;RS;;',
                'Kayser Viagens - Unidade Nova Petrópolis;;kayser@x.com;;;12%;Sim;'
                'Nova Petrópolis;RS;;']
        r = self._analyze(_import_csv(rows))
        self.assertEqual(r.status_code, 200)
        out = {x['line']: x for x in r.data['rows']}
        self.assertEqual(out[2]['action'], 'new')
        self.assertEqual(out[3]['action'], 'new')          # não bloqueia
        self.assertTrue(any('Mesmo e-mail da linha 2' in w for w in out[3]['warnings']))

    def test_same_email_same_name_is_duplicate(self):
        self.client.force_authenticate(self.importer)
        rows = ['MECATUR VIAGENS LTDA;;rodrigo@x.com;;;12%;Sim;São Paulo;SP;;',
                'Mecatur Viagens;;rodrigo@x.com;;;12%;Sim;Cotia;SP;;']
        r = self._analyze(_import_csv(rows))
        out = {x['line']: x for x in r.data['rows']}
        self.assertEqual(out[2]['action'], 'new')
        self.assertEqual(out[3]['action'], 'error')        # "Ltda" não faz diferença
        self.assertIn('duplicada no arquivo', out[3]['errors'][0])

    def test_email_alone_does_not_match_existing(self):
        """Cadastro existente só casa por e-mail se o nome também bater."""
        self.client.force_authenticate(self.importer)
        Agency.objects.create(name='MAP Turismo', email='adriana@x.com', city='Piraquara')
        rows = ['Via Map Viagens;;adriana@x.com;;;12%;Sim;Curitiba;PR;;',
                'Map Turismo Ltda;;adriana@x.com;;;12%;Sim;Piraquara;PR;;']
        r = self._analyze(_import_csv(rows))
        out = {x['line']: x for x in r.data['rows']}
        self.assertEqual(out[2]['action'], 'new')          # outro nome → outra agência
        self.assertEqual(out[3]['action'], 'update')       # mesmo nome → é ela
        self.assertEqual(out[3]['matched_by'], 'e-mail e nome')

    def test_two_rows_cannot_overwrite_the_same_agency(self):
        """Duas linhas que casam com o MESMO cadastro por caminhos diferentes
        (uma pelo CNPJ, outra por e-mail+nome): a segunda apagaria a primeira."""
        self.client.force_authenticate(self.importer)
        Agency.objects.create(name='Ag Um', cnpj=VALID_CNPJ, email='um@x.com')
        rows = [f'Ag Um;;novo@x.com;{VALID_CNPJ};;12%;Sim;POA;RS;;',
                'Ag Um;;um@x.com;;;20%;Sim;POA;RS;;']
        r = self._analyze(_import_csv(rows))
        out = {x['line']: x for x in r.data['rows']}
        self.assertEqual(out[2]['action'], 'update')
        self.assertEqual(out[3]['action'], 'error')
        self.assertIn('mesma agência', ' '.join(out[3]['errors']))

    # ── Modo excluir ────────────────────────────────────────────────────────

    def _apply(self, rows, mode):
        from django.core.files.uploadedfile import SimpleUploadedFile
        f = SimpleUploadedFile('a.csv', _import_csv(rows), content_type='text/csv')
        return self.client.post('/api/agencies/import/apply/', {'file': f, 'mode': mode},
                                format='multipart')

    def test_delete_mode_requires_delete_permission(self):
        Agency.objects.create(name='Ag Um', cnpj=VALID_CNPJ)
        self.client.force_authenticate(self.importer)      # só agencies_import
        r = self._apply([f'Ag Um;;;{VALID_CNPJ};;;Sim;POA;RS;;'], 'delete')
        self.assertEqual(r.status_code, 403)
        self.assertFalse(Agency.objects.get(name='Ag Um').is_deleted)

    def test_misaligned_row_is_rejected(self):
        """Linha com menos colunas que o cabeçalho tem os campos deslocados."""
        self.client.force_authenticate(self.importer)
        rows = ['Ag Boa;Boa Ltda;boa@x.com;;;12%;Sim;POA;RS;;',
                'Ag Torta;90020-022;Rua X;PORTO ALEGRE;RS']
        r = self._analyze(_import_csv(rows))
        out = {x['line']: x for x in r.data['rows']}
        self.assertEqual(out[2]['action'], 'new')
        self.assertEqual(out[3]['action'], 'error')
        self.assertIn('malformada', out[3]['errors'][0])


class ImportApplyTest(TransactionTestCase):
    """Aplicação da importação — agora um JOB no servidor.

    `TransactionTestCase` porque o trabalho roda em thread: dentro da transação
    do TestCase comum ela não enxergaria os dados do teste, e o job "importaria"
    zero linhas sem ninguém perceber."""

    def setUp(self):
        self.importer = _make_user('impjob', agencies_view=True, agencies_import=True,
                                   agencies_delete=True)
        self.client = APIClient()
        self.client.force_authenticate(self.importer)

    def _aplicar(self, rows, mode='upsert'):
        """Dispara a importação e espera o job terminar; devolve o resumo."""
        from django.core.files.uploadedfile import SimpleUploadedFile

        from dashboard.jobs import jobs_ativos
        f = SimpleUploadedFile('a.csv', _import_csv(rows), content_type='text/csv')
        r = self.client.post('/api/agencies/import/apply/', {'file': f, 'mode': mode},
                             format='multipart')
        self.assertEqual(r.status_code, 202)
        job_id = r.data['job_id']
        achar = lambda: next((j for j in jobs_ativos() if j['job_id'] == job_id), None)
        _esperar(lambda: (achar() or {}).get('status') in ('done', 'error'))
        job = achar() or {}
        self.assertEqual(job.get('status'), 'done', job.get('error'))
        return job['resumo']

    def test_upsert_atualiza_pelo_cnpj(self):
        Agency.objects.create(name='Ag Um', cnpj=VALID_CNPJ, email='old@x.com')
        resumo = self._aplicar([f'Ag Um Novo;Um Ltda;novo@x.com;{VALID_CNPJ};;14%;Sim;POA;RS;;'])
        self.assertEqual(resumo['updated'], 1)
        self.assertEqual(resumo['created'], 0)
        # A importação grava o documento COM máscara, como o cadastro à mão.
        a = Agency.objects.get(name='Ag Um Novo')
        self.assertEqual(only_digits(a.cnpj), VALID_CNPJ)
        self.assertEqual(str(a.commission_rate), '14.00')

    def test_create_ignora_quem_ja_existe(self):
        Agency.objects.create(name='Ag Um', cnpj=VALID_CNPJ)
        resumo = self._aplicar([f'Ag Um;Um Ltda;;{VALID_CNPJ};;12%;Sim;POA;RS;;',
                                'Ag Nova;Nova Ltda;nova@x.com;;;12%;Sim;POA;RS;;'], mode='create')
        self.assertEqual(resumo['created'], 1)
        self.assertEqual(resumo['skipped'], 1)

    def test_cria_o_usuario_admin_da_agencia(self):
        from agencies.models import AgencyMember
        resumo = self._aplicar(['Ag Nova;Nova Ltda;contato@nova.com;;;12%;Sim;POA;RS;;'],
                               mode='create')
        self.assertEqual(resumo['admins_created'], 1)
        u = User.objects.get(email__iexact='contato@nova.com')
        self.assertEqual(AgencyMember.objects.get(user=u).role, 'admin')
        self.assertFalse(u.has_usable_password())

    def test_sem_email_nao_inventa_usuario(self):
        antes = User.objects.count()
        resumo = self._aplicar(['Ag Sem Email;Sem Ltda;;;;12%;Sim;POA;RS;;'], mode='create')
        self.assertEqual(resumo['created'], 1)
        self.assertEqual(resumo['admins_created'], 0)
        self.assertEqual(User.objects.count(), antes)

    def test_reaproveita_usuario_existente_e_ignora_conta_interna(self):
        from agencies.models import AgencyMember
        User.objects.create_user(username='ja@existe.com', email='ja@existe.com')
        User.objects.create_superuser(username='chefe@x.com', email='chefe@x.com', password='x')
        antes = User.objects.count()
        resumo = self._aplicar(['Ag Dois;Dois Ltda;ja@existe.com;;;12%;Sim;POA;RS;;',
                                'Ag Tres;Tres Ltda;chefe@x.com;;;12%;Sim;POA;RS;;'], mode='create')
        self.assertEqual(resumo['created'], 2)
        self.assertEqual(User.objects.count(), antes, 'não pode criar conta repetida')
        self.assertTrue(AgencyMember.objects.filter(user__email='ja@existe.com', role='admin').exists())
        self.assertFalse(AgencyMember.objects.filter(user__email='chefe@x.com').exists())

    def test_substituir_lista_manda_para_a_lixeira_quem_nao_veio_no_arquivo(self):
        """O modo mais perigoso do sistema: a lista passa a ser o arquivo."""
        fica = Agency.objects.create(name='Fica', cnpj=VALID_CNPJ)
        sai1 = Agency.objects.create(name='Sai 1')
        sai2 = Agency.objects.create(name='Sai 2')
        resumo = self._aplicar([f'Fica;Fica Ltda;;{VALID_CNPJ};;12%;Sim;POA;RS;;',
                                'Nova;Nova Ltda;;;;12%;Sim;POA;RS;;'], mode='all')
        self.assertEqual(resumo['created'], 1, 'a nova entra')
        self.assertEqual(resumo['updated'], 1, 'a que veio no arquivo é atualizada')
        self.assertEqual(resumo['deleted'], 2, 'as duas que não vieram saem')
        fica.refresh_from_db(); sai1.refresh_from_db(); sai2.refresh_from_db()
        self.assertFalse(fica.is_deleted, 'quem está no arquivo NÃO pode sair')
        self.assertTrue(sai1.is_deleted)
        self.assertTrue(sai2.is_deleted)
        self.assertTrue(Agency.objects.filter(name='Nova', is_deleted=False).exists())

    def test_substituir_lista_usa_a_lixeira_e_nao_apaga_de_vez(self):
        """Reversível de propósito: uma agência carrega contratos e histórico."""
        sai = Agency.objects.create(name='Sai')
        self._aplicar(['Nova;Nova Ltda;;;;12%;Sim;POA;RS;;'], mode='all')
        self.assertTrue(Agency.objects.filter(pk=sai.pk).exists(), 'o registro continua no banco')
        self.assertTrue(Agency.objects.get(pk=sai.pk).is_deleted)

    def test_modo_excluir_manda_para_a_lixeira_so_quem_casou(self):
        Agency.objects.create(name='Ag Um', cnpj=VALID_CNPJ)
        Agency.objects.create(name='Outra', cnpj='11444777000161')
        resumo = self._aplicar([f'Ag Um;Um Ltda;;{VALID_CNPJ};;12%;Sim;POA;RS;;'], mode='delete')
        self.assertEqual(resumo['deleted'], 1)
        # Pelo documento CANONIZADO: desde a migração 0025 o campo guarda uma
        # forma só (pontuada), venha da tela ou da planilha — era por ter duas
        # que a mesma empresa cabia duas vezes no banco.
        self.assertTrue(Agency.objects.get(cnpj=canonico(VALID_CNPJ)).is_deleted)
        self.assertFalse(Agency.objects.get(cnpj=canonico('11444777000161')).is_deleted)

    def test_o_resumo_fica_disponivel_para_quem_recarrega_a_pagina(self):
        """É o que permite oferecer "ver o resultado" depois, de qualquer tela."""
        from django.core.files.uploadedfile import SimpleUploadedFile
        f = SimpleUploadedFile('a.csv', _import_csv(['Ag X;X Ltda;x@x.com;;;12%;Sim;POA;RS;;']),
                               content_type='text/csv')
        r = self.client.post('/api/agencies/import/apply/', {'file': f, 'mode': 'create'},
                             format='multipart')
        job_id = r.data['job_id']
        _esperar(lambda: Agency.objects.filter(name='Ag X').exists())
        lista = self.client.get('/api/dashboard/jobs/').data['jobs']
        job = next((j for j in lista if j['job_id'] == job_id), None)
        self.assertIsNotNone(job)
        self.assertEqual(job['resumo']['created'], 1)


class BulkJobEfeitoTest(TransactionTestCase):
    """Efeito das ações em massa.

    `TransactionTestCase` (e não o TestCase de sempre) porque o trabalho roda
    numa THREAD: com o teste dentro de uma transação aberta, a thread abre outra
    conexão e não enxergaria nada do que o teste criou — o job apagaria zero
    registros e o teste mentiria que está tudo bem."""
    reset_sequences = True

    def setUp(self):
        self.deleter = _make_user('delbulk', agencies_view=True, agencies_delete=True)
        self.chefe = User.objects.create_superuser(username='chefebulk', email='cb@x.com', password='x')
        self.client = APIClient()

    def test_bulk_manda_para_a_lixeira(self):
        self.client.force_authenticate(self.deleter)
        ids = [Agency.objects.create(name=f'Ag {i}').id for i in range(3)]
        r = self.client.post('/api/agencies/bulk/', {'ids': ids, 'action': 'delete'}, format='json')
        self.assertEqual(r.status_code, 202)
        self.assertIn('job_id', r.data)
        self.assertTrue(_esperar(lambda: Agency.objects.filter(pk__in=ids, is_deleted=True).count() == 3),
                        'o job tinha que ter mandado as três para a lixeira')

    def test_bulk_restaura_da_lixeira(self):
        self.client.force_authenticate(self.chefe)
        ids = [Agency.objects.create(name=f'Ag {i}', is_deleted=True).id for i in range(2)]
        r = self.client.post('/api/agencies/bulk/', {'ids': ids, 'action': 'restore'}, format='json')
        self.assertEqual(r.status_code, 202)
        self.assertTrue(_esperar(lambda: Agency.objects.filter(pk__in=ids, is_deleted=False).count() == 2))

    @override_settings(ALLOW_HARD_DELETE=True)
    def test_bulk_apaga_de_vez_e_quem_esta_em_uso_fica(self):
        """Uma agência presa a um contrato não sai — e não derruba as outras."""
        from contracts.models import Contract
        self.client.force_authenticate(self.chefe)
        livre = Agency.objects.create(name='Livre', is_deleted=True)
        presa = Agency.objects.create(name='Presa', is_deleted=True)
        Contract.objects.create(agency=presa)
        r = self.client.post('/api/agencies/bulk/',
                             {'ids': [livre.id, presa.id], 'action': 'purge'}, format='json')
        self.assertEqual(r.status_code, 202)
        self.assertTrue(_esperar(lambda: not Agency.objects.filter(pk=livre.id).exists()))
        self.assertTrue(Agency.objects.filter(pk=presa.id).exists(), 'a que está em uso fica')

    def test_job_continua_visivel_para_quem_recarrega_a_pagina(self):
        """É isto que faz a barra de progresso voltar depois de um F5."""
        self.client.force_authenticate(self.deleter)
        ids = [Agency.objects.create(name=f'Ag {i}').id for i in range(2)]
        r = self.client.post('/api/agencies/bulk/', {'ids': ids, 'action': 'delete'}, format='json')
        job_id = r.data['job_id']
        _esperar(lambda: Agency.objects.filter(pk__in=ids, is_deleted=True).count() == 2)
        lista = self.client.get('/api/dashboard/jobs/').data['jobs']
        meu = next((j for j in lista if j['job_id'] == job_id), None)
        self.assertIsNotNone(meu, 'o job precisa continuar na lista para a tela que voltar')
        self.assertEqual(meu['total'], 2)
        self.assertEqual(meu['status'], 'done')
