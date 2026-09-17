"""O "Trabalhe conosco" — a porta que recebe ARQUIVO de quem não está logado.

Junto com o envio de documento do passageiro, é uma das duas portas do sistema
em que um anônimo escreve um arquivo no disco. A diferença é que aquela exige
o token do pedido na URL e esta não exige nada: qualquer um na internet pode
chamar. Os testes abaixo existem para que o que ela aceita continue sendo
exatamente o que está escrito aqui.

O que mais importa: o tipo é conferido pelos BYTES. Extensão e `content_type`
são escolhidos por quem envia, e aceitar qualquer um dos dois como prova
transformaria esta porta num jeito de hospedar arquivo arbitrário num domínio
da UneWorld.
"""
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from rest_framework.test import APIClient

from curriculos.models import Curriculo
from users_api.models import UserPermissions

User = get_user_model()

ENVIAR = '/api/curriculos/enviar/'

PDF = b'%PDF-1.4\n' + b'conteudo do curriculo ' * 20
DOCX = b'PK\x03\x04' + b'\x00' * 40
DOC = b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1' + b'\x00' * 40


def arquivo(nome='curriculo.pdf', dados=PDF, tipo='application/pdf'):
    return SimpleUploadedFile(nome, dados, content_type=tipo)


class EnvioPublicoTest(TestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()   # de propósito: ninguém autenticado

    def _dados(self, **extra):
        base = {
            'nome': 'Ana Paula Souza',
            'email': 'ana@exemplo.com',
            'telefone': '(51) 99888-7766',
            'areas': 'comercial,vendas',
            'arquivo': arquivo(),
        }
        base.update(extra)
        return base

    def test_candidato_anonimo_consegue_enviar(self):
        r = self.client.post(ENVIAR, self._dados(), format='multipart')
        self.assertEqual(r.status_code, 201)
        self.assertEqual(r.data, {'ok': True})

        c = Curriculo.objects.get()
        self.assertEqual(c.nome, 'Ana Paula Souza')
        self.assertEqual(c.status, 'novo')
        self.assertTrue(c.arquivo)

    def test_o_nome_original_do_arquivo_e_guardado_mas_o_disco_recebe_um_uuid(self):
        """O nome do candidato é o que a tela mostra; o que vai para o disco não
        pode vir de fora."""
        self.client.post(ENVIAR, self._dados(
            arquivo=arquivo('Currículo Ana Paula 2026.pdf')), format='multipart')
        c = Curriculo.objects.get()
        self.assertIn('Ana Paula', c.arquivo_nome)
        self.assertNotIn('Ana Paula', c.arquivo.name)
        self.assertTrue(c.arquivo.name.startswith('curriculos/'))
        self.assertGreater(c.arquivo_bytes, 0)

    def test_doc_e_docx_tambem_entram(self):
        for nome, dados in [('cv.docx', DOCX), ('cv.doc', DOC)]:
            Curriculo.objects.all().delete()
            cache.clear()
            r = self.client.post(ENVIAR, self._dados(arquivo=arquivo(nome, dados)),
                                 format='multipart')
            self.assertEqual(r.status_code, 201, nome)

    def test_executavel_com_nome_de_pdf_nao_entra(self):
        """A extensão diz .pdf e o `content_type` diz application/pdf — os dois
        são escolhidos por quem envia. Os bytes não."""
        r = self.client.post(ENVIAR, self._dados(
            arquivo=arquivo('curriculo.pdf', b'MZ\x90\x00executavel', 'application/pdf'),
        ), format='multipart')
        self.assertEqual(r.status_code, 400)
        self.assertFalse(Curriculo.objects.exists())

    def test_html_disfarcado_de_pdf_nao_entra(self):
        r = self.client.post(ENVIAR, self._dados(
            arquivo=arquivo('cv.pdf', b'<html><script>alert(1)</script></html>', 'application/pdf'),
        ), format='multipart')
        self.assertEqual(r.status_code, 400)
        self.assertFalse(Curriculo.objects.exists())

    def test_arquivo_grande_demais_nao_entra(self):
        grande = b'%PDF-1.4\n' + b'x' * (5 * 1024 * 1024)
        r = self.client.post(ENVIAR, self._dados(arquivo=arquivo('cv.pdf', grande)),
                             format='multipart')
        self.assertEqual(r.status_code, 400)
        self.assertFalse(Curriculo.objects.exists())

    def test_arquivo_vazio_nao_entra(self):
        r = self.client.post(ENVIAR, self._dados(arquivo=arquivo('cv.pdf', b'')),
                             format='multipart')
        self.assertEqual(r.status_code, 400)

    def test_area_inventada_e_descartada(self):
        r = self.client.post(ENVIAR, self._dados(areas='comercial,diretoria,vendas'),
                             format='multipart')
        self.assertEqual(r.status_code, 201)
        self.assertEqual(Curriculo.objects.get().areas, 'comercial,vendas')

    def test_sem_email_e_sem_telefone_nao_entra(self):
        r = self.client.post(ENVIAR, self._dados(email='', telefone=''), format='multipart')
        self.assertEqual(r.status_code, 400)

    def test_o_candidato_nao_escolhe_situacao_nem_responsavel(self):
        chefe = User.objects.create_user('rh', 'rh@x.com', 'pw12345678')
        r = self.client.post(ENVIAR, self._dados(
            status='aprovado', responsavel=chefe.pk, observacoes='contratem-me',
        ), format='multipart')
        self.assertEqual(r.status_code, 201)

        c = Curriculo.objects.get()
        self.assertEqual(c.status, 'novo')
        self.assertIsNone(c.responsavel)
        self.assertEqual(c.observacoes, '')

    def test_armadilha_responde_sucesso_e_nao_grava(self):
        r = self.client.post(ENVIAR, self._dados(website='http://spam.example'),
                             format='multipart')
        self.assertEqual(r.status_code, 201)
        self.assertFalse(Curriculo.objects.exists())

    def test_o_teto_por_ip_corta_o_excesso(self):
        for _ in range(5):
            self.client.post(ENVIAR, self._dados(), format='multipart')
        r = self.client.post(ENVIAR, self._dados(), format='multipart')
        self.assertEqual(r.status_code, 429)


class TriagemInternaTest(TestCase):
    def setUp(self):
        cache.clear()
        self.c = Curriculo.objects.create(nome='Bruno Lima', email='bruno@x.com',
                                          areas='financeiro', arquivo_nome='cv.pdf')
        self.c.arquivo.save('cv.pdf', SimpleUploadedFile('cv.pdf', PDF), save=True)
        self.client = APIClient()

    def _usuario(self, **perms):
        u = User.objects.create_user(f'u{id(perms)}', 'u@x.com', 'pw12345678')
        UserPermissions.objects.update_or_create(user=u, defaults=perms)
        return u

    def test_sem_permissao_nao_ve_a_lista(self):
        self.client.force_authenticate(self._usuario())
        self.assertEqual(self.client.get('/api/curriculos/').status_code, 403)

    def test_quem_tem_curriculos_view_ve_a_lista(self):
        self.client.force_authenticate(self._usuario(curriculos_view=True))
        r = self.client.get('/api/curriculos/')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.data['count'], 1)

    def test_a_lista_nao_entrega_a_url_do_arquivo(self):
        """O arquivo mora no storage privado justamente para não ter URL. Se o
        serializer expusesse o FileField, haveria um caminho até ele fora da
        view que checa permissão."""
        self.client.force_authenticate(self._usuario(curriculos_view=True))
        r = self.client.get('/api/curriculos/')
        self.assertNotIn('arquivo', r.data['results'][0])
        self.assertTrue(r.data['results'][0]['tem_arquivo'])

    def test_sem_permissao_nao_baixa_o_arquivo(self):
        self.client.force_authenticate(self._usuario())
        r = self.client.get(f'/api/curriculos/{self.c.pk}/arquivo/')
        self.assertEqual(r.status_code, 403)

    def test_baixar_devolve_anexo_com_o_nome_original_e_nunca_inline(self):
        self.client.force_authenticate(self._usuario(curriculos_view=True))
        r = self.client.get(f'/api/curriculos/{self.c.pk}/arquivo/')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r['Content-Type'], 'application/octet-stream')
        self.assertIn('attachment', r['Content-Disposition'])
        self.assertIn('cv.pdf', r['Content-Disposition'])
        self.assertEqual(r['X-Content-Type-Options'], 'nosniff')

    def test_a_triagem_muda_situacao_mas_nao_reescreve_a_candidatura(self):
        self.client.force_authenticate(self._usuario(curriculos_view=True, curriculos_edit=True))
        r = self.client.patch(f'/api/curriculos/{self.c.pk}/',
                              {'status': 'em_analise', 'observacoes': 'agendar conversa',
                               'nome': 'Nome Trocado'}, format='json')
        self.assertEqual(r.status_code, 200)

        self.c.refresh_from_db()
        self.assertEqual(self.c.status, 'em_analise')
        self.assertEqual(self.c.observacoes, 'agendar conversa')
        self.assertEqual(self.c.nome, 'Bruno Lima')

    def test_nao_se_cadastra_curriculo_a_mao(self):
        self.client.force_authenticate(self._usuario(curriculos_view=True, curriculos_edit=True))
        r = self.client.post('/api/curriculos/', {'nome': 'X'}, format='json')
        self.assertEqual(r.status_code, 405)

    def test_o_resumo_conta_por_area(self):
        Curriculo.objects.create(nome='Carla', email='c@x.com', areas='financeiro,vendas')
        self.client.force_authenticate(self._usuario(curriculos_view=True))
        r = self.client.get('/api/curriculos/resumo/')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.data['total'], 2)
        self.assertEqual(r.data['por_area']['financeiro'], 2)
        self.assertEqual(r.data['por_area']['vendas'], 1)
        self.assertEqual(r.data['por_area']['comercial'], 0)
