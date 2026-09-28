"""QUEM NÃO TEM A SENHA NÃO ENTRA — a verificação de segurança do link público.

Pedido do Fred (25/09/2026): o material do guia (passaporte, visto e aéreo de
quarenta pessoas) sai num link que qualquer um abre. Ele passou a poder ter
SENHA e a valer só até o dia seguinte ao fim da viagem — e pediu, com estas
palavras, *"uma verificação de segurança para checar se isso tá válido, se a
outra pessoa sem permissão alguma consegue acessar a página"*.

Este arquivo é essa verificação. Cada teste é uma tentativa de entrar sem ter
o direito; o que se cobra é a porta fechada.
"""
import io
import tempfile
import zipfile

from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.test import TestCase, override_settings
from django.utils import timezone
from datetime import timedelta
from rest_framework.test import APIClient

from .models import DriveNode, DrivePublicLink

MEDIA_TMP = tempfile.mkdtemp(prefix='uneworld-test-link-')


@override_settings(MEDIA_ROOT=MEDIA_TMP)
class LinkComSenhaTest(TestCase):
    SENHA = 'guia-2026-XYZ'

    def setUp(self):
        User = get_user_model()
        self.dono = User.objects.create_user('zzdono', 'd@x.com', 'x')
        self.pasta = DriveNode.objects.create(owner=self.dono, kind='folder', name='Combo da viagem')
        self.arquivo = DriveNode.objects.create(owner=self.dono, parent=self.pasta, kind='file',
                                                name='passaportes.pdf', original_name='passaportes.pdf',
                                                mime_type='application/pdf', file_size=5)
        self.arquivo.file.save('passaportes.pdf', ContentFile(b'%PDF-1.4 teste'), save=True)
        self.link = DrivePublicLink.objects.create(node=self.pasta, created_by=self.dono)
        self.link.definir_senha(self.SENHA)
        self.link.save()
        self.fora = APIClient()          # quem tem o endereço e mais nada

    def url(self, o=''):
        return f'/api/drive/p/{self.link.token}/{o}'

    # ── a porta fechada ─────────────────────────────────────────────────────
    def test_sem_senha_a_pagina_nao_conta_NADA_do_conteudo(self):
        r = self.fora.get(self.url('info/'))
        self.assertEqual(r.status_code, 401)
        self.assertEqual(r.data['precisa_senha'], True)
        self.assertEqual(r.data['precisa_identificacao'], False)
        corpo = str(r.content)
        self.assertNotIn('Combo da viagem', corpo, 'nem o nome da pasta vaza')
        self.assertNotIn('passaportes', corpo, 'nem a relação de arquivos')

    def test_sem_senha_o_arquivo_nao_sai(self):
        r = self.fora.get(self.url(f'?item={self.arquivo.id}'))
        self.assertEqual(r.status_code, 401)

    def test_sem_senha_o_zip_nao_sai(self):
        self.assertEqual(self.fora.get(self.url('zip/')).status_code, 401)

    def test_sem_senha_a_miniatura_nao_sai(self):
        """Aqui responde 404 antes mesmo da senha, e está certo: miniatura é
        coisa de ARQUIVO, e este link é de pasta. O que o teste cobra é que
        nada saia — a porta fechada pode ser 401 ou 404, nunca 200."""
        self.assertNotEqual(self.fora.get(self.url('thumb/')).status_code, 200)

    def test_sem_senha_a_miniatura_de_um_ARQUIVO_protegido_tambem_nao_sai(self):
        from django.core.files.base import ContentFile as _CF
        solto = DriveNode.objects.create(owner=self.dono, kind='file', name='x.docx',
                                         original_name='x.docx', mime_type='application/vnd.ms-word')
        solto.file.save('x.docx', _CF(b'PK'), save=True)
        solto.thumb.save('x.png', _CF(b'\x89PNG'), save=True)
        link = DrivePublicLink.objects.create(node=solto, created_by=self.dono)
        link.definir_senha('abc'); link.save()
        self.assertEqual(APIClient().get(f'/api/drive/p/{link.token}/thumb/').status_code, 401)

    def test_senha_errada_nao_abre_e_nao_conta_mais_do_que_precisa(self):
        """A resposta de quem errou diz só "não passou" — nunca o que faltou.

        Ela carrega o que a página precisa para se desenhar (quais campos a
        porta pede) e o aviso de que a tentativa não passou, que quem tentou
        já sabe. O que ela não diz é QUAL campo não bateu: "a senha está
        certa, erre só o resto" é meio caminho andado para quem adivinha.
        """
        r = self.fora.post(self.url('entrar/'), {'senha': 'chute'}, format='json')
        self.assertEqual(r.status_code, 401)
        self.assertEqual(r.data, {'precisa_senha': True, 'precisa_identificacao': False, 'errou': True})
        self.assertEqual(self.fora.get(self.url('info/')).status_code, 401)

    def test_a_senha_NAO_aparece_em_lugar_nenhum_da_resposta(self):
        self.link.refresh_from_db()
        self.assertNotIn(self.SENHA, self.link.senha_hash, 'a senha é guardada em hash')
        r = self.fora.post(self.url('entrar/'), {'senha': self.SENHA}, format='json')
        self.assertNotIn(self.SENHA, str(r.content))

    # ── a porta aberta, para quem tem a senha ───────────────────────────────
    def test_com_a_senha_certa_entra_e_o_resto_abre(self):
        r = self.fora.post(self.url('entrar/'), {'senha': self.SENHA}, format='json')
        self.assertEqual(r.status_code, 200)
        info = self.fora.get(self.url('info/'))
        self.assertEqual(info.status_code, 200)
        self.assertEqual(info.data['name'], 'Combo da viagem')
        arquivo = self.fora.get(self.url(f'?item={self.arquivo.id}'))
        self.assertEqual(arquivo.status_code, 200)
        z = self.fora.get(self.url('zip/'))
        self.assertEqual(z.status_code, 200)
        self.assertTrue(zipfile.ZipFile(io.BytesIO(b''.join(z.streaming_content))).namelist())

    # ── as portas laterais ──────────────────────────────────────────────────
    def test_a_prova_de_UM_link_nao_abre_o_OUTRO(self):
        """O cookie carrega o token assinado: copiá-lo para outro link não vale."""
        outra = DriveNode.objects.create(owner=self.dono, kind='folder', name='Outra pasta')
        outro = DrivePublicLink.objects.create(node=outra, created_by=self.dono)
        outro.definir_senha('outra-senha'); outro.save()
        self.fora.post(self.url('entrar/'), {'senha': self.SENHA}, format='json')
        r = self.fora.get(f'/api/drive/p/{outro.token}/info/')
        self.assertEqual(r.status_code, 401, 'entrar num link não pode abrir o vizinho')

    def test_cookie_inventado_nao_abre(self):
        cliente = APIClient()
        cliente.cookies[f'up_{self.link.token[:10]}'] = self.link.token   # sem a assinatura
        self.assertEqual(cliente.get(self.url('info/')).status_code, 401)

    def test_link_VENCIDO_nao_abre_nem_com_a_senha_certa(self):
        self.link.expires_at = timezone.now() - timedelta(minutes=1)
        self.link.save(update_fields=['expires_at'])
        self.assertEqual(self.fora.post(self.url('entrar/'), {'senha': self.SENHA}, format='json').status_code, 404)
        self.assertEqual(self.fora.get(self.url('info/')).status_code, 404)

    def test_link_DESLIGADO_nao_abre_nem_com_a_senha_certa(self):
        self.fora.post(self.url('entrar/'), {'senha': self.SENHA}, format='json')   # entra antes
        self.link.revoked_at = timezone.now()
        self.link.save(update_fields=['revoked_at'])
        self.assertEqual(self.fora.get(self.url('info/')).status_code, 404,
                         'desligar vale AGORA, mesmo para quem já tinha entrado')

    def test_arquivo_de_FORA_da_pasta_nao_sai_nem_com_a_senha(self):
        de_outro = DriveNode.objects.create(owner=self.dono, kind='file', name='segredo.pdf',
                                            original_name='segredo.pdf', mime_type='application/pdf')
        de_outro.file.save('segredo.pdf', ContentFile(b'%PDF-1.4 nao'), save=True)
        self.fora.post(self.url('entrar/'), {'senha': self.SENHA}, format='json')
        self.assertEqual(self.fora.get(self.url(f'?item={de_outro.id}')).status_code, 404)

    def test_link_SEM_senha_segue_aberto_como_sempre(self):
        """A proteção é opcional: quem não pediu senha não ganhou porta."""
        aberta = DriveNode.objects.create(owner=self.dono, kind='folder', name='Sem senha')
        DriveNode.objects.create(owner=self.dono, parent=aberta, kind='file', name='a.pdf',
                                 original_name='a.pdf', mime_type='application/pdf')
        link = DrivePublicLink.objects.create(node=aberta, created_by=self.dono)
        self.assertEqual(APIClient().get(f'/api/drive/p/{link.token}/info/').status_code, 200)
