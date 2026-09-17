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

    def test_desfazer_pelo_mapa_apaga_a_marca_de_renomeado(self):
        """A marca (`fonte='renomeacao'`) é o que diz "este catálogo está em
        português", e é ela que impede o mapa de ser gerado de um catálogo já
        renomeado. Se o desfazer a deixasse para trás, a trava travaria para
        sempre — e foi o que aconteceu na primeira versão."""
        aplicar(MODELOS, mapa=self.mapa)
        self.assertTrue(ConfigPlaceName.objects.filter(fonte='renomeacao').exists())
        aplicar(MODELOS, mapa=self.mapa, desfazer=True)
        self.assertFalse(ConfigPlaceName.objects.filter(fonte='renomeacao').exists())
        # E o nome em português continua sendo apelido: quem digita "Bruxelas"
        # tem de achar Brussels.
        self.assertEqual([a['cidade'] for a in buscar_lugares('bruxelas', ('cidade',))], ['Brussels'])

    def test_nao_sobra_apelido_igual_ao_nome_principal(self):
        """Aplicar → desfazer → aplicar deixava, para cada lugar, uma linha de
        apelido IDÊNTICA ao nome principal: a busca já acha pelo principal, e
        na tela ela aparece como uma linha repetida sem origem. Foram 3.514
        dessas num banco de verdade."""
        aplicar(MODELOS, mapa=self.mapa)
        aplicar(MODELOS, mapa=self.mapa, desfazer=True)
        aplicar(MODELOS, mapa=self.mapa)
        self.cidade.refresh_from_db()
        iguais = ConfigPlaceName.objects.filter(city=self.cidade, name=self.cidade.name)
        self.assertFalse(iguais.exists(), f'sobrou {[x.name for x in iguais]}')
        # E o nome anterior continua guardado, que é o que importa.
        self.assertEqual([x.name for x in ConfigPlaceName.objects.filter(city=self.cidade)],
                         ['Brussels'])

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

    def test_desfazer_pelo_banco_volta_ao_nome_ORIGINAL_mesmo_apos_duas_voltas(self):
        """Aplicar duas vezes deixa RASTRO: o lugar acumula duas linhas de nome
        anterior ("Flanders" → "Flandres" → "Flanders Region"), e voltar pelo
        rastro na ordem errada devolveria o nome do MEIO. Aconteceu de verdade:
        gerar o mapa com o catálogo já renomeado e aplicar de novo deixou 183
        linhas penduradas e estados com o nome intermediário.

        A regra é a mais antiga manda — é a única que guarda o original."""
        aplicar(MODELOS, mapa=self.mapa)
        self.estado.refresh_from_db()
        self.assertEqual(self.estado.name, 'Flandres')
        # A segunda passada, com um mapa gerado do catálogo já renomeado.
        aplicar(MODELOS, mapa=mapa(estados=[{'sigla': 'BE', 'de': 'Flandres',
                                             'para': 'Flanders Region'}]))
        self.estado.refresh_from_db()
        self.assertEqual(self.estado.name, 'Flanders Region')
        self.assertEqual(ConfigPlaceName.objects.filter(state=self.estado,
                                                        fonte='renomeacao').count(), 2)

        desfazer_pelos_apelidos(MODELOS)

        self.estado.refresh_from_db()
        self.assertEqual(self.estado.name, 'Flanders', 'voltou para o nome do meio')
        self.assertEqual(ConfigPlaceName.objects.filter(fonte='renomeacao').count(), 0,
                         'sobrou rastro pendurado')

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
                if nivel != 'paises':
                    # Estado e cidade são achados PELO NOME, então uma entrada
                    # que não muda nada seria ruído. País é achado pela SIGLA e
                    # a tabela é a lista dos 249: a entrada que já está certa
                    # aqui é justamente a que conserta um servidor que tenha
                    # outro nome naquela sigla.
                    self.assertNotEqual(linha['de'], linha['para'], linha)

    def test_o_mapa_tem_os_249_paises_e_nomes_unicos(self):
        """A tabela de países é a lista inteira — é o que garante o pt-BR em
        qualquer servidor, e não só no banco de quem gerou o mapa. E os nomes
        têm de ser únicos: a coluna é `unique`, então dois países com o mesmo
        nome de destino fariam um deles ser pulado por conflito."""
        paises = carregar_mapa()['paises']
        self.assertGreater(len(paises), 200, 'o mapa não tem a tabela inteira de países')
        destinos = [x['para'] for x in paises]
        repetidos = {n for n in destinos if destinos.count(n) > 1}
        self.assertFalse(repetidos, f'nome de país repetido no mapa: {repetidos}')
        siglas = [x['sigla'] for x in paises]
        self.assertEqual(len(siglas), len(set(siglas)), 'sigla repetida no mapa')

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


