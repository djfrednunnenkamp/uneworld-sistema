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


class NomeProprioGanhaDoApelidoTests(APITestCase):
    """A CIDADE QUE SE CHAMA ASSIM VEM ANTES DA QUE ALGUÉM CHAMOU ASSIM.

    O GeoNames traz ruído na lista de nomes alternativos, e tratá-lo como
    equivalente ao nome principal punha a cidade errada abrindo a lista. Os dois
    casos aqui são reais, medidos no catálogo do servidor:

    - "cancun" abria em CHANGCHUN, na China: 5.691.024 habitantes e "Cancun"
      entre os outros nomes. Cancún, com 888.797, vinha depois.
    - "porto" abria em BORDÉUS, que tem "porto" entre os outros nomes.

    Empatados no nível de "nome exato", quem decidia era a população — e a
    cidade grande de nome nenhum parecido ganhava da cidade certa.
    """

    @classmethod
    def setUpTestData(cls):
        from .models import ConfigPlaceName
        cn = ConfigCountry.objects.create(name='China', code='CN')
        mx = ConfigCountry.objects.create(name='México', code='MX')
        de = ConfigCountry.objects.create(name='Alemanha', code='DE')
        us = ConfigCountry.objects.create(name='Estados Unidos', code='US')
        cls.changchun = ConfigCity.objects.create(
            state=ConfigState.objects.create(country=cn, name='Jilin', code='22'),
            name='Changchun', populacao=5_691_024)
        cls.cancun = ConfigCity.objects.create(
            state=ConfigState.objects.create(country=mx, name='Quintana Roo', code='QR'),
            name='Cancún', populacao=888_797)
        ConfigPlaceName.objects.create(city=cls.changchun, name='Cancun', name_ascii='cancun',
                                       fonte='geonames')
        # O contrário TAMBÉM tem de continuar valendo: quando ninguém SE CHAMA o
        # que se digitou, o outro nome é o que acha a cidade — e uma cidadezinha
        # que se chame quase igual não pode passar na frente dela.
        cls.colonia = ConfigCity.objects.create(
            state=ConfigState.objects.create(country=de, name='Renânia', code='NW'),
            name='Colônia', populacao=1_024_621)
        cls.koln_apelido = ConfigCity.objects.create(
            state=ConfigState.objects.create(country=us, name='Nova Jérsei', code='NJ'),
            name='Kolnville', populacao=900)
        ConfigPlaceName.objects.create(city=cls.colonia, name='Köln', name_ascii='koln',
                                       fonte='geonames')

    def setUp(self):
        u = User.objects.create_user('ranking', password='pw12345678')
        u.is_staff = u.is_superuser = True
        u.save()
        self.client.force_authenticate(user=u)

    def buscar(self, q):
        r = self.client.get('/api/config/cities/', {'q': q})
        self.assertEqual(r.status_code, 200, r.content)
        return [c['id'] for c in (r.data.get('results') if isinstance(r.data, dict) else r.data)]

    def test_cancun_abre_em_cancun_e_nao_na_changchun_de_57_milhoes(self):
        ids = self.buscar('cancun')
        self.assertIn(self.changchun.id, ids, 'a Changchun continua achável pelo outro nome')
        self.assertEqual(ids[0], self.cancun.id)

    def test_o_outro_nome_ainda_acha_quando_ninguem_se_chama_assim(self):
        """"koln" só existe como outro nome de Colônia: é ele que tem de achar."""
        self.assertEqual(self.buscar('koln')[0], self.colonia.id)

    def test_um_vilarejo_de_300_HABITANTES_nao_tira_a_cidade_da_frente(self):
        """O LADO OPOSTO DA MESMA REGRA — e é por isso que ela tem piso.

        "Muñique" é um povoado espanhol de trezentos habitantes cujo nome, sem
        acento, é exatamente "munique". Se "quem se chama assim vem primeiro"
        valesse sem piso, ele tiraria Munique da frente — que casa só pelo outro
        nome. O apelido de uma cidade de verdade vale mais que o nome próprio de
        um lugarejo; o que ele não pode é valer mais que o nome próprio de OUTRA
        cidade de verdade (ver o teste do Cancún, logo acima).

        Este caso está travado também em `tests_lugar_em_todo_lugar.py`, que
        cobra as três portas de busca de uma vez. Aqui ele fica ao lado do seu
        oposto, porque é o par que explica o piso.
        """
        from .models import ConfigPlaceName
        de = ConfigCountry.objects.get(code='DE')
        es = ConfigCountry.objects.create(name='Espanha', code='ES')
        munique = ConfigCity.objects.create(
            state=ConfigState.objects.create(country=de, name='Baviera', code='BY'),
            name='Munich', populacao=1_450_000)
        ConfigPlaceName.objects.create(city=munique, name='Munique', name_ascii='munique',
                                       idioma='pt')
        vilarejo = ConfigCity.objects.create(
            state=ConfigState.objects.create(country=es, name='Canárias', code='CN'),
            name='Muñique', populacao=300)

        ids = self.buscar('munique')
        self.assertEqual(ids[0], munique.id)
        self.assertIn(vilarejo.id, ids, 'o homônimo continua alcançável')


