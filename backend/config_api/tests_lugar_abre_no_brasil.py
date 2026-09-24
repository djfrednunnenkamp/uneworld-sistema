"""O CAMPO DE LUGAR ABRE COM O BRASIL — antes de alguém digitar.

Pedido do Fred (24/09/2026): "quando eu clicar no campo, ele já abre o
dropdown, e as primeiras opções têm que ser do Brasil". Um campo que só
responde depois da primeira letra obriga a adivinhar o que ele aceita — e, num
formulário de documento, a resposta é quase sempre o Brasil.

O LIMITE da ideia é o que estes testes guardam: é ORDEM e SUGESTÃO, não filtro.
Digitar continua procurando o mundo inteiro, e "porto portugal" não pode virar
Porto Alegre só porque o Brasil ganhou preferência.
"""
from django.test import TestCase

from config_api.buscaDeLugar import buscar_lugares
from config_api.models import ConfigCity, ConfigCountry, ConfigState


class LugarAbreNoBrasilTest(TestCase):
    def setUp(self):
        self.br = ConfigCountry.objects.create(name='Brasil', code='BR')
        self.pt = ConfigCountry.objects.create(name='Portugal', code='PT')
        self.ar = ConfigCountry.objects.create(name='Argentina', code='AR')
        self.rs = ConfigState.objects.create(name='Rio Grande do Sul', code='RS', country=self.br)
        self.sp = ConfigState.objects.create(name='São Paulo', code='SP', country=self.br)
        self.norte = ConfigState.objects.create(name='Norte', code='N', country=self.pt)
        ConfigCity.objects.create(name='São Paulo', state=self.sp, populacao=12_000_000)
        ConfigCity.objects.create(name='Porto Alegre', state=self.rs, populacao=1_400_000)
        ConfigCity.objects.create(name='Porto', state=self.norte, populacao=230_000)

    # ── Sem digitar ─────────────────────────────────────────────────────────
    def test_pais_abre_com_o_brasil_primeiro(self):
        nomes = [x['pais'] for x in buscar_lugares('', niveis=('pais',), limite=5)]
        self.assertEqual(nomes[0], 'Brasil')
        self.assertIn('Argentina', nomes, 'os outros continuam na lista')

    def test_estado_abre_com_os_estados_brasileiros(self):
        linhas = buscar_lugares('', niveis=('estado',), limite=10)
        self.assertTrue(linhas)
        self.assertTrue(all(x['sigla_pais'] == 'BR' for x in linhas), linhas)

    def test_cidade_abre_com_as_MAIORES_do_brasil(self):
        """Numa lista sem busca, a ordem alfabética começaria em "Abadia…"."""
        nomes = [x['cidade'] for x in buscar_lugares('', niveis=('cidade',), limite=5)]
        self.assertEqual(nomes[0], 'São Paulo')

    def test_campo_preso_a_um_pais_sugere_daquele_pais(self):
        """O campo de cidade brasileira (`brazil_city`) já vem preso ao BR; um
        campo presa a outro país tem de sugerir do país DELE."""
        linhas = buscar_lugares('', niveis=('cidade',), limite=5, pais_fixo='PT')
        self.assertEqual([x['cidade'] for x in linhas], ['Porto'])

    def test_sugestao_respeita_os_niveis_do_campo(self):
        """Campo "só país" não pode abrir oferecendo cidade."""
        self.assertTrue(all(x['nivel'] == 'pais' for x in buscar_lugares('', niveis=('pais',))))

    # ── Digitando ───────────────────────────────────────────────────────────
    def test_entre_iguais_o_brasil_vem_antes(self):
        nomes = [(x.get('cidade'), x['sigla_pais']) for x in buscar_lugares('porto', niveis=('cidade',), limite=5)]
        self.assertIn(('Porto Alegre', 'BR'), nomes)

    def test_a_precisao_continua_mandando(self):
        """"porto portugal" não pode virar Porto Alegre: o que foi escrito vale
        mais que a preferência pelo país da casa."""
        linhas = buscar_lugares('porto portugal', niveis=('cidade',), limite=5)
        self.assertEqual([x['cidade'] for x in linhas], ['Porto'])

    def test_digitar_continua_achando_o_mundo(self):
        nomes = [x['pais'] for x in buscar_lugares('argentina', niveis=('pais',), limite=5)]
        self.assertEqual(nomes, ['Argentina'])


class CampoDeCidadeAbreTest(TestCase):
    """O CAMPO DE CIDADE ABRE TAMBÉM (Fred, 24/09/2026: "na local de nascimento,
    quando eu clicar em cima, já tem que abrir o dropdown — isso tem que ser pra
    todos").

    Ele é outra porta (`CityViewSet`, e não `buscar_lugares`): o front pede a
    lista com `q` vazio. O que se guarda aqui é o que ela devolve — as MAIORES
    do país da casa, e não as primeiras do alfabeto, que abriam o campo em
    "Abadia de Goiás, Abadiânia, Abaeté…".
    """

    def setUp(self):
        from django.core.cache import cache
        cache.delete('pais_da_casa_id')
        self.br = ConfigCountry.objects.create(name='Brasil', code='BR')
        self.pt = ConfigCountry.objects.create(name='Portugal', code='PT')
        sp = ConfigState.objects.create(name='São Paulo', code='SP', country=self.br)
        go = ConfigState.objects.create(name='Goiás', code='GO', country=self.br)
        norte = ConfigState.objects.create(name='Norte', code='N', country=self.pt)
        ConfigCity.objects.create(name='São Paulo', state=sp, populacao=12_000_000)
        ConfigCity.objects.create(name='Abadia de Goiás', state=go, populacao=8_000)
        ConfigCity.objects.create(name='Porto', state=norte, populacao=230_000)

    def _abertos(self, **params):
        from config_api.views import CityViewSet
        from rest_framework.test import APIRequestFactory
        from rest_framework.request import Request

        vista = CityViewSet()
        # `Request` do DRF, e não o do Django: é ele que tem `query_params`, que
        # é por onde a view lê a busca.
        vista.request = Request(APIRequestFactory().get('/api/config/cities/', params))
        vista.action = 'list'
        return list(vista.get_queryset())

    def test_abre_nas_maiores_do_pais_da_casa(self):
        nomes = [c.name for c in self._abertos(q='')]
        self.assertTrue(nomes, 'a lista aberta não pode vir vazia')
        self.assertEqual(nomes[0], 'São Paulo')
        self.assertNotIn('Porto', nomes, 'sem contexto, a lista aberta é do país da casa')

    def test_o_alfabeto_nao_manda_mais(self):
        """Abadia de Goiás é a primeira no alfabeto e a última que alguém
        procura — é ela que denunciava a ordem errada."""
        nomes = [c.name for c in self._abertos()]
        self.assertNotEqual(nomes[0], 'Abadia de Goiás')

    def test_quem_tem_contexto_manda_nele(self):
        """A aba Terrestre manda os destinos do roteiro: ali o país da casa não
        tem nada a ver com a pergunta."""
        nomes = [c.name for c in self._abertos(prefer=str(self.pt.id))]
        self.assertEqual(nomes, ['Porto'])

    def test_texto_sem_palavra_nenhuma_vale_como_vazio(self):
        """Só espaço não é busca: é campo vazio. Sem isto, a lista voltava a
        ser alfabética justamente quando não havia o que procurar."""
        self.assertEqual([c.name for c in self._abertos(q='   ')],
                         [c.name for c in self._abertos(q='')])

    def test_digitar_continua_achando_fora_do_brasil(self):
        nomes = [c.name for c in self._abertos(q='porto')]
        self.assertIn('Porto', nomes)