class PortaDosOutrosNomesTest(TestCase):
    """A TELA DE "OUTROS NOMES" DEPOIS DA RENOMEAÇÃO — de ponta a ponta, pela API.

    A tela existia antes desta mudança (`components/OutrosNomesDoLugar.jsx`) e
    ela passou a receber um vizinho novo: a linha `fonte='renomeacao'`, que é o
    nome que o lugar TINHA. Estes testes cobram o caminho inteiro que o botão
    usa — listar, acrescentar, repetir, apagar — com o catálogo já em
    português, que é o estado em que o servidor vai ficar.
    """

    def setUp(self):
        from django.contrib.auth import get_user_model
        from rest_framework.test import APIClient
        self.client = APIClient()
        self.client.force_authenticate(
            get_user_model().objects.create_user('z', 'z@x.com', 'x',
                                                 is_staff=True, is_superuser=True))
        self.pais = ConfigCountry.objects.create(name='Belgium', code='BE')
        self.estado = ConfigState.objects.create(country=self.pais, name='Flanders', code='VLG')
        self.cidade = ConfigCity.objects.create(state=self.estado, name='Brussels')
        aplicar(MODELOS, mapa=mapa(
            paises=[{'sigla': 'BE', 'de': 'Belgium', 'para': 'Bélgica'}],
            estados=[{'sigla': 'BE', 'de': 'Flanders', 'para': 'Flandres'}],
            cidades=[{'sigla': 'BE', 'estado': 'Flanders', 'de': 'Brussels', 'para': 'Bruxelas'}]))

    def _lista(self, **filtro):
        r = self.client.get('/api/config/place-names/', filtro)
        self.assertEqual(r.status_code, 200, r.content[:300])
        return r.json()

    def test_a_lista_mostra_o_nome_anterior_com_a_origem_certa(self):
        """É o que a tela desenha. A origem tem de chegar como 'renomeacao' —
        com ela faltando, a linha aparecia rotulada "do catálogo de países"."""
        linhas = self._lista(city=self.cidade.id)
        self.assertEqual([(x['name'], x['fonte']) for x in linhas], [('Brussels', 'renomeacao')])
        self.assertEqual([(x['name'], x['fonte']) for x in self._lista(country=self.pais.id)],
                         [('Belgium', 'renomeacao')])
        self.assertEqual([(x['name'], x['fonte']) for x in self._lista(state=self.estado.id)],
                         [('Flanders', 'renomeacao')])

    def test_acrescentar_um_nome_continua_funcionando(self):
        r = self.client.post('/api/config/place-names/',
                             {'city': self.cidade.id, 'name': 'Bruselas'}, format='json')
        self.assertEqual(r.status_code, 201, r.content[:300])
        self.assertEqual(r.json()['fonte'], 'manual')
        self.assertEqual(sorted(x['name'] for x in self._lista(city=self.cidade.id)),
                         ['Bruselas', 'Brussels'])
        # E a busca acha por ele.
        self.assertEqual([a['cidade'] for a in buscar_lugares('bruselas', ('cidade',))], ['Bruxelas'])

    def test_nome_repetido_responde_400_e_nao_500(self):
        """A tela distingue os dois: no 400 ela diz "já está na lista", no 500
        diz "não foi possível salvar". Repetir um nome é o erro mais comum de
        quem usa a tela, e ele não é um defeito do servidor."""
        for nome in ('Brussels', 'brussels', 'BRUSSELS'):
            r = self.client.post('/api/config/place-names/',
                                 {'city': self.cidade.id, 'name': nome}, format='json')
            self.assertEqual(r.status_code, 400, f'{nome} → {r.status_code}: {r.content[:200]}')
        self.assertEqual(len(self._lista(city=self.cidade.id)), 1)

    def test_nome_igual_ao_principal_responde_400(self):
        """Guardar "Bruxelas" como outro nome de Bruxelas é uma linha que não
        muda nada — a busca já acha pelo nome principal."""
        r = self.client.post('/api/config/place-names/',
                             {'city': self.cidade.id, 'name': 'Bruxelas'}, format='json')
        self.assertEqual(r.status_code, 400, r.content[:300])

    def test_apagar_um_nome_continua_funcionando(self):
        linha = self._lista(city=self.cidade.id)[0]
        r = self.client.delete(f"/api/config/place-names/{linha['id']}/")
        self.assertEqual(r.status_code, 204, r.content[:200])
        self.assertEqual(self._lista(city=self.cidade.id), [])

    def test_apagar_o_nome_anterior_de_uma_CIDADE_nao_cega_a_busca(self):
        """A cidade guarda o nome antigo em DUAS portas (a tabela de nomes e a
        coluna `aliases`), e é por isso que apagar a linha aqui não faz a busca
        por "Brussels" parar: a coluna continua respondendo. Vale para cidade;
        país e estado não têm essa segunda porta."""
        linha = self._lista(city=self.cidade.id)[0]
        self.client.delete(f"/api/config/place-names/{linha['id']}/")
        self.assertEqual([a['cidade'] for a in buscar_lugares('brussels', ('cidade',))], ['Bruxelas'])
        self.assertEqual([a['cidade'] for a in buscar_lugares('bruxelas', ('cidade',))], ['Bruxelas'])

    def test_nome_sem_dono_ou_com_dois_donos_responde_400(self):
        """O banco tem uma restrição de "exatamente um dono"; sem validar aqui,
        ela voltava como erro 500."""
        r = self.client.post('/api/config/place-names/', {'name': 'Órfão'}, format='json')
        self.assertEqual(r.status_code, 400, r.content[:200])
        r = self.client.post('/api/config/place-names/',
                             {'name': 'Dois donos', 'city': self.cidade.id,
                              'country': self.pais.id}, format='json')
        self.assertEqual(r.status_code, 400, r.content[:200])

    def test_sem_lugar_na_pergunta_a_lista_vem_vazia(self):
        """O catálogo tem 3,4 milhões de linhas; a lista sem filtro não é uma
        tela, é um acidente."""
        self.assertEqual(self._lista(), [])

    def test_a_porta_exige_sessao(self):
        from rest_framework.test import APIClient
        r = APIClient().get('/api/config/place-names/', {'city': self.cidade.id})
        self.assertIn(r.status_code, (401, 403))


