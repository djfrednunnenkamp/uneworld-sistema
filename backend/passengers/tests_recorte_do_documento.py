"""CORTAR A FOTO DO DOCUMENTO SEM CORTAR O ARQUIVO.

Pedido do Fred (24/09/2026): "eu tenho que poder cortar a foto, e isso não pode
ser destrutivo — o sistema guarda a imagem grande e, quando for expor, faz o
corte pelo metadado; se precisar voltar, volta, sem re-renderizar o arquivo".

O que estes testes guardam é a promessa inteira, e não só o corte: a foto que
SAI está cortada, a que está NO DISCO continua completa, e apagar o retângulo
devolve tudo. É a diferença entre este recurso e o giro (`tests_girar_documento`),
que grava no arquivo de propósito.
"""
import io

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image
from rest_framework.test import APIClient, APITestCase

from agencies.models import Agency
from passengers.models import Passenger, PassengerDocument
from users_api.models import UserPermissions

METADE_DE_CIMA = {'x': 0.0, 'y': 0.0, 'w': 1.0, 'h': 0.5}


def _jpeg(largura=400, altura=200, cor='red'):
    buf = io.BytesIO()
    Image.new('RGB', (largura, altura), cor).save(buf, format='JPEG')
    return buf.getvalue()


class RecorteDoDocumentoTest(APITestCase):
    def setUp(self):
        self.op = User.objects.create_user('op', 'op@x.com', 'pw12345678')
        self.op.is_superuser = self.op.is_staff = True
        self.op.save()
        UserPermissions.objects.get_or_create(user=self.op)
        self.client = APIClient()
        self.client.force_authenticate(self.op)
        self.ag = Agency.objects.create(name='Agência A')
        self.pax = Passenger.objects.create(first_name='Ana', last_name='Souza')
        self.pax.agencies.add(self.ag)
        self.doc = PassengerDocument.objects.create(
            passenger=self.pax, doc_type='passport', original_name='passaporte.jpg',
            mime_type='image/jpeg',
            file=SimpleUploadedFile('passaporte.jpg', _jpeg(400, 200), content_type='image/jpeg'))
        self.url = f'/api/passengers/documents/{self.doc.id}/'

    def _tamanho_no_disco(self):
        self.doc.refresh_from_db()
        with self.doc.file.open('rb') as fh:
            return Image.open(io.BytesIO(fh.read())).size

    def _tamanho_servido(self):
        r = self.client.get(self.url + 'preview/')
        self.assertEqual(r.status_code, 200)
        return Image.open(io.BytesIO(b''.join(r.streaming_content))).size

    # ── O essencial ─────────────────────────────────────────────────────────
    def test_o_documento_nasce_sem_recorte(self):
        self.assertEqual(self.doc.recorte, {})
        self.assertEqual(self._tamanho_servido(), (400, 200))

    def test_cortar_muda_o_que_sai_e_nao_o_que_esta_guardado(self):
        r = self.client.patch(self.url, {'recorte': METADE_DE_CIMA}, format='json')
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(self._tamanho_servido(), (400, 100), 'a prévia sai cortada')
        self.assertEqual(self._tamanho_no_disco(), (400, 200), 'o arquivo continua inteiro')

    def test_desfazer_devolve_a_foto_inteira(self):
        """É o ponto todo do recurso: não há nada a restaurar, porque nada foi
        perdido — apagar o retângulo basta."""
        self.client.patch(self.url, {'recorte': METADE_DE_CIMA}, format='json')
        self.assertEqual(self._tamanho_servido(), (400, 100))
        self.client.patch(self.url, {'recorte': {}}, format='json')
        self.assertEqual(self._tamanho_servido(), (400, 200))

    def test_o_endereco_da_previa_muda_com_o_corte(self):
        """Sem isso o navegador (e a miniatura, guardada por uma hora) seguiria
        mostrando o enquadramento velho, e quem cortou juraria que não pegou."""
        antes = self.client.get(self.url).data['preview_url']
        self.client.patch(self.url, {'recorte': METADE_DE_CIMA}, format='json')
        depois = self.client.get(self.url).data['preview_url']
        self.assertNotEqual(antes, depois)
        self.assertIn('?r=', depois)

    def test_a_miniatura_tambem_sai_cortada(self):
        """A grade de documentos pede `?w=320`. Se a miniatura viesse do
        original, a lista mostraria um enquadramento e o pop-up, outro."""
        self.client.patch(self.url, {'recorte': METADE_DE_CIMA}, format='json')
        r = self.client.get(self.url + 'preview/?w=320')
        self.assertEqual(r.status_code, 200)
        img = Image.open(io.BytesIO(b''.join(r.streaming_content)))
        self.assertAlmostEqual(img.width / img.height, 4.0, delta=0.15)

    def test_o_download_leva_o_mesmo_enquadramento(self):
        """O arquivo baixado vai direto para a companhia aérea: entregar ali a
        foto com a mesa em volta faria o corte parecer que não pegou."""
        self.client.patch(self.url, {'recorte': METADE_DE_CIMA}, format='json')
        r = self.client.get(self.url + 'download/')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(Image.open(io.BytesIO(b''.join(r.streaming_content))).size, (400, 100))

    # ── As bordas ───────────────────────────────────────────────────────────
    def test_retangulo_invalido_nao_derruba_a_previa(self):
        r = self.client.patch(self.url, {'recorte': {'x': 'muito', 'y': None, 'w': -3, 'h': 9}},
                              format='json')
        self.assertEqual(r.status_code, 200, r.data)
        self.doc.refresh_from_db()
        self.assertEqual(self.doc.recorte, {}, 'o que não faz sentido vira "sem recorte"')
        self.assertEqual(self._tamanho_servido(), (400, 200))

    def test_cortar_duas_vezes_nao_corta_do_ja_cortado(self):
        """O corte sai SEMPRE do arquivo original. Cortando o que já estava
        cortado, cada ajuste comeria um pedaço novo da foto — e voltar para um
        enquadramento maior seria impossível."""
        self.client.patch(self.url, {'recorte': METADE_DE_CIMA}, format='json')
        self.assertEqual(self._tamanho_servido(), (400, 100))
        self.client.patch(self.url, {'recorte': {'x': 0.0, 'y': 0.0, 'w': 0.5, 'h': 1.0}},
                          format='json')
        self.assertEqual(self._tamanho_servido(), (200, 200))

    def test_girar_leva_o_recorte_junto(self):
        """O retângulo aponta para pedaços da imagem em frações dela: girando os
        pixels sem girar o retângulo, o corte passaria a pegar outro lugar."""
        self.client.patch(self.url, {'recorte': METADE_DE_CIMA}, format='json')
        r = self.client.post(self.url + 'girar/', {'graus': 90}, format='json')
        self.assertEqual(r.status_code, 200, r.data)
        self.doc.refresh_from_db()
        self.assertEqual(self.doc.recorte, {'x': 0.5, 'y': 0.0, 'w': 0.5, 'h': 1.0})
        self.assertEqual(self._tamanho_no_disco(), (200, 400), 'o arquivo girou inteiro')
        self.assertEqual(self._tamanho_servido(), (100, 400), 'e o corte continua na mesma metade')

    def test_agencia_nao_enxerga_documento_de_outra(self):
        """O recorte entra por PATCH no documento: a porta é a mesma de sempre,
        e a regra de quem pode vê-lo não muda por causa de um campo novo."""
        from agencies.models import AgencyMember
        outra = User.objects.create_user('ag', 'ag@x.com', 'pw12345678')
        perms, _ = UserPermissions.objects.get_or_create(user=outra)
        perms.passengers_edit = True
        perms.save()
        # Usuário DE AGÊNCIA é quem tem vínculo com uma agência e não é equipe
        # interna — é esse vínculo que limita o que ele enxerga.
        AgencyMember.objects.create(user=outra, agency=Agency.objects.create(name='B'))
        cliente = APIClient()
        cliente.force_authenticate(outra)
        r = cliente.patch(self.url, {'recorte': METADE_DE_CIMA}, format='json')
        self.assertIn(r.status_code, (403, 404), 'documento de outra agência não se corta')


