"""Enviar documento tem de ser confiável — e repetir não pode duplicar.

O relato veio de produção: enviando documento atrás de documento, às vezes
aparecia "O arquivo não foi enviado: o servidor não respondeu". Status 0 no
cliente quer dizer que NENHUMA resposta chegou — não que o servidor recusou.
Duas causas, e as duas estão cobertas aqui.

1. O TEMPO DA REQUISIÇÃO. O documento com verso passava pelo pipeline de
   imagem DUAS vezes: `juntar_faces` decodifica as duas faces, normaliza,
   empilha e entrega um WebP limpo — e `validate_document_file` decodificava
   esse WebP para re-encodá-lo igual. Dois encodes de vários segundos cada, o
   segundo sem acrescentar nada. Num servidor de um processo só, esses segundos
   viram fila, e a fila vira o proxy desistindo antes da resposta. Medido:
   8,70 s → 2,23 s por documento (e 14,7 s → 5,1 s com quatro ao mesmo tempo).

2. REPETIR SEM DUPLICAR. Mesmo rápido, uma subida vai falhar: a rede cai
   depois de os bytes subirem e a resposta se perde. Quem envia não sabe se
   gravou. Sem uma marca da tentativa, mandar de novo criava a segunda cópia do
   mesmo RG — e por isso o cliente nem tentava sozinho. Com o carimbo, o
   segundo envio encontra o primeiro e devolve ELE.
"""
import io

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image
from rest_framework.test import APIClient, APITestCase

from agencies.models import Agency
from passengers.models import Passenger, PassengerDocument
from passengers.serializers import juntar_faces
from passengers.validators import validate_document_file
from users_api.models import UserPermissions


def _jpeg(w=800, h=600, cor='red'):
    buf = io.BytesIO()
    Image.new('RGB', (w, h), cor).save(buf, 'JPEG', quality=88)
    return buf.getvalue()


def _envio(nome='rg.jpg'):
    return SimpleUploadedFile(nome, _jpeg(), content_type='image/jpeg')


class UploadConfiavelTest(APITestCase):
    def setUp(self):
        u = User.objects.create_user('op', 'op@x.com', 'pw12345678')
        u.is_superuser = u.is_staff = True
        u.save()
        UserPermissions.objects.get_or_create(user=u)
        self.client = APIClient()
        self.client.force_authenticate(u)
        ag = Agency.objects.create(name='Agência A')
        self.pax = Passenger.objects.create(first_name='Ana', last_name='Souza')
        self.pax.agencies.add(ag)
        self.outro = Passenger.objects.create(first_name='Beto', last_name='Lima')
        self.outro.agencies.add(ag)

    def _mandar(self, passageiro=None, carimbo=None, nome='rg.jpg'):
        dados = {'doc_type': 'rg', 'file': _envio(nome)}
        if carimbo:
            dados['upload_uid'] = carimbo
        return self.client.post(f'/api/passengers/{(passageiro or self.pax).id}/documents/',
                                dados, format='multipart')

    # ── Repetir sem duplicar ────────────────────────────────────────────────
    def test_o_mesmo_envio_repetido_nao_cria_dois_documentos(self):
        """O caso real: a resposta se perdeu, quem enviou mandou de novo."""
        r1 = self._mandar(carimbo='abc-123')
        self.assertEqual(r1.status_code, 201, r1.data)
        r2 = self._mandar(carimbo='abc-123')
        # 200, não 201: não foi criado agora — já existia.
        self.assertEqual(r2.status_code, 200, r2.data)
        self.assertEqual(r2.data['id'], r1.data['id'])
        self.assertEqual(PassengerDocument.objects.filter(passenger=self.pax).count(), 1)

    def test_envios_diferentes_continuam_sendo_documentos_diferentes(self):
        """A proteção não pode impedir de mandar o segundo documento de verdade."""
        self._mandar(carimbo='um')
        self._mandar(carimbo='dois')
        self.assertEqual(PassengerDocument.objects.filter(passenger=self.pax).count(), 2)

    def test_sem_carimbo_tudo_segue_como_antes(self):
        """Quem não manda carimbo (integração antiga, script) não é afetado."""
        self.assertEqual(self._mandar().status_code, 201)
        self.assertEqual(self._mandar().status_code, 201)
        self.assertEqual(PassengerDocument.objects.filter(passenger=self.pax).count(), 2)

    def test_carimbo_de_outro_passageiro_e_recusado(self):
        """Carimbo repetido em passageiro diferente é engano de quem chamou —
        devolver o documento do outro passageiro seria pior que o erro."""
        self._mandar(carimbo='mesmo-carimbo')
        r = self._mandar(passageiro=self.outro, carimbo='mesmo-carimbo')
        self.assertEqual(r.status_code, 409, r.data)
        self.assertEqual(PassengerDocument.objects.filter(passenger=self.outro).count(), 0)

    def test_o_documento_devolvido_na_repeticao_e_utilizavel(self):
        """Quem repetiu precisa do documento completo para seguir a tela — não
        de um 'ok' vazio."""
        r1 = self._mandar(carimbo='x1')
        r2 = self._mandar(carimbo='x1')
        for campo in ('id', 'doc_type', 'preview_url', 'download_url', 'display_name'):
            self.assertIn(campo, r2.data, campo)
        self.assertEqual(r2.data['preview_url'], r1.data['preview_url'])

    # ── O trabalho que era feito duas vezes ─────────────────────────────────
    def test_a_imagem_juntada_nao_passa_pelo_pipeline_de_novo(self):
        """`juntar_faces` já entrega o WebP final. Reprocessar custava segundos
        de CPU dentro da requisição e degradava mais uma geração."""
        juntado = juntar_faces(_envio('f.jpg'), _envio('v.jpg'))
        self.assertTrue(getattr(juntado, 'ja_passou_pelo_pipeline', False),
                        'o arquivo juntado precisa vir marcado')
        bytes_antes = juntado.read()
        juntado.seek(0)
        depois = validate_document_file(juntado)
        self.assertIs(depois, juntado, 'não pode re-encodar o que já saiu do pipeline')
        depois.seek(0)
        self.assertEqual(depois.read(), bytes_antes, 'os bytes têm de ser os mesmos')

    def test_o_arquivo_que_vem_do_cliente_continua_sendo_reprocessado(self):
        """A marca vale só para o que NÓS produzimos. Uma foto do cliente tem de
        passar pelo pipeline — é lá que EXIF, GPS e payload escondido caem."""
        enviado = _envio()
        saida = validate_document_file(enviado)
        self.assertIsNot(saida, enviado)
        self.assertEqual(saida.content_type, 'image/webp')

    def test_documento_com_verso_continua_virando_um_arquivo_so(self):
        """A correção é de custo, não de comportamento: o RG continua sendo um
        documento com os dois lados e a marca da emenda."""
        r = self.client.post(f'/api/passengers/{self.pax.id}/documents/',
                             {'doc_type': 'rg', 'file': _envio('f.jpg'), 'file_back': _envio('v.jpg')},
                             format='multipart')
        self.assertEqual(r.status_code, 201, r.data)
        doc = PassengerDocument.objects.get(passenger=self.pax)
        self.assertEqual(doc.mime_type, 'image/webp')
        self.assertIsNotNone(doc.divisao_y, 'a linha da emenda permite endireitar um lado só')
        self.assertGreater(doc.divisao_y, 0)
