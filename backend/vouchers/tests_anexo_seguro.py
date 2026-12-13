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


class AnexoEDeCadaUmTest(TestCase):
    """NO CASAL, O ANEXO É DE CADA UM.

    Relato do Fred (24/09/2026): *"quando é casal ele tá considerando que o
    aéreo dos dois é a mesma coisa — mas não, cada um tem o seu seguro e cada um
    tem o seu aéreo"*.

    O voucher do casal é UM (é assim que ele é entregue), mas bilhete e seguro
    são da pessoa. Presos só ao voucher, anexar o de um deixava o outro
    "resolvido" na lista — e no embarque faltava um bilhete.
    """

    def setUp(self):
        self.u = User.objects.create_user('op2', 'op2@x.com', 'pw12345678')
        self.u.is_superuser = self.u.is_staff = True
        self.u.save()
        UserPermissions.objects.get_or_create(user=self.u)
        self.client = APIClient()
        self.client.force_authenticate(self.u)
        self.pl = PassengerList.objects.create(name='China · Casal')
        self.ele = Passenger.objects.create(first_name='Ele', last_name='Teste')
        self.ela = Passenger.objects.create(first_name='Ela', last_name='Teste')
        # Mesmo quarto de casal → um voucher só para os dois.
        from config_api.models import ConfigAccommodation
        ConfigAccommodation.objects.create(name='Duplo Casal', capacity=2, is_couple=True)
        for p in (self.ele, self.ela):
            ListEnrollment.objects.create(passenger_list=self.pl, passenger=p, accommodation='Duplo Casal')
        self.key = 'room:Duplo Casal'

    def _anexar(self, passenger, kind='voo'):
        return self.client.post(
            f'/api/vouchers/{self.pl.id}/flight_confirmation/',
            {'entry_key': self.key, 'kind': kind, 'passenger': passenger.id,
             'image': SimpleUploadedFile(f'{kind}.pdf', PDF, content_type='application/pdf')},
            format='multipart')

    def _entrada(self):
        from vouchers import build
        voucher = VoucherList.objects.get(passenger_list=self.pl)
        return next(e for e in build.build_entries(self.pl, voucher=voucher) if e['key'] == self.key)

    def test_o_voucher_do_casal_e_um_so(self):
        """A premissa: os dois dividem o MESMO voucher — o que não dividem é o
        bilhete."""
        self._anexar(self.ele)
        entrada = self._entrada()
        self.assertEqual(sorted(entrada['passenger_ids']), sorted([self.ele.id, self.ela.id]))

    def test_o_anexo_guarda_de_quem_e(self):
        self._anexar(self.ele)
        fc = VoucherFlightConfirmation.objects.get()
        self.assertEqual(fc.passenger_id, self.ele.id)

    def test_a_LINHA_de_cada_um_mostra_so_o_dela(self):
        from vouchers.build import anexos_de
        self._anexar(self.ele, 'voo')
        self._anexar(self.ela, 'seguro')
        entrada = self._entrada()
        # O voucher (o PDF) leva os dois anexos…
        self.assertEqual(len(entrada['flight_confirmations']), 1)
        self.assertEqual(len(entrada['insurance_attachments']), 1)
        # …mas a linha de cada um mostra só o que é dele.
        self.assertEqual(len(anexos_de(entrada, self.ele.id, 'flight_confirmations')), 1)
        self.assertEqual(len(anexos_de(entrada, self.ela.id, 'flight_confirmations')), 0,
                         'o aéreo dele não pode deixar a coluna dela verde')
        self.assertEqual(len(anexos_de(entrada, self.ela.id, 'insurance_attachments')), 1)
        self.assertEqual(len(anexos_de(entrada, self.ele.id, 'insurance_attachments')), 0)

    def test_o_anexo_antigo_sem_dono_vale_para_os_dois(self):
        """Anexo de antes desta regra não sabe de quem é — e ali ele valia para
        o voucher inteiro. Escondê-lo de um dos dois seria sumir com o que já
        estava anexado."""
        from vouchers.build import anexos_de
        self._anexar(self.ele)
        VoucherFlightConfirmation.objects.update(passenger=None)
        entrada = self._entrada()
        for pid in (self.ele.id, self.ela.id):
            self.assertEqual(len(anexos_de(entrada, pid, 'flight_confirmations')), 1)

    def test_apagar_os_de_um_nao_leva_os_do_outro(self):
        self._anexar(self.ele)
        self._anexar(self.ela)
        r = self.client.delete(f'/api/vouchers/{self.pl.id}/flight_confirmation/',
                               {'entry_key': self.key, 'kind': 'voo', 'passenger': self.ele.id}, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        restantes = list(VoucherFlightConfirmation.objects.all())
        self.assertEqual([fc.passenger_id for fc in restantes], [self.ela.id])

    def test_passageiro_de_fora_da_lista_e_recusado(self):
        """Senão o anexo de um voucher apareceria no de outro."""
        de_fora = Passenger.objects.create(first_name='De', last_name='Fora')
        r = self.client.post(
            f'/api/vouchers/{self.pl.id}/flight_confirmation/',
            {'entry_key': self.key, 'passenger': de_fora.id,
             'image': SimpleUploadedFile('x.pdf', PDF, content_type='application/pdf')},
            format='multipart')
        self.assertEqual(r.status_code, 400, r.content)


class ODonoPodeSerOsDoisTest(TestCase):
    """A APÓLICE É DE CADA UM — mas às vezes sai uma só, para os dois.

    A regra não mudou e não muda (Fred, 06/10/2026): *"por padrão é uma apólice
    individual por pessoa"*. Cada um tem a sua, como cada um tem o seu bilhete,
    e é por isso que a coluna da lista cobra de um sem deixar o outro verde.

    A EXCEÇÃO é a apólice que sai num documento só, com os dois nomes dentro.
    Sem poder dizer isso, quem a anexava pela linha de cada pessoa acabava com
    o mesmo PDF duas vezes no voucher — e o voucher saía com a página repetida.

    O banco sempre soube representar "é do voucher inteiro" (anexo sem dono);
    o que faltava era poder DIZER isso, e poder corrigir depois o que entrou
    com o dono errado.
    """

    def setUp(self):
        self.u = User.objects.create_user('op3', 'op3@x.com', 'pw12345678')
        self.u.is_superuser = self.u.is_staff = True
        self.u.save()
        UserPermissions.objects.get_or_create(user=self.u)
        self.client = APIClient()
        self.client.force_authenticate(self.u)
        self.pl = PassengerList.objects.create(name='China · Casal 2')
        self.ele = Passenger.objects.create(first_name='Ele', last_name='Dois')
        self.ela = Passenger.objects.create(first_name='Ela', last_name='Dois')
        from config_api.models import ConfigAccommodation
        ConfigAccommodation.objects.get_or_create(name='Duplo Casal', defaults={'capacity': 2, 'is_couple': True})
        for p in (self.ele, self.ela):
            ListEnrollment.objects.create(passenger_list=self.pl, passenger=p, accommodation='Duplo Casal')
        self.key = 'room:Duplo Casal'

    def _anexar(self, passenger=None, kind='seguro'):
        dados = {'entry_key': self.key, 'kind': kind,
                 'image': SimpleUploadedFile(f'{kind}.pdf', PDF, content_type='application/pdf')}
        if passenger is not None:
            dados['passenger'] = passenger.id
        return self.client.post(f'/api/vouchers/{self.pl.id}/flight_confirmation/', dados, format='multipart')

    def _entrada(self):
        from vouchers import build
        voucher = VoucherList.objects.get(passenger_list=self.pl)
        return next(e for e in build.build_entries(self.pl, voucher=voucher) if e['key'] == self.key)

    def test_a_apolice_unica_entra_uma_vez_e_vale_para_os_dois(self):
        from vouchers.build import anexos_de
        self.assertEqual(self._anexar().status_code, 200)
        entrada = self._entrada()
        # Uma página no PDF…
        self.assertEqual(len(entrada['insurance_attachments']), 1)
        # …e a coluna dos DOIS resolvida: ninguém precisa anexar de novo.
        self.assertEqual(len(anexos_de(entrada, self.ele.id, 'insurance_attachments')), 1)
        self.assertEqual(len(anexos_de(entrada, self.ela.id, 'insurance_attachments')), 1)

    def test_o_dono_pode_ser_corrigido_depois(self):
        """O que entrou no nome de um e era dos dois se arruma sem excluir e
        subir o arquivo de novo — que nem sempre ainda está à mão."""
        from vouchers.build import anexos_de
        self._anexar(self.ele)
        fc = VoucherFlightConfirmation.objects.get()
        self.assertEqual(len(anexos_de(self._entrada(), self.ela.id, 'insurance_attachments')), 0)

        r = self.client.patch(f'/api/vouchers/{self.pl.id}/flight_confirmation/',
                              {'id': fc.id, 'passenger': ''}, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        fc.refresh_from_db()
        self.assertIsNone(fc.passenger_id)
        self.assertEqual(len(anexos_de(self._entrada(), self.ela.id, 'insurance_attachments')), 1)

    def test_trocar_o_dono_nao_apaga_o_titulo(self):
        """O PATCH serve a duas coisas; mexer numa não pode zerar a outra."""
        self._anexar(self.ele)
        fc = VoucherFlightConfirmation.objects.get()
        self.client.patch(f'/api/vouchers/{self.pl.id}/flight_confirmation/',
                          {'id': fc.id, 'title': 'Apólice 2027'}, format='json')
        self.client.patch(f'/api/vouchers/{self.pl.id}/flight_confirmation/',
                          {'id': fc.id, 'passenger': self.ela.id}, format='json')
        fc.refresh_from_db()
        self.assertEqual(fc.title, 'Apólice 2027')
        self.assertEqual(fc.passenger_id, self.ela.id)

    def test_a_lista_manda_os_ids_para_a_pergunta_ser_feita(self):
        """Sem os ids do voucher, a tela da lista não tem como oferecer "dos
        dois" — era por isso que ela anexava sempre no nome da linha."""
        from trips.models import ListEnrollment as LE
        self._anexar()
        r = self.client.get(f'/api/trips/lists/{self.pl.id}/passageiros/')
        self.assertEqual(r.status_code, 200, r.content)
        linha = next(x for x in r.json() if x['passenger'] == self.ele.id)
        self.assertEqual(sorted(linha['voucher_passenger_ids']), sorted([self.ele.id, self.ela.id]))
        self.assertEqual(len(linha['insurance_attachments']), 1, 'o anexo dos dois aparece na linha dos dois')
        self.assertTrue(LE.objects.filter(passenger_list=self.pl).exists())
