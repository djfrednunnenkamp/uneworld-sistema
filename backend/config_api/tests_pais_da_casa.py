"""O PAÍS DA CASA APARECE PRIMEIRO NA BUSCA DE CIDADE.

"É mais provável que a pessoa seja brasileira aqui" (Fred, 24/09/2026). Quem
digita o local de nascimento num cadastro daqui quase sempre procura uma cidade
brasileira, e sem isso "Santos" trazia a de Cabo Verde antes da do litoral
paulista.

O LIMITE da ideia é o que estes testes guardam: é RANKING, não filtro — nenhuma
cidade deixa de ser encontrada —, e a tela que tem contexto próprio (os
destinos do roteiro, na aba Terrestre) continua mandando o `prefer` dela.
"""
from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase
from rest_framework.test import APIClient

from config_api.models import ConfigCity, ConfigCountry, ConfigState


class PaisDaCasaNaBuscaTest(TestCase):
    def setUp(self):
        cache.delete('pais_da_casa_id')
        self.u = User.objects.create_user('ana', 'ana@x.com', 'pw12345678')
        self.cli = APIClient()
        self.cli.force_authenticate(self.u)

        self.br = ConfigCountry.objects.create(name='Brasil', code='BR')
        self.pt = ConfigCountry.objects.create(name='Portugal', code='PT')
        sp = ConfigState.objects.create(name='São Paulo', country=self.br)
        norte = ConfigState.objects.create(name='Norte', country=self.pt)
        self.santos_br = ConfigCity.objects.create(name='Santos', state=sp)
        self.porto_pt = ConfigCity.objects.create(name='Porto', state=norte)
        self.porto_br = ConfigCity.objects.create(name='Porto Alegre', state=sp)

    def _busca(self, q, **extra):
        r = self.cli.get('/api/config/cities/', {'q': q, **extra})
        linhas = r.data['results'] if isinstance(r.data, dict) and 'results' in r.data else r.data
        return [(x['name'], x.get('country_name')) for x in linhas]

    def test_a_cidade_brasileira_vem_primeiro(self):
        nomes = self._busca('porto')
        self.assertTrue(nomes, 'a busca acha alguma coisa')
        self.assertEqual(nomes[0][1], 'Brasil', f'esperava uma brasileira na frente: {nomes[:3]}')

    def test_a_de_fora_continua_na_lista(self):
        """Ranking, não filtro: quem procura o Porto de Portugal ainda o acha."""
        nomes = self._busca('porto')
        self.assertIn(('Porto', 'Portugal'), nomes)

    def test_quem_manda_contexto_proprio_MANDA(self):
        """A aba Terrestre prioriza os destinos do roteiro — ali o país da casa
        não tem nada a ver com a pergunta."""
        nomes = self._busca('porto', prefer=str(self.pt.id))
        self.assertEqual(nomes[0], ('Porto', 'Portugal'), nomes[:3])

    def test_sem_o_pais_da_casa_no_catalogo_nada_quebra(self):
        ConfigCity.objects.all().delete()
        ConfigState.objects.all().delete()
        ConfigCountry.objects.all().delete()
        cache.delete('pais_da_casa_id')
        pt = ConfigCountry.objects.create(name='Portugal', code='PT')
        st = ConfigState.objects.create(name='Norte', country=pt)
        ConfigCity.objects.create(name='Porto', state=st)
        self.assertEqual(self._busca('porto'), [('Porto', 'Portugal')])
