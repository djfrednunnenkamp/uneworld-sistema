"""TODA BUSCA DE LUGAR DO SISTEMA ENXERGA OS OUTROS NOMES.

O catálogo ganhou 341 mil nomes alternativos, mas cada tela procurava lugar do
seu jeito: a busca nova (`buscaDeLugar`) lia a tabela de nomes, o combobox de
cidade dos roteiros lia só a coluna `aliases` (78 apelidos escritos à mão anos
atrás) e o casamento do ponto do mapa lia outra coisa ainda. Escrever "Munique"
achava a cidade numa tela e não achava na outra — mesmo catálogo, respostas
diferentes, o tipo de coisa que ninguém reporta como bug e todo mundo contorna.

Estes testes cobrem as TRÊS portas de uma vez. Uma porta nova que não passe por
`nomesDeLugar` quebra aqui.
"""
from rest_framework.test import APIRequestFactory
from rest_framework.request import Request
from django.test import TestCase

from .buscaDeLugar import buscar_lugares
from .models import ConfigCity, ConfigCountry, ConfigState
from .nomesDeLugar import acrescentar_nome
from .views import CityViewSet


class TodaBuscaEnxergaOsNomesTest(TestCase):
    def setUp(self):
        pais = ConfigCountry.objects.create(name='Germany', code='DE')
        estado = ConfigState.objects.create(country=pais, name='Bavaria', code='BY')
        self.cidade = ConfigCity.objects.create(state=estado, name='Munich', populacao=1450000)
        acrescentar_nome(self.cidade, 'Munique', 'pt')
        # Uma homônima minúscula, para cobrar a ordem junto.
        es = ConfigCountry.objects.create(name='Espanha', code='ES')
        self.vilarejo = ConfigCity.objects.create(
            state=ConfigState.objects.create(country=es, name='Canarias', code='CN'),
            name='Muñique', populacao=300)

    def _combobox(self, q):
        v = CityViewSet()
        v.request = Request(APIRequestFactory().get('/', {'q': q}))
        v.format_kwarg = None
        return [c.name for c in v.get_queryset()[:3]]

    def test_a_busca_de_lugar_acha(self):
        achados = [x['cidade'] for x in buscar_lugares('munique', ('cidade',))]
        self.assertEqual(achados[0], 'Munich', f'saiu {achados}')

    def test_o_combobox_de_cidade_acha(self):
        """É o campo de dez telas — roteiro, lista, contrato, hotel, terrestre."""
        achados = self._combobox('munique')
        self.assertIn('Munich', achados)
        self.assertEqual(achados[0], 'Munich', f'saiu {achados}')

    def test_o_nome_alternativo_exato_ganha_do_homonimo_que_so_comeca_igual(self):
        """"Muñique" (300 habitantes) normaliza exatamente para "munique" e
        COMEÇA com o que foi escrito; Munich só casa pelo outro nome. Sem tratar
        nome alternativo exato como "começa com", o vilarejo vinha na frente."""
        for achados in (self._combobox('munique'),
                        [x['cidade'] for x in buscar_lugares('munique', ('cidade',))]):
            self.assertEqual(achados[0], 'Munich', f'saiu {achados}')
            self.assertIn('Muñique', achados, 'o homônimo continua alcançável')

    def test_o_ponto_do_mapa_tambem(self):
        """O casamento do título do ponto com a cidade do catálogo (trips) usa a
        mesma tabela: "Cidade do México" tem de achar Mexico City."""
        from config_api.nomesDeLugar import ids_com_nome_exato, ids_que_casam
        self.assertIn(self.cidade.id, ids_que_casam('muniq', 'cidade'))
        self.assertIn(self.cidade.id, ids_com_nome_exato('Munique', 'cidade'))


class AsDuasPortasRespondemIgualTest(TestCase):
    """AS DUAS PORTAS TÊM DE PÔR A MESMA CIDADE NA FRENTE.

    O combobox de cidade (`CityViewSet`) e o campo de lugar dos documentos
    (`buscar_lugares`) ordenam em lugares diferentes do código. Quando a regra
    do "nome exato" mudou — por causa do ruído do GeoNames, que dá "Cancun"
    como outro nome de Changchun —, ela tinha de mudar nos dois: uma porta
    certa e outra errada é exatamente o que este arquivo existe para impedir.
    """

    def setUp(self):
        cn = ConfigCountry.objects.create(name='China', code='CN')
        mx = ConfigCountry.objects.create(name='México', code='MX')
        self.changchun = ConfigCity.objects.create(
            state=ConfigState.objects.create(country=cn, name='Jilin', code='22'),
            name='Changchun', populacao=5_691_024)
        acrescentar_nome(self.changchun, 'Cancun')
        self.cancun = ConfigCity.objects.create(
            state=ConfigState.objects.create(country=mx, name='Quintana Roo', code='QR'),
            name='Cancún', populacao=888_797)

    def test_o_campo_de_lugar_dos_documentos(self):
        achados = [x['cidade'] for x in buscar_lugares('cancun', ('cidade',))]
        self.assertEqual(achados[0], 'Cancún', f'saiu {achados}')

    def test_o_combobox_de_cidade(self):
        v = CityViewSet()
        v.request = Request(APIRequestFactory().get('/', {'q': 'cancun'}))
        v.format_kwarg = None
        achados = [c.name for c in v.get_queryset()[:3]]
        self.assertEqual(achados[0], 'Cancún', f'saiu {achados}')
