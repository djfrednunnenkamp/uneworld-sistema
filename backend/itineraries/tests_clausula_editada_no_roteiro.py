"""CLÁUSULA DO CADASTRO COM O TEXTO TROCADO SÓ NESTE ROTEIRO.

A aba Regras marca cláusulas do cadastro e agora também as EDITA. Escolhendo
"só neste roteiro", o texto trocado fica em `custom_clauses` com a marca
`override_of` — o id continua marcado em `clauses`, o cadastro não é tocado.

O que este teste protege é a leitura: `clauses_data` é a lista única que o PDF e
a revisão consomem, e nela a regra tem de sair UMA vez, com o texto daqui. Sem
a resolução (`core/clausulas.py`), ela sairia duas — o texto do cadastro pelo id
marcado e o texto daqui como personalizada.
"""
from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APIClient

from config_api.models import ContractClause
from contracts.models import Contract
from itineraries.models import Itinerary
from users_api.models import UserPermissions


class ClausulaEditadaNoRoteiroTest(TestCase):
    def setUp(self):
        u = User.objects.create_user('op', 'op@x.com', 'pw12345678')
        u.is_superuser = True; u.is_staff = True; u.save()
        UserPermissions.objects.get_or_create(user=u)
        self.client = APIClient()
        self.client.force_authenticate(u)
        self.cl = ContractClause.objects.create(name='Foro', content='<p>Comarca de Blumenau.</p>')
        self.it = Itinerary.objects.create(name='Roteiro', base_currency='BRL')
        self.it.clauses.add(self.cl)

    def _clauses_data(self):
        r = self.client.get(f'/api/itineraries/{self.it.id}/')
        self.assertEqual(r.status_code, 200, r.data)
        return r.data['clauses_data']

    def test_sem_edicao_local_vale_o_texto_do_cadastro(self):
        self.assertEqual(self._clauses_data(),
                         [{'id': self.cl.id, 'name': 'Foro', 'content': '<p>Comarca de Blumenau.</p>'}])

    def test_a_regra_sai_uma_vez_so_com_o_texto_daqui(self):
        r = self.client.patch(f'/api/itineraries/{self.it.id}/', {'custom_clauses': [
            {'uid': 'c_bb22', 'name': 'Foro (deste roteiro)',
             'content': '<p>Comarca de Curitiba.</p>', 'override_of': self.cl.id},
        ]}, format='json')
        self.assertEqual(r.status_code, 200, r.data)
        data = self._clauses_data()
        self.assertEqual(len(data), 1)
        self.assertEqual(data[0]['id'], self.cl.id)
        self.assertEqual(data[0]['name'], 'Foro (deste roteiro)')
        self.assertEqual(data[0]['content'], '<p>Comarca de Curitiba.</p>')
        self.assertTrue(data[0]['edited_here'])
        # O cadastro NÃO foi tocado — os outros roteiros seguem com o texto dele.
        self.cl.refresh_from_db()
        self.assertEqual(self.cl.content, '<p>Comarca de Blumenau.</p>')

    def test_a_marca_override_of_sobrevive_ao_patch(self):
        self.client.patch(f'/api/itineraries/{self.it.id}/', {'custom_clauses': [
            {'uid': 'c_bb22', 'name': 'Foro', 'content': '<p>Curitiba.</p>', 'override_of': self.cl.id},
        ]}, format='json')
        self.it.refresh_from_db()
        self.assertEqual(self.it.custom_clauses[0]['override_of'], self.cl.id)

    def test_o_html_da_edicao_local_passa_pelo_sanitizador(self):
        self.client.patch(f'/api/itineraries/{self.it.id}/', {'custom_clauses': [
            {'uid': 'c_bb22', 'name': 'Foro',
             'content': '<p>Curitiba.<script>alert(1)</script></p>', 'override_of': self.cl.id},
        ]}, format='json')
        self.it.refresh_from_db()
        self.assertNotIn('<script>', self.it.custom_clauses[0]['content'])

    def test_edicao_de_clausula_desmarcada_nao_vale_nada(self):
        # Desmarcar a cláusula tira a regra do contrato — e o texto guardado aqui
        # não pode ressuscitá-la como personalizada.
        self.it.clauses.clear()
        self.client.patch(f'/api/itineraries/{self.it.id}/', {'custom_clauses': [
            {'uid': 'c_bb22', 'name': 'Foro', 'content': '<p>Curitiba.</p>', 'override_of': self.cl.id},
        ]}, format='json')
        self.assertEqual(self._clauses_data(), [])

    def test_as_escritas_a_mao_continuam_saindo_como_personalizadas(self):
        self.client.patch(f'/api/itineraries/{self.it.id}/', {'custom_clauses': [
            {'uid': 'c_aa11', 'name': 'Balão', 'content': '<p>Terceiros.</p>'},
            {'uid': 'c_bb22', 'name': 'Foro daqui', 'content': '<p>Curitiba.</p>', 'override_of': self.cl.id},
        ]}, format='json')
        data = self._clauses_data()
        self.assertEqual([c['name'] for c in data], ['Foro daqui', 'Balão'])
        self.assertIsNone(data[1]['id'])
        self.assertTrue(data[1]['custom'])

    def test_o_contrato_le_a_mesma_resolucao(self):
        # O contrato recebe as cláusulas do roteiro já resolvidas pelo front; se
        # ainda assim chegar a marca, ele não pode repetir a regra.
        c = Contract.objects.create(package_name='X', custom_clauses=[
            {'uid': 'c_bb22', 'name': 'Foro do contrato', 'content': '<p>Curitiba.</p>', 'override_of': self.cl.id},
        ])
        c.clauses.add(self.cl)
        r = self.client.get(f'/api/contracts/{c.id}/')
        self.assertEqual(r.status_code, 200, r.data)
        nomes = [x['name'] for x in r.data['clauses_data']]
        self.assertEqual(nomes, ['Foro do contrato'])
