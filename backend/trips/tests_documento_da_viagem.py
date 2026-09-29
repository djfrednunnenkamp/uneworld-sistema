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

    def test_entre_o_vencido_e_o_valido_ganha_o_valido(self):
        viagem = date(2027, 6, 1)
        vencido = self.Doc(1, 'passport', expiry_date=date(2027, 1, 1))
        valido = self.Doc(2, 'passport', expiry_date=date(2030, 1, 1))
        self.assertEqual(escolher_documento([vencido, valido], 'Internacional', viagem).id, 2)
        # e a ordem em que chegam não muda nada
        self.assertEqual(escolher_documento([valido, vencido], 'Internacional', viagem).id, 2)

    def test_a_validade_ganha_ate_do_brasileiro(self):
        """O brasileiro é a preferência entre passaportes que SERVEM. Um
        brasileiro vencido não embarca ninguém, e o italiano válido embarca."""
        viagem = date(2027, 6, 1)
        br = self.Doc(1, 'passport', issued_by='Brasil', expiry_date=date(2027, 1, 1))
        it = self.Doc(2, 'passport', issued_by='Itália', expiry_date=date(2030, 1, 1))
        self.assertEqual(escolher_documento([br, it], 'Internacional', viagem).id, 2)

    def test_o_unico_passaporte_vencido_e_escolhido_assim_mesmo(self):
        """A regra já foi "vencido não serve, e a viagem fica sem escolha". O
        problema era o que a tela dizia depois: o mesmo X vermelho de quem não
        tem documento nenhum — e quem olhava a lista ia pedir um passaporte que
        já existia e só precisava ser renovado. Escolhido, a tela mostra QUAL é
        e que está vencido."""
        viagem = date(2027, 6, 1)
        vencido = self.Doc(1, 'passport', expiry_date=date(2027, 1, 1))
        self.assertEqual(escolher_documento([vencido], 'Internacional', viagem).id, 1)

    def test_vencido_continua_valendo_só_para_o_tipo_certo(self):
        """Escolher o vencido é o último recurso DENTRO do que serve — não uma
        porta para o RG entrar numa viagem internacional."""
        viagem = date(2027, 6, 1)
        rg = self.Doc(1, 'rg', expiry_date=date(2027, 1, 1))
        self.assertIsNone(escolher_documento([rg], 'Internacional', viagem))

    def test_o_vencido_nao_atropela_a_conferencia(self):
        """O que o cliente mandou e ninguém olhou continua fora — mesmo que a
        alternativa seja ficar sem documento nenhum."""
        viagem = date(2027, 6, 1)
        pendente = self.Doc(1, 'passport', review_status='pending')
        self.assertIsNone(escolher_documento([pendente], 'Internacional', viagem))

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
        # O endereço leva o SELO de frescor (`?r=`): ele muda quando o arquivo,
        # o corte ou o giro mudam, e é o que faz o navegador largar a cópia
        # velha — a prévia é servida com cache de uma hora. Ver core/recorte.py.
        self.assertIn('/preview/', dados['preview_url'])
        self.assertRegex(dados['preview_url'], r'/preview/\?r=[0-9a-f]{12}$')
        self.assertEqual(dados['mime_type'], 'image/jpeg')


