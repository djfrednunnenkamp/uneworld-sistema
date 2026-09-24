"""A busca de lugar dos campos de documento — a mesma para quem está dentro do
sistema e para quem recebeu o link."""
from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from .buscaDeLugar import buscar_lugares, niveis_do_campo
from .models import ConfigCity, ConfigCountry, ConfigState


class BuscaDeLugarTest(TestCase):
    def setUp(self):
        br = ConfigCountry.objects.create(name='Brasil', code='BR')
        pt = ConfigCountry.objects.create(name='Portugal', code='PT')
        self.rs = ConfigState.objects.create(country=br, name='Rio Grande do Sul', code='RS')
        sp = ConfigState.objects.create(country=br, name='São Paulo', code='SP')
        porto_d = ConfigState.objects.create(country=pt, name='Porto District', code='13')
        self.poa = ConfigCity.objects.create(state=self.rs, name='Porto Alegre')
        ConfigCity.objects.create(state=sp, name='São Paulo')
        self.porto = ConfigCity.objects.create(state=porto_d, name='Porto')

    def nomes(self, r):
        return [x.get('cidade') or x.get('estado') or x['pais'] for x in r]

    def test_escrever_o_que_sabe_acha_em_qualquer_nivel(self):
        """Quem preenche não sabe em que nível está o que ele escreveu."""
        self.assertIn('Brasil', self.nomes(buscar_lugares('brasil')))
        self.assertIn('Rio Grande do Sul', self.nomes(buscar_lugares('rio grande')))
        self.assertIn('Porto Alegre', self.nomes(buscar_lugares('porto alegre')))

    def test_a_frase_inteira_estreita_a_busca(self):
        """'porto portugal' não pode devolver Porto Alegre."""
        achados = self.nomes(buscar_lugares('porto portugal'))
        self.assertIn('Porto', achados)
        self.assertNotIn('Porto Alegre', achados)

    def test_o_procurado_vem_na_frente(self):
        """Sem ranking, 'porto' devolvia a lista alfabética das cidades do
        distrito do Porto e o Porto aparecia na página três."""
        cidades = [x for x in buscar_lugares('porto') if x['nivel'] == 'cidade']
        self.assertEqual(cidades[0]['cidade'], 'Porto')

    def test_sigla_curta_nao_procura_no_meio_das_palavras(self):
        """'rs' tem de achar o Rio Grande do Sul, não toda palavra com 'rs'."""
        ConfigCountry.objects.create(name='Ilhas Marshall', code='MH')
        achados = self.nomes(buscar_lugares('rs'))
        self.assertIn('Rio Grande do Sul', achados)
        self.assertNotIn('Ilhas Marshall', achados)

    def test_palavrinha_no_meio_do_nome_nao_derruba_a_busca(self):
        """"rio grande do sul" não achava NADA: o "do" tem duas letras, e o termo
        curto só casava no começo do nome. Como palavra inteira, casa."""
        self.assertIn('Rio Grande do Sul', self.nomes(buscar_lugares('rio grande do sul')))
        self.assertIn('Rio Grande do Sul', self.nomes(buscar_lugares('rio grande sul')))
        ConfigCity.objects.create(state=self.rs, name='Foz do Iguaçu')
        self.assertIn('Foz do Iguaçu', self.nomes(buscar_lugares('foz do iguacu')))

    def test_o_campo_so_oferece_os_niveis_dele(self):
        niveis, pais = niveis_do_campo('country', 'country_only')
        self.assertEqual(niveis, ('pais',))
        self.assertTrue(all(x['nivel'] == 'pais' for x in buscar_lugares('brasil', niveis=niveis)))
        niveis, pais = niveis_do_campo('brazil_city')
        self.assertEqual((niveis, pais), (('cidade',), 'BR'))
        achados = buscar_lugares('porto', niveis=niveis, pais_fixo=pais)
        self.assertEqual(self.nomes(achados), ['Porto Alegre'], 'cidade brasileira não oferece o Porto de Portugal')

    def test_sem_texto_vem_sugestao_curta_e_nao_o_mundo(self):
        """Antes devolvia lista vazia; desde 24/09/2026 o campo ABRE com
        sugestões do país da casa (ver `tests_lugar_abre_no_brasil`). O que
        continua valendo é o limite: uma lista curta, e não o catálogo — são 3,4
        milhões de lugares do outro lado."""
        sugeridos = buscar_lugares('', limite=8)
        self.assertTrue(sugeridos, 'a lista aberta mostra alguma coisa')
        self.assertLessEqual(len(sugeridos), 8 * 3, 'no máximo o limite por nível')
        self.assertEqual(buscar_lugares('   ', limite=8), sugeridos, 'espaço é o mesmo que vazio')


class PortaDaBuscaTest(TestCase):
    """As duas portas: a de dentro (com sessão) e a do link (com o token)."""

    def setUp(self):
        self.client = APIClient()
        br = ConfigCountry.objects.create(name='Brasil', code='BR')
        rs = ConfigState.objects.create(country=br, name='Rio Grande do Sul', code='RS')
        ConfigCity.objects.create(state=rs, name='Porto Alegre')

    def test_a_porta_de_dentro_exige_sessao(self):
        r = self.client.get('/api/config/geo/busca/', {'q': 'porto'})
        self.assertIn(r.status_code, (401, 403), 'a geografia de dentro não é pública')

    def test_a_porta_de_dentro_devolve_a_busca(self):
        User = get_user_model()
        u = User.objects.create_user('z', 'z@x.com', 'x', is_staff=True, is_superuser=True)
        self.client.force_authenticate(u)
        r = self.client.get('/api/config/geo/busca/', {'q': 'porto alegre'})
        self.assertEqual(r.status_code, 200)
        self.assertEqual([x['cidade'] for x in r.json() if x['nivel'] == 'cidade'], ['Porto Alegre'])