class PaisDuplicadoTest(TestCase):
    """DOIS PAÍSES COM A MESMA SIGLA quebram em silêncio a renomeação (o mapa
    acha o país pela sigla e desiste quando vem mais de um) e a importação de
    cidades (o dicionário por sigla guarda um dos dois). O catálogo tinha
    "Suazilândia" e "Essuatíni", os dois SZ.

    A limpeza mora na migração `0154_pais_duplicado_sai`; aqui se cobra a regra
    dela, que é o que não pode falhar: **só sai a linha vazia e sem uso**.
    """

    def _rodar_a_migracao(self):
        """A função da migração, com o registro de modelos DE VERDADE — é o que
        ela recebe quando roda no deploy (`apps`)."""
        import importlib

        from django.apps import apps as registro
        mod = importlib.import_module('config_api.migrations.0154_pais_duplicado_sai')
        mod.tirar_duplicatas(registro, None)

    def test_a_duplicata_vazia_sai_e_a_que_tem_estado_fica(self):
        fica = ConfigCountry.objects.create(name='Suazilândia', code='SZ')
        ConfigState.objects.create(country=fica, name='Hhohho')
        sai = ConfigCountry.objects.create(name='Essuatíni', code='SZ')
        self._rodar_a_migracao()
        self.assertTrue(ConfigCountry.objects.filter(id=fica.id).exists())
        self.assertFalse(ConfigCountry.objects.filter(id=sai.id).exists())

    def test_duplicata_EM_USO_nao_sai(self):
        """Vínculo não se junta — nem aqui. A linha em uso fica, e quem decide
        o que fazer com ela é uma pessoa."""
        com_estado = ConfigCountry.objects.create(name='Suazilândia', code='SZ')
        ConfigState.objects.create(country=com_estado, name='Hhohho')
        usada = ConfigCountry.objects.create(name='Essuatíni', code='SZ')
        roteiro = Itinerary.objects.create(name='Essuatíni em 5 dias')
        roteiro.countries.add(usada)   # é o vínculo M2M do roteiro
        self._rodar_a_migracao()
        self.assertTrue(ConfigCountry.objects.filter(id=usada.id).exists())
        self.assertEqual([c.name for c in roteiro.countries.all()], ['Essuatíni'])

    def test_sigla_sem_duplicata_nao_e_tocada(self):
        um = ConfigCountry.objects.create(name='Bélgica', code='BE')
        outro = ConfigCountry.objects.create(name='França', code='FR')
        self._rodar_a_migracao()
        self.assertEqual(ConfigCountry.objects.filter(id__in=[um.id, outro.id]).count(), 2)


