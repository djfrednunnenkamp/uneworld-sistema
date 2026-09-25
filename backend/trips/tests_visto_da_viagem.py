"""O VISTO DA VIAGEM — a lista diz se exige, e de que país.

Pedido do Fred (25/09/2026): *"nas configurações da lista de passageiros, se
esse roteiro precisa de visto ou não. Se precisar, cria uma coluna com visto,
que vai ser a mesma coisa que os documentos. E também na edição da pessoa,
porque se ela é estrangeira e só ela precisa de visto, tu entra e adiciona o
visto pra ela."*

O visto é um documento do cadastro (`doc_type='visa'`) escolhido para ESTA
viagem — o mesmo desenho do passaporte. O que muda é quem cobra: a lista
inteira, ou uma pessoa só.

O QUE A LISTA GUARDA É O PAÍS (Fred, 25/09/2026: *"um visto sempre tá atrelado
a um país… o visto já nasce lá quando eu vou lançar um documento pro
passageiro"*). O documento da pessoa já traz o país emissor em `issued_by`, e é
com ele que a coluna compara — catálogo de vistos não existe mais.
"""
from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APIClient

from passengers.models import Passenger, PassengerDocument
from trips.models import ListEnrollment, PassengerList
from users_api.models import UserPermissions


class VistoDaViagemTest(TestCase):
    def setUp(self):
        self.u = User.objects.create_user('op', 'op@x.com', 'pw12345678')
        self.u.is_superuser = self.u.is_staff = True
        self.u.save()
        UserPermissions.objects.get_or_create(user=self.u)
        self.client = APIClient()
        self.client.force_authenticate(self.u)
        self.pl = PassengerList.objects.create(name='China · Março')
        self.ana = Passenger.objects.create(first_name='Ana', last_name='Lima')
        self.e = ListEnrollment.objects.create(passenger_list=self.pl, passenger=self.ana)

    def test_a_lista_diz_se_exige_visto_e_de_que_pais(self):
        r = self.client.patch(f'/api/trips/lists/{self.pl.id}/',
                              {'requires_visa': True, 'visa_country': 'China'}, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        self.pl.refresh_from_db()
        self.assertTrue(self.pl.requires_visa)
        # O MESMO TEXTO que o documento guarda no país emissor: é o que permite
        # a coluna dizer "esse visto é de outro país".
        self.assertEqual(self.pl.visa_country, 'China')
        self.assertEqual(r.json()['visa_country'], 'China')

    def test_exigir_visto_sem_dizer_o_pais_continua_valendo(self):
        """Nem toda casa sabe de antemão qual visto é — e a coluna já serve
        para cobrar o documento."""
        r = self.client.patch(f'/api/trips/lists/{self.pl.id}/',
                              {'requires_visa': True}, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        self.pl.refresh_from_db()
        self.assertTrue(self.pl.requires_visa)
        self.assertEqual(self.pl.visa_country, '')

    def test_so_ela_precisa(self):
        """Viagem em que o visto é de um passageiro só (o estrangeiro do grupo):
        ligar na pessoa cobra o visto DELA sem obrigar a lista inteira."""
        r = self.client.patch(f'/api/trips/lists/{self.pl.id}/passageiros/{self.e.id}/',
                              {'requires_visa': True}, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        self.e.refresh_from_db()
        self.assertTrue(self.e.requires_visa)
        self.assertFalse(self.pl.requires_visa, 'a lista continua sem exigir de todo mundo')

    def test_o_visto_escolhido_e_um_documento_do_cadastro(self):
        doc = PassengerDocument.objects.create(passenger=self.ana, doc_type='visa', label='Visto China')
        r = self.client.patch(f'/api/trips/lists/{self.pl.id}/passageiros/{self.e.id}/',
                              {'selected_visa': doc.id}, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        self.e.refresh_from_db()
        self.assertEqual(self.e.selected_visa_id, doc.id)

    def test_o_visto_tem_de_ser_da_propria_pessoa(self):
        """Um id de outro passageiro faria a coluna dizer "em ordem" sobre um
        documento que não é dela — e ninguém confere de novo o que já está
        verde."""
        outro = Passenger.objects.create(first_name='Bruno', last_name='Sá')
        doc_alheio = PassengerDocument.objects.create(passenger=outro, doc_type='visa', label='Visto China')
        r = self.client.patch(f'/api/trips/lists/{self.pl.id}/passageiros/{self.e.id}/',
                              {'selected_visa': doc_alheio.id}, format='json')
        self.assertEqual(r.status_code, 400, r.content)
        self.e.refresh_from_db()
        self.assertIsNone(self.e.selected_visa_id)

        # E um documento DELA que não é visto também não entra: a coluna do
        # visto mostraria a CNH da pessoa como se fosse o visto da viagem.
        cnh = PassengerDocument.objects.create(passenger=self.ana, doc_type='cnh', label='CNH')
        r2 = self.client.patch(f'/api/trips/lists/{self.pl.id}/passageiros/{self.e.id}/',
                               {'selected_visa': cnh.id}, format='json')
        self.assertEqual(r2.status_code, 400, r2.content)

    def test_o_visto_do_pais_certo_se_escolhe_sozinho(self):
        """Fred: *"quando eu defino que o visto é uruguaio, ele entra na lista e
        automaticamente já seleciona esse documento da pessoa"*."""
        PassengerDocument.objects.create(passenger=self.ana, doc_type='visa',
                                         label='Visto Uruguai', issued_by='Uruguai')
        PassengerDocument.objects.create(passenger=self.ana, doc_type='visa',
                                         label='Visto EUA', issued_by='Estados Unidos')
        # A exigência costuma ser marcada DEPOIS, com a lista já cheia.
        self.client.patch(f'/api/trips/lists/{self.pl.id}/',
                          {'requires_visa': True, 'visa_country': 'Uruguai'}, format='json')
        self.e.refresh_from_db()
        self.assertEqual(self.e.selected_visa.issued_by, 'Uruguai')

    def test_quem_entra_depois_tambem_ganha_o_visto(self):
        self.pl.requires_visa = True
        self.pl.visa_country = 'Uruguai'
        self.pl.save()
        bruno = Passenger.objects.create(first_name='Bruno', last_name='Sá')
        PassengerDocument.objects.create(passenger=bruno, doc_type='visa',
                                         label='Visto Uruguai', issued_by='uruguai')
        e2 = ListEnrollment.objects.create(passenger_list=self.pl, passenger=bruno)
        self.assertIsNotNone(e2.selected_visa_id, 'o visto entra junto com a pessoa')

    def test_o_visto_cadastrado_depois_entra_sozinho(self):
        """O mesmo caminho do passaporte: documento novo preenche a vaga."""
        self.pl.requires_visa = True
        self.pl.visa_country = 'Uruguai'
        self.pl.save()
        PassengerDocument.objects.create(passenger=self.ana, doc_type='visa',
                                         label='Visto Uruguai', issued_by='Uruguai')
        self.e.refresh_from_db()
        self.assertIsNotNone(self.e.selected_visa_id)

    def test_visto_de_outro_pais_NAO_e_escolhido(self):
        self.pl.requires_visa = True
        self.pl.visa_country = 'Uruguai'
        self.pl.save()
        PassengerDocument.objects.create(passenger=self.ana, doc_type='visa',
                                         label='Visto EUA', issued_by='Estados Unidos')
        self.e.refresh_from_db()
        self.assertIsNone(self.e.selected_visa_id, 'visto de outro país não serve para esta viagem')

    def test_sem_pais_exigido_NAO_se_escolhe_sozinho(self):
        """Entre três vistos de países diferentes, qualquer palpite é um
        palpite — e o errado embarcaria alguém com o visto de outra viagem."""
        self.pl.requires_visa = True
        self.pl.save()
        PassengerDocument.objects.create(passenger=self.ana, doc_type='visa',
                                         label='Visto EUA', issued_by='Estados Unidos')
        self.e.refresh_from_db()
        self.assertIsNone(self.e.selected_visa_id)

    def test_escolher_nao_e_trocar(self):
        doc_eua = PassengerDocument.objects.create(passenger=self.ana, doc_type='visa',
                                                   label='Visto EUA', issued_by='Estados Unidos')
        self.e.selected_visa = doc_eua
        self.e.save()
        self.pl.requires_visa = True
        self.pl.visa_country = 'Uruguai'
        self.pl.save()
        PassengerDocument.objects.create(passenger=self.ana, doc_type='visa',
                                         label='Visto Uruguai', issued_by='Uruguai')
        self.e.refresh_from_db()
        self.assertEqual(self.e.selected_visa_id, doc_eua.id,
                         'a escolha de alguém não é trocada sozinha — a coluna mostra que o país não bate')

    def test_o_visto_fica_fora_do_documento_da_viagem(self):
        """Ele tem seção própria: aparecendo nas duas, a mesma linha se repetia
        na tela do passageiro, uma delas marcada como "não serve"."""
        from trips.documentos import escolher_documento, documentos_de_identidade
        visto = PassengerDocument.objects.create(passenger=self.ana, doc_type='visa',
                                                 label='Visto Uruguai', issued_by='Uruguai')
        docs = list(self.ana.documents.all())
        self.assertNotIn(visto, documentos_de_identidade(docs))
        self.assertIsNone(escolher_documento(docs, 'Nacional'))

    def test_nao_existe_mais_catalogo_de_vistos(self):
        """O catálogo era um terceiro lugar para escrever o mesmo país."""
        r = self.client.get('/api/config/visas/')
        self.assertEqual(r.status_code, 404)

    def test_o_pais_do_visto_da_pessoa_vem_do_documento(self):
        """A coluna compara o país exigido com o país EMISSOR do documento —
        não há catálogo de vistos, e o país já foi escrito uma vez, na ficha."""
        self.pl.requires_visa = True
        self.pl.visa_country = 'China'
        self.pl.save()
        doc = PassengerDocument.objects.create(passenger=self.ana, doc_type='visa',
                                               label='Visto China', issued_by='China')
        self.client.patch(f'/api/trips/lists/{self.pl.id}/passageiros/{self.e.id}/',
                          {'selected_visa': doc.id}, format='json')
        linha = self.client.get(f'/api/trips/lists/{self.pl.id}/passageiros/').json()[0]
        self.assertEqual(linha['selected_visa_data']['issued_by'], 'China')
