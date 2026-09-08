"""Endireitar o documento — girar e espelhar o arquivo que já está guardado.

Foto de documento tirada com celular chega deitada, de cabeça para baixo ou
espelhada (a câmera frontal inverte). O único conserto era pedir a foto de novo
a um cliente que já tinha mandado a dele.

A correção é gravada NO ARQUIVO, e é isso que estes testes provam: o que sai da
próxima leitura já está certo — não é um ângulo guardado à parte que cada tela
teria de lembrar de aplicar.
"""
import io

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image
from rest_framework.test import APIClient, APITestCase

from agencies.models import Agency
from audit.models import AuditLog
from core.rotacao import girar_arquivo, RotacaoInvalida
from passengers.models import Passenger, PassengerDocument
from users_api.models import UserPermissions


def _jpeg(largura=40, altura=10, cor='red'):
    buf = io.BytesIO()
    Image.new('RGB', (largura, altura), cor).save(buf, format='JPEG')
    return buf.getvalue()


def _pdf():
    import fitz
    doc = fitz.open()
    doc.new_page(width=595, height=842)
    dados = doc.tobytes()
    doc.close()
    return dados


class GirarArquivoTest(APITestCase):
    """A função pura: o que ela devolve é o arquivo já corrigido."""

    def test_girar_90_troca_largura_e_altura(self):
        saida = girar_arquivo(_jpeg(40, 10), graus=90)
        self.assertEqual(Image.open(io.BytesIO(saida)).size, (10, 40))

    def test_girar_180_mantem_o_formato_e_vira_a_imagem(self):
        original = _jpeg(40, 10)
        saida = girar_arquivo(original, graus=180)
        img = Image.open(io.BytesIO(saida))
        self.assertEqual(img.size, (40, 10))
        self.assertEqual(img.format, 'JPEG')

    def test_espelhar_nao_muda_o_tamanho(self):
        for lado in ('horizontal', 'vertical'):
            saida = girar_arquivo(_jpeg(40, 10), espelho=lado)
            self.assertEqual(Image.open(io.BytesIO(saida)).size, (40, 10), lado)

    def test_espelho_e_giro_juntos(self):
        saida = girar_arquivo(_jpeg(40, 10), graus=90, espelho='vertical')
        self.assertEqual(Image.open(io.BytesIO(saida)).size, (10, 40))

    def test_sem_giro_e_sem_espelho_o_arquivo_volta_intacto(self):
        original = _jpeg()
        self.assertIs(girar_arquivo(original), original)

    def test_giro_torto_e_recusado(self):
        with self.assertRaises(RotacaoInvalida):
            girar_arquivo(_jpeg(), graus=45)
        with self.assertRaises(RotacaoInvalida):
            girar_arquivo(_jpeg(), espelho='diagonal')

    def test_pdf_gira(self):
        import fitz
        saida = girar_arquivo(_pdf(), graus=90)
        doc = fitz.open(stream=saida, filetype='pdf')
        self.assertEqual(doc[0].rotation, 90)
        doc.close()

    def test_pdf_nao_espelha_e_diz_por_que(self):
        with self.assertRaises(RotacaoInvalida) as e:
            girar_arquivo(_pdf(), espelho='horizontal')
        self.assertIn('PDF', str(e.exception))


class GirarPelaApiTest(APITestCase):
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
            file=SimpleUploadedFile('passaporte.jpg', _jpeg(40, 10), content_type='image/jpeg'))

    def _tamanho_no_disco(self):
        self.doc.refresh_from_db()
        with self.doc.file.open('rb') as fh:
            return Image.open(io.BytesIO(fh.read())).size

    def test_girar_endireita_o_arquivo_guardado(self):
        r = self.client.post(f'/api/passengers/documents/{self.doc.id}/girar/', {'graus': 90}, format='json')
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(self._tamanho_no_disco(), (10, 40),
                         'o giro tem que estar no ARQUIVO, não só na tela')

    def test_o_arquivo_torto_nao_fica_para_tras(self):
        """Guardar as duas versões seria guardar PII em dobro — e a torta não
        serve para nada."""
        import os
        caminho_antigo = self.doc.file.path
        self.client.post(f'/api/passengers/documents/{self.doc.id}/girar/', {'graus': 90}, format='json')
        self.doc.refresh_from_db()
        self.assertNotEqual(self.doc.file.path, caminho_antigo, 'o nome tem que mudar (caches)')
        self.assertFalse(os.path.isfile(caminho_antigo), 'a versão torta continuou no disco')

    def test_espelhar_pela_api(self):
        r = self.client.post(f'/api/passengers/documents/{self.doc.id}/girar/',
                             {'espelho': 'horizontal'}, format='json')
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(self._tamanho_no_disco(), (40, 10))

    def test_pedido_vazio_e_recusado(self):
        r = self.client.post(f'/api/passengers/documents/{self.doc.id}/girar/', {}, format='json')
        self.assertEqual(r.status_code, 400)

    def test_giro_torto_responde_com_a_explicacao(self):
        r = self.client.post(f'/api/passengers/documents/{self.doc.id}/girar/', {'graus': 45}, format='json')
        self.assertEqual(r.status_code, 400)
        self.assertIn('90', r.data['error'])

    def test_fica_no_log_quem_girou_e_o_que_fez(self):
        AuditLog.objects.all().delete()
        self.client.post(f'/api/passengers/documents/{self.doc.id}/girar/',
                         {'graus': 180, 'espelho': 'vertical'}, format='json')
        log = AuditLog.objects.filter(model_name='PassengerDocument', action='update').first()
        self.assertIsNotNone(log, 'girar um documento tem que deixar rastro')
        self.assertIn('180', log.changes['Imagem']['depois'])
        self.assertIn('vertical', log.changes['Imagem']['depois'])

    def test_sem_permissao_de_edicao_ninguem_gira(self):
        outro = User.objects.create_user('viewer', 'v@x.com', 'pw12345678')
        perms, _ = UserPermissions.objects.get_or_create(user=outro)
        perms.passengers_view_full = True
        perms.save()
        cliente = APIClient()
        cliente.force_authenticate(outro)
        r = cliente.post(f'/api/passengers/documents/{self.doc.id}/girar/', {'graus': 90}, format='json')
        self.assertEqual(r.status_code, 403)

    def test_documento_de_outra_agencia_nao_existe_para_quem_nao_e_dela(self):
        from agencies.models import AgencyMember
        de_fora = User.objects.create_user('fora', 'f@x.com', 'pw12345678')
        perms, _ = UserPermissions.objects.get_or_create(user=de_fora)
        perms.passengers_edit = True
        perms.save()
        # Usuário DE AGÊNCIA é quem tem vínculo com uma agência e não é equipe
        # interna — é esse vínculo que limita o que ele enxerga.
        AgencyMember.objects.create(user=de_fora, agency=Agency.objects.create(name='Outra'))
        cliente = APIClient()
        cliente.force_authenticate(de_fora)
        r = cliente.post(f'/api/passengers/documents/{self.doc.id}/girar/', {'graus': 90}, format='json')
        self.assertIn(r.status_code, (403, 404))
