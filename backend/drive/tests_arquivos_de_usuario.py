"""ARQUIVOS DE UM USUÁRIO, abertos pelo painel de Usuários.

Entrar no Drive de outra pessoa é ler documento privado. O que estes testes
travam é a separação dos degraus — cada um é uma permissão própria, e ter uma
NÃO dá a outra:

    users_files_view          abrir e baixar
    users_files_share         compartilhar com outra pessoa
    users_files_delete        excluir UM
    users_files_bulk_delete   excluir VÁRIOS de uma vez

E as duas fronteiras que não podem cair: `manage_users` (administrar contas) não
abre esta porta, e o id de um arquivo de terceiro passado na URL não abre o
arquivo errado com a permissão certa.
"""
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from rest_framework.test import APITestCase

from audit.models import AuditLog
from drive.models import DriveNode
from users_api.permissions import get_user_permissions

DOCX = b'PK\x03\x04' + b'0' * 40


def _usuario(nome, **perms):
    u = User.objects.create_user(nome, f'{nome}@x.com', 'Senha!2345')
    p = get_user_permissions(u)
    for k, v in perms.items():
        setattr(p, k, v)
    p.save()
    return u


@override_settings(RATELIMIT_ENABLE=False)
class ArquivosDeUsuarioTest(APITestCase):
    def setUp(self):
        # Dona dos arquivos: uma pasta com um arquivo dentro e dois na raiz.
        self.dona = _usuario('dona', documentos_view=True, documentos_receive=True)
        self.pasta = DriveNode.objects.create(owner=self.dona, kind='folder', name='Contratos')
        self.dentro = DriveNode.objects.create(
            owner=self.dona, kind='file', name='contrato.docx', parent=self.pasta,
            file=SimpleUploadedFile('contrato.docx', DOCX), file_size=len(DOCX))
        self.raiz1 = DriveNode.objects.create(
            owner=self.dona, kind='file', name='passaporte.docx',
            file=SimpleUploadedFile('passaporte.docx', DOCX), file_size=len(DOCX))
        self.raiz2 = DriveNode.objects.create(
            owner=self.dona, kind='file', name='rg.docx',
            file=SimpleUploadedFile('rg.docx', DOCX), file_size=len(DOCX))
        # Arquivo de OUTRA pessoa — não pode aparecer nem ser alcançado pelo id.
        self.terceiro = _usuario('terceiro', documentos_view=True)
        self.alheio = DriveNode.objects.create(
            owner=self.terceiro, kind='file', name='alheio.docx',
            file=SimpleUploadedFile('alheio.docx', DOCX))

        self.espiao  = _usuario('espiao',  users_files_view=True)
        self.gerente = _usuario('gerente', manage_users=True)       # administra contas, só isso
        self.recebe  = _usuario('recebe',  documentos_view=True, documentos_receive=True)

    def _como(self, u):
        self.client.force_authenticate(u)

    def _lista(self, dono=None, **params):
        return self.client.get(f'/api/users/{(dono or self.dona).id}/files/', params)

    # ── ver ────────────────────────────────────────────────────────────────
    def test_sem_permissao_nao_abre(self):
        self._como(self.recebe)
        self.assertEqual(self._lista().status_code, 403)

    def test_administrar_contas_nao_da_acesso_aos_arquivos(self):
        """manage_users cria, bloqueia e troca senha — não lê o que a pessoa guardou."""
        self._como(self.gerente)
        self.assertEqual(self._lista().status_code, 403)

    def test_com_a_permissao_ve_os_arquivos_da_pessoa(self):
        self._como(self.espiao)
        r = self._lista()
        self.assertEqual(r.status_code, 200)
        nomes = sorted(n['name'] for n in r.data['nodes'])
        self.assertEqual(nomes, ['Contratos', 'passaporte.docx', 'rg.docx'])
        self.assertEqual(r.data['user']['id'], self.dona.id)

    def test_entra_na_pasta_e_mostra_a_trilha(self):
        self._como(self.espiao)
        r = self._lista(parent=self.pasta.id)
        self.assertEqual(r.status_code, 200)
        self.assertEqual([n['name'] for n in r.data['nodes']], ['contrato.docx'])
        self.assertEqual([p['name'] for p in r.data['breadcrumb']], ['Contratos'])

    def test_pasta_de_outra_pessoa_nao_abre_por_este_caminho(self):
        """?parent com o id de uma pasta de terceiro não vaza o conteúdo dela."""
        pasta_alheia = DriveNode.objects.create(owner=self.terceiro, kind='folder', name='Dele')
        self._como(self.espiao)
        self.assertEqual(self._lista(parent=pasta_alheia.id).status_code, 404)

    def test_abrir_a_pasta_de_alguem_fica_no_log(self):
        self._como(self.espiao)
        self._lista()
        log = AuditLog.objects.filter(action='view', model_label='Arquivos do usuário').first()
        self.assertIsNotNone(log)
        self.assertEqual(log.user_id, self.espiao.id)
        self.assertIn('dona', log.object_repr)

    def test_baixa_o_arquivo_mesmo_sem_ter_o_drive_proprio_liberado(self):
        """O espião não tem documentos_view — o caminho é a permissão nova."""
        self._como(self.espiao)
        r = self.client.get(f'/api/drive/{self.raiz1.id}/download/')
        self.assertEqual(r.status_code, 200)

    def test_quem_nao_tem_nada_nao_baixa(self):
        self._como(self.recebe)
        r = self.client.get(f'/api/drive/{self.raiz1.id}/download/')
        self.assertIn(r.status_code, (403, 404))

    # ── compartilhar ───────────────────────────────────────────────────────
    def _compartilhar(self, node=None, com=None):
        node = node or self.raiz1
        return self.client.post(
            f'/api/users/{self.dona.id}/files/{node.id}/compartilhar/',
            {'shares': [{'user': (com or self.recebe).id, 'level': 'view'}]}, format='json')

    def test_ver_nao_da_direito_de_compartilhar(self):
        self._como(self.espiao)
        self.assertEqual(self._compartilhar().status_code, 403)

    def test_com_a_permissao_compartilha_o_arquivo_da_pessoa(self):
        p = get_user_permissions(self.espiao)
        p.users_files_share = True
        p.save()
        self._como(self.espiao)
        r = self._compartilhar()
        self.assertEqual(r.status_code, 200)
        self.assertIn(self.recebe.id, list(self.raiz1.shared_with.values_list('id', flat=True)))
        log = AuditLog.objects.filter(action='share', object_id=str(self.raiz1.id)).first()
        self.assertIsNotNone(log)
        self.assertEqual(log.changes.get('Arquivo de'), 'dona')

    def test_nao_compartilha_arquivo_de_terceiro_pelo_id(self):
        p = get_user_permissions(self.espiao)
        p.users_files_share = True
        p.save()
        self._como(self.espiao)
        r = self._compartilhar(node=self.alheio)
        self.assertEqual(r.status_code, 404)
        self.assertEqual(self.alheio.shared_with.count(), 0)

    # ── excluir ────────────────────────────────────────────────────────────
    def _excluir(self, *nodes):
        return self.client.post(f'/api/users/{self.dona.id}/files/excluir/',
                                {'ids': [n.id for n in nodes]}, format='json')

    def test_ver_nao_da_direito_de_excluir(self):
        self._como(self.espiao)
        self.assertEqual(self._excluir(self.raiz1).status_code, 403)
        self.raiz1.refresh_from_db()
        self.assertFalse(self.raiz1.is_deleted)

    def test_com_a_permissao_exclui_um_e_ele_vai_para_a_lixeira_do_dono(self):
        p = get_user_permissions(self.espiao)
        p.users_files_delete = True
        p.save()
        self._como(self.espiao)
        r = self._excluir(self.raiz1)
        self.assertEqual(r.status_code, 200)
        self.raiz1.refresh_from_db()
        self.assertTrue(self.raiz1.is_deleted)          # lixeira, não sumiço
        self.assertEqual(self.raiz1.owner_id, self.dona.id)
        log = AuditLog.objects.filter(action='delete', object_id=str(self.raiz1.id)).first()
        self.assertIsNotNone(log)
        self.assertEqual(log.changes.get('Arquivo de'), 'dona')

    def test_excluir_varios_exige_a_permissao_de_massa(self):
        p = get_user_permissions(self.espiao)
        p.users_files_delete = True
        p.save()
        self._como(self.espiao)
        r = self._excluir(self.raiz1, self.raiz2)
        self.assertEqual(r.status_code, 403)
        self.raiz1.refresh_from_db(); self.raiz2.refresh_from_db()
        self.assertFalse(self.raiz1.is_deleted)
        self.assertFalse(self.raiz2.is_deleted)

    def test_com_a_permissao_de_massa_exclui_varios(self):
        p = get_user_permissions(self.espiao)
        p.users_files_delete = True
        p.users_files_bulk_delete = True
        p.save()
        self._como(self.espiao)
        r = self._excluir(self.raiz1, self.raiz2)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.data['excluidos'], 2)
        self.raiz1.refresh_from_db(); self.raiz2.refresh_from_db()
        self.assertTrue(self.raiz1.is_deleted)
        self.assertTrue(self.raiz2.is_deleted)

    def test_massa_sozinha_nao_serve_sem_o_direito_de_excluir(self):
        """A permissão de massa é um degrau ACIMA, não um atalho."""
        p = get_user_permissions(self.espiao)
        p.users_files_bulk_delete = True
        p.save()
        self._como(self.espiao)
        self.assertEqual(self._excluir(self.raiz1, self.raiz2).status_code, 403)

    def test_excluir_pasta_leva_o_conteudo_junto(self):
        p = get_user_permissions(self.espiao)
        p.users_files_delete = True
        p.save()
        self._como(self.espiao)
        self.assertEqual(self._excluir(self.pasta).status_code, 200)
        self.dentro.refresh_from_db()
        self.assertTrue(self.dentro.is_deleted)

    def test_nao_exclui_arquivo_de_terceiro_pelo_id(self):
        p = get_user_permissions(self.espiao)
        p.users_files_delete = True
        p.save()
        self._como(self.espiao)
        r = self.client.post(f'/api/users/{self.dona.id}/files/excluir/',
                             {'ids': [self.alheio.id]}, format='json')
        self.assertEqual(r.status_code, 404)
        self.alheio.refresh_from_db()
        self.assertFalse(self.alheio.is_deleted)

    def test_a_lixeira_do_usuario_aparece(self):
        p = get_user_permissions(self.espiao)
        p.users_files_delete = True
        p.save()
        self._como(self.espiao)
        self._excluir(self.raiz1)
        r = self._lista(deleted=1)
        self.assertEqual(r.status_code, 200)
        self.assertEqual([n['name'] for n in r.data['nodes']], ['passaporte.docx'])

    # ── o que a tela pode oferecer ─────────────────────────────────────────
    def test_a_resposta_diz_o_que_a_tela_pode_oferecer(self):
        self._como(self.espiao)
        r = self._lista()
        self.assertEqual(r.data['pode'], {'compartilhar': False, 'excluir': False,
                                          'excluir_em_massa': False})
        p = get_user_permissions(self.espiao)
        p.users_files_share = p.users_files_delete = p.users_files_bulk_delete = True
        p.save()
        r = self._lista()
        self.assertEqual(r.data['pode'], {'compartilhar': True, 'excluir': True,
                                          'excluir_em_massa': True})
