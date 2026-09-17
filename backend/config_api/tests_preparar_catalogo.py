"""O PREPARO DO CATÁLOGO — o que antes era botão e agora acontece na subida.

O que estes testes cobram é o que não pode falhar num servidor: as etapas
decidem sozinhas se ainda são necessárias (para subir o container dez vezes não
refazer o trabalho), e **nenhuma etapa pode derrubar as outras nem a subida** —
sem internet, o sistema tem de subir igual.
"""
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.test import TestCase

from .management.commands import preparar_catalogo_de_lugares as preparo
from .models import ConfigCity, ConfigCountry, ConfigPlaceName, ConfigState


class PreparoDoCatalogoTest(TestCase):
    def _rodar(self, **extra):
        """Roda o comando com as importações trocadas por dublês, e devolve
        (etapas chamadas, saída)."""
        chamadas = []

        def fingir(nome, *a, **k):
            chamadas.append(nome)

        saida = StringIO()
        with patch.object(preparo, 'call_command', fingir):
            call_command('preparar_catalogo_de_lugares', stdout=saida, stderr=saida, **extra)
        return chamadas, saida.getvalue()

    # ── o que decide se a etapa roda ─────────────────────────────────────────
    def test_catalogo_vazio_pede_todas_as_etapas(self):
        """A instalação nova: sem país não há estado, e sem estado a importação
        de cidades pula tudo — por isso "os países" vem primeiro."""
        chamadas, _ = self._rodar()
        self.assertEqual(chamadas, ['importar_paises',
                                    'importar_cidades_do_mundo',      # as que faltam
                                    'importar_cidades_do_mundo',      # o planeta
                                    'importar_nomes_de_lugares',
                                    'nomes_em_portugues'])

    def test_catalogo_com_os_paises_nao_os_importa_de_novo(self):
        """O servidor que já tem os 249: a etapa zero é uma consulta e nada
        mais. Subir o container dez vezes não refaz o trabalho."""
        with patch.object(ConfigCountry.objects, 'count', lambda: preparo.PISO_DOS_PAISES + 1):
            chamadas, _ = self._rodar()
        self.assertNotIn('importar_paises', chamadas)

    def test_pais_que_ja_tem_cidade_nao_e_pedido_de_novo(self):
        """A etapa das cidades que faltam olha país por país: bastando que os 59
        tenham cidade, ela sai da lista."""
        for sigla in preparo.PAISES_SEM_CIDADE.split(','):
            pais = ConfigCountry.objects.create(name=f'País {sigla}', code=sigla)
            estado = ConfigState.objects.create(country=pais, name=f'Estado {sigla}')
            ConfigCity.objects.create(state=estado, name=f'Cidade {sigla}')
        chamadas, saida = self._rodar()
        self.assertIn('0 países sem cidade', saida)
        # Sobram o planeta (o catálogo é pequeno), os nomes e o português.
        self.assertEqual(chamadas.count('importar_cidades_do_mundo'), 1)

    def test_sem_planeta_pula_so_a_etapa_das_horas(self):
        chamadas, saida = self._rodar(sem_planeta=True)
        self.assertEqual(chamadas, ['importar_paises',
                                    'importar_cidades_do_mundo',
                                    'importar_nomes_de_lugares',
                                    'nomes_em_portugues'])

    def test_o_portugues_roda_sempre_e_por_ultimo(self):
        """Ele é o que põe em português o que as etapas de cima trouxeram — e é
        barato e sem internet, então não tem por que ser condicional."""
        chamadas, _ = self._rodar()
        self.assertEqual(chamadas[-1], 'nomes_em_portugues')

    def test_conferir_nao_chama_nada(self):
        chamadas, saida = self._rodar(conferir=True)
        self.assertEqual(chamadas, [])
        self.assertIn('faria, nesta ordem', saida)

    # ── o que não pode acontecer ─────────────────────────────────────────────
    def test_etapa_que_falha_nao_derruba_as_outras(self):
        """É o caso do servidor sem internet, e é o motivo de o `entrypoint.sh`
        poder chamar este comando sem medo: a etapa quebrada vira uma linha no
        log e as seguintes continuam."""
        chamadas = []

        def fingir(nome, *a, **k):
            chamadas.append(nome)
            if nome == 'importar_nomes_de_lugares':
                raise RuntimeError('sem internet')

        saida = StringIO()
        with patch.object(preparo, 'call_command', fingir):
            call_command('preparar_catalogo_de_lugares', stdout=saida, stderr=saida)
        self.assertIn('sem internet', saida.getvalue())
        self.assertIn('tenta de novo na próxima subida', saida.getvalue())
        self.assertEqual(chamadas[-1], 'nomes_em_portugues', 'a etapa seguinte não rodou')

    def test_nenhuma_falha_escapa_do_comando(self):
        """Se escapasse, o `&&` do entrypoint pararia a subida do sistema."""
        def explodir(nome, *a, **k):
            raise RuntimeError('tudo quebrado')

        saida = StringIO()
        with patch.object(preparo, 'call_command', explodir):
            call_command('preparar_catalogo_de_lugares', stdout=saida, stderr=saida)
        self.assertIn('tudo quebrado', saida.getvalue())

    def test_catalogo_pronto_pede_so_o_portugues(self):
        """O estado do servidor depois da primeira subida: nada a baixar."""
        with patch.object(ConfigCity.objects, 'count', lambda: preparo.PISO_DO_PLANETA + 1), \
             patch.object(ConfigCountry.objects, 'count', lambda: preparo.PISO_DOS_PAISES + 1), \
             patch.object(ConfigPlaceName.objects, 'count', lambda: preparo.PISO_DOS_NOMES + 1), \
             patch.object(preparo.Command, '_paises_sem_cidade', lambda self, a, b: []):
            chamadas, _ = self._rodar()
        self.assertEqual(chamadas, ['nomes_em_portugues'])


