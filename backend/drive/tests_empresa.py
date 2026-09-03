"""Documentos DA EMPRESA: o espaço comum.

Todo mundo com acesso enxerga tudo o que está lá — é esse o sentido. O que muda
de pessoa para pessoa é o que ela pode FAZER, e é isso que estes testes travam:

  - ver a aba                       → documentos_empresa_view
  - colocar pasta/arquivo lá        → documentos_empresa_upload
  - mexer no que OUTRA pessoa subiu → documentos_empresa_edit_any

E, o mais importante, o que o espaço comum NÃO pode abrir: os documentos
pessoais de ninguém.
"""
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from rest_framework.test import APITestCase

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
class EspacoDaEmpresaTest(APITestCase):
    def setUp(self):
        base = dict(documentos_view=True, documentos_upload=True, documentos_edit=True,
                    documentos_delete=True, documentos_create=True)
        # Ana coloca as coisas lá; Bruno só olha; Carla manda em tudo.
        self.ana   = _usuario('ana',   **base, documentos_empresa_view=True, documentos_empresa_upload=True)
        self.bruno = _usuario('bruno', **base, documentos_empresa_view=True)
        self.carla = _usuario('carla', **base, documentos_empresa_view=True,
                              documentos_empresa_upload=True, documentos_empresa_edit_any=True)
        self.dedo  = _usuario('dedo',  **base)      # sem acesso ao espaço comum

        self.arquivo = DriveNode.objects.create(
            owner=self.ana, kind='file', scope='empresa', name='ata.docx', original_name='ata.docx',
            file=SimpleUploadedFile('ata.docx', DOCX), file_size=len(DOCX))
        self.pessoal_da_ana = DriveNode.objects.create(
            owner=self.ana, kind='file', scope='pessoal', name='segredo.docx',
            file=SimpleUploadedFile('segredo.docx', DOCX))

    def _como(self, u):
        self.client.force_authenticate(u)

    def _lista_empresa(self):
        return self.client.get('/api/drive/', {'scope': 'empresa'})

    # ── ver ────────────────────────────────────────────────────────────────
    def test_todo_mundo_com_acesso_ve_o_que_os_outros_colocaram(self):
        self._como(self.bruno)
        r = self._lista_empresa()
        self.assertEqual(r.status_code, 200)
        nomes = [n['name'] for n in r.json()['nodes']]
        self.assertIn('ata.docx', nomes, 'Bruno não viu o arquivo que a Ana subiu')

    def test_sem_a_permissao_a_aba_nao_abre(self):
        self._como(self.dedo)
        self.assertEqual(self._lista_empresa().status_code, 403)

    def test_o_espaco_comum_nao_mostra_documento_pessoal_de_ninguem(self):
        self._como(self.bruno)
        nomes = [n['name'] for n in self._lista_empresa().json()['nodes']]
        self.assertNotIn('segredo.docx', nomes)

    def test_meus_arquivos_nao_mistura_com_o_da_empresa(self):
        self._como(self.ana)
        nomes = [n['name'] for n in self.client.get('/api/drive/').json()['nodes']]
        self.assertIn('segredo.docx', nomes)
        self.assertNotIn('ata.docx', nomes, 'o arquivo da empresa vazou para "Meus arquivos"')

    def test_ver_o_espaco_comum_nao_abre_o_drive_pessoal_do_outro(self):
        """A ampliação do queryset é o ponto perigoso desta funcionalidade."""
        self._como(self.bruno)
        r = self.client.get(f'/api/drive/{self.pessoal_da_ana.id}/details/')
        self.assertIn(r.status_code, (403, 404))
        r = self.client.patch(f'/api/drive/{self.pessoal_da_ana.id}/', {'name': 'x'}, format='json')
        self.assertIn(r.status_code, (403, 404))

    # ── colocar ────────────────────────────────────────────────────────────
    def test_quem_pode_enviar_cria_pasta_no_espaco_comum(self):
        self._como(self.ana)
        r = self.client.post('/api/drive/', {'name': 'Contratos', 'scope': 'empresa'}, format='json')
        self.assertEqual(r.status_code, 201)
        self.assertEqual(DriveNode.objects.get(name='Contratos').scope, 'empresa')

    def test_quem_so_ve_nao_coloca_nada(self):
        self._como(self.bruno)
        r = self.client.post('/api/drive/', {'name': 'Minha pasta', 'scope': 'empresa'}, format='json')
        self.assertEqual(r.status_code, 403)

    def test_dentro_de_pasta_da_empresa_o_arquivo_nasce_da_empresa(self):
        self._como(self.ana)
        pasta = self.client.post('/api/drive/', {'name': 'RH', 'scope': 'empresa'}, format='json').json()
        r = self.client.post('/api/drive/upload/',
                             {'file': SimpleUploadedFile('folha.docx', DOCX), 'parent': pasta['id']},
                             format='multipart')
        self.assertEqual(r.status_code, 201, r.content[:200])
        self.assertEqual(DriveNode.objects.get(name='folha.docx').scope, 'empresa')

    def test_nao_da_para_injetar_arquivo_da_empresa_em_pasta_pessoal(self):
        """O escopo vem da pasta-mãe, nunca do que o cliente pediu."""
        self._como(self.ana)
        minha = DriveNode.objects.create(owner=self.ana, kind='folder', scope='pessoal', name='Minha')
        r = self.client.post('/api/drive/',
                             {'name': 'sub', 'parent': minha.id, 'scope': 'empresa'}, format='json')
        self.assertEqual(r.status_code, 201)
        self.assertEqual(DriveNode.objects.get(name='sub').scope, 'pessoal')

    # ── mexer ──────────────────────────────────────────────────────────────
    def test_quem_subiu_mexe_no_proprio(self):
        self._como(self.ana)
        r = self.client.patch(f'/api/drive/{self.arquivo.id}/', {'name': 'ata-final.docx'}, format='json')
        self.assertEqual(r.status_code, 200)

    def test_mexer_no_dos_outros_exige_a_permissao(self):
        self._como(self.bruno)
        r = self.client.patch(f'/api/drive/{self.arquivo.id}/', {'name': 'renomeei.docx'}, format='json')
        self.assertEqual(r.status_code, 403)
        self.assertEqual(self.client.delete(f'/api/drive/{self.arquivo.id}/').status_code, 403)
        self.arquivo.refresh_from_db()
        self.assertEqual(self.arquivo.name, 'ata.docx')

    def test_com_a_permissao_mexe_no_dos_outros(self):
        self._como(self.carla)
        r = self.client.patch(f'/api/drive/{self.arquivo.id}/', {'name': 'ata-revisada.docx'}, format='json')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.client.delete(f'/api/drive/{self.arquivo.id}/').status_code, 204)

    def test_a_tela_recebe_quem_pode_mexer_em_cada_item(self):
        # Sem isto o menu ofereceria "Renomear" para quem o servidor vai recusar.
        self._como(self.bruno)
        item = next(n for n in self._lista_empresa().json()['nodes'] if n['name'] == 'ata.docx')
        self.assertFalse(item['can_edit'])
        self.assertEqual(item['scope'], 'empresa')
        self._como(self.carla)
        item = next(n for n in self._lista_empresa().json()['nodes'] if n['name'] == 'ata.docx')
        self.assertTrue(item['can_edit'])

    def test_a_listagem_diz_se_a_pessoa_pode_colocar_coisa_ali(self):
        self._como(self.bruno)
        self.assertFalse(self._lista_empresa().json()['can_upload'])
        self._como(self.ana)
        self.assertTrue(self._lista_empresa().json()['can_upload'])

    # ── link externo ───────────────────────────────────────────────────────
    def test_link_externo_exige_a_permissao_propria(self):
        self.ana.permissions.documentos_share = True
        self.ana.permissions.save()
        self._como(self.ana)
        r = self.client.post(f'/api/drive/{self.arquivo.id}/public-link/')
        self.assertEqual(r.status_code, 403, 'documentos_share sozinha não pode abrir para a internet')
        self.ana.permissions.documentos_public_link = True
        self.ana.permissions.save()
        self.assertEqual(self.client.post(f'/api/drive/{self.arquivo.id}/public-link/').status_code, 200)

    def test_mexer_no_arquivo_do_outro_nao_inclui_expo_lo_para_fora(self):
        """Carla pode editar o arquivo da Ana, mas abrir para a internet é
        decisão de quem RESPONDE pelo arquivo."""
        p = self.carla.permissions
        p.documentos_share = True
        p.documentos_public_link = True
        p.save()
        self._como(self.carla)
        r = self.client.post(f'/api/drive/{self.arquivo.id}/public-link/')
        self.assertEqual(r.status_code, 403)
