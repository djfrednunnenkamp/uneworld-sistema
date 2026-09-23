"""A FOTO SOBE ENQUANTO SE PREENCHE — TAMBÉM PELA PORTA DE DENTRO.

A área de espera nasceu para o link público (o passageiro manda a própria
foto). Quem cadastra o documento de dentro do sistema tinha o mesmo problema e
nenhuma solução: a foto inteira subia só no "Enviar", e um documento de 8 MB
numa conexão ruim deixava a pessoa olhando um botão travado — sem saber se
podia fechar a tela, e sem nada guardado se a rede caísse no meio.

Aqui a foto sobe sozinha durante o preenchimento, presa ao PASSAGEIRO e ao
CARIMBO daquele envio. Este arquivo é o que garante que essa porta a mais não
vira uma porta aberta — e que o documento continua nascendo igual.
"""
import io
import tempfile

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from PIL import Image
from rest_framework.test import APIClient

from .models import DocumentUploadStaging, Passenger, PassengerDocument

# Foto de documento é arquivo de verdade: sem isto o teste escreve no `media/`
# do desenvolvedor e deixa lá.
MEDIA_TMP = tempfile.mkdtemp(prefix='uneworld-test-media-interna-')


def _foto(nome='doc.jpg', cor=(200, 210, 230), tamanho=(600, 400)):
    buf = io.BytesIO()
    Image.new('RGB', tamanho, cor).save(buf, format='JPEG')
    return SimpleUploadedFile(nome, buf.getvalue(), 'image/jpeg')


