"""O TREINAMENTO NÃO ACEITA MAIS QUALQUER ARQUIVO.

`cover_image` e `video_file` eram campos crus gravando no storage PÚBLICO: sem
limite de tamanho, sem conferir o conteúdo e sem tirar os metadados. Um `.html`
ali é uma página executável servida pelo nosso domínio; uma foto de celular
entrega o GPS de quem a tirou.
"""
import io

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from PIL import Image

from .serializers import TrainingSerializer


def _imagem(w=40, h=30, fmt='JPEG'):
    buf = io.BytesIO()
    Image.new('RGB', (w, h), (120, 130, 140)).save(buf, fmt)
    buf.seek(0)
    return buf.read()


class UploadDoTreinamentoTest(TestCase):
    def _ser(self, **files):
        return TrainingSerializer(data={'title': 'ZZ Treino', **files})

    def test_capa_valida_passa_e_volta_em_webp(self):
        ser = self._ser(cover_image=SimpleUploadedFile('capa.jpg', _imagem(), content_type='image/jpeg'))
        self.assertTrue(ser.is_valid(), ser.errors)
        # O pipeline central devolve WebP — é o que apaga EXIF e GPS junto.
        self.assertTrue(ser.validated_data['cover_image'].name.lower().endswith('.webp'))

    def test_capa_que_nao_e_imagem_e_recusada(self):
        ser = self._ser(cover_image=SimpleUploadedFile('capa.jpg', b'<html>oi</html>', content_type='image/jpeg'))
        self.assertFalse(ser.is_valid())
        self.assertIn('cover_image', ser.errors)

    def test_video_que_nao_e_video_e_recusado(self):
        ser = self._ser(video_file=SimpleUploadedFile('aula.mp4', b'nao sou um video', content_type='video/mp4'))
        self.assertFalse(ser.is_valid())
        self.assertIn('video_file', ser.errors)

    def test_extensao_de_video_fora_da_lista_e_recusada(self):
        """O servidor serve este vídeo COMO VEIO — então a lista é a dos que o
        navegador toca crus, e não a da Galeria (que normaliza tudo)."""
        conteudo = b'\x00\x00\x00\x18ftypmp42' + b'\x00' * 64
        ser = self._ser(video_file=SimpleUploadedFile('aula.mkv', conteudo, content_type='video/x-matroska'))
        self.assertFalse(ser.is_valid())
        self.assertIn('video_file', ser.errors)

    def test_video_bom_passa(self):
        conteudo = b'\x00\x00\x00\x18ftypmp42' + b'\x00' * 64
        ser = self._ser(video_file=SimpleUploadedFile('aula.mp4', conteudo, content_type='video/mp4'))
        self.assertTrue(ser.is_valid(), ser.errors)
