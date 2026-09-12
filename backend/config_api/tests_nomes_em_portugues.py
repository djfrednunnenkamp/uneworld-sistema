"""O CATÁLOGO EM PORTUGUÊS — e a promessa de que nada perde o vínculo.

Renomear cidade é mexer no que o cliente vê. Estes testes cobrem, nesta ordem,
as três coisas que podem dar errado:

  1. o vínculo — o roteiro, o hotel e o passageiro continuam ligados à MESMA
     linha do catálogo, com o mesmo id, e passam a mostrar o nome novo;
  2. o nome antigo — quem escreve "Brussels" continua achando Bruxelas, na
     busca do servidor e na coluna que a API devolve;
  3. o que não pode acontecer — duas linhas com o mesmo nome no mesmo estado,
     renomear duas vezes, e a foto do roteiro publicado ficar para trás.
"""
import json
import tempfile
from pathlib import Path

from django.test import TestCase

from itineraries.models import Itinerary, ItineraryDay
from .buscaDeLugar import buscar_lugares
from .models import ConfigCity, ConfigCountry, ConfigPlaceName, ConfigState
from .nomesEmPortugues import (aplicar, atualizar_fotos_publicadas, carregar_mapa,
                               desfazer_pelos_apelidos, serve_como_nome_pt)

MODELOS = {'pais': ConfigCountry, 'estado': ConfigState, 'cidade': ConfigCity,
           'nome_de_lugar': ConfigPlaceName}


def mapa(paises=(), estados=(), cidades=()):
    return {'paises': list(paises), 'estados': list(estados), 'cidades': list(cidades)}


