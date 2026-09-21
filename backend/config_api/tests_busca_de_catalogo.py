"""A busca dos catálogos de aeroporto e companhia — sem acento e com várias palavras.

O defeito que estes testes travam: o seletor da aba Voo passou a buscar no
SERVIDOR, e a consulta era `Q(name__icontains=q)` cru. Com 833 dos 8.806
aeroportos acentuados, digitar "sao paulo" respondia "nenhum aeroporto
encontrado" para o aeroporto cadastrado — o pior jeito de errar, porque quem
procura conclui que o dado não existe.
"""
from django.contrib.auth.models import User
from rest_framework.test import APITestCase

from config_api.models import Airline, Airport


class BuscaDeAeroportoTest(APITestCase):
    URL = '/api/config/airports/'

    def setUp(self):
        Airport.objects.create(name='Guarulhos - Governador André Franco Montoro International Airport',
                               iata_code='GRU', city='São Paulo', country='Brasil')
        Airport.objects.create(name='Brasília International Airport',
                               iata_code='BSB', city='Brasília', country='Brasil')
        Airport.objects.create(name='Adolfo Suárez Madrid–Barajas Airport',
                               iata_code='MAD', city='Madrid', country='Espanha')
        self.client.force_authenticate(User.objects.create_superuser('adm', 'a@x.com', 'Senha!2345'))

    def _iatas(self, q):
        r = self.client.get(self.URL, {'q': q})
        self.assertEqual(r.status_code, 200, r.content[:200])
        dados = r.json()
        linhas = dados['results'] if isinstance(dados, dict) else dados
        return {l['iata_code'] for l in linhas}

    def test_sem_acento_acha_quem_tem_acento(self):
        self.assertEqual(self._iatas('sao paulo'), {'GRU'})
        self.assertEqual(self._iatas('brasilia'), {'BSB'})
        self.assertEqual(self._iatas('suarez'), {'MAD'})

    def test_com_acento_continua_achando(self):
        self.assertEqual(self._iatas('São Paulo'), {'GRU'})
        self.assertEqual(self._iatas('Brasília'), {'BSB'})

    def test_varias_palavras_em_campos_diferentes(self):
        """"guarulhos sao paulo" é nome + cidade: cada palavra em algum campo."""
        self.assertEqual(self._iatas('guarulhos sao paulo'), {'GRU'})

    def test_cada_palavra_estreita_a_busca(self):
        self.assertEqual(self._iatas('international'), {'GRU', 'BSB'})
        self.assertEqual(self._iatas('international brasilia'), {'BSB'})

    def test_iata_e_caixa(self):
        self.assertEqual(self._iatas('gru'), {'GRU'})
        self.assertEqual(self._iatas('GRU'), {'GRU'})

    def test_quem_nao_existe_nao_vem(self):
        self.assertEqual(self._iatas('xpto'), set())


class BuscaDeCompanhiaTest(APITestCase):
    URL = '/api/config/airlines/'

    def setUp(self):
        Airline.objects.create(name='LATAM Airlines', iata_code='LA')
        Airline.objects.create(name='Avianca El Salvador', iata_code='TA')
        Airline.objects.create(name='Tunisair Express', iata_code='UG')
        self.client.force_authenticate(User.objects.create_superuser('adm2', 'b@x.com', 'Senha!2345'))

    def _iatas(self, q):
        r = self.client.get(self.URL, {'q': q})
        self.assertEqual(r.status_code, 200, r.content[:200])
        dados = r.json()
        linhas = dados['results'] if isinstance(dados, dict) else dados
        return {l['iata_code'] for l in linhas}

    def test_busca_por_nome_e_iata(self):
        self.assertEqual(self._iatas('latam'), {'LA'})
        self.assertEqual(self._iatas('ta'), {'TA', 'LA'})   # 'ta' também está em "LATAM"

    def test_varias_palavras(self):
        self.assertEqual(self._iatas('avianca salvador'), {'TA'})
