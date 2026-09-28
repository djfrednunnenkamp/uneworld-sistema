"""O SERVIDOR SAI DA FRENTE DAS FOTOS.

Pedido do Fred (28/09/2026): *"no servidor de deploy eu tô sentindo que as
fotos tão carregando muito lentas, de todo o sistema. Elas demoram um século"*.

A causa estava aqui: a miniatura é um arquivo público e imutável, e mesmo
assim cada byte dela atravessava o Django — uma ida ao S3 para perguntar se
existe, outra para baixar, e um processo nosso ocupado enquanto os bytes
subiam para o navegador. Numa tela com cinquenta fotos, isso cinquenta vezes,
na fila dos mesmos trabalhadores que atendem o resto do sistema.

Duas mudanças, e os dois riscos que elas trazem:

  · o servidor RESPONDE UM DESVIO para o bucket — menos para o `fetch` do PDF,
    que precisa dos bytes daqui por causa do CORS. O risco é o navegador
    guardar o desvio e devolvê-lo ao `fetch`; por isso `Vary: Origin`.
  · o "já existe" fica GUARDADO — o risco é a lembrança ficar mentindo depois
    de alguém apagar o arquivo; por isso ela se desfaz sozinha.
"""
import io
import shutil
import tempfile

from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.files.base import ContentFile
from django.core.files.storage import FileSystemStorage
from django.test import TestCase, override_settings
from PIL import Image
from rest_framework.test import APIClient

from core import thumbs

TMP = tempfile.mkdtemp(prefix='uneworld-thumb-desvio-')


class _StorageDeMentirinhaNoS3(FileSystemStorage):
    """Um storage de disco que responde endereço de bucket, como o S3 faz."""
    def url(self, name):
        return f'https://meubucket.s3.us-east-2.amazonaws.com/prod/{name}'


def _imagem(lado=1200):
    buf = io.BytesIO()
    Image.new('RGB', (lado, lado), (90, 140, 200)).save(buf, format='JPEG', quality=90)
    return buf.getvalue()


@override_settings(MEDIA_ROOT=TMP)
class MiniaturaSaiDaFrenteTest(TestCase):
    URL = '/api/thumb/'

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(TMP, ignore_errors=True)

    def setUp(self):
        cache.clear()
        self.storage = _StorageDeMentirinhaNoS3(location=tempfile.mkdtemp(dir=TMP))
        self.origem = 'itineraries/capa-de-teste.jpg'
        self.storage.save(self.origem, ContentFile(_imagem()))
        self._storage_real = thumbs.public_media_storage
        thumbs.public_media_storage = lambda: self.storage
        self.u = User.objects.create_user('zzfotos', 'f@x.com', 'x')
        self.cli = APIClient()
        self.cli.force_authenticate(self.u)

    def tearDown(self):
        thumbs.public_media_storage = self._storage_real
        cache.clear()

    def _pegar(self, **extra):
        return self.cli.get(self.URL, {'src': self.origem, 'w': 320}, **extra)

    # ── o desvio ────────────────────────────────────────────────────────────
    def test_a_img_comum_e_mandada_direto_ao_bucket(self):
        """Sem `Origin` é uma `<img src>`: ela não checa CORS, então pode ir
        buscar no bucket — e é ela que enche a tela de fotos."""
        r = self._pegar()
        self.assertEqual(r.status_code, 302)
        self.assertIn('meubucket.s3', r['Location'])
        self.assertIn('_thumbs/320/', r['Location'], 'e vai para a MINIATURA, não para o original')
        self.assertIn('immutable', r['Cache-Control'])

    def test_o_fetch_do_PDF_continua_recebendo_os_BYTES(self):
        """O `fetch` do PDF e do canvas precisa dos bytes daqui: seguir um
        desvio para o bucket com credenciais falharia por CORS."""
        r = self._pegar(HTTP_ORIGIN='https://intranet.uneworld.com.br')
        self.assertEqual(r.status_code, 200)
        img = Image.open(io.BytesIO(b''.join(r.streaming_content)))
        self.assertEqual(img.width, 320)

    def test_o_desvio_NAO_pode_ser_reaproveitado_pelo_fetch(self):
        """Sem `Vary: Origin`, o navegador guardaria o desvio de uma `<img>` e
        o devolveria ao `fetch` — que então quebraria por CORS ao seguir para o
        bucket. É a mesma armadilha que o front já documenta."""
        for r in (self._pegar(), self._pegar(HTTP_ORIGIN='https://intranet.uneworld.com.br')):
            # O Django e o DRF acrescentam os deles (Accept, Cookie); o que se
            # cobra aqui é que `Origin` esteja na lista.
            partes = [p.strip().lower() for p in (r.get('Vary') or '').split(',')]
            self.assertIn('origin', partes, r.get('Vary'))

    def test_no_desenvolvimento_nada_muda(self):
        """No disco o endereço é relativo e não serve para desviar ninguém:
        o servidor entrega os bytes, como sempre fez."""
        thumbs.public_media_storage = lambda: FileSystemStorage(location=self.storage.location)
        r = self._pegar()
        self.assertEqual(r.status_code, 200)

    # ── a lembrança ─────────────────────────────────────────────────────────
    def test_a_segunda_vez_nao_pergunta_ao_bucket_se_o_arquivo_existe(self):
        """A pergunta é uma ida à rede, e ela acontecia em toda requisição de
        toda imagem."""
        self._pegar()
        perguntas = []
        exists_real = self.storage.exists
        self.storage.exists = lambda n: (perguntas.append(n), exists_real(n))[1]
        self._pegar()
        self.assertEqual(perguntas, [], 'a segunda vez sai só da memória')

    def test_a_lembranca_de_um_storage_nao_vale_para_o_outro(self):
        """Dois storages (o bucket e o disco, ou dois ambientes) dividindo a
        mesma memória fariam um apontar para o arquivo do outro."""
        self._pegar()
        destino = thumbs.caminho_da_miniatura(self.origem, 320)
        outro = _StorageDeMentirinhaNoS3(location=tempfile.mkdtemp(dir=TMP))
        self.assertFalse(thumbs._ja_existe(outro, destino))

    def test_miniatura_apagada_do_bucket_e_GERADA_DE_NOVO(self):
        """A memória mente quando alguém apaga o arquivo. Ela se desfaz — e o
        servidor gera outra, em vez de devolver o original de quatro mil pixels
        para um cartão de poucos centímetros."""
        self._pegar()
        destino = thumbs.caminho_da_miniatura(self.origem, 320)
        self.storage.delete(destino)
        r = self._pegar(HTTP_ORIGIN='https://intranet.uneworld.com.br')
        self.assertEqual(r.status_code, 200)
        img = Image.open(io.BytesIO(b''.join(r.streaming_content)))
        self.assertEqual(img.width, 320, 'veio a miniatura, não o original')
        self.assertTrue(self.storage.exists(destino), 'e ela ficou guardada de novo')
