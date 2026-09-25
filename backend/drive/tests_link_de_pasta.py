"""O LINK PÚBLICO DE UMA PASTA — vários arquivos num endereço só.

Pedido do Fred (25/09/2026), junto com o combo pré-viagem: o combo gera cinco
ou seis PDFs e o guia recebe UM link por e-mail ou WhatsApp. O link público do
Drive só abria arquivo; mandar seis links seria mandar seis chances de alguém
abrir só o primeiro.

O que estes testes cobram é o que separa um link público de um vazamento: só os
filhos diretos, nada de subpasta, e 404 (nunca 403) para tudo o que não vale.
"""
import io
from django.contrib.auth.models import User
from django.test import TestCase
from django.core.files.base import ContentFile
from rest_framework.test import APIClient

from drive.models import DriveNode, DrivePublicLink
from users_api.models import UserPermissions


def arquivo(dono, pasta, nome, dados=b'%PDF-1.4 teste'):
    no = DriveNode.objects.create(owner=dono, parent=pasta, kind='file', name=nome,
                                  original_name=nome, file_size=len(dados))
    no.file.save(nome, ContentFile(dados), save=True)
    return no


class LinkDePastaTest(TestCase):
    def setUp(self):
        self.u = User.objects.create_user('op', 'op@x.com', 'pw12345678')
        perms, _ = UserPermissions.objects.get_or_create(user=self.u)
        perms.documentos_view = True
        perms.documentos_public_link = True
        perms.save()
        self.client = APIClient()
        self.client.force_authenticate(self.u)
        self.pasta = DriveNode.objects.create(owner=self.u, kind='folder', name='Combo pré-viagem')
        self.a = arquivo(self.u, self.pasta, 'Passaportes.pdf')
        self.b = arquivo(self.u, self.pasta, 'Vistos.pdf')

    def _link(self):
        r = self.client.post(f'/api/drive/{self.pasta.id}/public-link/', {}, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        return DrivePublicLink.objects.get(node=self.pasta).token

    def test_a_pasta_agora_tem_link_publico(self):
        token = self._link()
        publico = APIClient()
        r = publico.get(f'/api/drive/p/{token}/info/')
        self.assertEqual(r.status_code, 200, r.content)
        d = r.json()
        self.assertEqual(d['kind'], 'folder')
        self.assertEqual(d['count'], 2)
        self.assertEqual(sorted(i['name'] for i in d['itens']), ['Passaportes.pdf', 'Vistos.pdf'])
        # O que a página NÃO recebe: dono, pasta-mãe, nada do sistema.
        self.assertNotIn('owner', d)

    def test_baixa_um_arquivo_pelo_id_que_a_pagina_recebeu(self):
        token = self._link()
        publico = APIClient()
        r = publico.get(f'/api/drive/p/{token}/?item={self.a.id}')
        self.assertEqual(r.status_code, 200)

    def test_id_de_fora_da_pasta_responde_404(self):
        """403 confirmaria que aquele arquivo existe."""
        outra = DriveNode.objects.create(owner=self.u, kind='folder', name='Outra')
        alheio = arquivo(self.u, outra, 'Sigiloso.pdf')
        token = self._link()
        publico = APIClient()
        self.assertEqual(publico.get(f'/api/drive/p/{token}/?item={alheio.id}').status_code, 404)
        self.assertEqual(publico.get(f'/api/drive/p/{token}/').status_code, 404)

    def test_subpasta_nao_entra(self):
        """O link é de uma pasta montada para mandar, não de uma árvore."""
        dentro = DriveNode.objects.create(owner=self.u, parent=self.pasta, kind='folder', name='Interno')
        arquivo(self.u, dentro, 'Nao vai.pdf')
        token = self._link()
        d = APIClient().get(f'/api/drive/p/{token}/info/').json()
        self.assertEqual([i['name'] for i in d['itens']], ['Passaportes.pdf', 'Vistos.pdf'])

    def test_baixar_tudo_em_zip(self):
        import zipfile
        token = self._link()
        r = APIClient().get(f'/api/drive/p/{token}/zip/')
        self.assertEqual(r.status_code, 200)
        z = zipfile.ZipFile(io.BytesIO(b''.join(r.streaming_content)))
        self.assertEqual(sorted(z.namelist()), ['Passaportes.pdf', 'Vistos.pdf'])

    def test_desligar_o_link_fecha_tudo(self):
        token = self._link()
        self.client.delete(f'/api/drive/{self.pasta.id}/public-link/')
        publico = APIClient()
        self.assertEqual(publico.get(f'/api/drive/p/{token}/info/').status_code, 404)
        self.assertEqual(publico.get(f'/api/drive/p/{token}/zip/').status_code, 404)
        self.assertEqual(publico.get(f'/api/drive/p/{token}/?item={self.a.id}').status_code, 404)

    def test_arquivo_excluido_some_da_relacao(self):
        token = self._link()
        self.a.is_deleted = True
        self.a.save(update_fields=['is_deleted'])
        d = APIClient().get(f'/api/drive/p/{token}/info/').json()
        self.assertEqual([i['name'] for i in d['itens']], ['Vistos.pdf'])

    def test_mandar_o_link_por_email(self):
        self._link()
        r = self.client.post(f'/api/drive/{self.pasta.id}/enviar_link/',
                             {'emails': 'guia@x.com, invalido', 'mensagem': 'Segue o combo.'}, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()['enviados'], ['guia@x.com'])
        self.assertEqual(r.json()['invalidos'], ['invalido'])
        self.assertIn('/p/', r.json()['url'])

    def test_sem_link_ativo_o_email_nao_sai(self):
        """Mandar o link não é o mesmo que ABRIR o item para a internet — isso é
        decisão do dono, e fica registrada como tal."""
        r = self.client.post(f'/api/drive/{self.pasta.id}/enviar_link/',
                             {'emails': 'guia@x.com'}, format='json')
        self.assertEqual(r.status_code, 400, r.content)
