"""A FOTO EM ESPERA NÃO PODE VIRAR LIXO NO SERVIDOR.

Pedido do Fred (24/09/2026): "verificar no servidor se, quando envia o PDF e
ele converte, e daí eu não envio de fato, ele apaga no banco — não pode ter
foto armazenada para nada".

A conferência no banco de desenvolvimento achou 34 esperas paradas (todas de
testes automatizados que fecham o navegador no meio) e ZERO arquivo órfão — ou
seja: a limpeza de arquivo funciona, o que faltava era alguém avisar que
desistiu. Estes testes travam as duas pontas.
"""
import io
import shutil
import tempfile

from django.contrib.auth.models import User
from django.core.files.storage import default_storage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from PIL import Image
from rest_framework.test import APIClient, APITestCase

from agencies.models import Agency
from passengers.models import DocumentUploadStaging, Passenger, PassengerDocument
from users_api.models import UserPermissions


def _jpeg(largura=400, altura=200, cor='red'):
    buf = io.BytesIO()
    Image.new('RGB', (largura, altura), cor).save(buf, format='JPEG')
    return buf.getvalue()


PASTA_DE_TESTE = tempfile.mkdtemp(prefix='espera-')


@override_settings(MEDIA_ROOT=PASTA_DE_TESTE)
class EsperaNaoAcumulaTest(APITestCase):
    """O TESTE ESCREVE NUMA PASTA PRÓPRIA, e a devolve no fim.

    Sem isto ele grava na mídia REAL do ambiente onde roda: o banco de teste é
    descartado, mas o arquivo fica — e um teste que fala sobre não deixar lixo
    no servidor deixando lixo no servidor seria uma piada de mau gosto. (Foi o
    que aconteceu na primeira execução: cinco .webp de 236 bytes em
    `doc_staging/passageiro-1/`.)
    """

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(PASTA_DE_TESTE, ignore_errors=True)

    def setUp(self):
        self.op = User.objects.create_user('op', 'op@x.com', 'pw12345678')
        self.op.is_superuser = self.op.is_staff = True
        self.op.save()
        UserPermissions.objects.get_or_create(user=self.op)
        self.client = APIClient()
        self.client.force_authenticate(self.op)
        self.pax = Passenger.objects.create(first_name='Ana', last_name='Souza')
        self.pax.agencies.add(Agency.objects.create(name='Agência A'))
        self.espera = f'/api/passengers/{self.pax.id}/documents/staging/'
        self.descartar = self.espera + 'descartar/'

    def _subir(self, nome='p.jpg', carimbo='c1', lado='frente', tipo='passport'):
        return self.client.post(self.espera, {
            'file': SimpleUploadedFile(nome, _jpeg(), content_type='image/jpeg'),
            'doc_type': tipo, 'lado': lado, 'staging_uid': carimbo,
        }, format='multipart')

    def _arquivos(self):
        return {e.file.name for e in DocumentUploadStaging.objects.all()}

    def test_mandar_de_novo_SUBSTITUI_e_apaga_o_arquivo_anterior(self):
        """É o caso do PDF que vira foto: a mesma espera recebe o arquivo novo,
        e o de antes não pode ficar no disco."""
        # (o arquivo de antes e o de depois são fotos aqui: o que se mede é a
        # SUBSTITUIÇÃO, que é o caminho do PDF convertido em foto)
        self._subir(nome='original.jpg')
        antes = self._arquivos()
        self.assertEqual(len(antes), 1)
        velho = next(iter(antes))
        self.assertTrue(default_storage.exists(velho))

        self._subir(nome='convertido.jpg')
        self.assertEqual(DocumentUploadStaging.objects.count(), 1, 'uma espera por lado')
        self.assertFalse(default_storage.exists(velho), 'o arquivo de antes some do disco')
        self.assertTrue(default_storage.exists(next(iter(self._arquivos()))))

    def test_desistir_apaga_linha_e_arquivo(self):
        self._subir()
        caminho = next(iter(self._arquivos()))
        r = self.client.post(self.descartar, {'staging_uid': 'c1'}, format='json')
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data['apagadas'], 1)
        self.assertEqual(DocumentUploadStaging.objects.count(), 0)
        self.assertFalse(default_storage.exists(caminho))

    def test_desistir_leva_os_dois_lados(self):
        self._subir(lado='frente', tipo='rg')
        self._subir(lado='verso', tipo='rg')
        caminhos = self._arquivos()
        self.assertEqual(len(caminhos), 2)
        self.client.post(self.descartar, {'staging_uid': 'c1'}, format='json')
        self.assertEqual(DocumentUploadStaging.objects.count(), 0)
        for c in caminhos:
            self.assertFalse(default_storage.exists(c))

    def test_virar_documento_consome_a_espera(self):
        """Nasceu o documento: a espera não tem mais razão de existir, e o
        arquivo dela seria uma cópia a mais ocupando espaço."""
        self._subir()
        caminho = next(iter(self._arquivos()))
        r = self.client.post(f'/api/passengers/{self.pax.id}/documents/', {
            'doc_type': 'passport', 'staging_uid': 'c1', 'upload_uid': 'c1',
        }, format='multipart')
        self.assertEqual(r.status_code, 201, r.data)
        self.assertEqual(DocumentUploadStaging.objects.count(), 0, 'a espera foi consumida')
        self.assertFalse(default_storage.exists(caminho), 'e o arquivo dela também')
        # O documento ficou com um arquivo PRÓPRIO, que continua lá.
        doc = PassengerDocument.objects.get(pk=r.data['id'])
        self.assertTrue(default_storage.exists(doc.file.name))

    def test_a_varredura_por_idade_pega_o_que_escapou(self):
        """A aba que morreu com o celular não avisa ninguém. A varredura roda
        junto das chamadas da porta — e é a rede embaixo de tudo."""
        import datetime

        from django.utils import timezone

        self._subir()
        caminho = next(iter(self._arquivos()))
        DocumentUploadStaging.objects.update(
            created_at=timezone.now() - datetime.timedelta(hours=7))
        self._subir(carimbo='c2')          # qualquer chamada da porta varre
        self.assertFalse(default_storage.exists(caminho))
        self.assertEqual(DocumentUploadStaging.objects.count(), 1, 'só a nova ficou')

    def test_a_pasta_diz_de_quem_e_a_espera(self):
        """Tudo o que vem da agência caía numa pasta chamada "None"."""
        self._subir()
        caminho = next(iter(self._arquivos()))
        self.assertIn(f'doc_staging/passageiro-{self.pax.id}/', caminho)
        self.assertNotIn('/None/', caminho)