class RenomearParaPortuguesTest(TestCase):
    def setUp(self):
        self.pais = ConfigCountry.objects.create(name='Belgium', code='BE')
        self.estado = ConfigState.objects.create(country=self.pais, name='Flanders', code='VLG')
        self.cidade = ConfigCity.objects.create(state=self.estado, name='Brussels')
        self.mapa = mapa(
            paises=[{'sigla': 'BE', 'de': 'Belgium', 'para': 'Bélgica'}],
            estados=[{'sigla': 'BE', 'de': 'Flanders', 'para': 'Flandres'}],
            cidades=[{'sigla': 'BE', 'estado': 'Flanders', 'de': 'Brussels', 'para': 'Bruxelas'}])

    # ── 1. o vínculo ─────────────────────────────────────────────────────────
    def test_o_roteiro_nao_perde_a_cidade_e_passa_a_mostrar_o_nome_novo(self):
        """O ponto inteiro desta funcionalidade: o vínculo é o id, e o id não
        muda. O roteiro que vendia Brussels vende Bruxelas sem ser reeditado."""
        roteiro = Itinerary.objects.create(name='Bélgica em 7 dias')
        roteiro.cities.add(self.cidade)
        dia = ItineraryDay.objects.create(itinerary=roteiro, day_number=1, city=self.cidade)

        aplicar(MODELOS, mapa=self.mapa)

        self.cidade.refresh_from_db()
        dia.refresh_from_db()
        self.assertEqual(self.cidade.name, 'Bruxelas')
        self.assertEqual(dia.city_id, self.cidade.id)
        self.assertEqual(dia.city.name, 'Bruxelas')
        self.assertEqual([c.name for c in roteiro.cities.all()], ['Bruxelas'])

    def test_a_cidade_continua_no_mesmo_estado_e_o_estado_no_mesmo_pais(self):
        antes = (self.cidade.id, self.cidade.state_id, self.estado.country_id)
        aplicar(MODELOS, mapa=self.mapa)
        self.cidade.refresh_from_db()
        self.estado.refresh_from_db()
        self.assertEqual((self.cidade.id, self.cidade.state_id, self.estado.country_id), antes)
        self.assertEqual(self.estado.name, 'Flandres')
        self.assertEqual(ConfigCountry.objects.get(id=self.pais.id).name, 'Bélgica')

    def test_a_busca_acha_pelo_nome_novo(self):
        aplicar(MODELOS, mapa=self.mapa)
        achados = [a['cidade'] for a in buscar_lugares('bruxelas', ('cidade',))]
        self.assertEqual(achados, ['Bruxelas'])

    # ── 2. o nome antigo ─────────────────────────────────────────────────────
    def test_o_nome_antigo_vira_apelido_e_a_busca_continua_achando(self):
        """Quem colou um roteiro em inglês, quem tem o nome antigo anotado e a
        importação por IA continuam achando a cidade."""
        aplicar(MODELOS, mapa=self.mapa)
        self.assertEqual([a['cidade'] for a in buscar_lugares('brussels', ('cidade',))], ['Bruxelas'])
        self.assertEqual([a['pais'] for a in buscar_lugares('belgium', ('pais',))], ['Bélgica'])
        self.assertEqual([a['estado'] for a in buscar_lugares('flanders', ('estado',))], ['Flandres'])

    def test_o_nome_antigo_fica_guardado_com_a_origem_certa(self):
        aplicar(MODELOS, mapa=self.mapa)
        linha = ConfigPlaceName.objects.get(city=self.cidade)
        self.assertEqual((linha.name, linha.fonte), ('Brussels', 'renomeacao'))

    def test_o_nome_antigo_entra_na_coluna_de_apelidos_da_cidade(self):
        """`aliases` é a coluna que sai na API, e é por ela que a importação por
        IA reconhece a cidade citada em inglês (ver cidadeDoCatalogo.js)."""
        aplicar(MODELOS, mapa=self.mapa)
        self.cidade.refresh_from_db()
        self.assertIn('brussels', self.cidade.aliases.split())

    # ── 3. o que não pode acontecer ──────────────────────────────────────────
    def test_nome_repetido_no_mesmo_estado_e_pulado(self):
        """A mesma cidade cadastrada duas vezes acontece. Renomear uma para o
        nome da outra juntaria duas linhas — e vínculo não se junta."""
        ConfigCity.objects.create(state=self.estado, name='Bruxelas')
        relatorio = aplicar(MODELOS, mapa=self.mapa)
        self.cidade.refresh_from_db()
        self.assertEqual(self.cidade.name, 'Brussels')
        self.assertEqual(len(relatorio['cidades']['conflitos']), 1)

    def test_rodar_duas_vezes_nao_muda_nada_na_segunda(self):
        aplicar(MODELOS, mapa=self.mapa)
        relatorio = aplicar(MODELOS, mapa=self.mapa)
        self.assertEqual(relatorio['cidades']['renomeados'], [])
        self.assertEqual(relatorio['cidades']['ja_aplicados'], 1)
        self.assertEqual(ConfigPlaceName.objects.filter(city=self.cidade).count(), 1)

    def test_renomeacao_que_so_acrescenta_acento_acontece(self):
        """"Ontario" → "Ontário" tem o mesmo nome normalizado (é o que faz a
        busca achar os dois escrevendo de qualquer jeito). Comparar por ele
        daria a troca como já feita, e o acento nunca entrava."""
        estado = ConfigState.objects.create(country=self.pais, name='Ontario')
        aplicar(MODELOS, mapa=mapa(estados=[{'sigla': 'BE', 'de': 'Ontario', 'para': 'Ontário'}]))
        estado.refresh_from_db()
        self.assertEqual(estado.name, 'Ontário')

    def test_conferir_nao_grava(self):
        relatorio = aplicar(MODELOS, mapa=self.mapa, conferir=True)
        self.cidade.refresh_from_db()
        self.assertEqual(self.cidade.name, 'Brussels')
        self.assertEqual(len(relatorio['cidades']['renomeados']), 1)

    def test_desfazer_pelo_banco_devolve_os_nomes_de_antes(self):
        """O caminho de volta que NÃO depende do arquivo: o nome antigo está
        guardado em `ConfigPlaceName`, e é de lá que ele volta. É o que vale
        quando o mapa já mudou de versão desde que foi aplicado."""
        aplicar(MODELOS, mapa=self.mapa)
        desfazer_pelos_apelidos(MODELOS)
        self.cidade.refresh_from_db()
        self.estado.refresh_from_db()
        self.assertEqual((self.cidade.name, self.estado.name), ('Brussels', 'Flanders'))
        self.assertEqual(ConfigPlaceName.objects.filter(fonte='renomeacao').count(), 0)

    def test_desfazer_pelo_banco_devolve_tambem_a_troca_de_acento(self):
        """"Padua" → "Pádua" tem o mesmo nome normalizado dos dois lados, e o
        apelido do nome antigo ocupa a mesma linha que a importação já havia
        criado para "Pádua". Sem tratar isso, a troca de acento não tinha
        caminho de volta — e o desfazer a pulava calado."""
        cidade = ConfigCity.objects.create(state=self.estado, name='Padua')
        ConfigPlaceName.objects.create(city=cidade, name='Pádua', name_ascii='padua',
                                       fonte='geonames')
        so_acento = mapa(cidades=[{'sigla': 'BE', 'estado': 'Flanders',
                                   'de': 'Padua', 'para': 'Pádua'}])
        aplicar(MODELOS, mapa=so_acento)
        cidade.refresh_from_db()
        self.assertEqual(cidade.name, 'Pádua')
        desfazer_pelos_apelidos(MODELOS)
        cidade.refresh_from_db()
        self.assertEqual(cidade.name, 'Padua')

    def test_desfazer_devolve_os_nomes_de_antes(self):
        aplicar(MODELOS, mapa=self.mapa)
        aplicar(MODELOS, mapa=self.mapa, desfazer=True)
        self.cidade.refresh_from_db()
        self.estado.refresh_from_db()
        self.assertEqual((self.cidade.name, self.estado.name), ('Brussels', 'Flanders'))

    def test_cidade_e_achada_mesmo_depois_de_o_estado_ter_sido_renomeado(self):
        """O mapa diz "a cidade Brussels, no estado Flanders" — e o estado já
        pode ter virado Flandres na mesma passada. O nome antigo do estado
        continua achando o estado porque virou apelido dele."""
        aplicar(MODELOS, mapa=mapa(estados=self.mapa['estados']))
        relatorio = aplicar(MODELOS, mapa=mapa(cidades=self.mapa['cidades']))
        self.cidade.refresh_from_db()
        self.assertEqual(self.cidade.name, 'Bruxelas')
        self.assertEqual(relatorio['cidades']['nao_achados'], [])

    def test_lugar_que_nao_existe_aqui_entra_no_relatorio_e_nao_derruba(self):
        relatorio = aplicar(MODELOS, mapa=mapa(
            cidades=[{'sigla': 'BE', 'estado': 'Flanders', 'de': 'Gent', 'para': 'Gante'}]))
        self.assertEqual(len(relatorio['cidades']['nao_achados']), 1)

    # ── o mapa ───────────────────────────────────────────────────────────────
    def test_mapa_ausente_nao_e_erro(self):
        """Banco de teste e instalação nova rodam a migração sem catálogo; isso
        não pode derrubar o deploy."""
        self.assertEqual(carregar_mapa(Path(tempfile.gettempdir()) / 'nao-existe-nomes.json'),
                         {'paises': [], 'estados': [], 'cidades': []})

    def test_mapa_de_verdade_esta_no_repositorio_e_e_legivel(self):
        real = carregar_mapa()
        self.assertTrue(real['cidades'], 'o mapa versionado está vazio')
        for nivel in ('paises', 'estados', 'cidades'):
            for linha in real[nivel]:
                self.assertTrue(linha.get('de') and linha.get('para'), linha)
                self.assertNotEqual(linha['de'], linha['para'], linha)

    def test_nome_que_nao_serve(self):
        self.assertEqual(serve_como_nome_pt('  '), '')
        self.assertEqual(serve_como_nome_pt('x' * 200), '')
        self.assertEqual(serve_como_nome_pt('Lisboa', 'lisboa'), '')
        self.assertEqual(serve_como_nome_pt('  Bruxelas  '), 'Bruxelas')


