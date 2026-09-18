"""O documento que a pessoa leva na viagem, escolhido sozinho.

A escolha é óbvia quase sempre — internacional pede passaporte, nacional aceita
identidade com foto — e ficava em branco até alguém abrir a ficha de cada
passageiro e marcar. Numa lista de quarenta, quarenta vezes.

O que este arquivo trava são as bordas, que é onde escolher sozinho vira
problema:

  · ESCOLHER NÃO É TROCAR. Cadastrar um segundo passaporte não mexe no da
    viagem. Quem tem dois sabe qual usa, e a troca calada mandaria alguém ao
    aeroporto com o documento que não separou.
  · O QUE NÃO FOI CONFERIDO NÃO VALE. Documento que o cliente mandou pelo link
    nasce "aguardando conferência", e o sistema inteiro o trata como ainda não
    válido. Ele entra quando for conferido — não antes.
  · VENCIDO NÃO SERVE. Passaporte que expira antes da viagem não é o documento
    daquela viagem; se é o único, a viagem fica sem escolha, e o X na tela é a
    informação certa.
  · E o reflexo: cadastrar o documento que faltava preenche as viagens que
    ainda não têm — sem tocar nas que já passaram.
"""
from datetime import date, timedelta

from django.contrib.auth.models import User
from django.utils import timezone
from rest_framework.test import APITestCase

from passengers.models import Passenger, PassengerDocument
from trips.documentos import escolher_documento
from trips.models import ListEnrollment, PassengerList
from users_api.models import UserPermissions


class EscolhaPuraTest(APITestCase):
    """A regra sem banco: dada uma pilha de documentos, qual serve."""

    class Doc:
        def __init__(self, id, doc_type, issued_by='', expiry_date=None, review_status=''):
            self.id, self.doc_type, self.issued_by = id, doc_type, issued_by
            self.expiry_date, self.review_status = expiry_date, review_status

    def test_internacional_pega_passaporte(self):
        docs = [self.Doc(1, 'rg'), self.Doc(2, 'passport')]
        self.assertEqual(escolher_documento(docs, 'Internacional').id, 2)

    def test_entre_dois_passaportes_o_brasileiro(self):
        """O segundo passaporte existe para dupla cidadania; o que a pessoa usa
        no balcão é o brasileiro."""
        docs = [self.Doc(1, 'passport', issued_by='Itália'), self.Doc(2, 'passport', issued_by='Brasil')]
        self.assertEqual(escolher_documento(docs, 'Internacional').id, 2)

    def test_nacional_aceita_qualquer_documento_com_foto(self):
        self.assertEqual(escolher_documento([self.Doc(1, 'cnh')], 'Nacional').id, 1)
        self.assertEqual(escolher_documento([self.Doc(1, 'rg')], 'Nacional').id, 1)
        # Só passaporte também serve numa viagem interna.
        self.assertEqual(escolher_documento([self.Doc(1, 'passport')], 'Nacional').id, 1)

    def test_nacional_prefere_rg_a_cnh_quando_tem_os_dois(self):
        docs = [self.Doc(1, 'cnh'), self.Doc(2, 'rg')]
        self.assertEqual(escolher_documento(docs, 'Nacional').id, 2)

    def test_internacional_nao_aceita_rg_nem_cnh(self):
        self.assertIsNone(escolher_documento([self.Doc(1, 'rg'), self.Doc(2, 'cnh')], 'Internacional'))

    def test_comprovante_de_residencia_nunca_serve(self):
        self.assertIsNone(escolher_documento([self.Doc(1, 'residence')], 'Nacional'))

    def test_o_que_aguarda_conferencia_fica_de_fora(self):
        docs = [self.Doc(1, 'passport', review_status='pending')]
        self.assertIsNone(escolher_documento(docs, 'Internacional'))
        # …e entra assim que for conferido.
        docs[0].review_status = 'approved'
        self.assertEqual(escolher_documento(docs, 'Internacional').id, 1)

    def test_vencido_antes_da_viagem_nao_serve(self):
        viagem = date(2027, 6, 1)
        vencido = self.Doc(1, 'passport', expiry_date=date(2027, 1, 1))
        valido = self.Doc(2, 'passport', expiry_date=date(2030, 1, 1))
        self.assertIsNone(escolher_documento([vencido], 'Internacional', viagem))
        self.assertEqual(escolher_documento([vencido, valido], 'Internacional', viagem).id, 2)

    def test_documento_sem_validade_serve(self):
        """RG antigo não tem validade — recusá-lo deixaria gente sem documento."""
        self.assertEqual(escolher_documento([self.Doc(1, 'rg')], 'Nacional', date(2027, 6, 1)).id, 1)

    def test_sem_documento_nenhum_nao_inventa(self):
        self.assertIsNone(escolher_documento([], 'Internacional'))