class ACidadeCONHECIDAVemAntesDoNomeExatoDeUmVILAREJOTest(APITestCase):
    """SETE VILAREJOS CHAMADOS "PORT" ABRIAM A LISTA DE QUEM DIGITAVA "port".

    O nome exato ganhava de tudo, e "Port" é o nome exato de meia dúzia de
    lugarejos na França, na Romênia, na Suíça e na Irlanda. O Porto — 252 mil
    habitantes, e o que a pessoa estava escrevendo — vinha depois deles.

    A regra que ficou tem três degraus: a cidade que **se chama** aquilo e que
    alguém conhece; qualquer cidade que alguém conhece; e só então o nome exato
    de um lugar que ninguém conhece (que continua na frente do resto — quem
    escreve o nome inteiro de um vilarejo quer o vilarejo).

    "Conhecer" tem a mesma medida do resto do sistema: o piso de vinte mil
    habitantes de `buscaDeCidade`.
    """

    @classmethod
    def setUpTestData(cls):
        pt = ConfigCountry.objects.create(name='Portugal', code='PT')
        fr = ConfigCountry.objects.create(name='França', code='FR')
        cls.porto = ConfigCity.objects.create(
            state=ConfigState.objects.create(country=pt, name='Distrito do Porto', code='13'),
            name='Porto', populacao=252_687)
        cls.vilarejo = ConfigCity.objects.create(
            state=ConfigState.objects.create(country=fr, name='Ródano-Alpes', code='84'),
            name='Port', populacao=0)

    def setUp(self):
        u = User.objects.create_user('conhecida', password='pw12345678')
        u.is_staff = u.is_superuser = True
        u.save()
        self.client.force_authenticate(user=u)

    def buscar(self, q):
        r = self.client.get('/api/config/cities/', {'q': q})
        self.assertEqual(r.status_code, 200, r.content)
        return [c['id'] for c in (r.data.get('results') if isinstance(r.data, dict) else r.data)]

    def test_meio_nome_digitado_abre_na_cidade_de_verdade(self):
        ids = self.buscar('port')
        self.assertEqual(ids[0], self.porto.id)
        self.assertIn(self.vilarejo.id, ids, 'o vilarejo continua alcançável')

    def test_mas_o_nome_INTEIRO_do_vilarejo_ainda_o_acha(self):
        """A regra não some com ele: digitando o nome dele, ele é o primeiro
        entre os pequenos — e aqui não há cidade conhecida que se chame "Port"."""
        self.assertEqual(self.buscar('port')[0], self.porto.id)
        ids = self.buscar('port franca')
        self.assertEqual(ids[0], self.vilarejo.id)

    def test_e_a_cidade_que_SE_CHAMA_assim_continua_na_frente_de_todas(self):
        self.assertEqual(self.buscar('porto')[0], self.porto.id)
