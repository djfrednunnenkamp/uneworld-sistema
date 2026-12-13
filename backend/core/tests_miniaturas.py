"""AS MINIATURAS — a mesma foto, no tamanho em que ela vai aparecer.

A medição que originou isto (23/09/2026): a Galeria baixava 5,1 MB em 52
arquivos para desenhar cartões de poucos centímetros, porque toda imagem é
guardada em até 4000 px (é dela que sai o PDF comercial).

Metade destes testes é DESEMPENHO (a miniatura é menor, é reaproveitada, não
amplia imagem pequena). A outra metade é SEGURANÇA, e é a que não pode falhar:
este endpoint lê um arquivo a partir de um caminho que veio do cliente.
"""
import io
import tempfile

from django.contrib.auth.models import User
from django.core.files.base import ContentFile
from django.test import TestCase, override_settings
from PIL import Image
from rest_framework.test import APIClient

from core import thumbs
from core.storages import public_media_storage


def corpo_da_resposta(r):
    """Os bytes da resposta, venha ela inteira ou em pedaços.

    A miniatura sai do cache local como uma resposta comum (os bytes já estão
    na memória); o ORIGINAL, que pode ter megabytes, continua saindo em
    pedaços. O teste não deve se importar com qual dos dois é."""
    return b''.join(r.streaming_content) if getattr(r, 'streaming', False) else r.content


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


#: O cache local das miniaturas é isolado por execução: ele é um arquivo no
#: disco que SOBREVIVE ao teste, e uma cópia deixada para trás faria a
#: execução seguinte ler dela em vez de gerar — o teste passaria sem
#: exercitar nada. (Foi o que aconteceu ao escrever isto.)
@override_settings(MEDIA_ROOT='/tmp/uw-test-media',
                   THUMB_CACHE_DIR=tempfile.mkdtemp(prefix='uw-cache-mini-'))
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
        miniatura = corpo_da_resposta(r)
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
            img = Image.open(io.BytesIO(corpo_da_resposta(r)))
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


class MiniaturaDeDocumentoTest(TestCase):
    """A miniatura de um DOCUMENTO (RG, passaporte) sai pela view autenticada.

    A grade de documentos mostra o RG num quadrado de poucos centímetros, e o
    arquivo guardado tem até 4000 px — baixá-lo inteiro para isso é o que fazia
    a tela demorar. O que NÃO pode mudar é a porta: a miniatura de um documento
    é tão sensível quanto ele, e fica no mesmo storage privado.
    """

    def setUp(self):
        from django.core.files.storage import default_storage
        self.default_storage = default_storage
        self.u = User.objects.create_user('ana', 'ana@x.com', 'pw12345678')
        self.u.is_superuser = self.u.is_staff = True
        self.u.save()
        self.cli = APIClient()
        self.cli.force_authenticate(self.u)

        from passengers.models import Passenger, PassengerDocument
        self.p = Passenger.objects.create(first_name='Ana', last_name='Lima')
        self.doc = PassengerDocument.objects.create(passenger=self.p, doc_type='RG')
        self.doc.file.save('rg.webp', ContentFile(_imagem()), save=True)

    def tearDown(self):
        for c in (self.doc.file.name,
                  thumbs.caminho_da_miniatura(self.doc.file.name, 320)):
            try:
                self.default_storage.delete(c)
            except Exception:
                pass

    def _url(self):
        return f'/api/passengers/documents/{self.doc.id}/preview/'

    def test_sem_largura_vem_o_arquivo_inteiro(self):
        """Ampliar para LER o documento continua indo no original — uma
        miniatura esticada não se lê."""
        r = self.cli.get(self._url())
        self.assertEqual(r.status_code, 200)
        inteiro = corpo_da_resposta(r)
        self.assertEqual(len(inteiro), self.doc.file.size)

    def test_com_largura_vem_menor(self):
        r = self.cli.get(self._url(), {'w': 320})
        self.assertEqual(r.status_code, 200)
        menor = corpo_da_resposta(r)
        img = Image.open(io.BytesIO(menor))
        self.assertEqual(img.width, 320)
        self.assertLess(len(menor), self.doc.file.size / 3)

    def test_a_miniatura_do_documento_nao_sai_pela_porta_publica(self):
        """A miniatura de um RG é tão sensível quanto ele. Ela fica no storage
        do documento e, mesmo existindo, o endpoint PÚBLICO não a entrega: a
        pasta `_thumbs` não está na allowlist, e nem o caminho do documento."""
        self.cli.get(self._url(), {'w': 320})
        caminho = thumbs.caminho_da_miniatura(self.doc.file.name, 320)
        self.assertTrue(self.default_storage.exists(caminho), 'foi gerada')
        self.assertIsNone(thumbs.caminho_de_origem(caminho),
                          'o endpoint público não enxerga a miniatura')
        self.assertIsNone(thumbs.caminho_de_origem(self.doc.file.name),
                          'nem o documento que a originou')
        r = self.cli.get('/api/thumb/', {'src': caminho, 'w': 320})
        self.assertEqual(r.status_code, 400)

    def test_continua_exigindo_login(self):
        self.assertIn(APIClient().get(self._url(), {'w': 320}).status_code, (401, 403))

    def test_o_cache_e_privado(self):
        """Pode ficar no navegador de quem tem acesso, nunca num cache
        compartilhado no caminho."""
        r = self.cli.get(self._url(), {'w': 320})
        self.assertIn('private', r['Cache-Control'])


