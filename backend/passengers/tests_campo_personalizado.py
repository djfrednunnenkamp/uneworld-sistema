"""O CAMPO QUE A CASA ACRESCENTA AO TIPO DE DOCUMENTO TEM DE CHEGAR AO CLIENTE.

O tipo de documento é configurável: em Configurações › Tipos de documento dá
para acrescentar "Nome do passageiro" ao passaporte. O campo aparecia no
cadastro, aparecia no formulário da agência… e sumia em dois lugares, os dois
calados — a página do link não o desenhava (uma lista fixa de cinco chaves) e o
servidor o descartava ao gravar (não havia coluna para ele).

O resultado, para quem configura, era o pior possível: nenhum erro, nenhum
aviso, e o campo simplesmente não existia para o cliente. Estes testes cobram o
caminho inteiro — o que o tipo pede é o que o cliente preenche, é o que fica
guardado, e é o que a agência lê depois.
"""
import io
from datetime import date

from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from rest_framework.test import APIClient

from agencies.models import Agency
from config_api.models import CustomDocType, CustomDocField
from passengers.models import Passenger, PassengerDocument
from users_api.models import UserPermissions


def _jpeg():
    from PIL import Image
    buf = io.BytesIO()
    Image.new('RGB', (60, 40), (10, 20, 30)).save(buf, format='JPEG')
    return SimpleUploadedFile('passaporte.jpg', buf.getvalue(), content_type='image/jpeg')


