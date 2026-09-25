"""O COMBO PRÉ-VIAGEM — a pasta da viagem, montada num clique.

Pedido do Fred (25/09/2026): um botão que separa *"o arquivo que é pra
imprimir"* (listas por hotel, lista completa, acionamento do seguro, roteiro) do
que *"vai pra levar"* (passaportes, vistos e aéreos do grupo, um PDF cada), e já
entrega pronto para imprimir, baixar em zip ou mandar para o guia.

Os PDFs são montados no NAVEGADOR (é lá que vivem os geradores da casa) e sobem
para cá. O que se testa aqui é o que o servidor faz com eles: guardar no Drive,
abrir o link da pasta e mandar o endereço — nunca os arquivos.
"""
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from rest_framework.test import APIClient

from drive.models import DriveNode, DrivePublicLink
from trips.models import PassengerList
from users_api.models import UserPermissions

PDF = b'%PDF-1.4\n%%EOF\n'


def pdf(nome):
    return SimpleUploadedFile(nome, PDF, content_type='application/pdf')


class ComboPreViagemTest(TestCase):
    def setUp(self):
        self.u = User.objects.create_user('op', 'op@x.com', 'pw12345678')
        p, _ = UserPermissions.objects.get_or_create(user=self.u)
        p.voucher_view = True
        p.voucher_combo = True
        p.save()
        self.client = APIClient()
        self.client.force_authenticate(self.u)
        self.pl = PassengerList.objects.create(name='Alpes Europeus')

    def _gerar(self, nomes=('Combo para imprimir.pdf', 'Passaportes Gp Alpes Europeus.pdf')):
        return self.client.post(f'/api/vouchers/{self.pl.id}/combo/',
                                {'file': [pdf(n) for n in nomes]}, format='multipart')

    def test_o_combo_vira_uma_pasta_com_link(self):
        r = self._gerar()
        self.assertEqual(r.status_code, 200, r.content)
        d = r.json()
        self.assertEqual(len(d['itens']), 2)
        self.assertIn('/p/', d['url'])
        pasta = DriveNode.objects.get(pk=d['folder_id'])
        self.assertEqual(pasta.name, 'Combo pré-viagem — Alpes Europeus')
        self.assertEqual(pasta.owner, self.u, 'os arquivos ficam no Drive de quem gerou')
        self.assertTrue(DrivePublicLink.objects.filter(node=pasta, revoked_at__isnull=True).exists())

    def test_o_link_publico_abre_a_relacao_sem_login(self):
        url = self._gerar().json()['url']
        token = url.rsplit('/', 1)[-1]
        publico = APIClient()
        info = publico.get(f'/api/drive/p/{token}/info/')
        self.assertEqual(info.status_code, 200, info.content)
        self.assertEqual(info.json()['count'], 2)
        self.assertEqual(publico.get(f'/api/drive/p/{token}/zip/').status_code, 200)

    def test_gerar_de_novo_substitui_e_mantem_o_endereco(self):
        """O guia não precisa de três versões do mesmo combo — e o link que já
        foi mandado não pode parar de valer."""
        primeiro = self._gerar().json()
        segundo = self._gerar(('Combo para imprimir.pdf',)).json()
        self.assertEqual(primeiro['folder_id'], segundo['folder_id'])
        self.assertEqual(primeiro['url'], segundo['url'])
        pasta = DriveNode.objects.get(pk=segundo['folder_id'])
        vivos = pasta.children.filter(is_deleted=False)
        self.assertEqual([n.name for n in vivos], ['Combo para imprimir.pdf'])
        # Os antigos não somem do banco: vão para a lixeira, restauráveis.
        self.assertEqual(pasta.children.filter(is_deleted=True).count(), 2)

    def test_so_pdf_entra(self):
        r = self.client.post(f'/api/vouchers/{self.pl.id}/combo/',
                             {'file': SimpleUploadedFile('planilha.xlsx', b'x')}, format='multipart')
        self.assertEqual(r.status_code, 400, r.content)

    def test_sem_permissao_de_combo_nao_passa(self):
        p = UserPermissions.objects.get(user=self.u)
        p.voucher_combo = False
        p.save()
        # As permissões são memoizadas NA INSTÂNCIA do usuário (uma leitura por
        # request); o teste segura a mesma instância entre as chamadas.
        self.u = User.objects.get(pk=self.u.pk)
        self.client.force_authenticate(self.u)
        self.assertEqual(self._gerar().status_code, 403)

    def test_enviar_manda_o_link_e_nao_os_arquivos(self):
        self._gerar()
        r = self.client.post(f'/api/vouchers/{self.pl.id}/combo/enviar/',
                             {'emails': 'guia@x.com, nada', 'mensagem': 'Segue o combo.'}, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()['enviados'], ['guia@x.com'])
        self.assertEqual(r.json()['invalidos'], ['nada'])
        self.assertIn('/p/', r.json()['url'])

    def test_enviar_antes_de_gerar_nao_sai(self):
        r = self.client.post(f'/api/vouchers/{self.pl.id}/combo/enviar/',
                             {'emails': 'guia@x.com'}, format='json')
        self.assertEqual(r.status_code, 400, r.content)