class AsConferenciasEntramNAPRIMEIRASUBIDATest(TestCase):
    """NUMA INSTALAÇÃO NOVA O BANCO ESTÁ VAZIO QUANDO AS ETAPAS SÃO ESCOLHIDAS.

    As três conferências — cidades repetidas, população conferida na fonte e
    pontos no mapa — olham o catálogo para saber se têm o que fazer. Se essa
    pergunta fosse feita na hora de MONTAR a lista de etapas, numa instalação
    nova todo sinal daria zero (não há cidade nenhuma ainda) e as três ficariam
    de fora justamente da subida que enche o catálogo: só rodariam na SEGUNDA,
    e o servidor passaria o primeiro dia sem ponto no mapa e sem as populações
    conferidas.

    Por isso elas entram sempre, e cada uma pergunta quando chega a sua vez.
    """

    def test_o_catalogo_vazio_ainda_assim_agenda_as_tres(self):
        chamadas, saida = PreparoDoCatalogoTest._rodar(self)
        for etapa in ('as cidades repetidas', 'a população conferida na fonte',
                      'os pontos no mapa'):
            self.assertIn(etapa, saida, f'{etapa!r} ficou de fora da primeira subida')

    def test_e_nao_fazem_nada_quando_nao_ha_o_que_fazer(self):
        """Entrar sempre não pode custar trabalho à toa: sem sinal, cada uma diz
        "nada a fazer" e sai — sem baixar a fonte."""
        _, saida = PreparoDoCatalogoTest._rodar(self)
        depois = saida[saida.index('as cidades repetidas'):]
        self.assertEqual(depois.count('nada a fazer.'), 3,
                         f'alguma conferência foi trabalhar sem precisar:\n{depois}')


