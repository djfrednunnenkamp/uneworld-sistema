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
import io
import os
import shutil
import tempfile
import zipfile

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from curriculos.models import Curriculo
from users_api.models import UserPermissions

User = get_user_model()

ENVIAR = '/api/curriculos/enviar/'


def _zip(*nomes):
    """Um zip de verdade com os arquivos `nomes` dentro (conteúdo irrelevante)."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w') as z:
        for nome in nomes:
            z.writestr(nome, '<x/>')
    return buf.getvalue()


PDF = b'%PDF-1.4\n' + b'conteudo do curriculo ' * 20
# O mínimo que faz de um zip um .docx: o corpo do documento em word/document.xml.
DOCX = _zip('[Content_Types].xml', 'word/document.xml')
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

    def test_o_nome_que_o_candidato_deu_ao_arquivo_nao_e_guardado(self):
        """Nem no disco, nem no banco (Fred, 05/10/2026). O que a tela mostra e o
        que o download devolve é montado dos DADOS do candidato
        (`core/nomesDeDownload.py`) — e, por isso, acompanha uma correção no
        nome dele em vez de ficar preso ao arquivo que ele mandou."""
        from core.nomesDeDownload import nome_de_curriculo
        self.client.post(ENVIAR, self._dados(
            arquivo=arquivo('cv final 2 (1).pdf')), format='multipart')
        c = Curriculo.objects.get()
        self.assertNotIn('cv final', c.arquivo.name)
        self.assertTrue(c.arquivo.name.startswith('curriculos/'))
        self.assertGreater(c.arquivo_bytes, 0)
        # Nenhuma coluna de texto do registro guarda o nome enviado.
        guardado = ' '.join(str(getattr(c, f.name) or '') for f in c._meta.concrete_fields
                            if f.get_internal_type() in ('CharField', 'TextField'))
        self.assertNotIn('cv final', guardado)
        self.assertEqual(nome_de_curriculo(c), 'Currículo - Ana Paula Souza - Comercial e Vendas.pdf')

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

    def test_zip_qualquer_com_nome_de_docx_nao_entra(self):
        """`PK\\x03\\x04` é o começo de todo zip. Um .jar ou um zip de executáveis
        renomeado para .docx passava pela assinatura; o que prova que é Word é o
        `word/document.xml` lá dentro."""
        for dados in (_zip('malware.exe', 'leia-me.txt'), b'PK\x03\x04' + b'\x00' * 40):
            r = self.client.post(ENVIAR, self._dados(
                arquivo=arquivo('cv.docx', dados,
                                'application/vnd.openxmlformats-officedocument.wordprocessingml.document'),
            ), format='multipart')
            self.assertEqual(r.status_code, 400)
        self.assertFalse(Curriculo.objects.exists())

    def test_a_extensao_no_disco_vem_dos_bytes_e_nao_do_nome(self):
        """Um PDF chamado "cv.html" é um PDF: vai para o disco como .pdf — e é
        do disco que a extensão do nome baixado sai."""
        casos = [('cv.html', PDF, '.pdf'), ('curriculo.pdf', DOCX, '.docx'),
                 ('sem-extensao', DOC, '.doc')]
        for nome, dados, ext in casos:
            Curriculo.objects.all().delete()
            cache.clear()
            r = self.client.post(ENVIAR, self._dados(arquivo=arquivo(nome, dados)),
                                 format='multipart')
            self.assertEqual(r.status_code, 201, nome)
            c = Curriculo.objects.get()
            self.assertTrue(c.arquivo.name.endswith(ext), f'{nome} → {c.arquivo.name}')
            from core.nomesDeDownload import nome_de_curriculo
            self.assertTrue(nome_de_curriculo(c).endswith(ext), nome)

    def test_content_length_acima_do_teto_e_recusado_antes_de_ler_o_corpo(self):
        """O cabeçalho já diz que não cabe: 413 sem parsear o multipart e sem
        gravar nada — e com o CORS do site, para o formulário ver o motivo."""
        site = 'https://uneworld.com.br'
        with self.settings(SITE_PUBLIC_ORIGINS=[site]):
            r = self.client.post(ENVIAR, self._dados(), format='multipart',
                                 CONTENT_LENGTH=str(7 * 1024 * 1024), HTTP_ORIGIN=site)
        self.assertEqual(r.status_code, 413)
        self.assertEqual(r.headers.get('Access-Control-Allow-Origin'), site)
        self.assertFalse(Curriculo.objects.exists())

    def test_o_teto_do_content_length_vale_so_para_a_porta_publica(self):
        """O middleware não pode virar limite de upload do resto da API."""
        from core.middleware import TetoDoCorpoNasPortasPublicasMiddleware
        from django.test import RequestFactory
        chamou = []
        mw = TetoDoCorpoNasPortasPublicasMiddleware(lambda req: chamou.append(req) or 'ok')
        req = RequestFactory().post('/api/drive/upload/', data=b'x', content_type='application/octet-stream',
                                    CONTENT_LENGTH=str(50 * 1024 * 1024))
        self.assertEqual(mw(req), 'ok')
        self.assertEqual(len(chamou), 1)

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
                                          areas='financeiro')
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

    def test_baixar_devolve_anexo_com_o_nome_descritivo_e_nunca_inline(self):
        self.client.force_authenticate(self._usuario(curriculos_view=True))
        r = self.client.get(f'/api/curriculos/{self.c.pk}/arquivo/')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r['Content-Type'], 'application/octet-stream')
        self.assertIn('attachment', r['Content-Disposition'])
        # O nome diz de QUEM é o currículo, e não como o candidato salvou o arquivo.
        self.assertIn('Bruno Lima', r['Content-Disposition'])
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

    def test_put_nao_existe_so_patch(self):
        """Como nos leads: a triagem é PATCH. PUT pediria a candidatura inteira."""
        self.client.force_authenticate(self._usuario(curriculos_view=True, curriculos_edit=True))
        r = self.client.put(f'/api/curriculos/{self.c.pk}/',
                            {'nome': 'Bruno Lima', 'status': 'aprovado'}, format='json')
        self.assertEqual(r.status_code, 405)
        self.c.refresh_from_db()
        self.assertEqual(self.c.status, 'novo')

    def test_filtro_por_data(self):
        self.client.force_authenticate(self._usuario(curriculos_view=True))
        hoje = timezone.localdate(self.c.created_at).isoformat()
        r = self.client.get('/api/curriculos/', {'de': hoje, 'ate': hoje})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.data['count'], 1)

    def test_filtro_com_data_invalida_e_400_e_nao_500(self):
        self.client.force_authenticate(self._usuario(curriculos_view=True))
        for campo, valor in [('de', 'semana-passada'), ('ate', '2026-13-01')]:
            r = self.client.get('/api/curriculos/', {campo: valor})
            self.assertEqual(r.status_code, 400, f'{campo}={valor}')
            self.assertIn(campo, r.data)

    def test_o_resumo_conta_por_area(self):
        Curriculo.objects.create(nome='Carla', email='c@x.com', areas='financeiro,vendas')
        self.client.force_authenticate(self._usuario(curriculos_view=True))
        r = self.client.get('/api/curriculos/resumo/')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.data['total'], 2)
        self.assertEqual(r.data['por_area']['financeiro'], 2)
        self.assertEqual(r.data['por_area']['vendas'], 1)
        self.assertEqual(r.data['por_area']['comercial'], 0)


_MEDIA = tempfile.mkdtemp(prefix='curriculos_purge_')


@override_settings(MEDIA_ROOT=_MEDIA, ALLOW_HARD_DELETE=True)
class ExclusaoDefinitivaTest(TestCase):
    """Apagar de vez um currículo apaga o ARQUIVO também.

    Antes a linha sumia e o PDF ficava no disco: dado pessoal de alguém, sem
    registro nenhum apontando para ele — fora do alcance da tela e de quem
    pedisse a remoção dos próprios dados."""

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(_MEDIA, ignore_errors=True)

    def setUp(self):
        cache.clear()
        self.c = Curriculo.objects.create(nome='Bruno Lima', email='bruno@x.com', is_deleted=True,
                                          deleted_at=timezone.now())
        self.c.arquivo.save('cv.pdf', SimpleUploadedFile('cv.pdf', PDF), save=True)
        self.caminho = self.c.arquivo.path
        self.client = APIClient()
        self.client.force_authenticate(
            User.objects.create_superuser('root', 'root@x.com', 'pw12345678'))

    def test_purge_apaga_o_arquivo_do_disco(self):
        self.assertTrue(os.path.exists(self.caminho))
        r = self.client.delete(f'/api/curriculos/{self.c.pk}/purge/')
        self.assertEqual(r.status_code, 204)
        self.assertFalse(Curriculo.objects.filter(pk=self.c.pk).exists())
        self.assertFalse(os.path.exists(self.caminho))

    def test_ir_para_a_lixeira_nao_apaga_o_arquivo(self):
        """Lixeira é reversível: o arquivo só sai no purge."""
        vivo = Curriculo.objects.create(nome='Carla', email='c@x.com')
        vivo.arquivo.save('cv.pdf', SimpleUploadedFile('cv.pdf', PDF), save=True)
        r = self.client.delete(f'/api/curriculos/{vivo.pk}/')
        self.assertEqual(r.status_code, 204)
        self.assertTrue(os.path.exists(vivo.arquivo.path))
