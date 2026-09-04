"""Documento de dois lados vira UM arquivo.

RG e CNH só valem com os dois lados. Guardados como dois arquivos, aparecem
duas vezes na lista, são conferidos duas vezes e, na hora de anexar ao processo,
alguém leva metade. Aqui as duas faces chegam juntas e saem empilhadas — o
documento continua sendo um.
"""
import io

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from PIL import Image
from rest_framework.test import APIClient

from config_api.models import CustomDocType
from passengers.models import Passenger, PassengerDocument
from users_api.models import UserPermissions


def foto(largura, altura, cor=(200, 30, 30)):
    buf = io.BytesIO()
    Image.new('RGB', (largura, altura), cor).save(buf, format='JPEG')
    return SimpleUploadedFile(f'{largura}x{altura}.jpg', buf.getvalue(), content_type='image/jpeg')


class FrenteEVersoTest(TestCase):
    def setUp(self):
        u = User.objects.create_user('op', 'op@x.com', 'pw12345678')
        u.is_superuser = True; u.is_staff = True; u.save()
        UserPermissions.objects.get_or_create(user=u)
        self.client = APIClient(); self.client.force_authenticate(u)
        CustomDocType.objects.create(key='rg', label='Identidade', two_sided=True)
        CustomDocType.objects.create(key='passport', label='Passaporte')
        self.pax = Passenger.objects.create(full_name='Iracema')

    def enviar(self, **arquivos):
        return self.client.post(f'/api/passengers/{self.pax.id}/documents/',
                                {'doc_type': 'rg', **arquivos}, format='multipart')

    def test_as_duas_faces_viram_um_documento_so(self):
        r = self.enviar(file=foto(800, 500), file_back=foto(800, 500, (30, 30, 200)))
        self.assertEqual(r.status_code, 201, r.data)
        self.assertEqual(PassengerDocument.objects.filter(passenger=self.pax).count(), 1)

        doc = PassengerDocument.objects.get(passenger=self.pax)
        with Image.open(doc.file.path) as img:
            # Uma sobre a outra: a altura soma as duas (mais a linha entre elas).
            self.assertGreater(img.height, img.width)
            self.assertAlmostEqual(img.height / img.width, 1000 / 800, delta=0.1)

    def test_o_verso_de_tamanho_diferente_e_ajustado_a_largura_da_frente(self):
        """A foto de trás quase nunca sai no mesmo enquadramento da da frente."""
        r = self.enviar(file=foto(800, 500), file_back=foto(400, 250, (30, 30, 200)))
        self.assertEqual(r.status_code, 201, r.data)
        doc = PassengerDocument.objects.get(passenger=self.pax)
        with Image.open(doc.file.path) as img:
            self.assertAlmostEqual(img.height / img.width, 1000 / 800, delta=0.1)

    def test_sem_verso_continua_funcionando(self):
        r = self.enviar(file=foto(800, 500))
        self.assertEqual(r.status_code, 201, r.data)
        doc = PassengerDocument.objects.get(passenger=self.pax)
        with Image.open(doc.file.path) as img:
            self.assertGreater(img.width, img.height)   # a foto como veio

    def test_o_tipo_diz_quem_tem_verso(self):
        r = self.client.get('/api/config/doc-types/')
        dados = r.json()
        linhas = dados['results'] if isinstance(dados, dict) else dados   # a rota não pagina
        tipos = {t['key']: t['two_sided'] for t in linhas}
        self.assertTrue(tipos['rg'])
        self.assertFalse(tipos['passport'])