class CampoPersonalizadoDoDocumentoTest(TestCase):
    def setUp(self):
        cache.clear()
        self.op = User.objects.create_user('op', 'op@x.com', 'pw12345678')
        self.op.is_superuser = True; self.op.is_staff = True; self.op.save()
        UserPermissions.objects.get_or_create(user=self.op)
        self.client = APIClient()
        self.client.force_authenticate(self.op)
        self.ag = Agency.objects.create(name='Agência A')
        self.pax = Passenger.objects.create(full_name='Afonso Antonio Dick',
                                            first_name='Afonso', birth_date=date(1957, 4, 4))
        self.pax.agencies.add(self.ag)
        self.tipo = CustomDocType.objects.create(key='passport', label='Passaporte')
        for k, lab, req in (('doc_number', 'Número', True), ('issued_date', 'Emissão', True),
                            ('expiry_date', 'Validade', True), ('issued_by', 'País emissor', True)):
            CustomDocField.objects.create(doc_type=self.tipo, key=k, label=lab, required=req)
        # O CAMPO QUE A CASA ACRESCENTOU — o caso do Fred.
        self.extra = CustomDocField.objects.create(
            doc_type=self.tipo, key='nome_do_passageiro', label='Nome do passageiro', order=9)

    def _pedir(self, tipos=('passport',)):
        r = self.client.post('/api/passengers/doc-requests/',
                             {'passenger': self.pax.id, 'doc_types': list(tipos)}, format='json')
        self.assertEqual(r.status_code, 201, r.data)
        return r.data

    def _envio(self, **extra):
        base = {'birth_date': '1957-04-04', 'file': _jpeg(), 'doc_number': 'AB123456',
                'issued_date': '2020-01-10', 'expiry_date': '2030-01-09', 'issued_by': 'Brasil'}
        base.update(extra)
        return base

    # ── O caminho inteiro ───────────────────────────────────────────────────
    def test_o_campo_novo_vai_no_link_e_o_que_o_cliente_digita_fica_guardado(self):
        pedido = self._pedir()
        anon = APIClient()
        r = anon.post(f'/api/passengers/doc/{pedido["token"]}/verificar/',
                      {'birth_date': '1957-04-04'}, format='json')
        self.assertEqual(r.status_code, 200)
        chaves = [c['key'] for c in r.data['pendentes'][0]['fields']]
        self.assertIn('nome_do_passageiro', chaves, 'o campo criado em Configurações tem de ir no link')

        r = anon.post(f'/api/passengers/doc/{pedido["token"]}/enviar/',
                      self._envio(nome_do_passageiro='MARIA DE SOUZA'), format='multipart')
        self.assertEqual(r.status_code, 201, r.data)
        doc = PassengerDocument.objects.get(passenger=self.pax)
        self.assertEqual(doc.extra_fields.get('nome_do_passageiro'), 'MARIA DE SOUZA')
        # e a agência lê o que o cliente digitou
        r = self.client.get(f'/api/passengers/documents/{doc.id}/')
        self.assertEqual(r.data['extra_fields']['nome_do_passageiro'], 'MARIA DE SOUZA')

    def test_campo_personalizado_obrigatorio_e_exigido_pelo_servidor(self):
        """Marcar "obrigatório" num campo criado pela casa vale de verdade.

        A regra vivia só na tela; pelo link, o formulário que chega é o que o
        cliente quiser mandar."""
        self.extra.required = True
        self.extra.save(update_fields=['required'])
        pedido = self._pedir()
        anon = APIClient()
        r = anon.post(f'/api/passengers/doc/{pedido["token"]}/enviar/', self._envio(), format='multipart')
        self.assertEqual(r.status_code, 400)
        self.assertIn('nome_do_passageiro', r.data.get('fields', []))
        self.assertEqual(PassengerDocument.objects.count(), 0)

    def test_chave_que_ninguem_cadastrou_nao_vira_dado(self):
        """O formulário que chega pelo link é o que o cliente quiser mandar."""
        pedido = self._pedir()
        anon = APIClient()
        r = anon.post(f'/api/passengers/doc/{pedido["token"]}/enviar/',
                      self._envio(nome_do_passageiro='MARIA', inventado='xxx'), format='multipart')
        self.assertEqual(r.status_code, 201, r.data)
        doc = PassengerDocument.objects.get(passenger=self.pax)
        self.assertEqual(doc.extra_fields, {'nome_do_passageiro': 'MARIA'})

    def test_o_formato_do_campo_vale_tambem_no_personalizado(self):
        """Caixa alta, sem acento, só letras: a regra do cadastro é a mesma."""
        self.extra.text_case = 'upper'
        self.extra.charset = 'letras'
        self.extra.save(update_fields=['text_case', 'charset'])
        pedido = self._pedir()
        anon = APIClient()
        r = anon.post(f'/api/passengers/doc/{pedido["token"]}/enviar/',
                      self._envio(nome_do_passageiro='maria 123'), format='multipart')
        self.assertEqual(r.status_code, 201, r.data)
        doc = PassengerDocument.objects.get(passenger=self.pax)
        self.assertEqual(doc.extra_fields['nome_do_passageiro'], 'MARIA')

    # ── A outra porta: a agência anexando ───────────────────────────────────
    def test_a_agencia_anexando_guarda_o_mesmo_campo(self):
        r = self.client.post(f'/api/passengers/{self.pax.id}/documents/',
                             {'doc_type': 'passport', 'file': _jpeg(), 'doc_number': 'AB1',
                              'nome_do_passageiro': 'JOAO DA SILVA'}, format='multipart')
        self.assertEqual(r.status_code, 201, r.data)
        doc = PassengerDocument.objects.get(passenger=self.pax)
        self.assertEqual(doc.extra_fields.get('nome_do_passageiro'), 'JOAO DA SILVA')

    def test_corrigir_na_conferencia_nao_apaga_os_outros_campos(self):
        doc = PassengerDocument.objects.create(
            passenger=self.pax, doc_type='passport', file=_jpeg(), original_name='p.jpg',
            extra_fields={'nome_do_passageiro': 'MARIA', 'nome_da_mae': 'ANA'})
        r = self.client.patch(f'/api/passengers/documents/{doc.id}/',
                              {'nome_do_passageiro': 'MARIA SOUZA'}, format='json')
        self.assertEqual(r.status_code, 200, r.data)
        doc.refresh_from_db()
        self.assertEqual(doc.extra_fields,
                         {'nome_do_passageiro': 'MARIA SOUZA', 'nome_da_mae': 'ANA'})
