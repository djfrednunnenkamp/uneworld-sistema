"""JUNTAR DUAS LINHAS DA MESMA CIDADE SEM QUE NENHUM ROTEIRO PERCA O DESTINO.

"Barisal" e "Barisāl" no mesmo distrito são a mesma cidade escrita duas vezes:
para o banco são nomes diferentes (a unicidade é `state` + `name`), para quem
procura são duas linhas iguais na lista.

O risco de juntar não é juntar — é APAGAR. São onze chaves estrangeiras e uma
tabela de ligação apontando para a cidade, quase todas `SET_NULL`: apagar a
linha perdedora sem reapontar tira o destino de um roteiro em silêncio, e isso
só aparece meses depois num PDF sem a cidade.
"""
from django.test import TestCase

from itineraries.models import Itinerary, ItineraryDay
from trips.models import PassengerList
from .cidadesRepetidas import _campos_que_apontam, grupos_repetidos, juntar_repetidas
from .models import ConfigCity, ConfigCountry, ConfigHotel, ConfigPlaceName, ConfigState


class JuntarNaoPerdeVinculoTest(TestCase):
    def setUp(self):
        bd = ConfigCountry.objects.create(name='Bangladesh', code='BD')
        self.distrito = ConfigState.objects.create(country=bd, name='Barisal District')
        # A mais completa (com coordenada) e a repetida, só com acento diferente.
        self.boa = ConfigCity.objects.create(state=self.distrito, name='Barisal',
                                             populacao=202_242, latitude=22.7, longitude=90.37)
        self.repetida = ConfigCity.objects.create(state=self.distrito, name='Barisāl',
                                                  populacao=202_242)
        self.roteiro = Itinerary.objects.create(name='ZZ Bangladesh')
        self.dia = ItineraryDay.objects.create(itinerary=self.roteiro, day_number=1,
                                               city=self.repetida)
        self.hotel = ConfigHotel.objects.create(name='ZZ Hotel', city=self.repetida)
        self.lista = PassengerList.objects.create(name='ZZ Lista', departure_city=self.repetida)
        self.roteiro.cities.add(self.repetida)

    def test_o_roteiro_passa_a_apontar_para_a_que_ficou(self):
        juntar_repetidas()
        self.dia.refresh_from_db()
        self.assertEqual(self.dia.city_id, self.boa.id)

    def test_o_hotel_e_a_lista_tambem(self):
        juntar_repetidas()
        self.hotel.refresh_from_db()
        self.lista.refresh_from_db()
        self.assertEqual(self.hotel.city_id, self.boa.id)
        self.assertEqual(self.lista.departure_city_id, self.boa.id)

    def test_a_ligacao_do_roteiro_com_as_cidades_tambem(self):
        juntar_repetidas()
        self.assertEqual(list(self.roteiro.cities.values_list('id', flat=True)), [self.boa.id])

    def test_nenhum_vinculo_fica_vazio(self):
        """É o desfecho que ninguém percebe: `SET_NULL` apagando o destino."""
        juntar_repetidas()
        self.dia.refresh_from_db()
        self.hotel.refresh_from_db()
        self.lista.refresh_from_db()
        for o, campo in ((self.dia, 'city_id'), (self.hotel, 'city_id'),
                         (self.lista, 'departure_city_id')):
            self.assertIsNotNone(getattr(o, campo), f'{o.__class__.__name__}.{campo} ficou vazio')

    def test_fica_uma_linha_so(self):
        juntar_repetidas()
        self.assertEqual(ConfigCity.objects.filter(state=self.distrito).count(), 1)
        self.assertEqual(ConfigCity.objects.filter(id=self.boa.id).count(), 1)

    def test_quem_fica_e_a_mais_COMPLETA(self):
        """A que tem coordenada: é dela que o mapa do roteiro depende."""
        juntar_repetidas()
        ficou = ConfigCity.objects.get(state=self.distrito)
        self.assertEqual(ficou.id, self.boa.id)
        self.assertIsNotNone(ficou.latitude)

    def test_quem_procurava_pela_outra_grafia_continua_achando(self):
        """"Barisāl" tem de continuar achando a cidade depois da junta.

        Aqui ele acha pelo próprio nome principal: as duas grafias normalizam
        para "barisal", que é como a busca compara — e é por isso que
        `acrescentar_nome` recusa guardá-la como apelido (seria uma linha que
        não acrescenta nada). Quando as grafias NÃO normalizam igual, o apelido
        é gravado; o teste abaixo cobra esse caso.
        """
        from .textsearch import normalize_text
        juntar_repetidas()
        self.assertEqual(normalize_text('Barisāl'), self.boa.name_ascii)
        self.assertTrue(ConfigCity.objects.filter(name_ascii=normalize_text('Barisāl')).exists())

    def test_o_nome_REALMENTE_diferente_vira_outro_nome(self):
        """Duas linhas da mesma cidade com nomes que não normalizam igual: o
        nome da que sai fica guardado, senão quem o digitava perde a cidade."""
        outra = ConfigCity.objects.create(state=self.distrito, name='Borishal')
        # Duas linhas do mesmo lugar: o nome é outro, o normalizado é o mesmo —
        # é assim que a busca as vê como iguais.
        ConfigCity.objects.filter(id=outra.id).update(name_ascii=self.boa.name_ascii)
        juntar_repetidas()
        nomes = set(ConfigPlaceName.objects.filter(city=self.boa).values_list('name', flat=True))
        self.assertIn('Borishal', nomes)

    def test_rodar_duas_vezes_nao_faz_nada_na_segunda(self):
        juntar_repetidas()
        self.assertEqual(juntar_repetidas(), (0, 0))

    def test_cidades_de_ESTADOS_diferentes_nao_sao_repetidas(self):
        """Doze "Porto Alegre" em doze estados são doze cidades, não uma."""
        br = ConfigCountry.objects.create(name='Brasil', code='BR')
        for uf in ('RS', 'AC', 'BA'):
            estado = ConfigState.objects.create(country=br, name=f'Estado {uf}', code=uf)
            ConfigCity.objects.create(state=estado, name='Porto Alegre')
        grupos = grupos_repetidos()
        self.assertTrue(all(self.boa.id in g or self.repetida.id in g for g in grupos))
        self.assertEqual(ConfigCity.objects.filter(name_ascii='porto alegre').count(), 3)
        juntar_repetidas()
        self.assertEqual(ConfigCity.objects.filter(name_ascii='porto alegre').count(), 3)

    def test_os_campos_sao_DESCOBERTOS_e_nao_escritos_a_mao(self):
        """Uma chave estrangeira nova criada amanhã entra sozinha — lista fixa
        envelheceria em silêncio."""
        achados = {f'{m._meta.label}.{c.name}' for m, c in _campos_que_apontam()}
        for esperado in ('itineraries.ItineraryDay.city', 'config_api.ConfigHotel.city',
                         'trips.PassengerList.departure_city',
                         'itineraries.ItineraryTerrestreLeg.origin'):
            self.assertIn(esperado, achados)
        self.assertGreaterEqual(len(achados), 11)