class FotoPublicadaTest(TestCase):
    """A foto do roteiro publicado guarda o nome do lugar junto com o id dele.
    O nome envelhece; o id não. Por isso a foto se relê do catálogo."""

    def setUp(self):
        self.pais = ConfigCountry.objects.create(name='Belgium', code='BE')
        self.estado = ConfigState.objects.create(country=self.pais, name='Flanders', code='VLG')
        self.cidade = ConfigCity.objects.create(state=self.estado, name='Brussels')
        self.roteiro = Itinerary.objects.create(name='Bélgica', is_published=True, published_data={
            'name': 'Bélgica',
            'cities': [self.cidade.id],
            'cities_data': [{'id': self.cidade.id, 'name': 'Brussels',
                             'state_name': 'Flanders', 'country_name': 'Belgium'}],
            'countries_data': [{'id': self.pais.id, 'name': 'Belgium', 'code': 'BE'}],
            'days': [{'day_number': 1, 'city': self.cidade.id, 'city_name': 'Brussels'}],
            'airports_data': [{'id': 9, 'name': 'Zaventem', 'city': 'Brussels', 'country': 'Belgium'}],
        })

    def _aplicar(self):
        aplicar(MODELOS, mapa=mapa(
            paises=[{'sigla': 'BE', 'de': 'Belgium', 'para': 'Bélgica'}],
            estados=[{'sigla': 'BE', 'de': 'Flanders', 'para': 'Flandres'}],
            cidades=[{'sigla': 'BE', 'estado': 'Flanders', 'de': 'Brussels', 'para': 'Bruxelas'}]))
        return atualizar_fotos_publicadas(Itinerary, MODELOS)

    def test_a_foto_passa_a_mostrar_o_nome_novo(self):
        self.assertEqual(self._aplicar(), 1)
        self.roteiro.refresh_from_db()
        foto = self.roteiro.published_data
        self.assertEqual(foto['cities_data'][0]['name'], 'Bruxelas')
        self.assertEqual(foto['cities_data'][0]['state_name'], 'Flandres')
        self.assertEqual(foto['cities_data'][0]['country_name'], 'Bélgica')
        self.assertEqual(foto['countries_data'][0]['name'], 'Bélgica')
        self.assertEqual(foto['days'][0]['city_name'], 'Bruxelas')

    def test_o_resto_da_foto_fica_intacto(self):
        """Não se republica nada: o que não é nome de lugar não é tocado — nem o
        aeroporto, cujo "city" é texto escrito à mão e não vínculo."""
        self._aplicar()
        self.roteiro.refresh_from_db()
        foto = self.roteiro.published_data
        self.assertEqual(foto['name'], 'Bélgica')
        self.assertEqual(foto['cities'], [self.cidade.id])
        self.assertEqual(foto['airports_data'][0]['city'], 'Brussels')
        self.assertIs(self.roteiro.has_unpublished_changes, False)

    def test_rodar_de_novo_nao_mexe_em_foto_nenhuma(self):
        self._aplicar()
        self.assertEqual(atualizar_fotos_publicadas(Itinerary, MODELOS), 0)

    def test_roteiro_sem_foto_e_ignorado(self):
        Itinerary.objects.create(name='Rascunho')
        self.assertEqual(self._aplicar(), 1)