class EscolhaNaListaTest(APITestCase):
    def setUp(self):
        u = User.objects.create_user('op', 'op@x.com', 'pw12345678')
        u.is_superuser = u.is_staff = True
        u.save()
        UserPermissions.objects.get_or_create(user=u)
        self.hoje = timezone.localdate()
        self.internacional = PassengerList.objects.create(
            name='Europa', category='Internacional', list_type='aereo',
            start_date=self.hoje + timedelta(days=60), end_date=self.hoje + timedelta(days=70))
        self.nacional = PassengerList.objects.create(
            name='Gramado', category='Nacional', list_type='terrestre',
            start_date=self.hoje + timedelta(days=30), end_date=self.hoje + timedelta(days=33))
        self.pax = Passenger.objects.create(first_name='ANA', last_name='SOUZA')

    def _doc(self, tipo, **extra):
        return PassengerDocument.objects.create(passenger=self.pax, doc_type=tipo,
                                                original_name=f'{tipo}.jpg', mime_type='image/jpeg', **extra)

    def test_entrando_na_viagem_internacional_o_passaporte_ja_vem_escolhido(self):
        p = self._doc('passport', doc_number='AB123', issued_by='Brasil')
        self._doc('rg', doc_number='111')
        e = ListEnrollment.objects.create(passenger_list=self.internacional, passenger=self.pax)
        self.assertEqual(e.selected_passport_id, p.id)

    def test_entrando_na_viagem_nacional_vale_a_identidade(self):
        rg = self._doc('rg', doc_number='111')
        e = ListEnrollment.objects.create(passenger_list=self.nacional, passenger=self.pax)
        self.assertEqual(e.selected_passport_id, rg.id)

    def test_sem_documento_que_sirva_a_viagem_fica_sem_escolha(self):
        self._doc('rg', doc_number='111')       # RG não serve para internacional
        e = ListEnrollment.objects.create(passenger_list=self.internacional, passenger=self.pax)
        self.assertIsNone(e.selected_passport_id)

    # ── O reflexo: cadastrar depois ─────────────────────────────────────────
    def test_cadastrar_o_passaporte_depois_preenche_a_viagem(self):
        """O caminho comum: a pessoa entra sem passaporte, fica com o X, e
        alguém vai à ficha e cadastra o que faltava."""
        e = ListEnrollment.objects.create(passenger_list=self.internacional, passenger=self.pax)
        self.assertIsNone(e.selected_passport_id)
        p = self._doc('passport', doc_number='AB123', issued_by='Brasil')
        e.refresh_from_db()
        self.assertEqual(e.selected_passport_id, p.id)

    def test_cadastrar_um_SEGUNDO_passaporte_nao_troca_o_escolhido(self):
        primeiro = self._doc('passport', doc_number='AB123', issued_by='Brasil')
        e = ListEnrollment.objects.create(passenger_list=self.internacional, passenger=self.pax)
        self.assertEqual(e.selected_passport_id, primeiro.id)
        self._doc('passport', doc_number='XY999', issued_by='Itália')
        e.refresh_from_db()
        self.assertEqual(e.selected_passport_id, primeiro.id, 'a escolha não pode mudar sozinha')

    def test_o_que_o_cliente_mandou_so_entra_depois_de_conferido(self):
        e = ListEnrollment.objects.create(passenger_list=self.internacional, passenger=self.pax)
        doc = self._doc('passport', doc_number='AB123', issued_by='Brasil',
                        origin='cliente', review_status='pending')
        e.refresh_from_db()
        self.assertIsNone(e.selected_passport_id, 'aguardando conferência não vale')
        doc.review_status = 'approved'
        doc.save()
        e.refresh_from_db()
        self.assertEqual(e.selected_passport_id, doc.id)

    def test_viagem_que_ja_passou_nao_e_mexida(self):
        antiga = PassengerList.objects.create(
            name='Ano passado', category='Internacional', list_type='aereo',
            start_date=self.hoje - timedelta(days=400), end_date=self.hoje - timedelta(days=390))
        e = ListEnrollment.objects.create(passenger_list=antiga, passenger=self.pax)
        self._doc('passport', doc_number='AB123', issued_by='Brasil')
        e.refresh_from_db()
        self.assertIsNone(e.selected_passport_id, 'história não se reescreve')

    def test_escolha_feita_na_mao_e_respeitada(self):
        outro = self._doc('passport', doc_number='MANUAL', issued_by='Itália')
        e = ListEnrollment.objects.create(passenger_list=self.internacional, passenger=self.pax)
        e.selected_passport = outro
        e.save(update_fields=['selected_passport'])
        self._doc('passport', doc_number='NOVO', issued_by='Brasil')
        e.refresh_from_db()
        self.assertEqual(e.selected_passport_id, outro.id)

    def test_a_lista_manda_a_previa_do_documento(self):
        """A coluna mostra a miniatura ao passar o mouse — sem isso, ela pediria
        os documentos de cada passageiro, linha por linha."""
        from trips.serializers import ListEnrollmentSerializer
        self._doc('passport', doc_number='AB123', issued_by='Brasil')
        e = ListEnrollment.objects.create(passenger_list=self.internacional, passenger=self.pax)
        dados = ListEnrollmentSerializer(e).data['selected_passport_data']
        self.assertIn('preview_url', dados)
        self.assertTrue(dados['preview_url'].endswith('/preview/'))
        self.assertEqual(dados['mime_type'], 'image/jpeg')
