"""AS IMAGENS DO SITE PÚBLICO PASSAM PELO PIPELINE.

São gravadas no storage público e aparecem na home para qualquer visitante —
aceitar arquivo sem conferir era deixar o nosso domínio servir o que subissem.
"""
import io

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from PIL import Image

from .serializers import HomeContentSerializer, HomeDestinationCardSerializer


def _png():
    buf = io.BytesIO()
    Image.new('RGB', (30, 20), (10, 20, 30)).save(buf, 'PNG')
    return buf.getvalue()


class ImagensDaHomeTest(TestCase):
    def test_card_recusa_o_que_nao_e_imagem(self):
        ser = HomeDestinationCardSerializer(data={
            'title': 'ZZ', 'image': SimpleUploadedFile('foto.png', b'PK\x03\x04zip', content_type='image/png')})
        self.assertFalse(ser.is_valid())
        self.assertIn('image', ser.errors)

    def test_card_aceita_imagem_e_converte(self):
        ser = HomeDestinationCardSerializer(data={
            'title': 'ZZ', 'image': SimpleUploadedFile('foto.png', _png(), content_type='image/png')})
        self.assertTrue(ser.is_valid(), ser.errors)
        self.assertTrue(ser.validated_data['image'].name.lower().endswith('.webp'))

    def test_hero_da_home_tambem(self):
        ser = HomeContentSerializer(data={
            'destinations_hero_image': SimpleUploadedFile('h.png', b'nao sou imagem', content_type='image/png')},
            partial=True)
        self.assertFalse(ser.is_valid())
        self.assertIn('destinations_hero_image', ser.errors)
