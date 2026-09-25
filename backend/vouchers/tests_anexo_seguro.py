"""O voucher leva também o SEGURO — e o anexo pode ser PDF.

Pedido do Fred (24/09/2026): *"cria uma coluna na lista de passageiros que vai
ter a mesma ação do voo, só que para o seguro; e pode ser PDF ou uma captura de
tela, como nos voos — os voos também têm que aceitar PDF"*.

São a mesma tabela e a mesma porta, separadas por `kind`. O que estes testes
travam é o que não pode se misturar: a fila de cada tipo, o que cada um devolve
para a tela, e o PDF entrando onde antes só cabia imagem.
"""
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from rest_framework.test import APIClient

from passengers.models import Passenger
from trips.models import ListEnrollment, PassengerList
from users_api.models import UserPermissions
from vouchers.models import VoucherFlightConfirmation, VoucherList

PNG = (b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00'
       b'\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82')
PDF = b'%PDF-1.4\n1 0 obj<</Type/Catalog>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n'


class AnexoDoVoucherTest(TestCase):
    def setUp(self):
        self.u = User.objects.create_user('op', 'op@x.com', 'pw12345678')
        self.u.is_superuser = self.u.is_staff = True
        self.u.save()
        UserPermissions.objects.get_or_create(user=self.u)
        self.client = APIClient()
        self.client.force_authenticate(self.u)
        self.pl = PassengerList.objects.create(name='China · Março')
        self.p = Passenger.objects.create(first_name='Ana', last_name='Lima')
        self.e = ListEnrollment.objects.create(passenger_list=self.pl, passenger=self.p)
        self.key = f'pax:{self.e.id}'

    def _url(self):
        return f'/api/vouchers/{self.pl.id}/flight_confirmation/'

    def _anexar(self, conteudo, nome, kind=None, tipo='image/png'):
        dados = {'entry_key': self.key, 'image': SimpleUploadedFile(nome, conteudo, content_type=tipo)}
        if kind:
            dados['kind'] = kind
        return self.client.post(self._url(), dados, format='multipart')

    def test_o_voo_tambem_aceita_pdf(self):
        """Era só imagem — e o bilhete que chega em PDF obrigava a printar."""
        r = self._anexar(PDF, 'bilhete.pdf', tipo='application/pdf')
        self.assertEqual(r.status_code, 200, r.content)
        fc = VoucherFlightConfirmation.objects.get()
        self.assertEqual(fc.kind, 'voo')
        self.assertTrue(fc.e_pdf)

    def test_a_imagem_continua_entrando(self):
        r = self._anexar(PNG, 'print.png')
        self.assertEqual(r.status_code, 200, r.content)
        fc = VoucherFlightConfirmation.objects.get()
        self.assertFalse(fc.e_pdf)
        # Imagem é re-encodada pelo pipeline (WebP); PDF passa como está.
        self.assertTrue(fc.image.name.endswith('.webp'), fc.image.name)

    def test_sem_kind_e_voo(self):
        """Quem chamava antes do seguro existir continua funcionando igual."""
        self._anexar(PNG, 'print.png')
        self.assertEqual(VoucherFlightConfirmation.objects.get().kind, 'voo')

    def test_o_seguro_e_uma_fila_separada(self):
        self._anexar(PNG, 'voo1.png')
        self._anexar(PDF, 'apolice.pdf', kind='seguro', tipo='application/pdf')
        self._anexar(PDF, 'apolice2.pdf', kind='seguro', tipo='application/pdf')
        voos = VoucherFlightConfirmation.objects.filter(kind='voo')
        seguros = VoucherFlightConfirmation.objects.filter(kind='seguro').order_by('order')
        self.assertEqual(voos.count(), 1)
        self.assertEqual([s.order for s in seguros], [0, 1],
                         'a ordem do seguro começa do zero — não continua a do voo')

    def test_apagar_todos_de_um_tipo_nao_leva_o_outro(self):
        self._anexar(PNG, 'voo1.png')
        self._anexar(PDF, 'apolice.pdf', kind='seguro', tipo='application/pdf')
        r = self.client.delete(self._url(), {'entry_key': self.key, 'kind': 'seguro'}, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(VoucherFlightConfirmation.objects.filter(kind='voo').count(), 1)
        self.assertEqual(VoucherFlightConfirmation.objects.filter(kind='seguro').count(), 0)

    def test_a_tela_recebe_as_duas_listas_separadas(self):
        from vouchers import build
        self._anexar(PNG, 'voo1.png')
        self._anexar(PDF, 'apolice.pdf', kind='seguro', tipo='application/pdf')
        voucher = VoucherList.objects.get(passenger_list=self.pl)
        entrada = next(e for e in build.build_entries(self.pl, voucher=voucher) if e['key'] == self.key)
        self.assertEqual(len(entrada['flight_confirmations']), 1)
        self.assertEqual(len(entrada['insurance_attachments']), 1)
        # O PDF se anuncia: o gerador do voucher desenha página de PDF de outro
        # jeito (pdf.js) do que uma imagem.
        self.assertTrue(entrada['insurance_attachments'][0]['is_pdf'])
        self.assertFalse(entrada['flight_confirmations'][0]['is_pdf'])
