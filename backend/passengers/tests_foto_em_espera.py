"""A FOTO QUE SOBE ANTES DO FORMULÁRIO — e o que a protege.

A foto começa a subir assim que é confirmada, enquanto a pessoa digita o número
e as datas. Ela fica numa área de espera presa ao pedido; o documento só nasce
quando o formulário chega. Isto aqui é o que garante que essa porta a mais não
vira uma porta aberta.
"""
import datetime
import io
import os
import tempfile

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.utils import timezone
from PIL import Image
from rest_framework.test import APIClient

from .models import DocumentRequest, DocumentUploadStaging, Passenger, PassengerDocument

# Foto de documento é arquivo de verdade: sem isto o teste escreve no `media/`
# do desenvolvedor e deixa lá — justamente o que este arquivo existe para impedir.
MEDIA_TMP = tempfile.mkdtemp(prefix='uneworld-test-media-')


def _foto(nome='doc.jpg', cor=(200, 210, 230)):
    buf = io.BytesIO()
    Image.new('RGB', (600, 400), cor).save(buf, format='JPEG')
    return SimpleUploadedFile(nome, buf.getvalue(), 'image/jpeg')


@override_settings(MEDIA_ROOT=MEDIA_TMP)
class FotoEmEsperaTest(TestCase):
    def setUp(self):
        self.anon = APIClient()
        User = get_user_model()
        self.u = User.objects.create_user('zzstage', 'z@x.com', 'x', is_staff=True)
        self.pax = Passenger.objects.create(first_name='ZZ', last_name='Teste', birth_date='1990-05-04')
        self.pedido = DocumentRequest.objects.create(
            passenger=self.pax, doc_types=['passport'], created_by=self.u,
            requires_birth_date=False, token='zz-token-espera',
            expires_at=timezone.now() + datetime.timedelta(days=1))

    def url(self, o='foto'):
        return f'/api/passengers/doc/{self.pedido.token}/{o}/'

    def subir(self, **extra):
        dados = {'file': _foto(), 'doc_type': 'passport', 'lado': 'frente'}
        dados.update(extra)
        return self.anon.post(self.url(), dados, format='multipart')

    # ── o caminho normal ────────────────────────────────────────────────────
    def test_a_foto_sobe_sem_login_e_fica_esperando(self):
        r = self.subir()
        self.assertEqual(r.status_code, 201, r.content[:200])
        espera = DocumentUploadStaging.objects.get(request=self.pedido)
        self.assertEqual(espera.lado, 'frente')
        self.assertTrue(espera.file.name.startswith('doc_staging/'))
        # nenhum documento nasceu ainda: a foto está esperando o formulário
        self.assertEqual(PassengerDocument.objects.count(), 0)

    def test_a_imagem_volta_reencodada_sem_exif(self):
        """A mesma validação do envio final: a assinatura do conteúdo manda, e
        imagem sai em WebP — sem EXIF e sem GPS, que numa foto de documento é a
        casa da pessoa."""
        self.subir()
        espera = DocumentUploadStaging.objects.get()
        self.assertTrue(espera.file.name.endswith('.webp'), espera.file.name)

    def test_mandar_de_novo_SUBSTITUI(self):
        """Endireitou a foto, tirou outra: não pode acumular arquivo no servidor
        a cada tentativa."""
        self.subir()
        primeiro = DocumentUploadStaging.objects.get()
        caminho = primeiro.file.path
        self.subir()
        self.assertEqual(DocumentUploadStaging.objects.count(), 1)
        self.assertFalse(os.path.exists(caminho), 'o arquivo anterior tem de sumir do disco')

    # ── o que essa porta NÃO aceita ─────────────────────────────────────────
    def test_sem_token_valido_nao_entra(self):
        r = self.anon.post(f'/api/passengers/doc/token-que-nao-existe/foto/',
                           {'file': _foto(), 'doc_type': 'passport'}, format='multipart')
        self.assertEqual(r.status_code, 404)

    def test_pedido_fechado_nao_aceita_mais_foto(self):
        self.pedido.revoked_at = timezone.now()
        self.pedido.save(update_fields=['revoked_at'])
        self.assertEqual(self.subir().status_code, 404)

    def test_tipo_que_ninguem_pediu_nao_entra(self):
        self.assertEqual(self.subir(doc_type='rg').status_code, 404)

    def test_lado_inventado_nao_entra(self):
        self.assertEqual(self.subir(lado='meio').status_code, 404)

    def test_arquivo_que_nao_e_documento_e_RECUSADO_na_chegada(self):
        """Validar só no envio final deixaria qualquer coisa no disco enquanto
        isso."""
        veneno = SimpleUploadedFile('x.jpg', b'<?php system($_GET[0]); ?>', 'image/jpeg')
        r = self.anon.post(self.url(), {'file': veneno, 'doc_type': 'passport'}, format='multipart')
        self.assertEqual(r.status_code, 400)
        self.assertEqual(DocumentUploadStaging.objects.count(), 0)

    def test_a_espera_de_um_pedido_nao_serve_a_outro(self):
        self.subir()
        outro = DocumentRequest.objects.create(
            passenger=self.pax, doc_types=['passport'], created_by=self.u,
            requires_birth_date=False, token='zz-outro-pedido',
            expires_at=timezone.now() + datetime.timedelta(days=1))
        r = self.anon.post(f'/api/passengers/doc/{outro.token}/enviar/',
                           {'doc_type': 'passport'}, format='multipart')
        self.assertEqual(r.status_code, 400, 'sem foto própria, não há o que enviar')
        self.assertEqual(DocumentUploadStaging.objects.count(), 1, 'a foto do outro continua onde estava')

    # ── desistiu ────────────────────────────────────────────────────────────
    def test_descartar_apaga_registro_E_arquivo(self):
        self.subir()
        caminho = DocumentUploadStaging.objects.get().file.path
        r = self.anon.post(self.url('descartar'))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(DocumentUploadStaging.objects.count(), 0)
        self.assertFalse(os.path.exists(caminho))

    def test_o_que_escapa_morre_de_velho(self):
        """A aba que morreu com o celular não avisa ninguém."""
        from .views import HORAS_DA_FOTO_EM_ESPERA
        self.subir()
        velha = DocumentUploadStaging.objects.get()
        DocumentUploadStaging.objects.filter(pk=velha.pk).update(
            created_at=timezone.now() - datetime.timedelta(hours=HORAS_DA_FOTO_EM_ESPERA + 1))
        caminho = velha.file.path
        self.subir()   # qualquer chamada da porta faz a varredura
        self.assertFalse(os.path.exists(caminho), 'a foto velha tem de sumir do disco')

    def test_apagar_o_pedido_leva_a_foto_junto_DO_DISCO(self):
        """O Django apaga a linha e deixa o arquivo: seria um vazamento calado —
        some o pedido e a foto do documento fica no disco para sempre, sem nada
        que aponte para ela."""
        self.subir()
        caminho = DocumentUploadStaging.objects.get().file.path
        self.pedido.delete()
        self.assertEqual(DocumentUploadStaging.objects.count(), 0)
        self.assertFalse(os.path.exists(caminho), 'o arquivo tem de sumir junto com o pedido')

    def test_delete_de_conjunto_tambem_limpa_o_disco(self):
        self.subir()
        caminho = DocumentUploadStaging.objects.get().file.path
        DocumentUploadStaging.objects.all().delete()
        self.assertFalse(os.path.exists(caminho))

    # ── o envio ─────────────────────────────────────────────────────────────
    def test_o_envio_usa_a_foto_que_ja_subiu(self):
        self.subir()
        r = self.anon.post(f'/api/passengers/doc/{self.pedido.token}/enviar/',
                           {'doc_type': 'passport', 'doc_number': 'AB12', 'issued_date': '2020-01-10',
                            'expiry_date': '2030-01-10', 'issued_by': 'Brasil'}, format='multipart')
        self.assertEqual(r.status_code, 201, r.content[:300])
        doc = PassengerDocument.objects.get()
        self.assertEqual(doc.origin, 'cliente')
        self.assertGreater(doc.file.size, 0)
        self.assertEqual(DocumentUploadStaging.objects.count(), 0, 'a espera acabou quando o documento nasceu')

    def test_sem_foto_nenhuma_o_envio_continua_recusando(self):
        r = self.anon.post(f'/api/passengers/doc/{self.pedido.token}/enviar/',
                           {'doc_type': 'passport'}, format='multipart')
        self.assertEqual(r.status_code, 400)

    def test_o_envio_direto_continua_valendo(self):
        """Se a área de espera falhar no meio do caminho, o arquivo vai junto do
        formulário, como sempre foi."""
        r = self.anon.post(f'/api/passengers/doc/{self.pedido.token}/enviar/',
                           {'file': _foto(), 'doc_type': 'passport', 'doc_number': 'AB12',
                            'issued_date': '2020-01-10', 'expiry_date': '2030-01-10', 'issued_by': 'Brasil'},
                           format='multipart')
        self.assertEqual(r.status_code, 201, r.content[:300])


