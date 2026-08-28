"""Busca de cidade: a pessoa escreve o que sabe, na ordem que lembra.

"Porto Portugal", "Porto, Portugal" e "porto pt" têm de achar a mesma cidade.
Antes, a frase inteira era comparada com o nome da cidade e nenhuma das três
achava nada — só "porto" sozinho, que devolvia os trinta Portos do mundo.
"""
from django.contrib.auth.models import User
from django.test import SimpleTestCase
from rest_framework.test import APITestCase

from .models import ConfigCity, ConfigContinent, ConfigCountry, ConfigState
from .textsearch import normalize_text, search_terms


class TermosDeBuscaTests(SimpleTestCase):
    def test_quebra_por_espaco_virgula_e_barra(self):
        self.assertEqual(search_terms('Porto, Portugal'), ['porto', 'portugal'])
        self.assertEqual(search_terms('Porto Portugal'), ['porto', 'portugal'])
        self.assertEqual(search_terms('Porto/Portugal'), ['porto', 'portugal'])

    def test_tira_acento_repeticao_e_vazio(self):
        self.assertEqual(search_terms('  São   Paulo, são '), ['sao', 'paulo'])
        self.assertEqual(search_terms(''), [])
        self.assertEqual(search_terms('   ,  '), [])

    def test_limita_o_tamanho(self):
        self.assertEqual(len(search_terms('a b c d e f g')), 4)


class BuscaDeCidadeTests(APITestCase):
    @classmethod
    def setUpTestData(cls):
        cont = ConfigContinent.objects.create(name='Europa')
        pt = ConfigCountry.objects.create(name='Portugal', code='PT', continent=cont)
        br = ConfigCountry.objects.create(name='Brasil', code='BR', continent=cont)
        cls.porto_pt = ConfigCity.objects.create(
            state=ConfigState.objects.create(country=pt, name='Porto District', code='13'), name='Porto')
        cls.lisboa = ConfigCity.objects.create(
            state=ConfigState.objects.create(country=pt, name='Lisbon District', code='11'),
            name='Lisbon', aliases='lisboa')
        rs = ConfigState.objects.create(country=br, name='Rio Grande do Sul', code='RS')
        cls.porto_alegre = ConfigCity.objects.create(state=rs, name='Porto Alegre')
        sp = ConfigState.objects.create(country=br, name='São Paulo', code='SP')
        cls.sao_paulo = ConfigCity.objects.create(state=sp, name='São Paulo')
        ConfigCity.objects.create(state=sp, name='São Bento do Sapucaí')

    def setUp(self):
        u = User.objects.create_user('busca', password='pw12345678')
        u.is_staff = u.is_superuser = True
        u.save()
        self.client.force_authenticate(user=u)

    def buscar(self, q, **extra):
        r = self.client.get('/api/config/cities/', {'q': q, **extra})
        self.assertEqual(r.status_code, 200, r.content)
        return [c['id'] for c in (r.data.get('results') if isinstance(r.data, dict) else r.data)]

    def test_cidade_mais_pais_acha_e_vem_na_frente(self):
        for termo in ('Porto Portugal', 'Porto, Portugal', 'porto/portugal', 'PORTO   portugal'):
            ids = self.buscar(termo)
            self.assertEqual(ids[0], self.porto_pt.id, termo)
            self.assertNotIn(self.porto_alegre.id, ids, termo)

    def test_sigla_do_pais_e_do_estado_tambem_valem(self):
        self.assertEqual(self.buscar('porto pt')[0], self.porto_pt.id)
        self.assertEqual(self.buscar('porto alegre rs')[0], self.porto_alegre.id)

    def test_nome_exato_ganha_de_quem_so_comeca_igual(self):
        # 'sao' e 'paulo' aparecem em São Bento do Sapucaí? não — mas o teste
        # trava a regra do nome exato na frente.
        self.assertEqual(self.buscar('sao paulo brasil')[0], self.sao_paulo.id)

    def test_apelido_em_portugues(self):
        self.assertEqual(self.buscar('lisboa portugal')[0], self.lisboa.id)

    def test_acento_nao_atrapalha_nem_no_estado_nem_no_pais(self):
        self.assertIn(self.sao_paulo.id, self.buscar('sao paulo sp'))

    def test_termo_a_mais_nao_zera_a_busca(self):
        # Endereço colado inteiro: o primeiro pedaço ainda encontra a cidade.
        self.assertIn(self.porto_pt.id, self.buscar('porto rua das flores 123'))

    def test_busca_sem_resposta_devolve_lista_vazia(self):
        self.assertEqual(self.buscar('zzzz qqqq'), [])

    def test_paises_preferidos_vem_primeiro(self):
        ids = self.buscar('porto', prefer=str(self.porto_alegre.state.country_id))
        self.assertEqual(ids[0], self.porto_alegre.id)

    def test_estado_e_pais_ganham_nome_normalizado_ao_salvar(self):
        pais = ConfigCountry.objects.create(name='México', code='MX')
        estado = ConfigState.objects.create(country=pais, name='Yucatán')
        self.assertEqual(pais.name_ascii, 'mexico')
        self.assertEqual(estado.name_ascii, normalize_text('Yucatán'))
