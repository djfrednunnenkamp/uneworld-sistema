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
from .textsearch import normalize_text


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


class CriarEstadosTest(TestCase):
    """`--criar-estados`: o que faz 64 países terem, finalmente, cidade.

    Eram dois defeitos somados. O estado novo nascia com o CÓDIGO da divisão no
    lugar do nome ("88", "HEA"), e a cidade de um território cuja divisão o
    GeoNames não nomeia — Aruba, Curaçao, Gibraltar, Cayman, Vaticano — era
    pulada sempre, por mais vezes que a importação rodasse. Juntos, eles
    deixavam Praga, Aruba e Hong Kong fora do sistema.
    """

    LINHAS = [
        # geonameid, nome, ascii, alternativos, lat, lon, classe, código, país,
        # cc2, admin1, …, população (coluna 14)
        ['1', 'Prague', 'Prague', '', '50.08', '14.43', 'P', 'PPLC', 'CZ', '', '52'] + [''] * 3 + ['1300000'],
        ['2', 'Oranjestad', 'Oranjestad', '', '12.52', '-70.02', 'P', 'PPLC', 'AW', '', '00'] + [''] * 3 + ['29998'],
        ['3', 'Noord', 'Noord', '', '12.57', '-70.03', 'P', 'PPL', 'AW', '', ''] + [''] * 3 + ['5000'],
        ['4', 'Cidade Perdida', 'Cidade Perdida', '', '-10', '-50', 'P', 'PPL', 'BR', '', '99'] + [''] * 3 + ['900'],
    ]
    DIVISOES = {'CZ.52': 'Prague', 'AW.00': ''}
    #: O mesmo, como o GeoNames escreve — é este que batiza o estado novo.
    CRUAS = {'CZ.52': 'Prague', 'AW.00': ''}

    def setUp(self):
        ConfigCountry.objects.create(name='República Tcheca', code='CZ')
        ConfigCountry.objects.create(name='Aruba', code='AW')
        br = ConfigCountry.objects.create(name='Brasil', code='BR')
        # O Brasil tem estados: é o caso em que o atalho do território de
        # divisão única NÃO pode valer.
        for uf in ('São Paulo', 'Bahia', 'Paraná'):
            ConfigState.objects.create(country=br, name=uf)

    #: O mapa de nomes em português que o comando vai consultar. VAZIO por
    #: padrão, de propósito: o comando lê o mapa DE VERDADE
    #: (`config_api/data/nomes_pt.json`) para a cidade nova nascer em português
    #: — e teste que depende do conteúdo daquele arquivo quebra quando alguém
    #: acrescenta um nome nele. Foi o que aconteceu: a importação dos países que
    #: faltavam pôs "Prague → Praga" no mapa e derrubou dois testes daqui, que
    #: esperavam "Prague".
    MAPA = {'paises': [], 'estados': [], 'cidades': []}

    def _rodar(self, **extra):
        from unittest.mock import patch

        from django.core.management import call_command
        from .management.commands.importar_cidades_do_mundo import Command

        def divisoes(cmd):
            # O comando guarda o nome CRU no mesmo passo (é o que batiza o
            # estado novo); o normalizado é o que ele devolve.
            cmd._divisoes_cruas = dict(self.CRUAS)
            return {k: normalize_text(v) for k, v in self.DIVISOES.items()}

        with patch.object(Command, '_linhas', lambda cmd, fonte: iter(self.LINHAS)), \
             patch.object(Command, '_mapa_de_divisoes', divisoes), \
             patch('config_api.nomesEmPortugues.carregar_mapa', lambda *a, **k: self.MAPA):
            call_command('importar_cidades_do_mundo', criar_estados=True, verbosity=0, **extra)

    def test_o_estado_novo_recebe_o_NOME_da_divisao_e_nao_o_codigo(self):
        """`cols[10]` é o CÓDIGO da divisão ('52', 'HEA', '00'), e era ele que
        virava o nome do estado."""
        self._rodar()
        self.assertEqual([s.name for s in ConfigState.objects.filter(country__code='CZ')], ['Prague'])

    def test_o_estado_novo_nasce_com_a_GRAFIA_da_fonte_e_nao_a_normalizada(self):
        """O mapa de divisões é normalizado (minúsculo, sem acento) porque é
        assim que `casar_estado` compara. Usá-lo para CRIAR deixava no cadastro
        estados chamados "prague" e "south moravian region"."""
        self.DIVISOES = {'CZ.52': 'Hlavní město Praha'}
        self.CRUAS = {'CZ.52': 'Hlavní město Praha'}
        self._rodar()
        self.assertEqual([s.name for s in ConfigState.objects.filter(country__code='CZ')],
                         ['Hlavní město Praha'])

    def test_territorio_sem_nome_de_divisao_ganha_estado_com_o_nome_do_pais(self):
        """Aruba tem uma divisão só, e o GeoNames não a nomeia. Sem isto, as 14
        cidades de Aruba eram puladas para sempre."""
        self._rodar()
        self.assertEqual([s.name for s in ConfigState.objects.filter(country__code='AW')], ['Aruba'])
        cidades = ConfigCity.objects.filter(state__country__code='AW')
        self.assertEqual(sorted(c.name for c in cidades), ['Noord', 'Oranjestad'])

    def test_a_divisao_sem_nome_nao_inventa_estado_em_pais_que_tem_estados(self):
        """No Brasil, linha com divisão desconhecida continua sendo pulada: um
        estado "Brasil" ao lado dos 27 seria estrago pior que a cidade
        faltando."""
        self._rodar()
        self.assertEqual(ConfigState.objects.filter(country__code='BR').count(), 3)
        self.assertFalse(ConfigCity.objects.filter(name='Cidade Perdida').exists())

    def test_cidade_nasce_em_portugues_quando_o_mapa_a_conhece(self):
        """O catálogo já está em português; cidade nova em inglês seria um
        remendo visível. O mapa é consultado na hora de criar."""
        self.MAPA = {'paises': [], 'estados': [], 'cidades': [
            {'sigla': 'CZ', 'estado': 'Prague', 'de': 'Prague', 'para': 'Praga'}]}
        self._rodar()
        self.assertTrue(ConfigCity.objects.filter(name='Praga').exists())
        self.assertFalse(ConfigCity.objects.filter(name='Prague').exists())

    def test_estado_novo_tambem_nasce_em_portugues_quando_o_mapa_o_conhece(self):
        self.MAPA = {'paises': [], 'cidades': [], 'estados': [
            {'sigla': 'CZ', 'de': 'Prague', 'para': 'Praga'}]}
        self._rodar()
        self.assertEqual([e.name for e in ConfigState.objects.filter(country__code='CZ')], ['Praga'])

    def test_rodar_duas_vezes_nao_duplica_estado_nem_cidade(self):
        self._rodar()
        self._rodar()
        self.assertEqual(ConfigState.objects.filter(country__code='AW').count(), 1)
        self.assertEqual(ConfigCity.objects.filter(state__country__code='AW').count(), 2)

    def test_estado_criado_com_nome_novo_nao_e_criado_duas_vezes(self):
        """O estado nasce com o nome do MAPA ("Prague" → "Praga"), mas a cidade
        seguinte da mesma divisão chega perguntando pelo nome DA FONTE. Guardando
        só o nome novo, a pergunta não achava nada e o comando tentava criar o
        estado de novo — numa instalação do zero isso parava tudo com
        "UNIQUE constraint failed" depois de criar os países e nenhuma cidade."""
        self.MAPA = {'paises': [], 'cidades': [], 'estados': [
            {'sigla': 'CZ', 'de': 'Prague', 'para': 'Praga'}]}
        self.LINHAS = [
            ['1', 'Prague', 'Prague', '', '50.08', '14.43', 'P', 'PPLC', 'CZ', '', '52'] + [''] * 3 + ['1300000'],
            ['9', 'Kobylisy', 'Kobylisy', '', '50.1', '14.4', 'P', 'PPL', 'CZ', '', '52'] + [''] * 3 + ['12000'],
        ]
        self._rodar()
        self.assertEqual([e.name for e in ConfigState.objects.filter(country__code='CZ')], ['Praga'])
        self.assertEqual(sorted(c.name for c in ConfigCity.objects.filter(state__country__code='CZ')),
                         ['Kobylisy', 'Prague'])

    def test_territorio_de_uma_divisao_usa_o_nome_do_pais_EM_PORTUGUES(self):
        """As cidades entram antes da tradução, então o estado que empresta o
        nome do país precisa pegá-lo já traduzido — senão a instalação nova fica
        com um estado chamado "ilha da Curação" para sempre."""
        ConfigCountry.objects.create(name='ilha da Curação', code='CW')
        self.MAPA = {'estados': [], 'cidades': [], 'paises': [
            {'sigla': 'CW', 'de': 'ilha da Curação', 'para': 'Curaçao'}]}
        self.LINHAS = [
            ['7', 'Willemstad', 'Willemstad', '', '12.1', '-68.9', 'P', 'PPLC', 'CW', '', '00'] + [''] * 3 + ['136000'],
        ]
        self.DIVISOES = {'CW.00': ''}
        self.CRUAS = {'CW.00': ''}
        self._rodar()
        self.assertEqual([e.name for e in ConfigState.objects.filter(country__code='CW')], ['Curaçao'])

    def test_o_PLANETA_tambem_cria_o_estado_que_falta(self):
        """`--criar-estados` chegava ao caminho do planeta e não era usado: a
        cidade cujo estado não existe era pulada. Foram 721.482 cidades perdidas
        assim no catálogo deste projeto — países inteiros sem uma linha. Quem
        pede o planeta está pedindo o mundo, e o estado que falta é parte do
        pedido."""
        from unittest.mock import patch

        from django.core.management import call_command
        from .management.commands.importar_cidades_do_mundo import Command
        ConfigCountry.objects.create(name='Quênia', code='KE')   # sem estado nenhum

        # As colunas do `allCountries`: nome, ascii, …, lat, lon, …, classe,
        # código, país, …, divisão, …, população.
        linha = [''] * 19
        linha[1], linha[2] = 'Nairobi', 'Nairobi'
        linha[4], linha[5] = '-1.28', '36.81'
        linha[6], linha[7], linha[8] = 'P', 'PPLC', 'KE'
        linha[10], linha[14] = '30', '2750547'

        with patch.object(Command, '_linhas', lambda cmd, fonte: iter([linha])), \
             patch.object(Command, '_mapa_de_divisoes', lambda cmd: (
                 setattr(cmd, '_divisoes_cruas', {'KE.30': 'Nairobi County'})
                 or {'KE.30': 'nairobi county'})), \
             patch('config_api.nomesEmPortugues.carregar_mapa', lambda *a, **k: self.MAPA):
            call_command('importar_cidades_do_mundo', planeta=True, criar_estados=True, verbosity=0)

        # E nasce SEM a embalagem inglesa: o estado criado no servidor pode não
        # existir no mapa, e mesmo assim não pode ficar com "County" no nome.
        self.assertEqual([e.name for e in ConfigState.objects.filter(country__code='KE')],
                         ['Nairobi'])
        self.assertEqual([c.name for c in ConfigCity.objects.filter(state__country__code='KE')],
                         ['Nairobi'])

    def test_o_planeta_SEM_criar_estados_continua_pulando(self):
        """A opção existe justamente para quem não quer estado inventado."""
        from unittest.mock import patch

        from django.core.management import call_command
        from .management.commands.importar_cidades_do_mundo import Command
        ConfigCountry.objects.create(name='Quênia', code='KE')
        linha = [''] * 19
        linha[1], linha[2] = 'Nairobi', 'Nairobi'
        linha[4], linha[5] = '-1.28', '36.81'
        linha[6], linha[7], linha[8] = 'P', 'PPLC', 'KE'
        linha[10], linha[14] = '30', '2750547'
        with patch.object(Command, '_linhas', lambda cmd, fonte: iter([linha])), \
             patch.object(Command, '_mapa_de_divisoes', lambda cmd: (
                 setattr(cmd, '_divisoes_cruas', {'KE.30': 'Nairobi County'})
                 or {'KE.30': 'nairobi county'})), \
             patch('config_api.nomesEmPortugues.carregar_mapa', lambda *a, **k: self.MAPA):
            call_command('importar_cidades_do_mundo', planeta=True, verbosity=0)
        self.assertFalse(ConfigState.objects.filter(country__code='KE').exists())
        self.assertFalse(ConfigCity.objects.filter(state__country__code='KE').exists())
