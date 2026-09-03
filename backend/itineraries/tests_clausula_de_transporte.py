"""CLÁUSULA QUE DEPENDE DO TRANSPORTE (com / sem o aéreo, com / sem o ônibus).

O mesmo roteiro é vendido das duas formas: quem compra o aéreo junto e quem
chega por conta própria assinam regras diferentes — bagagem e remarcação de um
lado, "apresentar-se no destino" do outro. Como as duas versões existem ao mesmo
tempo, elas não cabem na lista de cláusulas marcadas, que vale para todos.

Cada slot guarda uma IDENTIDADE, na mesma convenção do vínculo de cláusula do
opcional: número = cláusula do cadastro, 'c_xxxx' = cláusula escrita só para
este roteiro. O que estes testes travam é a leitura — o contrato e o PDF recebem
o texto pronto — e o descarte do que não existe mais.
"""
from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APIClient

from config_api.models import ContractClause
from itineraries.models import Itinerary
from users_api.models import UserPermissions


class ClausulaDeTransporteTest(TestCase):
    def setUp(self):
        u = User.objects.create_user('op', 'op@x.com', 'pw12345678')
        u.is_superuser = True; u.is_staff = True; u.save()
        UserPermissions.objects.get_or_create(user=u)
        self.client = APIClient()
        self.client.force_authenticate(u)
        self.cl = ContractClause.objects.create(name='Bagagem aérea', content='<p>23kg por pessoa.</p>')
        self.it = Itinerary.objects.create(name='Roteiro', base_currency='BRL', has_voo=True)

    def _get(self):
        r = self.client.get(f'/api/itineraries/{self.it.id}/')
        self.assertEqual(r.status_code, 200, r.data)
        return r.data

    def test_slot_aponta_para_clausula_do_cadastro(self):
        self.it.clauses.add(self.cl)
        r = self.client.patch(f'/api/itineraries/{self.it.id}/',
                              {'transport_clauses': {'aereo_com': self.cl.id}}, format='json')
        self.assertEqual(r.status_code, 200, r.data)
        d = self._get()['transport_clauses_data']
        self.assertEqual(d['aereo_com']['name'], 'Bagagem aérea')
        self.assertEqual(d['aereo_com']['content'], '<p>23kg por pessoa.</p>')

    def test_slot_aponta_para_clausula_escrita_so_para_este_roteiro(self):
        self.client.patch(f'/api/itineraries/{self.it.id}/', {
            'custom_clauses': [{'uid': 'c_ab12', 'name': 'Sem o aéreo',
                                'content': '<p>Apresentar-se no destino.</p>'}],
            'transport_clauses': {'aereo_sem': 'c_ab12'},
        }, format='json')
        d = self._get()['transport_clauses_data']
        self.assertEqual(d['aereo_sem']['name'], 'Sem o aéreo')
        self.assertEqual(d['aereo_sem']['uid'], 'c_ab12')
        self.assertIsNone(d['aereo_sem']['id'])

    def test_os_quatro_slots_convivem(self):
        self.it.clauses.add(self.cl)
        self.client.patch(f'/api/itineraries/{self.it.id}/', {
            'custom_clauses': [{'uid': 'c_x', 'name': 'X', 'content': '<p>x</p>'}],
            'transport_clauses': {'aereo_com': self.cl.id, 'aereo_sem': 'c_x',
                                  'rodoviario_com': self.cl.id, 'rodoviario_sem': 'c_x'},
        }, format='json')
        d = self._get()['transport_clauses_data']
        self.assertEqual(sorted(d.keys()), ['aereo_com', 'aereo_sem', 'rodoviario_com', 'rodoviario_sem'])

    def test_slot_desconhecido_e_ignorado(self):
        r = self.client.patch(f'/api/itineraries/{self.it.id}/',
                              {'transport_clauses': {'navio_com': 3, 'aereo_com': ''}}, format='json')
        self.assertEqual(r.status_code, 200, r.data)
        self.it.refresh_from_db()
        self.assertEqual(self.it.transport_clauses, {})

    def test_clausula_apagada_some_da_leitura(self):
        # Vínculo para o nada não vira linha sem nome no contrato.
        self.it.clauses.add(self.cl)
        self.client.patch(f'/api/itineraries/{self.it.id}/',
                          {'transport_clauses': {'aereo_com': self.cl.id}}, format='json')
        self.cl.delete()
        self.assertEqual(self._get()['transport_clauses_data'], {})

    def test_a_escolha_nao_entra_na_lista_de_marcadas(self):
        # A cláusula de transporte vale para PARTE dos contratos; a lista de
        # marcadas vale para todos. Misturá-las cobraria a regra errada.
        self.client.patch(f'/api/itineraries/{self.it.id}/', {
            'custom_clauses': [{'uid': 'c_x', 'name': 'Só sem aéreo', 'content': '<p>x</p>'}],
            'transport_clauses': {'aereo_sem': 'c_x'},
        }, format='json')
        nomes = [c['name'] for c in self._get()['clauses_data']]
        self.assertEqual(nomes, [])   # ela entra pelo slot, e só quando o caso for esse