class RecorteNoEnvioTest(APITestCase):
    """O CORTE FEITO AO ANEXAR TAMBÉM NÃO CORTA O ARQUIVO.

    Fred, 24/09/2026: "peguei a foto do documento, fiz um crop, adicionei o
    documento; quando vou editar o crop, ele não me deixa aumentar de volta o
    espaço que eu tinha comido — isso tá errado, ele tá destruindo".

    Era verdade: o enquadramento do envio cortava o arquivo no navegador, e o
    que ficava fora ia embora antes de o documento nascer. Agora o retângulo
    viaja junto e o arquivo sobe inteiro.
    """

    def setUp(self):
        self.op = User.objects.create_user('op3', 'op3@x.com', 'pw12345678')
        self.op.is_superuser = self.op.is_staff = True
        self.op.save()
        UserPermissions.objects.get_or_create(user=self.op)
        self.client = APIClient()
        self.client.force_authenticate(self.op)
        self.ag = Agency.objects.create(name='Agência A')
        self.pax = Passenger.objects.create(first_name='Ana', last_name='Souza')
        self.pax.agencies.add(self.ag)
        self.url = f'/api/passengers/{self.pax.id}/documents/'

    def _tamanho(self, doc):
        with doc.file.open('rb') as fh:
            return Image.open(io.BytesIO(fh.read())).size

    def test_um_lado_so_guarda_o_retangulo_e_o_arquivo_inteiro(self):
        r = self.client.post(self.url, {
            'doc_type': 'passport',
            'file': SimpleUploadedFile('p.jpg', _jpeg(400, 200), content_type='image/jpeg'),
            # `multipart` manda TEXTO: é assim que o retângulo chega do envio.
            'recorte': '{"x":0,"y":0,"w":1,"h":0.5}',
        }, format='multipart')
        self.assertEqual(r.status_code, 201, r.data)
        doc = PassengerDocument.objects.get(pk=r.data['id'])
        self.assertEqual(doc.recorte, {'x': 0.0, 'y': 0.0, 'w': 1.0, 'h': 0.5})
        self.assertEqual(self._tamanho(doc), (400, 200), 'o arquivo sobe inteiro')

    def test_e_a_previa_sai_cortada(self):
        r = self.client.post(self.url, {
            'doc_type': 'passport',
            'file': SimpleUploadedFile('p.jpg', _jpeg(400, 200), content_type='image/jpeg'),
            'recorte': '{"x":0,"y":0,"w":1,"h":0.5}',
        }, format='multipart')
        previa = self.client.get(f"/api/passengers/documents/{r.data['id']}/preview/")
        self.assertEqual(Image.open(io.BytesIO(b''.join(previa.streaming_content))).size, (400, 100))

    def test_retangulo_sem_sentido_nao_impede_o_envio(self):
        """O documento é o que importa; um retângulo estragado não pode ser o
        motivo de a pessoa não conseguir anexar o passaporte."""
        r = self.client.post(self.url, {
            'doc_type': 'passport',
            'file': SimpleUploadedFile('p.jpg', _jpeg(400, 200), content_type='image/jpeg'),
            'recorte': 'nem json isso é',
        }, format='multipart')
        self.assertEqual(r.status_code, 201, r.data)
        self.assertEqual(PassengerDocument.objects.get(pk=r.data['id']).recorte, {})

    def test_frente_e_verso_guardam_UM_RETANGULO_POR_LADO(self):
        """ERA a exceção da regra, e deixou de ser (25/09/2026).

        O motivo de cortar os pixels aqui era real: as duas faces viram UMA
        imagem, e um retângulo apontava para uma imagem só. Desde que o recorte
        passou a ter um valor POR LADO, cada face é uma faixa da imagem
        empilhada e tem o enquadramento dela — então nada mais precisa ser
        cortado no envio, e o que a pessoa tirou de vista continua no arquivo.
        """
        r = self.client.post(self.url, {
            'doc_type': 'rg',
            'file': SimpleUploadedFile('f.jpg', _jpeg(400, 200), content_type='image/jpeg'),
            'file_back': SimpleUploadedFile('v.jpg', _jpeg(400, 200), content_type='image/jpeg'),
            'recorte': '{"x":0,"y":0,"w":0.5,"h":1}',
            'recorte_verso': '{"x":0,"y":0,"w":0.5,"h":1}',
        }, format='multipart')
        self.assertEqual(r.status_code, 201, r.data)
        doc = PassengerDocument.objects.get(pk=r.data['id'])
        self.assertEqual(doc.recorte['frente']['w'], 0.5)
        self.assertEqual(doc.recorte['verso']['w'], 0.5)
        largura, altura = self._tamanho(doc)
        self.assertEqual(largura, 400, 'o ARQUIVO guarda as faces inteiras — o corte é metadado')
        self.assertGreater(altura, 380, 'e empilhadas')
        # E a prévia sai cortada, que é o que a pessoa pediu ao enquadrar.
        previa = self.client.get(f"/api/passengers/documents/{doc.id}/preview/")
        self.assertEqual(Image.open(io.BytesIO(b''.join(previa.streaming_content))).width, 200)

    def test_sem_recorte_nada_muda(self):
        r = self.client.post(self.url, {
            'doc_type': 'passport',
            'file': SimpleUploadedFile('p.jpg', _jpeg(400, 200), content_type='image/jpeg'),
        }, format='multipart')
        doc = PassengerDocument.objects.get(pk=r.data['id'])
        self.assertEqual(doc.recorte, {})
        self.assertEqual(self._tamanho(doc), (400, 200))