@override_settings(MEDIA_ROOT=MEDIA_TMP)
class FotoEmEsperaInternaTest(TestCase):
    def setUp(self):
        User = get_user_model()
        self.u = User.objects.create_superuser('zzinterna', 'zi@x.com', 'x')
        self.pax = Passenger.objects.create(first_name='ZZ', last_name='Interna', birth_date='1990-05-04')
        self.cli = APIClient()
        self.cli.force_authenticate(self.u)

    def url(self, sufixo=''):
        return f'/api/passengers/{self.pax.pk}/documents/{sufixo}'

    def subir(self, lado='frente', carimbo='c-1', tipo='passport', arquivo=None):
        return self.cli.post(self.url('staging/'), {
            'file': arquivo or _foto(), 'lado': lado, 'doc_type': tipo, 'upload_uid': carimbo,
        }, format='multipart')

    # ── O caminho que a pessoa percorre ──────────────────────────────────────
    def test_a_foto_sobe_antes_e_o_documento_nasce_sem_ela_no_formulario(self):
        """O ponto do recurso: o formulário chega LEVE, só com texto."""
        self.assertEqual(self.subir().status_code, 201)
        self.assertEqual(DocumentUploadStaging.objects.filter(passenger=self.pax).count(), 1)

        r = self.cli.post(self.url(), {
            'doc_type': 'passport', 'doc_number': 'AB123', 'upload_uid': 'c-1',
        }, format='multipart')
        self.assertEqual(r.status_code, 201, r.data)
        doc = PassengerDocument.objects.get(passenger=self.pax)
        self.assertTrue(doc.file.name, 'o documento tem de ter nascido COM o arquivo que esperava')
        self.assertTrue(doc.file_size > 0)
        # A espera some junto: deixá-la seria guardar a mesma foto duas vezes.
        self.assertEqual(DocumentUploadStaging.objects.filter(passenger=self.pax).count(), 0)

    def test_as_duas_faces_esperam_e_viram_um_documento_so(self):
        self.assertEqual(self.subir('frente', tipo='rg').status_code, 201)
        self.assertEqual(self.subir('verso', tipo='rg').status_code, 201)
        r = self.cli.post(self.url(), {'doc_type': 'rg', 'upload_uid': 'c-1'}, format='multipart')
        self.assertEqual(r.status_code, 201, r.data)
        doc = PassengerDocument.objects.get(passenger=self.pax)
        # O serializer empilha as duas faces num arquivo só e marca onde é a emenda.
        self.assertTrue(doc.divisao_y, 'sem a marca da emenda não há como girar um lado só')
        self.assertEqual(DocumentUploadStaging.objects.filter(passenger=self.pax).count(), 0)

    def test_mandar_o_mesmo_lado_de_novo_SUBSTITUI(self):
        """Endireitou a foto e ela subiu outra vez: a torta não pode ficar para trás."""
        self.subir(arquivo=_foto(tamanho=(600, 400)))
        primeira = DocumentUploadStaging.objects.get(passenger=self.pax)
        self.subir(arquivo=_foto(tamanho=(900, 600)))
        self.assertEqual(DocumentUploadStaging.objects.filter(passenger=self.pax).count(), 1,
                         'duas tentativas não podem virar dois arquivos no servidor')
        segunda = DocumentUploadStaging.objects.get(passenger=self.pax)
        self.assertNotEqual(primeira.pk, segunda.pk)

    def test_o_arquivo_junto_do_formulario_continua_valendo(self):
        """A porta antiga não pode fechar: é a saída quando a espera falha."""
        r = self.cli.post(self.url(), {
            'doc_type': 'passport', 'file': _foto(), 'upload_uid': 'c-sem-espera',
        }, format='multipart')
        self.assertEqual(r.status_code, 201, r.data)
        self.assertTrue(PassengerDocument.objects.filter(passenger=self.pax).exists())

    def test_desistir_apaga_a_foto_na_hora(self):
        self.subir()
        r = self.cli.post(self.url('staging/descartar/'), {'upload_uid': 'c-1'}, format='json')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.data['apagadas'], 1)
        self.assertEqual(DocumentUploadStaging.objects.filter(passenger=self.pax).count(), 0)

    # ── O que protege a porta ────────────────────────────────────────────────
    def test_carimbos_diferentes_nao_se_misturam(self):
        """Duas pessoas cadastrando para o MESMO passageiro ao mesmo tempo.

        Sem o carimbo separando, a foto de uma entraria no documento da outra —
        o pior erro possível num cadastro de documento."""
        self.subir(carimbo='c-ana')
        self.subir(carimbo='c-bia', arquivo=_foto(tamanho=(900, 600)))
        self.assertEqual(DocumentUploadStaging.objects.filter(passenger=self.pax).count(), 2)
        r = self.cli.post(self.url(), {'doc_type': 'passport', 'upload_uid': 'c-ana'}, format='multipart')
        self.assertEqual(r.status_code, 201, r.data)
        restantes = DocumentUploadStaging.objects.filter(passenger=self.pax)
        self.assertEqual([e.carimbo for e in restantes], ['c-bia'],
                         'o envio de uma não pode levar a foto da outra')

    def test_sem_carimbo_a_porta_recusa(self):
        r = self.cli.post(self.url('staging/'), {'file': _foto(), 'lado': 'frente'}, format='multipart')
        self.assertEqual(r.status_code, 400)

    def test_lado_inventado_recusa(self):
        r = self.cli.post(self.url('staging/'), {
            'file': _foto(), 'lado': 'diagonal', 'upload_uid': 'c-1'}, format='multipart')
        self.assertEqual(r.status_code, 400)

    def test_o_que_nao_e_arquivo_de_documento_e_recusado_ANTES_de_esperar(self):
        """A validação é a mesma do envio final — a assinatura do conteúdo manda,
        não a extensão. Um executável renomeado não pode ficar guardado."""
        veneno = SimpleUploadedFile('doc.jpg', b'MZ\x90\x00\x03' + b'\x00' * 400, 'image/jpeg')
        r = self.cli.post(self.url('staging/'), {
            'file': veneno, 'lado': 'frente', 'upload_uid': 'c-1'}, format='multipart')
        self.assertEqual(r.status_code, 400)
        self.assertEqual(DocumentUploadStaging.objects.count(), 0)

    def test_sem_sessao_ninguem_entra(self):
        r = APIClient().post(self.url('staging/'), {
            'file': _foto(), 'lado': 'frente', 'upload_uid': 'c-1'}, format='multipart')
        self.assertIn(r.status_code, (401, 403))

    def test_sem_permissao_de_subir_documento_a_porta_fecha(self):
        User = get_user_model()
        ze = User.objects.create_user('zzsemperm', 'zp@x.com', 'x')
        cli = APIClient(); cli.force_authenticate(ze)
        r = cli.post(self.url('staging/'), {
            'file': _foto(), 'lado': 'frente', 'upload_uid': 'c-1'}, format='multipart')
        self.assertIn(r.status_code, (403, 404))
        self.assertEqual(DocumentUploadStaging.objects.count(), 0)

    def test_a_espera_de_um_passageiro_nao_serve_a_outro(self):
        """O carimbo é sorteado, mas o passageiro é o que amarra: uma foto
        esperando não pode virar documento de outra pessoa."""
        outro = Passenger.objects.create(first_name='ZZ', last_name='Outro', birth_date='1991-01-01')
        self.subir(carimbo='c-1')
        r = self.cli.post(f'/api/passengers/{outro.pk}/documents/',
                          {'doc_type': 'passport', 'upload_uid': 'c-1'}, format='multipart')
        # Sem arquivo e sem espera daquele passageiro, não há documento a criar.
        self.assertEqual(r.status_code, 400, r.data)
        self.assertFalse(PassengerDocument.objects.filter(passenger=outro).exists())