class SugestaoDaListaTest(APITestCase):
    """A SUGESTÃO que a lista mostra é a MESMA regra — e não era.

    Quando a inscrição ainda não tem documento escolhido, a listagem oferece um
    ("Confirmar este documento"). Essa sugestão era uma segunda regra, mais
    velha que a de verdade: *se a pessoa só tem um documento, passaporte ou RG,
    sugere esse*. Ela não sabia a CATEGORIA da viagem.

    O resultado apareceu na tela do Fred: numa lista **internacional**, um RG
    sugerido, com o selo pintado de verde — sobre a pessoa que seria barrada no
    balcão do check-in. E o contrário também: quem só tinha CNH não recebia
    sugestão nenhuma numa viagem nacional, onde a CNH vale.

    Estes testes passam pela porta de verdade (a API da listagem), porque é ali
    que a segunda regra vivia — a função pura já estava certa e continuou certa
    o tempo todo.
    """

    def setUp(self):
        u = User.objects.create_user('op2', 'op2@x.com', 'pw12345678')
        u.is_superuser = u.is_staff = True
        u.save()
        UserPermissions.objects.get_or_create(user=u)
        self.client.force_authenticate(user=u)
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

    def _sugerido(self, lista):
        """O que a listagem mostra na coluna do documento."""
        r = self.client.get(f'/api/trips/lists/{lista.id}/passageiros/')
        self.assertEqual(r.status_code, 200)
        linhas = r.data['results'] if isinstance(r.data, dict) and 'results' in r.data else r.data
        linha = next(x for x in linhas if x['passenger'] == self.pax.id)
        return linha['selected_passport_data']

    def _inscrever(self, lista):
        """Entra na lista SEM escolha gravada — é quando a sugestão aparece."""
        e = ListEnrollment.objects.create(passenger_list=lista, passenger=self.pax)
        if e.selected_passport_id:
            ListEnrollment.objects.filter(pk=e.pk).update(selected_passport=None)
        return e

    def test_internacional_nao_sugere_rg(self):
        """O caso que o Fred viu na tela."""
        self._doc('rg', doc_number='123456')
        self._inscrever(self.internacional)
        self.assertIsNone(self._sugerido(self.internacional),
                          'viagem internacional não pode sugerir RG — ninguém embarca com ele')

    def test_internacional_sugere_o_passaporte(self):
        p = self._doc('passport', doc_number='AB123', issued_by='Brasil')
        self._doc('rg', doc_number='123456')
        self._inscrever(self.internacional)
        sug = self._sugerido(self.internacional)
        self.assertEqual(sug['id'], p.id)
        self.assertTrue(sug['auto'], 'a sugestão não está gravada: a tela pede para confirmar')

    def test_nacional_sugere_a_cnh_de_quem_so_tem_cnh(self):
        """O outro lado do mesmo defeito: a regra aceita CNH numa viagem
        nacional, mas a sugestão só enxergava passaporte e RG."""
        cnh = self._doc('cnh', doc_number='999')
        self._inscrever(self.nacional)
        self.assertEqual(self._sugerido(self.nacional)['id'], cnh.id)

    def test_nao_sugere_o_que_ainda_nao_foi_conferido(self):
        """Documento que o cliente mandou pelo link nasce esperando conferência,
        e o sistema inteiro o trata como ainda não válido."""
        self._doc('passport', doc_number='AB123', issued_by='Brasil', review_status='pending')
        self._inscrever(self.internacional)
        self.assertIsNone(self._sugerido(self.internacional))

    def test_sugere_o_vencido_quando_é_o_que_existe(self):
        """Sugerir é a mesma conta de escolher, e ela mudou: o vencido entra
        quando não há outro. O X vermelho de "não tem documento" mandava pedir
        um passaporte que já existia — a tela precisa dizer QUAL é e que está
        vencido (âmbar com ampulheta), que é o que faz alguém renovar."""
        p = self._doc('passport', doc_number='AB123', issued_by='Brasil',
                      expiry_date=self.hoje + timedelta(days=10))   # a viagem sai em 60
        self._inscrever(self.internacional)
        self.assertEqual(self._sugerido(self.internacional)['id'], p.id)

    def test_entre_o_vencido_e_o_valido_sugere_o_valido(self):
        self._doc('passport', doc_number='VELHO', issued_by='Brasil',
                  expiry_date=self.hoje + timedelta(days=10))
        bom = self._doc('passport', doc_number='NOVO', issued_by='Brasil',
                        expiry_date=self.hoje + timedelta(days=900))
        self._inscrever(self.internacional)
        self.assertEqual(self._sugerido(self.internacional)['id'], bom.id)

    def test_com_dois_passaportes_sugere_o_brasileiro(self):
        self._doc('passport', doc_number='IT9', issued_by='Itália')
        br = self._doc('passport', doc_number='BR9', issued_by='Brasil')
        self._inscrever(self.internacional)
        self.assertEqual(self._sugerido(self.internacional)['id'], br.id)

    def test_o_que_foi_escolhido_na_mao_continua_valendo(self):
        """Trocar o documento é direito de quem confere: a sugestão não volta
        por cima, e o escolhido não vem marcado como automático."""
        rg = self._doc('rg', doc_number='123456')
        self._doc('passport', doc_number='AB123', issued_by='Brasil')
        e = self._inscrever(self.internacional)
        ListEnrollment.objects.filter(pk=e.pk).update(selected_passport=rg)
        sug = self._sugerido(self.internacional)
        self.assertEqual(sug['id'], rg.id, 'o RG escolhido na mão tem de continuar lá')
        self.assertFalse(sug['auto'], 'escolhido na mão não é sugestão')

    def test_a_listagem_nao_vai_ao_banco_por_passageiro(self):
        """A sugestão passou a olhar TODOS os documentos, e não só dois tipos:
        sem o pré-carregamento, uma lista de quarenta viraria quarenta idas ao
        banco — foi por isso que o atalho existia."""
        for i in range(6):
            outro = Passenger.objects.create(first_name=f'P{i}', last_name='X')
            PassengerDocument.objects.create(passenger=outro, doc_type='rg', doc_number=f'{i}',
                                             original_name='r.jpg', mime_type='image/jpeg')
            e = ListEnrollment.objects.create(passenger_list=self.nacional, passenger=outro)
            ListEnrollment.objects.filter(pk=e.pk).update(selected_passport=None)
        from django.test.utils import CaptureQueriesContext
        from django.db import connection
        self.client.get(f'/api/trips/lists/{self.nacional.id}/passageiros/')   # aquece
        with CaptureQueriesContext(connection) as ctx:
            self.client.get(f'/api/trips/lists/{self.nacional.id}/passageiros/')
        docs = [q for q in ctx.captured_queries if 'passengers_passengerdocument' in q['sql']]
        self.assertLessEqual(len(docs), 4,
                             f'uma consulta de documento por passageiro: {len(docs)} consultas')
