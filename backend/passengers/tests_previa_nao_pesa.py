"""A PRÉVIA DO DOCUMENTO DEIXA DE PESAR — duas coisas que ela cobrava por imagem.

Pedido do Fred (28/09/2026): *"o sistema inteiro está muito devagar para buscar
as imagens, os documentos, tudo"*.

Uma grade de documentos pede uma miniatura por linha, e cada pedido custava:

  · UMA ESCRITA NO BANCO. O histórico registrava "documento aberto/preview"
    antes de qualquer coisa, então trinta miniaturas escreviam trinta linhas
    dizendo que alguém abriu trinta documentos — sem ninguém ter aberto nada.
    Eram 3.459 linhas assim só no banco de desenvolvimento. Ruído que esconde a
    visita de verdade, e uma ida ao banco no caminho de cada imagem da tela.

  · UM DOWNLOAD INTEIRO, DE NOVO. Só a miniatura tinha prazo de cache; o
    arquivo cheio (até 4000 px de lado) voltava do servidor a cada vez que
    alguém abria o mesmo documento.
"""
import io

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image
from rest_framework.test import APIClient, APITestCase

from agencies.models import Agency
from audit.models import AuditLog
from passengers.models import Passenger, PassengerDocument
from users_api.models import UserPermissions


def _jpeg(lado=900):
    buf = io.BytesIO()
    Image.new('RGB', (lado, lado), (200, 80, 60)).save(buf, 'JPEG', quality=85)
    return buf.getvalue()


class PreviaNaoPesaTest(APITestCase):
    def setUp(self):
        u = User.objects.create_user('opfotos', 'op@x.com', 'pw12345678')
        u.is_superuser = u.is_staff = True
        u.save()
        UserPermissions.objects.get_or_create(user=u)
        self.client = APIClient()
        self.client.force_authenticate(u)
        pax = Passenger.objects.create(first_name='Ana', last_name='Souza')
        pax.agencies.add(Agency.objects.create(name='Agência A'))
        self.doc = PassengerDocument.objects.create(
            passenger=pax, doc_type='rg', original_name='rg.jpg', mime_type='image/jpeg',
            file=SimpleUploadedFile('rg.jpg', _jpeg(), content_type='image/jpeg'))
        self.url = f'/api/passengers/documents/{self.doc.id}/preview/'

    def _visitas_no_historico(self):
        return AuditLog.objects.filter(model_name='PassengerDocument', action='download',
                                       object_id=str(self.doc.id)).count()

    # ── o histórico ─────────────────────────────────────────────────────────
    def test_miniatura_NAO_escreve_no_historico(self):
        """Desenhar a grade não é abrir documento nenhum."""
        for _ in range(5):
            self.assertEqual(self.client.get(self.url, {'w': 320}).status_code, 200)
        self.assertEqual(self._visitas_no_historico(), 0)

    def test_abrir_o_documento_INTEIRO_continua_no_histórico(self):
        """O que se queria registrar continua registrado — quem abriu a foto do
        RG de alguém é exatamente o tipo de coisa que precisa deixar rastro."""
        self.assertEqual(self.client.get(self.url).status_code, 200)
        self.assertEqual(self._visitas_no_historico(), 1)

    def test_o_PDF_tambem_continua_no_histórico(self):
        """`?w=` num PDF não vira miniatura (quem desenha a primeira página é o
        pdf.js), então ele é abertura de verdade."""
        pdf = PassengerDocument.objects.create(
            passenger=self.doc.passenger, doc_type='rg', original_name='rg.pdf',
            mime_type='application/pdf',
            file=SimpleUploadedFile('rg.pdf', b'%PDF-1.4\ntrailer<<>>\n%%EOF\n',
                                    content_type='application/pdf'))
        self.client.get(f'/api/passengers/documents/{pdf.id}/preview/', {'w': 320})
        self.assertEqual(AuditLog.objects.filter(model_name='PassengerDocument', action='download',
                                                 object_id=str(pdf.id)).count(), 1)

    # ── o cache ─────────────────────────────────────────────────────────────
    def test_o_arquivo_cheio_pode_ficar_no_navegador(self):
        r = self.client.get(self.url)
        self.assertEqual(r.status_code, 200)
        self.assertIn('private', r['Cache-Control'], 'nunca num cache compartilhado no caminho')
        self.assertIn('max-age=', r['Cache-Control'])

    def test_a_miniatura_continua_com_prazo(self):
        r = self.client.get(self.url, {'w': 320})
        self.assertIn('private', r['Cache-Control'])

    def test_o_prazo_e_PRIVATE_e_nunca_public(self):
        """O documento é de uma pessoa. Um cache compartilhado no caminho
        guardando o RG dela seria um vazamento com cara de otimização."""
        for params in ({}, {'w': 320}):
            r = self.client.get(self.url, params)
            self.assertNotIn('public', r['Cache-Control'])

    def test_cortar_a_foto_muda_o_endereco_e_o_prazo_nao_segura_o_corte_velho(self):
        """É a marca `?r=` que faz o prazo de cache ser seguro aqui."""
        antes = self.doc.preview_url
        self.doc.recorte = {'x': 0.1, 'y': 0.1, 'w': 0.5, 'h': 0.5}
        self.doc.save()
        self.doc.refresh_from_db()
        self.assertNotEqual(self.doc.preview_url, antes)
        self.assertIn('?r=', self.doc.preview_url)
