"""A MINIATURA SAI DO LUGAR MAIS PERTO DE QUEM PEDE.

Pedido do Fred (28/09/2026): *"as thumbnails demoram um século pra carregar"*.

Medido da máquina dele, com a conexão reaproveitada (como o navegador faz):

  · o nosso servidor responde em ~60 ms por pedido;
  · o bucket, em `us-east-2` (Ohio), em ~198 ms — e 650 ms na PRIMEIRA
    conexão, por ser um host novo, com o aperto de mão do TLS por cima.

O bucket é três vezes mais longe do que nós. Uma versão anterior deste
endpoint DESVIAVA o navegador para lá: a ideia (tirar o Django do caminho dos
bytes) estava certa, e a geografia a desmentiu — desviar mandava o navegador
para o ponto mais distante. Agora a miniatura, depois de gerada uma vez, fica
também no disco DESTE servidor, e é daí que ela sai.

O cache local é um cache de verdade: apagar a pasta não perde nada, porque o
original e a miniatura continuam no bucket. E a chave dele inclui ONDE o
original mora — sem isso, dois storages dividem a mesma cópia e um serve a
miniatura do outro.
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

TMP = tempfile.mkdtemp(prefix='uneworld-thumb-perto-')
CACHE = tempfile.mkdtemp(prefix='uneworld-thumb-cache-')


class _StorageQueCobraAIda(FileSystemStorage):
    """Um storage de disco que CONTA as idas — é o que o bucket cobraria."""
    def __init__(self, **kw):
        super().__init__(**kw)
        self.idas = 0

    def exists(self, name):
        self.idas += 1
        return super().exists(name)

    def open(self, name, mode='rb'):
        self.idas += 1
        return super().open(name, mode)

    def save(self, name, content, max_length=None):
        self.idas += 1
        return super().save(name, content, max_length)

    def url(self, name):
        return f'https://meubucket.s3.us-east-2.amazonaws.com/prod/{name}'


def corpo(r):
    return b''.join(r.streaming_content) if getattr(r, 'streaming', False) else r.content


def _imagem(lado=1200):
    buf = io.BytesIO()
    Image.new('RGB', (lado, lado), (90, 140, 200)).save(buf, format='JPEG', quality=90)
    return buf.getvalue()


@override_settings(MEDIA_ROOT=TMP, THUMB_CACHE_DIR=CACHE)
class MiniaturaPertoTest(TestCase):
    URL = '/api/thumb/'

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(TMP, ignore_errors=True)
        shutil.rmtree(CACHE, ignore_errors=True)

    def setUp(self):
        cache.clear()
        self.storage = _StorageQueCobraAIda(location=tempfile.mkdtemp(dir=TMP))
        self.origem = 'itineraries/capa-de-teste.jpg'
        self.storage.save(self.origem, ContentFile(_imagem()))
        self.storage.idas = 0
        self._real = thumbs.public_media_storage
        thumbs.public_media_storage = lambda: self.storage
        self.u = User.objects.create_user('zzperto', 'p@x.com', 'x')
        self.cli = APIClient()
        self.cli.force_authenticate(self.u)

    def tearDown(self):
        thumbs.public_media_storage = self._real
        cache.clear()

    def _pegar(self, **extra):
        return self.cli.get(self.URL, {'src': self.origem, 'w': 320}, **extra)

    # ── de onde saem os bytes ───────────────────────────────────────────────
    def test_a_miniatura_sai_daqui_sem_desviar_para_o_bucket(self):
        """Desviar mandaria o navegador para Ohio, três vezes mais longe."""
        r = self._pegar()
        self.assertEqual(r.status_code, 200)
        self.assertNotIn('Location', r, 'nada de desvio')
        self.assertEqual(r['Content-Type'], 'image/webp')
        self.assertIn('immutable', r['Cache-Control'])
        img = Image.open(io.BytesIO(corpo(r)))
        self.assertEqual(img.width, 320, 'e é a MINIATURA, não o original')

    def test_a_segunda_vez_nao_atravessa_o_oceano(self):
        """É o ponto da mudança: o arquivo fica no disco daqui."""
        self._pegar()
        idas = self.storage.idas
        self.assertGreater(idas, 0, 'a primeira vez gera, e isso custa')
        for _ in range(4):
            self.assertEqual(self._pegar().status_code, 200)
        self.assertEqual(self.storage.idas, idas,
                         'pedidos seguintes saem do disco local, sem tocar no bucket')

    def test_o_fetch_do_PDF_recebe_os_MESMOS_bytes(self):
        """Não há mais dois caminhos: a `<img>` e o `fetch` do PDF recebem a
        mesma resposta — e por isso não há armadilha de cache a evitar."""
        com = self._pegar(HTTP_ORIGIN='https://intranet.uneworld.com.br')
        sem = self._pegar()
        self.assertEqual(com.status_code, 200)
        self.assertEqual(corpo(com), corpo(sem))

    # ── o cache é um cache ──────────────────────────────────────────────────
    def test_apagar_a_pasta_do_cache_nao_perde_nada(self):
        self._pegar()
        shutil.rmtree(CACHE, ignore_errors=True)
        r = self._pegar()
        self.assertEqual(r.status_code, 200)
        self.assertEqual(Image.open(io.BytesIO(corpo(r))).width, 320)

    def test_a_copia_de_um_storage_nao_serve_o_outro(self):
        """Dois storages (o bucket e o disco, ou dois ambientes) dividindo a
        mesma cópia fariam um servir a miniatura do outro."""
        self._pegar()
        destino = thumbs.caminho_da_miniatura(self.origem, 320)
        outro = _StorageQueCobraAIda(location=tempfile.mkdtemp(dir=TMP))
        self.assertIsNone(thumbs.ler_do_cache(outro, destino))
        self.assertIsNotNone(thumbs.ler_do_cache(self.storage, destino))

    # ── a lembrança de "já existe" ──────────────────────────────────────────
    def test_a_lembranca_de_um_storage_nao_vale_para_o_outro(self):
        self._pegar()
        destino = thumbs.caminho_da_miniatura(self.origem, 320)
        outro = _StorageQueCobraAIda(location=tempfile.mkdtemp(dir=TMP))
        self.assertFalse(thumbs._ja_existe(outro, destino))

    def test_miniatura_apagada_do_bucket_e_gerada_de_novo(self):
        """A memória mente quando alguém apaga o arquivo. Ela se desfaz — e o
        servidor gera outra, em vez de devolver o original de quatro mil
        pixels para um cartão de poucos centímetros."""
        self._pegar()
        destino = thumbs.caminho_da_miniatura(self.origem, 320)
        self.storage.delete(destino)
        shutil.rmtree(CACHE, ignore_errors=True)      # e a cópia local também
        r = self._pegar()
        self.assertEqual(r.status_code, 200)
        self.assertEqual(Image.open(io.BytesIO(corpo(r))).width, 320, 'veio a miniatura')
        self.assertTrue(self.storage.exists(destino), 'e ela ficou guardada de novo')
