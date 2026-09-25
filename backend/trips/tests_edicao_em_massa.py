"""EDIÇÃO EM MASSA DAS LISTAS — a mesma mudança em cinquenta de uma vez.

Pedido do Fred (25/09/2026): *"fazer todas essas saídas de Porto Alegre, e
outras coisas que eu faria em massa pra várias"*. A casa abre as listas do ano
inteiro de um roteiro e todas saem da mesma cidade, com a mesma categoria e os
mesmos documentos — era cinquenta vezes a mesma edição.

O que estes testes seguram são as duas regras que separam a ferramenta do
estrago: só mexe no que foi mandado, e o que não se aplica àquela lista é
pulado em vez de forçado.
"""
from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APIClient

from config_api.models import Airport, ConfigCity, ConfigState, ConfigCountry
from trips.models import PassengerList
from users_api.models import UserPermissions

URL = '/api/trips/lists/em-massa/'


class EdicaoEmMassaTest(TestCase):
    def setUp(self):
        self.u = User.objects.create_user('op', 'op@x.com', 'pw12345678')
        p, _ = UserPermissions.objects.get_or_create(user=self.u)
        p.lists_view = True
        p.lists_edit = True
        p.save()
        self.client = APIClient()
        self.client.force_authenticate(self.u)

        br = ConfigCountry.objects.create(name='Brasil')
        rs = ConfigState.objects.create(name='Rio Grande do Sul', country=br)
        self.poa = ConfigCity.objects.create(name='Porto Alegre', state=rs)
        self.poa_aero = Airport.objects.create(name='Salgado Filho', iata_code='POA')
        self.gru = Airport.objects.create(name='Guarulhos', iata_code='GRU')

        self.aerea = PassengerList.objects.create(name='Aérea 1', list_type='aereo', category='Internacional')
        self.terrestre = PassengerList.objects.create(name='Terrestre 1', list_type='terrestre', category='Internacional')

    def test_aplica_a_mesma_categoria_em_varias(self):
        r = self.client.post(URL, {'ids': [self.aerea.id, self.terrestre.id],
                                   'campos': {'category': 'Nacional'}}, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()['alteradas'], 2)
        for pl in (self.aerea, self.terrestre):
            pl.refresh_from_db()
            self.assertEqual(pl.category, 'Nacional')

    def test_campo_ausente_NAO_e_esvaziar(self):
        """A regra que evita o estrago: mandar só a categoria não pode apagar a
        saída de quarenta listas."""
        self.terrestre.departure_city = self.poa
        self.terrestre.save()
        self.client.post(URL, {'ids': [self.terrestre.id], 'campos': {'category': 'Nacional'}}, format='json')
        self.terrestre.refresh_from_db()
        self.assertEqual(self.terrestre.departure_city_id, self.poa.id)

    def test_a_saida_segue_o_tipo_da_lista(self):
        """Cidade é de lista terrestre; aeroporto, de aérea. Mandar os dois para
        as duas deixaria cada lista com metade de uma configuração."""
        r = self.client.post(URL, {
            'ids': [self.aerea.id, self.terrestre.id],
            'campos': {'departure_city': self.poa.id,
                       'default_airports': [self.poa_aero.id],
                       'default_airport': self.poa_aero.id},
        }, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        self.aerea.refresh_from_db(); self.terrestre.refresh_from_db()
        self.assertEqual(self.terrestre.departure_city_id, self.poa.id)
        self.assertIsNone(self.terrestre.departure_city_id and None)   # a terrestre ganhou cidade
        self.assertEqual(list(self.aerea.default_airports.values_list('id', flat=True)), [self.poa_aero.id])
        self.assertEqual(self.aerea.default_airport_id, self.poa_aero.id)
        # E a aérea NÃO ganhou cidade de saída, nem a terrestre ganhou aeroporto.
        self.assertIsNone(self.aerea.departure_city_id)
        self.assertEqual(self.terrestre.default_airports.count(), 0)

    def test_a_cidade_traz_estado_e_pais_juntos(self):
        self.client.post(URL, {'ids': [self.terrestre.id],
                               'campos': {'departure_city': self.poa.id}}, format='json')
        self.terrestre.refresh_from_db()
        self.assertEqual(self.terrestre.departure_state_id, self.poa.state_id)
        self.assertEqual(self.terrestre.departure_country_id, self.poa.state.country_id)

    def test_o_padrao_precisa_ser_um_dos_base(self):
        """Mesma regra do pop-up da lista: senão a lista carimba passageiro com
        um aeroporto que ela não usa."""
        self.client.post(URL, {'ids': [self.aerea.id],
                               'campos': {'default_airports': [self.poa_aero.id],
                                          'default_airport': self.gru.id}}, format='json')
        self.aerea.refresh_from_db()
        self.assertIsNone(self.aerea.default_airport_id)

    def test_campo_fora_da_lista_branca_e_recusado(self):
        """Nome, datas e roteiro identificam cada lista — não se mexe neles em
        massa nem por engano."""
        for campo in ({'name': 'Tudo igual'}, {'start_date': '2027-01-01'}, {'roteiros': [1]}):
            r = self.client.post(URL, {'ids': [self.aerea.id], 'campos': campo}, format='json')
            self.assertEqual(r.status_code, 400, r.content)

    def test_status_invalido_nao_passa(self):
        r = self.client.post(URL, {'ids': [self.aerea.id], 'campos': {'status': 'qualquer'}}, format='json')
        self.assertEqual(r.status_code, 400, r.content)

    def test_documento_requerido_invalido_nao_passa(self):
        r = self.client.post(URL, {'ids': [self.aerea.id],
                                   'campos': {'required_documents': ['carteirinha']}}, format='json')
        self.assertEqual(r.status_code, 400, r.content)

    def test_o_visto_so_ganha_pais_quando_a_lista_exige_visto(self):
        self.client.post(URL, {'ids': [self.aerea.id],
                               'campos': {'requires_visa': True, 'visa_country': 'China'}}, format='json')
        self.aerea.refresh_from_db()
        self.assertTrue(self.aerea.requires_visa)
        self.assertEqual(self.aerea.visa_country, 'China')

    def test_lista_sem_mudanca_e_contada_a_parte(self):
        r = self.client.post(URL, {'ids': [self.aerea.id],
                                   'campos': {'category': 'Internacional'}}, format='json')
        self.assertEqual(r.json(), {'alteradas': 0, 'sem_mudanca': 1, 'ids': []})

    def test_cada_lista_alterada_entra_na_auditoria(self):
        from audit.models import AuditLog
        self.client.post(URL, {'ids': [self.aerea.id, self.terrestre.id],
                               'campos': {'category': 'Nacional'}}, format='json')
        # A lista também é registrada ao nascer e ao salvar; o que se procura
        # aqui é a marca da edição em massa, que é o que permite desfazer na mão.
        logs = [l for l in AuditLog.objects.filter(model_name='PassengerList')
                if 'Edição em massa' in (l.changes or {})]
        self.assertEqual(len(logs), 2)
        self.assertEqual({str(l.object_id) for l in logs}, {str(self.aerea.id), str(self.terrestre.id)})

    def test_sem_permissao_de_editar_nao_passa(self):
        p = UserPermissions.objects.get(user=self.u)
        p.lists_edit = False
        p.save()
        self.u = User.objects.get(pk=self.u.pk)
        self.client.force_authenticate(self.u)
        r = self.client.post(URL, {'ids': [self.aerea.id], 'campos': {'category': 'Nacional'}}, format='json')
        self.assertEqual(r.status_code, 403)