class BarraDoPreparoTest(TestCase):
    """A BARRA DA LATERAL é a única janela que sobrou para acompanhar.

    Os botões saíram, então o trabalho não nasce mais de um clique — e, sem
    barra, quem abre o sistema no meio das horas do planeta não tem como saber
    que as cidades do mundo estão entrando. Em produção isso atravessa
    processos porque o canal é o Redis.
    """

    def test_cada_etapa_aparece_na_barra_e_o_fim_tambem(self):
        eventos = []

        def anotar(job_id, kind, label, done, total, status='running', **e):
            eventos.append((job_id, label, done, total, status))

        with patch('dashboard.jobs.publicar_progresso', anotar), \
             patch.object(preparo, 'call_command', lambda *a, **k: None):
            call_command('preparar_catalogo_de_lugares', stdout=StringIO(), stderr=StringIO())

        self.assertTrue(eventos, 'nada foi publicado na barra')
        ids = {e[0] for e in eventos}
        self.assertEqual(len(ids), 1, f'um trabalho só, um id só — vieram {ids}')
        # O rótulo é curto e diz a ETAPA: a barra corta em ~130px, e um prefixo
        # comum comeria justamente a parte que muda.
        self.assertIn('Os países', [e[1] for e in eventos])
        self.assertTrue(all(len(e[1]) < 40 for e in eventos), eventos)
        self.assertEqual(eventos[-1][4], 'done', 'a barra ficaria girando para sempre')
        # E o progresso anda: a primeira etapa em 0, a última no total.
        self.assertEqual(eventos[0][2], 0)
        self.assertEqual(eventos[-1][2], eventos[-1][3])

    def test_a_barra_nunca_derruba_o_preparo(self):
        """Sem Redis, sem canal, com o dashboard quebrado: o catálogo continua
        sendo preenchido."""
        def explodir(*a, **k):
            raise RuntimeError('sem canal')

        chamadas = []
        with patch('dashboard.jobs.publicar_progresso', explodir), \
             patch.object(preparo, 'call_command', lambda nome, *a, **k: chamadas.append(nome)):
            call_command('preparar_catalogo_de_lugares', stdout=StringIO(), stderr=StringIO())
        self.assertIn('nomes_em_portugues', chamadas)

    def test_o_planeta_publica_a_regua_fina(self):
        """A etapa de horas precisa de progresso país a país — a barra parada
        por horas é indistinguível de barra travada."""
        from unittest.mock import patch as p2

        from .management.commands.importar_cidades_do_mundo import Command
        eventos = []
        cmd = Command()
        with p2('dashboard.jobs.publicar_progresso',
                lambda *a, **k: eventos.append(a)):
            cmd._barra()(370, 1000)
        self.assertEqual(len(eventos), 1)
        self.assertEqual(eventos[0][0], preparo.Command.JOB_ID, 'a barra do planeta é a mesma do preparo')
        self.assertEqual(eventos[0][2], 'As cidades do mundo inteiro')

    def test_status_nao_baixa_nada_e_diz_o_que_falta(self):
        saida = StringIO()
        chamadas = []
        with patch.object(preparo, 'call_command', lambda nome, *a, **k: chamadas.append(nome)):
            call_command('preparar_catalogo_de_lugares', status=True, stdout=saida, stderr=saida)
        self.assertEqual(chamadas, [], '--status não pode baixar nem gravar nada')
        texto = saida.getvalue()
        self.assertIn('planeta: FALTA', texto)
        self.assertIn('pendente:', texto)