class EnvelopeInglesTest(TestCase):
    """TIRAR A EMBALAGEM INGLÊSA do nome da divisão não depende de fonte
    nenhuma — e é o que o servidor usa quando cria um estado que o mapa não
    conhece (o mapa nasceu do catálogo de quem o gerou)."""

    def test_tira_a_embalagem_do_fim_e_do_comeco(self):
        from .nomesEmPortugues import sem_o_envelope
        self.assertEqual(sem_o_envelope('Barcelona Province'), 'Barcelona')
        self.assertEqual(sem_o_envelope('County Cork'), 'Cork')
        self.assertEqual(sem_o_envelope('Metropolitan City of Bari'), 'Bari')
        self.assertEqual(sem_o_envelope('Bolívar Department'), 'Bolívar')
        self.assertEqual(sem_o_envelope('Nairobi County'), 'Nairobi')

    def test_a_caixa_da_palavra_nao_importa(self):
        """O GeoNames escreve "Nyamira county" com 'c' minúsculo ao lado de
        "Nairobi County" — e foi assim que sobrou um estado em inglês no meio
        de sessenta traduzidos."""
        from .nomesEmPortugues import sem_o_envelope
        self.assertEqual(sem_o_envelope('Nyamira county'), 'Nyamira')
        self.assertEqual(sem_o_envelope('Kisumu COUNTY'), 'Kisumu')

    def test_tira_embalagem_dupla(self):
        from .nomesEmPortugues import sem_o_envelope
        self.assertEqual(sem_o_envelope('Akmenė District Municipality'), 'Akmenė')

    def test_nao_mexe_no_que_nao_tem_embalagem(self):
        from .nomesEmPortugues import sem_o_envelope
        self.assertEqual(sem_o_envelope('Baviera'), '')
        self.assertEqual(sem_o_envelope('Flandres'), '')

    def test_State_nao_e_embalagem(self):
        """"Free State" (África do Sul) não é um "State" chamado "Free"."""
        from .nomesEmPortugues import sem_o_envelope
        self.assertEqual(sem_o_envelope('Free State'), '')
