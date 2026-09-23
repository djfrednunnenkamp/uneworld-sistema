"""AS MINIATURAS — a mesma foto, no tamanho em que ela vai aparecer.

A medição que originou isto (23/09/2026): a Galeria baixava 5,1 MB em 52
arquivos para desenhar cartões de poucos centímetros, porque toda imagem é
guardada em até 4000 px (é dela que sai o PDF comercial).

Metade destes testes é DESEMPENHO (a miniatura é menor, é reaproveitada, não
amplia imagem pequena). A outra metade é SEGURANÇA, e é a que não pode falhar:
este endpoint lê um arquivo a partir de um caminho que veio do cliente.
"""
import io

from django.contrib.auth.models import User
from django.core.files.base import ContentFile
from django.test import TestCase, override_settings
from PIL import Image
from rest_framework.test import APIClient

from core import thumbs
from core.storages import public_media_storage


def _imagem(largura=2000, altura=1200, cor=(200, 60, 40)):
    buf = io.BytesIO()
    Image.new('RGB', (largura, altura), cor).save(buf, format='WEBP', quality=90)
    return buf.getvalue()


class CaminhoDaMiniaturaTest(TestCase):
    """A fronteira: o que pode e o que não pode virar miniatura."""

    def test_pasta_publica_passa(self):
        self.assertEqual(thumbs.caminho_de_origem('itineraries/abc.webp'), 'itineraries/abc.webp')
        self.assertEqual(thumbs.caminho_de_origem('/media/avatars/1/foto.png'), 'avatars/1/foto.png')

    def test_arquivo_sensivel_nao_passa(self):
        """Documento de passageiro, contrato e arquivo do Drive saem só por view
        autenticada. Virar miniatura seria um segundo caminho de leitura."""
        for caminho in ('passenger_docs/rg.webp', 'contracts/assinado.png',
                        'drive/1/arquivo.png', 'curriculos/foto.png',
                        'audit_artifacts/x.png', 'passengers/foto.webp'):
            self.assertIsNone(thumbs.caminho_de_origem(caminho), caminho)

    def test_subir_pastas_nao_passa(self):
        for caminho in ('../secret.webp', 'itineraries/../../etc/passwd.png',
                        '/etc/passwd.png', 'itineraries/..%2F..%2Fx.png',
                        'itineraries\\x.png', 'itineraries/x.png\x00.txt'):
            self.assertIsNone(thumbs.caminho_de_origem(caminho), caminho)

    def test_so_imagem_parada(self):
        for caminho in ('itineraries/video.mp4', 'itineraries/a.svg',
                        'itineraries/a.pdf', 'itineraries'):
            self.assertIsNone(thumbs.caminho_de_origem(caminho), caminho)

    def test_largura_sobe_para_a_da_lista(self):
        """Aceitar qualquer número deixaria o cliente mandar o servidor gerar
        mil variações da mesma foto."""
        self.assertEqual(thumbs.largura_valida(48), 160)
        self.assertEqual(thumbs.largura_valida(160), 160)
        self.assertEqual(thumbs.largura_valida(300), 320)
        self.assertEqual(thumbs.largura_valida(99999), 1280)
        self.assertEqual(thumbs.largura_valida('abc'), 320)
        self.assertEqual(thumbs.largura_valida(None), 320)


@override_settings(MEDIA_ROOT='/tmp/uw-test-media')
class EndpointDaMiniaturaTest(TestCase):
    URL = '/api/thumb/'

    def setUp(self):
        self.u = User.objects.create_user('ana', 'ana@x.com', 'pw12345678')
        self.cli = APIClient()
        self.cli.force_authenticate(self.u)
        self.storage = public_media_storage()
        self.origem = self.storage.save('itineraries/teste-grande.webp', ContentFile(_imagem()))

    def tearDown(self):
        for c in (self.origem, thumbs.caminho_da_miniatura(self.origem, 320)):
            try:
                self.storage.delete(c)
            except Exception:
                pass

    def _pegar(self, **params):
        p = {'src': self.origem, 'w': 320}
        p.update(params)
        return self.cli.get(self.URL, p)

    def test_precisa_estar_logado(self):
        self.assertIn(APIClient().get(self.URL, {'src': self.origem}).status_code, (401, 403))

    def test_devolve_a_imagem_menor_que_o_original(self):
        r = self._pegar()
        self.assertEqual(r.status_code, 200)
        miniatura = b''.join(r.streaming_content)
        img = Image.open(io.BytesIO(miniatura))
        self.assertEqual(img.width, 320, 'a largura é a pedida')
        original = self.storage.open(self.origem, 'rb').read()
        self.assertLess(len(miniatura), len(original) / 3,
                        'a miniatura tem de valer a pena — senão não há motivo para existir')

    def test_o_cache_e_imutavel(self):
        """O nome sai do uuid do original: o conteúdo nunca muda para a mesma
        URL. Sem isto o navegador rebaixa tudo a cada visita — que era o
        problema original."""
        r = self._pegar()
        self.assertIn('immutable', r['Cache-Control'])
        self.assertIn('max-age=31536000', r['Cache-Control'])

    def test_a_segunda_vez_reaproveita_o_arquivo_gerado(self):
        self._pegar()
        destino = thumbs.caminho_da_miniatura(self.origem, 320)
        self.assertTrue(self.storage.exists(destino), 'a miniatura fica guardada')
        antes = self.storage.get_modified_time(destino)
        self._pegar()
        self.assertEqual(self.storage.get_modified_time(destino), antes,
                         'pedir de novo não regera — só lê')

    def test_nao_amplia_imagem_pequena(self):
        """Uma foto de 120 px pedida em 1280 continua com 120: ampliar daria um
        borrão, e o arquivo ficaria MAIOR que o original."""
        pequena = self.storage.save('itineraries/pequena.webp', ContentFile(_imagem(120, 80)))
        try:
            r = self.cli.get(self.URL, {'src': pequena, 'w': 1280})
            img = Image.open(io.BytesIO(b''.join(r.streaming_content)))
            self.assertEqual(img.width, 120)
        finally:
            self.storage.delete(pequena)
            try:
                self.storage.delete(thumbs.caminho_da_miniatura(pequena, 1280))
            except Exception:
                pass

    def test_caminho_invalido_e_recusado(self):
        for src in ('../../etc/passwd.png', 'passenger_docs/rg.webp', '', 'itineraries/nao-existe'):
            self.assertEqual(self._pegar(src=src).status_code, 400, src)

    def test_arquivo_que_nao_existe_devolve_404(self):
        self.assertEqual(self._pegar(src='itineraries/sumiu.webp').status_code, 404)