class PrimeiraSubidaDeUmServidorNOVOTest(TestCase):
    """O SERVIDOR SOBE COM O BANCO VAZIO E TEM DE ACABAR COM TUDO PRONTO.

    A pergunta que este teste responde é a do deploy: subindo o código num
    servidor novo, o catálogo termina a PRIMEIRA subida com os pontos no mapa
    preenchidos — ou só na segunda?

    A migração `0156_ponto_no_mapa` apenas CRIA as colunas, vazias; quem as
    preenche é este preparo, chamado pelo `entrypoint.sh` em segundo plano. E
    ele precisa fazer isso na mesma execução em que as cidades entram.

    Aqui as importações são dublês que inserem um catálogo pequeno — é o que a
    subida de verdade faz, só que em segundos em vez de horas.
    """

    def _fonte_falsa(self):
        """Duas linhas do GeoNames, no formato que o importador entrega."""
        def linha(nome, lat, lon):
            c = [''] * 19
            c[1] = c[2] = nome
            c[4], c[5] = str(lat), str(lon)
            c[6], c[7] = 'P', 'PPL'
            c[8] = 'BR'
            c[14] = '1500000'
            return c
        return [linha('Porto Alegre', -30.03306, -51.23), linha('Pelotas', -31.77194, -52.3425)]

    def test_os_pontos_no_mapa_saem_na_MESMA_subida_que_enche_o_catalogo(self):
        from unittest.mock import patch

        from .management.commands import importar_cidades_do_mundo as importador
        from .models import ConfigContinent

        def importar(nome, *a, **k):
            """O dublê das importações: insere o que a subida de verdade traria."""
            # `get_or_create` porque a importação de cidades é chamada DUAS vezes
            # na subida (os países vazios e, depois, o planeta) — como na de
            # verdade, que só insere o que falta.
            if nome == 'importar_paises':
                cont, _ = ConfigContinent.objects.get_or_create(name='Américas')
                ConfigCountry.objects.get_or_create(name='Brasil', code='BR', continent=cont)
            elif nome == 'importar_cidades_do_mundo':
                pais = ConfigCountry.objects.get(code='BR')
                estado, _ = ConfigState.objects.get_or_create(country=pais,
                                                              name='Rio Grande do Sul', code='RS')
                for nome_da_cidade, lat, lon in (('Porto Alegre', -30.03306, -51.23),
                                                 ('Pelotas', -31.77194, -52.3425)):
                    ConfigCity.objects.get_or_create(state=estado, name=nome_da_cidade,
                                                     defaults={'latitude': lat, 'longitude': lon})

        with patch.object(preparo, 'call_command', importar), \
             patch.object(importador.Command, '_linhas', lambda s, fonte: iter(self._fonte_falsa())):
            call_command('preparar_catalogo_de_lugares', stdout=StringIO(), stderr=StringIO())

        estado = ConfigState.objects.get(name='Rio Grande do Sul')
        pais = ConfigCountry.objects.get(code='BR')
        continente = ConfigContinent.objects.get(name='Américas')
        for lugar, rotulo in ((estado, 'o estado'), (pais, 'o país'), (continente, 'o continente')):
            self.assertIsNotNone(lugar.latitude, f'{rotulo} ficou sem ponto na primeira subida')
            self.assertIsNotNone(lugar.zoom, f'{rotulo} ficou sem zoom na primeira subida')
        self.assertAlmostEqual(estado.latitude, -30.9, places=0)

    def test_e_a_cidade_SEM_coordenada_ganha_a_sua_na_mesma_subida(self):
        """O caso do servidor que JÁ TEM catálogo: as cidades antigas entram
        sem coordenada, e é nesta subida que elas a recebem."""
        from unittest.mock import patch

        from .management.commands import importar_cidades_do_mundo as importador
        from .models import ConfigContinent

        cont = ConfigContinent.objects.create(name='Américas')
        pais = ConfigCountry.objects.create(name='Brasil', code='BR', continent=cont)
        estado = ConfigState.objects.create(country=pais, name='Rio Grande do Sul', code='RS')
        antiga = ConfigCity.objects.create(state=estado, name='Porto Alegre')   # sem coordenada

        with patch.object(preparo, 'call_command', lambda *a, **k: None), \
             patch.object(importador.Command, '_linhas', lambda s, fonte: iter(self._fonte_falsa())):
            call_command('preparar_catalogo_de_lugares', stdout=StringIO(), stderr=StringIO())

        antiga.refresh_from_db()
        self.assertEqual((antiga.latitude, antiga.longitude), (-30.03306, -51.23))