class TipoSeguroTest(TestCase):
    """O tipo real do arquivo, lido dos bytes — e o WebP que faltava.

    O pipeline converte TODO upload para WebP (`core/images.py`), mas o
    reconhecedor só conhecia JPEG, PNG e PDF: a prévia de um documento enviado
    hoje caía em "tipo desconhecido" e era devolvida como DOWNLOAD. A foto do
    RG não abria na tela, e quem conferia documento tinha de baixar cada um.
    """

    def test_reconhece_os_formatos_do_sistema(self):
        from core.tipo_de_arquivo import tipo_seguro
        self.assertEqual(tipo_seguro(b'\xff\xd8\xff\xe0' + b'0' * 12), 'image/jpeg')
        self.assertEqual(tipo_seguro(b'\x89PNG\r\n\x1a\n' + b'0' * 8), 'image/png')
        self.assertEqual(tipo_seguro(b'%PDF-1.7' + b'0' * 8), 'application/pdf')
        self.assertEqual(tipo_seguro(b'RIFF\x00\x00\x00\x00WEBPVP8 '), 'image/webp')

    def test_o_que_pode_executar_NAO_passa(self):
        """Um arquivo com bytes de HTML servido inline executaria na origem da
        API — é por isso que a lista é curta e fechada."""
        from core.tipo_de_arquivo import tipo_seguro
        for cabecalho in (b'<html><script>al', b'<?xml version="1.', b'\x00\x00\x00\x00',
                          b'RIFF\x00\x00\x00\x00WAVEfmt ', b'PK\x03\x04' + b'0' * 12, b''):
            self.assertIsNone(tipo_seguro(cabecalho), cabecalho[:8])

    def test_a_previa_do_documento_em_webp_abre_INLINE(self):
        from django.core.files.storage import default_storage
        from passengers.models import Passenger, PassengerDocument
        u = User.objects.create_user('bia', 'bia@x.com', 'pw12345678')
        u.is_superuser = u.is_staff = True
        u.save()
        cli = APIClient()
        cli.force_authenticate(u)
        p = Passenger.objects.create(first_name='Bia', last_name='Souza')
        doc = PassengerDocument.objects.create(passenger=p, doc_type='RG')
        doc.file.save('rg.webp', ContentFile(_imagem(400, 300)), save=True)
        try:
            r = cli.get(f'/api/passengers/documents/{doc.id}/preview/')
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r['Content-Type'], 'image/webp')
            self.assertEqual(r.get('Content-Disposition'), 'inline',
                             'documento em WebP tem de ABRIR, não baixar')
        finally:
            default_storage.delete(doc.file.name)
