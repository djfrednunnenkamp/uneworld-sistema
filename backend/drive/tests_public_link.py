"""Link público de um arquivo do Drive: abre sem login, para quem tiver o endereço.

É a funcionalidade mais perigosa do Drive — expõe um arquivo para fora do
sistema —, então o que está travado aqui é sobretudo o que ela NÃO pode fazer:
não pode nascer sem permissão, não pode sobreviver ao desligamento, não pode
sobreviver à lixeira, e não pode servir HTML inline na origem da API.
"""
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from rest_framework.test import APITestCase

from drive.models import DriveNode, DrivePublicLink
from users_api.permissions import get_user_permissions

PNG = b'\x89PNG\r\n\x1a\n' + b'0' * 40


def _usuario(nome, **perms):
    u = User.objects.create_user(nome, f'{nome}@x.com', 'Senha!2345')
    p = get_user_permissions(u)
    for k, v in perms.items():
        setattr(p, k, v)
    p.save()
    return u


@override_settings(RATELIMIT_ENABLE=False)
class LinkPublicoTest(APITestCase):
    def setUp(self):
        self.dono = _usuario('dono', documentos_view=True, documentos_share=True,
                             documentos_upload=True, documentos_delete=True)
        self.client.force_authenticate(self.dono)
        self.node = DriveNode.objects.create(
            owner=self.dono, kind='file', name='foto.png', original_name='foto.png',
            file=SimpleUploadedFile('foto.png', PNG, content_type='image/png'),
            mime_type='image/png', file_size=len(PNG))

    def _ligar(self):
        return self.client.post(f'/api/drive/{self.node.id}/public-link/')

    # ── o caminho feliz ────────────────────────────────────────────────────
    def test_ligar_devolve_endereco_absoluto_que_abre_sem_login(self):
        r = self._ligar()
        self.assertEqual(r.status_code, 200)
        url = r.json()['url']
        self.assertTrue(url.startswith('http'), url)

        anonimo = APITestCase.client_class()          # sem autenticação nenhuma
        resp = anonimo.get(url)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp['Content-Type'], 'image/png')
        self.assertIn('inline', resp['Content-Disposition'])
        self.assertEqual(b''.join(resp.streaming_content), PNG)

    def test_ligar_duas_vezes_devolve_o_mesmo_endereco(self):
        # O botão é "copiar o link", não "gerar mais um".
        primeiro = self._ligar().json()['url']
        self.assertEqual(self._ligar().json()['url'], primeiro)
        self.assertEqual(self.node.public_links.count(), 1)

    def test_download_forcado_vira_anexo(self):
        url = self._ligar().json()['url']
        resp = APITestCase.client_class().get(url + '?download=1')
        self.assertEqual(resp.status_code, 200)
        self.assertIn('attachment', resp['Content-Disposition'])

    def test_conta_as_aberturas(self):
        url = self._ligar().json()['url']
        anonimo = APITestCase.client_class()
        anonimo.get(url); anonimo.get(url)
        self.assertEqual(DrivePublicLink.objects.get(node=self.node).opens, 2)

    # ── o que não pode ─────────────────────────────────────────────────────
    def test_desligar_derruba_o_endereco_na_hora(self):
        url = self._ligar().json()['url']
        self.assertEqual(self.client.delete(f'/api/drive/{self.node.id}/public-link/').status_code, 200)
        self.assertEqual(APITestCase.client_class().get(url).status_code, 404)

    def test_religar_gera_endereco_novo_e_o_antigo_nao_volta(self):
        antigo = self._ligar().json()['url']
        self.client.delete(f'/api/drive/{self.node.id}/public-link/')
        novo = self._ligar().json()['url']
        self.assertNotEqual(novo, antigo)
        self.assertEqual(APITestCase.client_class().get(antigo).status_code, 404)
        self.assertEqual(APITestCase.client_class().get(novo).status_code, 200)

    def test_mandar_para_a_lixeira_fecha_o_endereco(self):
        """Quem exclui um documento espera que ele PARE de ser acessível — e não
        que siga aberto para o mundo até o expurgo dos 30 dias."""
        url = self._ligar().json()['url']
        self.assertEqual(self.client.delete(f'/api/drive/{self.node.id}/').status_code, 204)
        self.assertEqual(APITestCase.client_class().get(url).status_code, 404)

    def test_token_inexistente_da_404_e_nao_403(self):
        # 403 confirmaria que aquele endereço um dia existiu.
        self.assertEqual(APITestCase.client_class().get('/api/drive/p/naoexiste/').status_code, 404)

    def test_sem_permissao_de_compartilhar_nao_cria_link(self):
        outro = _usuario('semshare', documentos_view=True, documentos_upload=True)
        self.client.force_authenticate(outro)
        node = DriveNode.objects.create(owner=outro, kind='file', name='a.png',
                                        file=SimpleUploadedFile('a.png', PNG))
        self.assertEqual(self.client.post(f'/api/drive/{node.id}/public-link/').status_code, 403)

    def test_nao_da_para_abrir_arquivo_de_outro_dono(self):
        alheio = _usuario('alheio', documentos_view=True, documentos_share=True)
        node = DriveNode.objects.create(owner=alheio, kind='file', name='b.png',
                                        file=SimpleUploadedFile('b.png', PNG))
        # `get_queryset` limita ao dono: para quem não é, o arquivo nem existe.
        self.assertEqual(self.client.post(f'/api/drive/{node.id}/public-link/').status_code, 404)

    def test_pasta_nao_tem_link_publico(self):
        pasta = DriveNode.objects.create(owner=self.dono, kind='folder', name='Pasta')
        r = self.client.post(f'/api/drive/{pasta.id}/public-link/')
        self.assertEqual(r.status_code, 400)

    def test_arquivo_com_bytes_de_html_nunca_abre_inline(self):
        """Stored XSS: servido inline na origem da API, o HTML executaria ali."""
        veneno = DriveNode.objects.create(
            owner=self.dono, kind='file', name='nota.png', original_name='nota.png',
            file=SimpleUploadedFile('nota.png', b'<html><script>alert(1)</script>',
                                    content_type='image/png'),
            mime_type='image/png')
        url = self.client.post(f'/api/drive/{veneno.id}/public-link/').json()['url']
        resp = APITestCase.client_class().get(url)
        self.assertEqual(resp['Content-Type'], 'application/octet-stream')
        self.assertIn('attachment', resp['Content-Disposition'])
        self.assertEqual(resp['X-Content-Type-Options'], 'nosniff')

    def test_link_publico_nao_pode_ser_guardado_por_proxy(self):
        url = self._ligar().json()['url']
        resp = APITestCase.client_class().get(url)
        self.assertIn('no-store', resp['Cache-Control'])

    def test_tokens_sao_imprevisiveis_e_longos(self):
        outro = DriveNode.objects.create(owner=self.dono, kind='file', name='c.png',
                                         file=SimpleUploadedFile('c.png', PNG))
        a = self._ligar().json()['url']
        b = self.client.post(f'/api/drive/{outro.id}/public-link/').json()['url']
        self.assertNotEqual(a, b)
        for link in DrivePublicLink.objects.all():
            self.assertGreaterEqual(len(link.token), 40)

    # ── o que a tela precisa saber ─────────────────────────────────────────
    def test_a_listagem_diz_quais_arquivos_estao_abertos_para_fora(self):
        r = self.client.get('/api/drive/')
        achado = next(n for n in r.json()['nodes'] if n['id'] == self.node.id)
        self.assertIsNone(achado['public_url'])
        self._ligar()
        r = self.client.get('/api/drive/')
        achado = next(n for n in r.json()['nodes'] if n['id'] == self.node.id)
        self.assertTrue(achado['public_url'])

    def test_ligar_e_desligar_ficam_na_auditoria(self):
        from audit.models import AuditLog
        self._ligar()
        self.client.delete(f'/api/drive/{self.node.id}/public-link/')
        registros = AuditLog.objects.filter(object_id=self.node.id, model_name='DriveNode')
        textos = ' '.join(str(r.changes) for r in registros)
        self.assertIn('ligado', textos)
        self.assertIn('desligado', textos)
