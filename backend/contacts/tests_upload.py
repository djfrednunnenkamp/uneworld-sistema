"""A FOTO DO CONTATO PASSA PELO PIPELINE.

Vai para o storage público e aparece na página de contatos. Sem conferir, era
qualquer arquivo de qualquer tamanho — e com o EXIF (GPS) da foto original.
"""
import io

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from PIL import Image

from .models import ContactDepartment
from .serializers import ContactPersonSerializer


class FotoDoContatoTest(TestCase):
    def setUp(self):
        self.dep = ContactDepartment.objects.create(name='ZZ Setor')

    def test_recusa_o_que_nao_e_imagem(self):
        ser = ContactPersonSerializer(data={
            'name': 'ZZ Contato',
            'photo': SimpleUploadedFile('p.jpg', b'<svg onload=alert(1)>', content_type='image/jpeg')})
        self.assertFalse(ser.is_valid())
        self.assertIn('photo', ser.errors)

    def test_aceita_imagem_e_converte_em_webp(self):
        buf = io.BytesIO()
        Image.new('RGB', (25, 25), (200, 100, 50)).save(buf, 'JPEG')
        ser = ContactPersonSerializer(data={
            'name': 'ZZ Contato', 'department': self.dep.id,
            'photo': SimpleUploadedFile('p.jpg', buf.getvalue(), content_type='image/jpeg')})
        self.assertTrue(ser.is_valid(), ser.errors)
        self.assertTrue(ser.validated_data['photo'].name.lower().endswith('.webp'))
