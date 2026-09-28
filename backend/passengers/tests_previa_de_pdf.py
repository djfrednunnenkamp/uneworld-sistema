"""PDF também tem prévia — metade dos documentos que chegam é PDF.

Escâner de cartório, CNH digital, comprovante do banco: tudo sai em PDF. A
prévia era só de imagem (`get_preview_url` devolvia `None` para o resto), e sem
esse endereço o front não tinha o que mostrar — a lista exibia um emoji, o
pop-up de conferência dizia "sem prévia, baixe o arquivo para conferir", e quem
acabara de enviar não via o que enviou.

A view `preview` sempre soube servir PDF: ela confere a ASSINATURA do arquivo
(`%PDF` está na allowlist) e responde `inline`. Faltava só deixar de esconder o
endereço dela. Quem consome decide como desenhar pelo `mime_type`, que vai no
mesmo JSON.
"""
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APIClient, APITestCase

from agencies.models import Agency
from passengers.models import Passenger, PassengerDocument
from passengers.serializers import PassengerDocumentSerializer
from users_api.models import UserPermissions

# Um PDF de uma página, mínimo mas de verdade — a view confere os primeiros bytes.
PDF = (b'%PDF-1.4\n'
       b'1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n'
       b'2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n'
       b'3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 200]>>endobj\n'
       b'trailer<</Root 1 0 R>>\n%%EOF\n')


def _jpeg():
    import io
    from PIL import Image
    buf = io.BytesIO()
    Image.new('RGB', (30, 20), 'red').save(buf, 'JPEG')
    return buf.getvalue()


class PreviaDePdfTest(APITestCase):
    def setUp(self):
        u = User.objects.create_user('op', 'op@x.com', 'pw12345678')
        u.is_superuser = u.is_staff = True
        u.save()
        UserPermissions.objects.get_or_create(user=u)
        self.client = APIClient()
        self.client.force_authenticate(u)
        self.pax = Passenger.objects.create(first_name='Ana', last_name='Souza')
        self.pax.agencies.add(Agency.objects.create(name='Agência A'))

    def _doc(self, nome, dados, mime):
        return PassengerDocument.objects.create(
            passenger=self.pax, doc_type='rg', original_name=nome, mime_type=mime,
            file=SimpleUploadedFile(nome, dados, content_type=mime))

    def test_documento_em_pdf_tem_endereco_de_previa(self):
        doc = self._doc('rg.pdf', PDF, 'application/pdf')
        url = PassengerDocumentSerializer(doc).data['preview_url']
        self.assertTrue(url.startswith(f'/api/passengers/documents/{doc.id}/preview/'), url)
        # A MARCA vai sempre junto: o endereço é fixo e a resposta fica uma
        # hora no navegador, então tudo o que muda a imagem (o arquivo, o
        # enquadramento) precisa mudar o endereço. Ver
        # `tests_trocar_a_foto_troca_o_endereco.py`.
        self.assertIn('?r=', url)

    def test_foto_continua_com_previa(self):
        doc = self._doc('rg.jpg', _jpeg(), 'image/jpeg')
        self.assertIsNotNone(PassengerDocumentSerializer(doc).data['preview_url'])

    def test_o_que_o_navegador_nao_desenha_continua_sem_previa(self):
        """Prometer prévia de um .docx daria uma caixa quebrada na tela — pior
        que o ícone honesto que ela substituiria."""
        doc = self._doc('rg.docx', b'PK\x03\x04qualquer',
                        'application/vnd.openxmlformats-officedocument.wordprocessingml.document')
        self.assertIsNone(PassengerDocumentSerializer(doc).data['preview_url'])

    def test_a_previa_do_pdf_abre_no_navegador(self):
        doc = self._doc('rg.pdf', PDF, 'application/pdf')
        r = self.client.get(f'/api/passengers/documents/{doc.id}/preview/')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r['Content-Type'], 'application/pdf')
        # `inline` é o que deixa desenhar na página em vez de baixar.
        self.assertIn('inline', r.get('Content-Disposition', ''))
        self.assertEqual(r['X-Content-Type-Options'], 'nosniff')

    def test_pdf_nao_ganha_verso_empilhado(self):
        """Frente e verso viram uma imagem só; PDF é a exceção e passa inteiro.
        Anunciar `dois_lados` num PDF faria a tela oferecer um giro do verso que
        não existe."""
        doc = self._doc('rg.pdf', PDF, 'application/pdf')
        self.assertFalse(PassengerDocumentSerializer(doc).data['dois_lados'])
