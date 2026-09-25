"""O VISTO DA VIAGEM — a lista diz se exige, e qual.

Pedido do Fred (25/09/2026): *"nas configurações da lista de passageiros, se
esse roteiro precisa de visto ou não. Se precisar, cria uma coluna com visto,
que vai ser a mesma coisa que os documentos. E também na edição da pessoa,
porque se ela é estrangeira e só ela precisa de visto, tu entra e adiciona o
visto pra ela."*

O visto é um documento do cadastro (`doc_type='visa'`) escolhido para ESTA
viagem — o mesmo desenho do passaporte. O que muda é quem cobra: a lista
inteira, ou uma pessoa só.
"""
from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APIClient

from config_api.models import ConfigVisa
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
        self.visto = ConfigVisa.objects.create(name='Visto de turismo L', country='China',
                                               notes='Passaporte com 6 meses de validade.')
        self.pl = PassengerList.objects.create(name='China · Março')
        self.ana = Passenger.objects.create(first_name='Ana', last_name='Lima')
        self.e = ListEnrollment.objects.create(passenger_list=self.pl, passenger=self.ana)

    def test_a_lista_diz_se_exige_visto_e_qual(self):
        r = self.client.patch(f'/api/trips/lists/{self.pl.id}/',
                              {'requires_visa': True, 'visa': self.visto.id}, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        self.pl.refresh_from_db()
        self.assertTrue(self.pl.requires_visa)
        self.assertEqual(self.pl.visa_id, self.visto.id)
        # A tela recebe o visto ESCRITO — nome, país e o que a pessoa precisa.
        self.assertEqual(r.json()['visa_data']['name'], 'Visto de turismo L')
        self.assertEqual(r.json()['visa_data']['country'], 'China')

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

    def test_o_visto_NAO_se_escolhe_sozinho(self):
        """O documento da viagem se escolhe sozinho porque a regra é óbvia
        (internacional pede passaporte). O visto, não: a pessoa pode ter três de
        países diferentes, e adivinhar mandaria alguém embarcar com o errado."""
        PassengerDocument.objects.create(passenger=self.ana, doc_type='visa', label='Visto EUA')
        r = self.client.get(f'/api/trips/lists/{self.pl.id}/passageiros/')
        linha = r.json()[0]
        self.assertIsNone(linha['selected_visa_data'])

    def test_o_catalogo_de_vistos_e_uma_tela_de_configuracoes(self):
        r = self.client.get('/api/config/visas/')
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual([v['name'] for v in r.json()], ['Visto de turismo L'])
        novo = self.client.post('/api/config/visas/', {'name': 'Schengen', 'country': 'União Europeia'}, format='json')
        self.assertEqual(novo.status_code, 201, novo.content)

    def test_apagar_o_visto_do_catalogo_nao_derruba_a_lista(self):
        """A lista perde a exigência do NOME, não a viagem inteira."""
        self.pl.requires_visa = True
        self.pl.visa = self.visto
        self.pl.save()
        self.visto.delete()
        self.pl.refresh_from_db()
        self.assertIsNone(self.pl.visa_id)
        self.assertTrue(self.pl.requires_visa)
