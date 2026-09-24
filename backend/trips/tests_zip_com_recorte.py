"""O ZIP DA LISTA LEVA O DOCUMENTO COMO ELE É VISTO.

Fred, 24/09/2026: "quando eu baixar os documentos, ele já me manda tudo
cropadinho, no tamanho que eu defini — claro, se o item for cortado".

O recorte é um retângulo guardado ao lado do arquivo (`core/recorte.py`), e quem
expõe o documento é quem corta. Faltando isto aqui, a agência enquadrava o
passaporte na tela e recebia de volta, no pacote que manda para a companhia
aérea, a foto com a mesa em volta.
"""
import io
import zipfile

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image
from rest_framework.test import APIClient, APITestCase

from agencies.models import Agency
from passengers.models import Passenger, PassengerDocument
from trips.models import PassengerList, ListEnrollment
from users_api.models import UserPermissions


def _jpeg(largura=400, altura=200, cor='red'):
    buf = io.BytesIO()
    Image.new('RGB', (largura, altura), cor).save(buf, format='JPEG')
    return buf.getvalue()


class ZipComRecorteTest(APITestCase):
    def setUp(self):
        self.op = User.objects.create_user('op', 'op@x.com', 'pw12345678')
        self.op.is_superuser = self.op.is_staff = True
        self.op.save()
        UserPermissions.objects.get_or_create(user=self.op)
        self.client = APIClient()
        self.client.force_authenticate(self.op)
        self.ag = Agency.objects.create(name='Agência A')
        self.lista = PassengerList.objects.create(name='Buenos Aires')
        self.pax = Passenger.objects.create(first_name='Ana', last_name='Souza', full_name='Ana Souza')
        self.pax.agencies.add(self.ag)
        ListEnrollment.objects.create(passenger_list=self.lista, passenger=self.pax, agency=self.ag)
        self.doc = PassengerDocument.objects.create(
            passenger=self.pax, doc_type='passport', original_name='p.jpg', mime_type='image/jpeg',
            file=SimpleUploadedFile('p.jpg', _jpeg(400, 200), content_type='image/jpeg'))
        self.url = f'/api/trips/lists/{self.lista.id}/documents-zip/'

    def _do_zip(self):
        r = self.client.post(self.url, {}, format='json')
        self.assertEqual(r.status_code, 200, getattr(r, 'data', r))
        z = zipfile.ZipFile(io.BytesIO(r.content))
        nomes = [n for n in z.namelist() if not n.endswith('/')]
        self.assertEqual(len(nomes), 1, nomes)
        return Image.open(io.BytesIO(z.read(nomes[0]))).size

    def test_sem_recorte_vai_a_foto_inteira(self):
        self.assertEqual(self._do_zip(), (400, 200))

    def test_com_recorte_vai_cortado(self):
        self.doc.recorte = {'x': 0.0, 'y': 0.0, 'w': 1.0, 'h': 0.5}
        self.doc.save(update_fields=['recorte'])
        self.assertEqual(self._do_zip(), (400, 100))

    def test_e_o_arquivo_guardado_continua_inteiro(self):
        """O ZIP é uma leitura, não uma edição: baixar dez vezes não come dez
        pedaços do documento."""
        self.doc.recorte = {'x': 0.0, 'y': 0.0, 'w': 1.0, 'h': 0.5}
        self.doc.save(update_fields=['recorte'])
        self._do_zip()
        self._do_zip()
        self.doc.refresh_from_db()
        with self.doc.file.open('rb') as fh:
            self.assertEqual(Image.open(io.BytesIO(fh.read())).size, (400, 200))
