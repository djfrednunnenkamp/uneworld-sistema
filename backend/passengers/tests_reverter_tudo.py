"""REVERTER TUDO — o enquadramento do ENVIO também volta atrás.

Pedido do Fred (25/09/2026): *"como poder reverter tudo no padrão do sistema"*.

Até aqui havia uma exceção declarada: no envio de um documento de DUAS FACES, o
corte entrava nos pixels antes de empilhar, porque um retângulo guardado
apontava para UMA imagem e ali eram duas. Isso deixou de ser verdade quando o
recorte passou a ter um valor POR LADO — e com isso cai a última exceção.

O que este arquivo prova: o que a pessoa cortou fora no envio CONTINUA no
arquivo, e desfazer devolve a foto inteira.
"""
import io
import tempfile

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from PIL import Image
from rest_framework.test import APIClient

from .models import Passenger, PassengerDocument

MEDIA_TMP = tempfile.mkdtemp(prefix='uneworld-test-reverter-')
METADE = '{"x": 0, "y": 0, "w": 0.5, "h": 1.0}'


def _face(cor, nome='face.jpg', tamanho=(600, 400)):
    buf = io.BytesIO()
    Image.new('RGB', tamanho, cor).save(buf, format='JPEG')
    return SimpleUploadedFile(nome, buf.getvalue(), 'image/jpeg')


def _medida(doc):
    doc.file.open('rb')
    try:
        img = Image.open(io.BytesIO(doc.file.read())); img.load()
        return img.size
    finally:
        doc.file.close()


@override_settings(MEDIA_ROOT=MEDIA_TMP)
class ReverterOEnvioTest(TestCase):
    def setUp(self):
        User = get_user_model()
        self.u = User.objects.create_user('zzrev', 'r@x.com', 'x', is_staff=True, is_superuser=True)
        self.pax = Passenger.objects.create(first_name='ZZ', last_name='Reverter', birth_date='1990-05-04')
        self.api = APIClient(); self.api.force_authenticate(self.u)

    def _enviar(self, **extra):
        dados = {'file': _face((220, 60, 60)), 'file_back': _face((60, 60, 220)),
                 'doc_type': 'rg', 'doc_number': 'X1'}
        dados.update(extra)
        r = self.api.post(f'/api/passengers/{self.pax.id}/documents/', dados, format='multipart')
        self.assertIn(r.status_code, (200, 201), r.content[:300])
        return PassengerDocument.objects.get(passenger=self.pax)

    def test_o_ARQUIVO_guarda_as_faces_INTEIRAS_mesmo_com_corte_no_envio(self):
        """Era a exceção: os pixels iam embora no envio e não havia volta."""
        inteiro = _medida(self._enviar())
        PassengerDocument.objects.all().delete()
        cortado = _medida(self._enviar(recorte=METADE, recorte_verso=METADE))
        self.assertEqual(cortado, inteiro,
                         'o arquivo tem de ser o mesmo — o corte é metadado, não tesoura')

    def test_o_corte_do_envio_vira_recorte_POR_LADO(self):
        doc = self._enviar(recorte=METADE, recorte_verso=METADE)
        self.assertIn('frente', doc.recorte)
        self.assertIn('verso', doc.recorte)
        self.assertEqual(doc.recorte['frente']['w'], 0.5)

    def test_desfazer_devolve_a_foto_inteira(self):
        doc = self._enviar(recorte=METADE)
        cortada = self.api.get(f'/api/passengers/documents/{doc.id}/preview/')
        largura_cortada = Image.open(io.BytesIO(b''.join(cortada.streaming_content))).width

        r = self.api.patch(f'/api/passengers/documents/{doc.id}/', {'recorte': {}}, format='json')
        self.assertEqual(r.status_code, 200, r.content[:200])
        self.assertEqual(PassengerDocument.objects.get(pk=doc.pk).recorte, {})

        inteira = self.api.get(f'/api/passengers/documents/{doc.id}/preview/')
        largura_inteira = Image.open(io.BytesIO(b''.join(inteira.streaming_content))).width
        self.assertGreater(largura_inteira, largura_cortada,
                           'depois de desfazer, a prévia volta a ser a foto inteira')

    def test_os_quatro_cantos_do_envio_tambem_voltam(self):
        cantos = '{"cantos": [[0.1, 0.1], [0.9, 0.05], [0.95, 0.9], [0.05, 0.95]]}'
        doc = self._enviar(recorte=cantos)
        self.assertIn('cantos', doc.recorte['frente'])
        self.api.patch(f'/api/passengers/documents/{doc.id}/', {'recorte': {}}, format='json')
        self.assertEqual(PassengerDocument.objects.get(pk=doc.pk).recorte, {})
