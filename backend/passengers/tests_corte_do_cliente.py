"""O CORTE QUE O CLIENTE FEZ TEM DE CHEGAR AQUI.

Relato do Fred (25/09/2026): *"a pessoa gerou o link, tirou a foto do documento,
cortou o espaço que não queria e enviou — e a foto não veio cortada para o nosso
servidor"*.

A página do link guarda o retângulo e o manda junto do formulário; quem o
aplica é o servidor (metadado num documento de um lado só, pixels quando são
duas faces que viram uma). Este arquivo cobre os dois caminhos da porta pública,
incluindo o NORMAL — aquele em que a foto subiu antes, para a área de espera, e
o formulário chega sem arquivo nenhum.
"""
import datetime
import io
import tempfile

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.utils import timezone
from PIL import Image
from rest_framework.test import APIClient

from .models import DocumentRequest, Passenger, PassengerDocument

MEDIA_TMP = tempfile.mkdtemp(prefix='uneworld-test-corte-')
METADE = '{"x": 0, "y": 0, "w": 0.5, "h": 1.0}'


def _foto(nome='doc.jpg'):
    buf = io.BytesIO()
    Image.new('RGB', (600, 400), (200, 210, 230)).save(buf, format='JPEG')
    return SimpleUploadedFile(nome, buf.getvalue(), 'image/jpeg')


@override_settings(MEDIA_ROOT=MEDIA_TMP)
class CorteDoClienteTest(TestCase):
    def setUp(self):
        self.anon = APIClient()
        User = get_user_model()
        u = User.objects.create_user('zzcorte', 'zc@x.com', 'x', is_staff=True)
        self.pax = Passenger.objects.create(first_name='ZZ', last_name='Corte', birth_date='1990-05-04')
        self.pedido = DocumentRequest.objects.create(
            passenger=self.pax, doc_types=['passport'], created_by=u,
            requires_birth_date=False, token='zz-token-corte',
            expires_at=timezone.now() + datetime.timedelta(days=1))

    def url(self, o):
        return f'/api/passengers/doc/{self.pedido.token}/{o}/'

    def test_com_o_arquivo_junto_o_corte_e_guardado(self):
        r = self.anon.post(self.url('enviar'), {
            'file': _foto(), 'doc_type': 'passport', 'doc_number': 'AB123456',
            'recorte': METADE}, format='multipart')
        self.assertEqual(r.status_code, 201, r.content[:300])
        doc = PassengerDocument.objects.get(passenger=self.pax)
        self.assertEqual(doc.recorte.get('w'), 0.5, 'o retângulo do cliente tem de estar no documento')

    def test_O_CAMINHO_NORMAL_a_foto_subiu_antes_e_o_corte_vem_no_formulario(self):
        """É ESTE o caso do relato: a foto sobe enquanto a pessoa digita, e o
        formulário chega depois — sem arquivo — trazendo só o retângulo."""
        r = self.anon.post(self.url('foto'), {'file': _foto(), 'doc_type': 'passport', 'lado': 'frente'},
                           format='multipart')
        self.assertEqual(r.status_code, 201, r.content[:300])
        r = self.anon.post(self.url('enviar'), {
            'doc_type': 'passport', 'doc_number': 'AB123456', 'recorte': METADE}, format='multipart')
        self.assertEqual(r.status_code, 201, r.content[:300])
        doc = PassengerDocument.objects.get(passenger=self.pax)
        self.assertEqual(doc.recorte.get('w'), 0.5,
                         'o corte se perdia aqui: o formulário sem arquivo não levava o retângulo adiante')

    def test_sem_corte_o_documento_fica_inteiro(self):
        self.anon.post(self.url('foto'), {'file': _foto(), 'doc_type': 'passport', 'lado': 'frente'},
                       format='multipart')
        self.anon.post(self.url('enviar'), {'doc_type': 'passport', 'doc_number': 'AB1'}, format='multipart')
        self.assertEqual(PassengerDocument.objects.get(passenger=self.pax).recorte, {})


@override_settings(MEDIA_ROOT=MEDIA_TMP)
class CantosNoEnvioTest(TestCase):
    """OS QUATRO CANTOS TAMBÉM CHEGAM PELO ENVIO — pelas duas portas.

    O endireitar nasceu na edição do documento; no ENVIO ele passa pelo mesmo
    campo (`recorte`), e é ali que a foto torta aparece pela primeira vez.
    """
    CANTOS = '{"cantos": [[0.14, 0.11], [0.86, 0.21], [0.8, 0.86], [0.11, 0.75]]}'

    def setUp(self):
        User = get_user_model()
        self.u = User.objects.create_user('zzcantos', 'zz@x.com', 'x', is_staff=True, is_superuser=True)
        self.pax = Passenger.objects.create(first_name='ZZ', last_name='Cantos', birth_date='1990-05-04')
        self.api = APIClient(); self.api.force_authenticate(self.u)

    def test_a_agencia_envia_com_os_quatro_cantos(self):
        r = self.api.post(f'/api/passengers/{self.pax.id}/documents/', {
            'file': _foto(), 'doc_type': 'passport', 'doc_number': 'AB1',
            'recorte': self.CANTOS}, format='multipart')
        self.assertIn(r.status_code, (200, 201), r.content[:300])
        doc = PassengerDocument.objects.get(passenger=self.pax)
        self.assertIn('cantos', doc.recorte, 'o endireitamento do envio tem de chegar ao documento')
        self.assertEqual(len(doc.recorte['cantos']), 4)

    def test_o_cliente_envia_com_os_quatro_cantos(self):
        import datetime
        from django.utils import timezone
        pedido = DocumentRequest.objects.create(
            passenger=self.pax, doc_types=['passport'], created_by=self.u,
            requires_birth_date=False, token='zz-cantos',
            expires_at=timezone.now() + datetime.timedelta(days=1))
        r = APIClient().post(f'/api/passengers/doc/{pedido.token}/enviar/', {
            'file': _foto(), 'doc_type': 'passport', 'doc_number': 'AB2',
            'recorte': self.CANTOS}, format='multipart')
        self.assertEqual(r.status_code, 201, r.content[:300])
        doc = PassengerDocument.objects.get(passenger=self.pax)
        self.assertIn('cantos', doc.recorte)
