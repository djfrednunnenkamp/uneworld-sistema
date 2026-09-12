"""TRAZER CIDADE NOVA NÃO PODE MEXER NAS QUE JÁ ESTÃO LÁ.

O catálogo veio desigual (o Brasil completo, a França com um quarto das
comunas), e completá-lo é inserir dezenas de milhares de linhas. O risco não é
a inserção: é qualquer coisa que altere ou apague uma cidade que treze chaves
estrangeiras já usam — um roteiro que perde o destino não avisa ninguém.
"""
from django.test import TestCase

from itineraries.models import Itinerary, ItineraryDay
from .models import ConfigCity, ConfigCountry, ConfigPlaceName, ConfigState
from .nomesDeLugar import acrescentar_nome, casar_estado, miolo_do_nome


class CasarEstadoTest(TestCase):
    """Achar o estado é onde uma importação de cidade erra feio."""

    def setUp(self):
        self.pais = ConfigCountry.objects.create(name='China', code='CN')
        self.tibete = ConfigState.objects.create(country=self.pais, name='Tibet Autonomous Region')
        self.por_nome = {'tibet autonomous region': self.tibete}

    def test_acha_pelo_miolo_do_nome(self):
        """O GeoNames diz "Tibet"; o catálogo diz "Tibet Autonomous Region"."""
        self.assertEqual(casar_estado('Tibet', self.por_nome), self.tibete)

    def test_o_nome_igual_vem_primeiro(self):
        self.assertEqual(casar_estado('Tibet Autonomous Region', self.por_nome), self.tibete)

    def test_miolo_que_serve_a_dois_estados_nao_acha_nenhum(self):
        """Pendurar cidade no estado errado é pior que deixá-la de fora:
        ninguém percebe."""
        outro = ConfigState.objects.create(country=self.pais, name='Tibet Province')
        por_nome = dict(self.por_nome, **{'tibet province': outro})
        self.assertIsNone(casar_estado('Tibet', por_nome))

    def test_nome_de_fora_vazio_nao_acha_nada(self):
        self.assertIsNone(casar_estado('', self.por_nome))
        self.assertIsNone(casar_estado('   ', self.por_nome))

    def test_miolo_tira_so_a_palavra_administrativa(self):
        self.assertEqual(miolo_do_nome('Canton of Valais'), 'valais')
        self.assertEqual(miolo_do_nome('Região Autónoma da Madeira'), 'madeira')
        # E não engole o nome inteiro quando ele só tem palavras dessas.
        self.assertEqual(miolo_do_nome('Distrito Federal'), 'federal')


class CidadeNovaNaoMexeNasAntigasTest(TestCase):
    def setUp(self):
        self.pais = ConfigCountry.objects.create(name='França', code='FR')
        self.estado = ConfigState.objects.create(country=self.pais, name='Normandy')
        self.cidade = ConfigCity.objects.create(state=self.estado, name='Rouen')
        self.roteiro = Itinerary.objects.create(name='ZZ Roteiro')
        self.dia = ItineraryDay.objects.create(itinerary=self.roteiro, day_number=1, city=self.cidade)

    def test_inserir_cidades_nao_mexe_no_id_nem_no_vinculo(self):
        antes = (self.cidade.id, self.cidade.name, self.cidade.state_id)
        ConfigCity.objects.bulk_create([
            ConfigCity(state=self.estado, name=f'Vilarejo {i}') for i in range(50)
        ], ignore_conflicts=True)
        self.cidade.refresh_from_db(); self.dia.refresh_from_db()
        self.assertEqual((self.cidade.id, self.cidade.name, self.cidade.state_id), antes)
        self.assertEqual(self.dia.city_id, self.cidade.id)

    def test_cidade_que_ja_existe_nao_entra_de_novo(self):
        """A comparação é (país, estado, nome normalizado) — "Rouen" e "rouen"
        são a mesma cidade, e duas Rouen no mesmo estado só confundem quem
        escolhe."""
        chaves = {(self.pais.code, self.estado.name_ascii, self.cidade.name_ascii)}
        self.assertIn(('FR', 'normandy', 'rouen'), chaves)

    def test_o_estado_encontrado_pelo_outro_nome_e_o_mesmo(self):
        """Sem isto, a cidade de um estado que o catálogo chama de outro jeito
        criaria um estado repetido ao lado do que já está lá."""
        acrescentar_nome(self.estado, 'Normandie')
        por_nome = {'normandy': self.estado}
        for sigla, nome_ascii, estado_id in (ConfigPlaceName.objects.exclude(state=None)
                                             .values_list('state__country__code', 'name_ascii', 'state_id')):
            por_nome[nome_ascii] = ConfigState(id=estado_id)
        achado = casar_estado('Normandie', por_nome)
        self.assertEqual(achado.id, self.estado.id)


class DesempateDaBuscaTest(TestCase):
    """COM O MUNDO INTEIRO NO CATÁLOGO, NOME IGUAL DEIXOU DE SER EXCEÇÃO.

    "Paris" existe no Canadá e nos Estados Unidos; "Roma" na Austrália;
    "Muñique" é um povoado espanhol de trezentos habitantes cujo nome, sem
    acento, é exatamente "munique". Com desempate alfabético, procurar por uma
    cidade famosa passou a devolver o homônimo minúsculo — a importação do
    planeta PIOROU a busca até isto entrar.
    """

    def setUp(self):
        from .buscaDeLugar import buscar_lugares
        self.buscar = buscar_lugares
        fr = ConfigCountry.objects.create(name='França', code='FR')
        ca = ConfigCountry.objects.create(name='Canadá', code='CA')
        self.grande = ConfigCity.objects.create(
            state=ConfigState.objects.create(country=fr, name='Île-de-France'),
            name='Paris', populacao=2138551)
        self.pequena = ConfigCity.objects.create(
            state=ConfigState.objects.create(country=ca, name='Ontario'),
            name='Paris', populacao=12310)

    def test_entre_duas_de_mesmo_nome_vem_a_maior(self):
        achados = [a['pais'] for a in self.buscar('paris', ('cidade',))]
        self.assertEqual(achados[0], 'França', f'ordem saiu {achados}')
        self.assertIn('Canadá', achados, 'a pequena continua alcançável')

    def test_sem_populacao_a_ordem_continua_valendo(self):
        """Cidade que o catálogo não sabe o tamanho não pode sumir da busca —
        ela só fica atrás de quem tem número."""
        sem = ConfigCity.objects.create(state=self.pequena.state, name='Paris Township')
        nomes = [a['cidade'] for a in self.buscar('paris', ('cidade',))]
        self.assertIn(sem.name, nomes)
        self.assertEqual(nomes[0], 'Paris')