@override_settings(MEDIA_ROOT=MEDIA_TMP)
class ArquivoDoPassageiroNaLimpezaTest(TestCase):
    """TODO ARQUIVO DESTE APP TEM DE ESTAR NA LIMPEZA CENTRAL.

    O Django não apaga o arquivo ao apagar o registro. Aqui isso seria um
    vazamento calado — some o pedido (o cliente terminou, a agência revogou) e a
    foto do documento fica no disco para sempre, sem nada que aponte para ela. A
    limpeza mora em `core/file_cleanup.py`, que cobre o CASCADE e o `delete()`
    de conjunto, não apaga arquivo que outro registro ainda usa e regista a
    falha; campo de arquivo novo neste app entra lá — este teste é o lembrete.
    """

    def test_todo_campo_de_arquivo_esta_registrado(self):
        from django.apps import apps
        from django.db.models import FileField
        from core.file_cleanup import _FILE_FIELDS

        faltando = []
        for modelo in apps.get_app_config('passengers').get_models():
            campos = {f.name for f in modelo._meta.get_fields() if isinstance(f, FileField)}
            if not campos:
                continue
            registrados = set(_FILE_FIELDS.get(modelo._meta.label) or ())
            if campos - registrados:
                faltando.append(f'{modelo._meta.label}: {sorted(campos - registrados)}')
        self.assertEqual(faltando, [],
                         'campo de arquivo fora de core/file_cleanup._FILE_FIELDS — '
                         'apagar o registro vai deixar o arquivo no disco')
