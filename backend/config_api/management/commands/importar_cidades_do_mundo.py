"""AS CIDADES QUE FALTAM NO CATÁLOGO.

O catálogo de cidades nasceu do `countriesnow`, e ele é desigual: o Brasil está
completo (5.571 de 5.570 municípios), os Estados Unidos também, mas a França
tem 8.910 de ~35 mil comunas, a Argentina 963 de ~2.300, a Alemanha 7.100 de
~10.800. Quem vende uma cidade pequena — e é disso que vive uma agência —
esbarra na cidade que não existe no sistema.

Este comando traz do GeoNames as que faltam.

    python manage.py importar_cidades_do_mundo --conferir
    python manage.py importar_cidades_do_mundo --so FR,AR,DE
    python manage.py importar_cidades_do_mundo

O QUE ELE **NÃO** FAZ — e é o que permite rodá-lo com o sistema em uso: não
renomeia, não move e **não apaga** cidade nenhuma. Só INSERE o que não existe.
São treze chaves estrangeiras apontando para o catálogo (dias de roteiro,
hotéis, listas de passageiros); nenhuma delas é tocada aqui, e nenhuma cidade
que um roteiro usa muda de id.

AS FONTES, e por que a escolha importa

  · `cities500` (13 MB, ~200 mil) — **o padrão**. Toda cidade com mais de 500
    habitantes no mundo. É o ponto em que o catálogo fica útil de verdade sem
    virar um problema de desempenho: a busca varre a tabela a cada tecla.
  · `cities1000`, `cities5000`, `cities15000` — cortes maiores, para uma
    passada rápida.
  · `allCountries` (400 MB, ~4,8 milhões de povoados) — o planeta inteiro,
    incluindo vilarejo sem população registrada. **Multiplicaria o catálogo por
    trinta**, e a busca por lugar (que hoje leva 55 ms) passaria a levar
    segundos em toda tela que usa lugar. Existe aqui, mas o caminho sensato é
    usá-lo com `--so` nos países que a agência realmente vende.

ONDE A CIDADE ENTRA

Cada linha do GeoNames traz o país (sigla ISO) e o código da divisão; o
`admin1CodesASCII` transforma esse código no nome do estado, e é por ele que a
cidade encontra o estado daqui. Estado que não existe no catálogo faz a cidade
ser **pulada** — a não ser com `--criar-estados`, que o cria. Preferir pular é
deliberado: cidade pendurada no estado errado é pior que cidade faltando,
porque ninguém percebe.
"""
import collections
import io
import zipfile

from django.core.management.base import BaseCommand
from django.db import transaction

from config_api.models import ConfigCity, ConfigCountry, ConfigState
from config_api.nomesDeLugar import casar_estado
from config_api.nomesEmPortugues import (em_portugues_na_criacao, mapa_para_quem_importa,
                                         sem_o_envelope)
from config_api.textsearch import normalize_text

GEONAMES = 'https://download.geonames.org/export/dump'

#: Códigos de "lugar habitado" do GeoNames. PPLX é bairro, PPLL é povoado sem
#: administração, PPLA* são capitais de divisão. Fora daqui ficam montanha,
#: rio, fazenda e ruína — que não são cidade.
#: Quantas linhas tem o `allCountries` (medido: 13.464.117). Serve só para a
#: barra andar enquanto o arquivo é separado — errar um pouco aqui atrasa ou
#: adianta a porcentagem, não quebra nada.
LINHAS_DO_ARQUIVO = 13_500_000

CODIGOS_DE_CIDADE = {
    'PPL', 'PPLA', 'PPLA2', 'PPLA3', 'PPLA4', 'PPLA5', 'PPLC', 'PPLG', 'PPLS', 'PPLX', 'PPLL',
}


class Command(BaseCommand):
    help = 'Traz do GeoNames as cidades que faltam no catálogo. Só insere; nunca altera nem apaga.'

    def add_arguments(self, p):
        p.add_argument('--fonte', default='cities500',
                       help='cities500 (padrão), cities1000, cities5000, cities15000 ou allCountries.')
        p.add_argument('--so', default='', help='Só estes países (siglas ISO separadas por vírgula).')
        p.add_argument('--criar-estados', action='store_true',
                       help='Cria o estado quando ele não existe (em vez de pular a cidade).')
        p.add_argument('--conferir', action='store_true',
                       help='Só o relatório do que falta, sem gravar nada.')
        p.add_argument('--limite', type=int, default=0,
                       help='Para depois de N cidades novas (para experimentar).')
        p.add_argument('--planeta', action='store_true',
                       help='O arquivo completo, país a país (o jeito de trazer o mundo inteiro).')
        p.add_argument('--painel', action='store_true',
                       help='Publica o andamento na barra lateral do sistema (usado pelo preparo).')

    def _barra(self):
        """A régua fina do planeta na barra da lateral.

        A etapa leva HORAS e não nasce de um clique — ela roda no
        `entrypoint.sh` quando o sistema sobe. Sem isto, quem abre o sistema no
        meio não tem como saber que as cidades do mundo estão entrando; com
        isto, vê a mesma barra de qualquer importação, andando país a país.

        O trabalho é o mesmo do preparo, então o id é o dele: duas barras para
        um trabalho só seria pior que nenhuma.
        """
        from .preparar_catalogo_de_lugares import Command as Preparo

        def progresso(feito, total):
            try:
                from dashboard.jobs import publicar_progresso
                publicar_progresso(Preparo.JOB_ID, 'catalogo_lugares',
                                   'As cidades do mundo inteiro', feito, total)
            except Exception:      # noqa: BLE001 — barra é conforto, não função
                pass
        return progresso

    # ── infra ────────────────────────────────────────────────────────────────
    def _baixar(self, url, binario=False, tentativas=4):
        """Baixa, e TENTA DE NOVO quando a rede tropeça.

        O GeoNames recusa conexão de vez em quando, e a importação leva
        minutos: perder tudo por um tropeço de um segundo no meio do caminho é
        o tipo de falha que faz alguém desistir de rodar o comando. Quatro
        tentativas, esperando um pouco mais a cada vez.
        """
        import time

        import requests
        self.stdout.write(f'  baixando {url.split("/")[-1]}…')
        for tentativa in range(1, tentativas + 1):
            try:
                r = requests.get(url, timeout=600, stream=binario,
                                 headers={'User-Agent': 'UneWorld/1.0 (catalogo de lugares)'})
                r.raise_for_status()
                return r.content if binario else r.text
            except requests.RequestException as e:
                if tentativa == tentativas:
                    raise
                espera = 5 * tentativa
                self.stdout.write(self.style.WARNING(
                    f'  {type(e).__name__} — tentando de novo em {espera}s '
                    f'({tentativa}/{tentativas - 1})'))
                time.sleep(espera)

    def _linhas(self, fonte):
        """As linhas do arquivo do GeoNames, uma lista de colunas por vez.

        O arquivo grande vai para o disco antes de ser lido: 400 MB na memória
        de um servidor que está atendendo gente é um jeito de derrubá-lo."""
        import os
        import tempfile
        dados = self._baixar(f'{GEONAMES}/{fonte}.zip', binario=True)
        caminho = tempfile.mkstemp(suffix='.zip')[1]
        try:
            with open(caminho, 'wb') as fh:
                fh.write(dados)
            del dados
            with zipfile.ZipFile(caminho) as z:
                with z.open(f'{fonte}.txt') as fh:
                    for linha in io.TextIOWrapper(fh, encoding='utf-8'):
                        cols = linha.rstrip('\n').split('\t')
                        if len(cols) >= 12:
                            yield cols
        finally:
            os.unlink(caminho)

    def _nome_do_estado(self, sigla, bruto):
        """Com que nome o estado novo nasce.

        Primeiro o mapa, que sabe traduzir ("Bavaria" → "Baviera"). Não
        sabendo, tira-se ao menos a EMBALAGEM inglesa ("Nairobi County" →
        "Nairobi"): o servidor pode criar um estado que não existe no mapa —
        o mapa nasceu do catálogo de quem o gerou —, e esse estado não pode
        ficar com uma palavra em inglês no meio do cadastro para sempre.
        """
        novo = em_portugues_na_criacao(self._pt_estados, sigla, bruto)
        if novo != bruto:
            return novo
        return sem_o_envelope(bruto) or bruto

    def _criar_estado(self, sigla, div, divisoes, paises, do_pais, criar_estados):
        """O estado que falta, criado na hora — ou None, e a cidade é pulada.

        É a MESMA regra do outro caminho (ver `handle`), escrita uma vez só: o
        nome vem da divisão do GeoNames (cru, não normalizado), já traduzido
        pelo mapa; território de divisão única empresta o nome do país; e a
        criação é `get_or_create`, porque dois caminhos podem chegar ao mesmo
        nome e um erro de integridade aqui derrubaria a importação inteira.
        """
        if not criar_estados:
            return None
        pais = paises.get(sigla)
        if pais is None:
            return None
        nome = divisoes.get(f'{sigla}.{div}', '')
        if not nome:
            # Território de divisão única (Aruba, Curaçao, Gibraltar…): o
            # GeoNames não nomeia a divisão. Vale só onde o país não tem
            # estado nenhum ou tem um só — no Brasil, divisão desconhecida
            # continua sendo cidade pulada.
            if len({getattr(x, "id", None) for x in do_pais.values()}) > 1:
                return None
            nome = self._pt_paises.get(sigla) or pais.name
        bruto = self._divisoes_cruas.get(f'{sigla}.{div}') or nome
        estado, _ = ConfigState.objects.get_or_create(
            country=pais, name=self._nome_do_estado(sigla, bruto)[:100])
        # Guardado pelos DOIS nomes: o da fonte e o que ele recebeu (podem
        # diferir, porque o mapa traduz na hora de criar).
        for chave in (normalize_text(estado.name), normalize_text(bruto), normalize_text(nome)):
            if chave:
                do_pais[chave] = estado
        return estado

    def _mapa_de_divisoes(self):
        """'BR.27' → 'sao paulo'. E guarda 'São Paulo' em `_divisoes_cruas`.

        São dois usos e eles pedem formas diferentes, de um download só. Para
        CASAR o estado do GeoNames com o do catálogo vale o normalizado, que é
        como `casar_estado` compara. Para CRIAR o estado vale o nome como ele é
        escrito — sem isto, `--criar-estados` deixava no cadastro estados
        chamados "prague" e "south moravian region", em minúsculas e sem
        acento, que é a forma de comparar e não a de mostrar a alguém.
        """
        mapa = {}
        self._divisoes_cruas = {}
        for linha in self._baixar(f'{GEONAMES}/admin1CodesASCII.txt').splitlines():
            cols = linha.split('\t')
            if len(cols) >= 3:
                mapa[cols[0]] = normalize_text(cols[2] or cols[1])
                self._divisoes_cruas[cols[0]] = cols[1] or cols[2]
        return mapa

    # ── o planeta, país a país ───────────────────────────────────────────────
    def importar_planeta(self, so=(), criar_estados=False, progresso=None):
        """O arquivo completo do GeoNames — 5,1 milhões de lugares habitados.

        Não dá para fazer isso numa passada só: o conjunto do "que já existe"
        precisaria das 5 milhões de chaves na memória, e um servidor que está
        atendendo gente não tem um giga sobrando para isso.

        Então o arquivo é baixado UMA vez, separado em um balde por país no
        disco (que é barato), e cada país é processado sozinho: carrega as
        cidades DAQUELE país, insere as que faltam, esquece tudo e passa para o
        próximo. A memória fica do tamanho do maior país (a China, com 881 mil)
        e não do mundo.

        `progresso(feito, 1000)` anda numa régua de mil passos, e não de país em
        país: só a separação do arquivo leva uns dez minutos, e uma barra parada
        em 0% por dez minutos é indistinguível de uma barra travada. A leitura
        do arquivo ocupa os primeiros 20%%; os países, o resto.
        """
        import os
        import shutil
        import tempfile

        divisoes = self._mapa_de_divisoes()
        paises = {(c.code or '').upper(): c for c in ConfigCountry.objects.exclude(code='')}
        pasta = tempfile.mkdtemp(prefix='uneworld-geonames-')
        try:
            # 1. baixa e separa por país
            self.stdout.write('  separando o arquivo por país…')
            abertos = {}
            lidas = 0
            try:
                for cols in self._linhas('allCountries'):
                    lidas += 1
                    if progresso and lidas % 200000 == 0:
                        progresso(min(int(lidas / LINHAS_DO_ARQUIVO * 200), 199), 1000)
                    if cols[6] != 'P' or cols[7] not in CODIGOS_DE_CIDADE:
                        continue
                    sigla = (cols[8] or '').upper()
                    if sigla not in paises or (so and sigla not in so):
                        continue
                    fh = abertos.get(sigla)
                    if fh is None:
                        fh = abertos[sigla] = open(os.path.join(pasta, f'{sigla}.txt'), 'w', encoding='utf-8')
                    fh.write('\t'.join((cols[1], cols[2], cols[4], cols[5], cols[10], cols[14])) + '\n')
            finally:
                for fh in abertos.values():
                    fh.close()

            siglas = sorted(abertos)
            self.stdout.write(f'  {len(siglas)} países para percorrer.')
            total_novas = total_pulou = 0
            for i, sigla in enumerate(siglas, 1):
                novas, pulou = self._um_pais(sigla, os.path.join(pasta, f'{sigla}.txt'),
                                             divisoes, paises, criar_estados)
                total_novas += novas
                total_pulou += pulou
                self.stdout.write(f'  [{i}/{len(siglas)}] {sigla}: +{novas}')
                if progresso:
                    progresso(200 + int(i / len(siglas) * 780), 1000)
            return total_novas, total_pulou
        finally:
            shutil.rmtree(pasta, ignore_errors=True)

    def _um_pais(self, sigla, caminho, divisoes, paises, criar_estados):
        """Um país por vez: carrega o que ele já tem, insere o que falta.

        `criar_estados` vale AQUI TAMBÉM. Ele chegava a esta função e não era
        usado: no caminho do planeta, cidade cujo estado não existe era pulada
        — e são muitas. No catálogo deste projeto foram **721.482 cidades**
        perdidas assim, países inteiros sem uma linha. Quem pede o planeta está
        pedindo o mundo; o estado que falta faz parte do pedido.
        """
        do_pais = {}
        for s in ConfigState.objects.filter(country__code=sigla).select_related('country'):
            do_pais[normalize_text(s.name)] = s
        from config_api.models import ConfigPlaceName
        for nome_ascii, estado_id in (ConfigPlaceName.objects.filter(state__country__code=sigla)
                                      .values_list('name_ascii', 'state_id')):
            do_pais.setdefault(nome_ascii, ConfigState(id=estado_id))

        existentes = set()
        for estado, nome in (ConfigCity.objects.filter(state__country__code=sigla)
                             .values_list('state__name_ascii', 'name_ascii').iterator(chunk_size=10000)):
            existentes.add((estado or '', nome))

        novas = pulou = 0
        lote = []
        with open(caminho, encoding='utf-8') as fh:
            for linha in fh:
                nome, ascii_, lat, lon, div, pop = linha.rstrip('\n').split('\t')
                estado = casar_estado(divisoes.get(f'{sigla}.{div}', ''), do_pais)
                if estado is None:
                    estado = self._criar_estado(sigla, div, divisoes, paises, do_pais,
                                                criar_estados)
                    if estado is None:
                        pulou += 1
                        continue
                if not getattr(estado, 'name', ''):
                    estado = ConfigState.objects.get(id=estado.id)
                    do_pais[normalize_text(estado.name)] = estado
                chave_estado = normalize_text(estado.name)
                if ((chave_estado, normalize_text(nome)) in existentes
                        or (chave_estado, normalize_text(ascii_)) in existentes):
                    continue
                existentes.add((chave_estado, normalize_text(nome)))
                # NASCE EM PORTUGUÊS quando o mapa conhece a cidade: o catálogo
                # já está em português, e cidade nova em inglês seria um remendo
                # visível (ver `nomesEmPortugues.mapa_para_quem_importa`).
                cidade = ConfigCity(state=estado, name=em_portugues_na_criacao(
                    self._pt_cidades, sigla, nome.strip(), estado.name)[:150])
                cidade.name_ascii = normalize_text(cidade.name)
                try:
                    cidade.latitude, cidade.longitude = float(lat), float(lon)
                except (TypeError, ValueError):
                    pass
                # A população vem de graça na mesma linha, e é ela que faz
                # "munique" achar Munich e não um povoado espanhol homônimo.
                cidade.populacao = int(pop) if pop.isdigit() else 0
                lote.append(cidade)
                novas += 1
                if len(lote) >= 2000:
                    with transaction.atomic():
                        ConfigCity.objects.bulk_create(lote, batch_size=1000, ignore_conflicts=True)
                    lote = []
        if lote:
            with transaction.atomic():
                ConfigCity.objects.bulk_create(lote, batch_size=1000, ignore_conflicts=True)
        return novas, pulou

    # ── o trabalho ───────────────────────────────────────────────────────────
    def handle(self, *a, **o):
        # O mapa de nomes em português, lido UMA vez (ver
        # `nomesEmPortugues.mapa_para_quem_importa`): é o que faz a cidade nova
        # nascer "Praga" em vez de "Prague" num catálogo já em português.
        self._pt_paises, self._pt_estados, self._pt_cidades = mapa_para_quem_importa()
        # O nome CRU da divisão sai do mesmo download do mapa de divisões (ver
        # `_mapa_de_divisoes`): o normalizado serve para casar, o cru para criar.
        self._divisoes_cruas = {}
        so = tuple(s.strip().upper() for s in (o['so'] or '').split(',') if s.strip())
        fonte = o['fonte']
        conferir = o['conferir']
        if o['planeta'] and not conferir:
            antes = ConfigCity.objects.count()
            novas, pulou = self.importar_planeta(so, o['criar_estados'],
                                                 progresso=self._barra() if o['painel'] else None)
            self.stdout.write(self.style.SUCCESS(
                f'  {novas} cidades novas ({pulou} puladas por estado) — '
                f'catálogo de {antes} para {ConfigCity.objects.count()}.'))
            return
        divisoes = self._mapa_de_divisoes()

        # O catálogo na memória: uma consulta contra 138 mil idas ao banco.
        paises = {(c.code or '').upper(): c for c in ConfigCountry.objects.exclude(code='')}
        estados = {}
        for s in ConfigState.objects.select_related('country').iterator(chunk_size=2000):
            estados.setdefault((s.country.code or '').upper(), {})[normalize_text(s.name)] = s
        # OS OUTROS NOMES DO ESTADO TAMBÉM ENCONTRAM. O catálogo guarda
        # "Bavaria" e o GeoNames chama de "Bayern"; sem isto, toda cidade da
        # Baviera seria pulada por "estado que não existe" — ou, pior, criaria
        # um estado repetido ao lado do que já está lá.
        from config_api.models import ConfigPlaceName
        for sigla, nome_ascii, estado_id in (ConfigPlaceName.objects.exclude(state=None)
                                             .values_list('state__country__code', 'name_ascii', 'state_id')
                                             .iterator(chunk_size=5000)):
            do_pais = estados.get((sigla or '').upper())
            if do_pais is not None and nome_ascii not in do_pais:
                do_pais[nome_ascii] = ConfigState(id=estado_id)
        # O QUE JÁ EXISTE, em memória — e SÓ dos países pedidos.
        #
        # Sem o recorte por país, importar a Argentina carregaria as 5 milhões
        # de cidades do catálogo inteiro num conjunto Python: mais de um giga de
        # RAM, num servidor que está atendendo gente. Com `--so`, o conjunto
        # é do tamanho daquele país. É o que torna a importação do planeta
        # possível país a país, que é como ela deve ser feita.
        de_quem = ConfigCity.objects.values_list(
            'state__country__code', 'state__name_ascii', 'name_ascii')
        if so:
            de_quem = de_quem.filter(state__country__code__in=so)
        existentes = set()
        for pais, estado, nome in de_quem.iterator(chunk_size=10000):
            existentes.add(((pais or '').upper(), estado or '', nome))

        # Quantos estados DE VERDADE cada país tem. O `do_pais` acima também
        # guarda os apelidos dos estados, então contar por ele daria número
        # inflado — e é este número que decide o caso do território de divisão
        # única (ver abaixo).
        estados_reais = collections.Counter(
            (sigla or '').upper() for sigla in
            ConfigState.objects.values_list('country__code', flat=True))

        antes = ConfigCity.objects.count()
        novas = sem_estado = ja_tinha = 0
        por_pais = {}
        lote = []

        def gravar(lote):
            """Em lote e sem signal: são dezenas de milhares de linhas, e o log
            do sistema é para o que alguém faz, não para uma importação."""
            if lote and not conferir:
                with transaction.atomic():
                    ConfigCity.objects.bulk_create(lote, batch_size=1000, ignore_conflicts=True)

        for cols in self._linhas(fonte):
            nome, ascii_, sigla, div, classe, codigo = cols[1], cols[2], cols[8], cols[10], cols[6], cols[7]
            if classe != 'P' or codigo not in CODIGOS_DE_CIDADE:
                continue
            sigla = (sigla or '').upper()
            if (so and sigla not in so) or sigla not in paises:
                continue
            do_pais = estados.get(sigla) or {}
            nome_do_estado = divisoes.get(f'{sigla}.{div}', '')
            # TERRITÓRIO DE DIVISÃO ÚNICA: o estado se chama como o país.
            #
            # Aruba, Curaçao, Gibraltar, Ilhas Cayman, Vaticano, Turks e
            # Caicos, Ilhas Virgens Britânicas, Sint Maarten, Malvinas, Niue —
            # nesses o GeoNames marca a divisão como '00' (ou deixa em branco)
            # e o `admin1CodesASCII` não lhe dá nome nenhum. Sem nome de
            # divisão, toda cidade deles era pulada — para sempre, por mais
            # vezes que alguém rodasse a importação. Era por isso que 64 países
            # do catálogo não tinham cidade nenhuma.
            #
            # A condição é estreita de propósito: vale só onde o país tem no
            # máximo UM estado. No Brasil, uma linha com divisão desconhecida
            # continua sendo pulada — criar um estado "Brasil" ao lado dos 27
            # seria estrago pior que a cidade faltando.
            if not nome_do_estado and estados_reais[sigla] <= 1:
                # O nome do país JÁ EM PORTUGUÊS: as cidades entram antes da
                # tradução, e sem isto a instalação nova ficava com um estado
                # chamado "ilha da Curação" para sempre.
                nome_do_estado = self._pt_paises.get(sigla) or paises[sigla].name
            estado = casar_estado(nome_do_estado, do_pais)
            if not estado:
                if not (o['criar_estados'] and nome_do_estado):
                    sem_estado += 1
                    continue
                if conferir:
                    sem_estado += 1
                    continue
                # O NOME da divisão, nunca o CÓDIGO dela. `cols[10]` é '88',
                # 'HEA', '00' — e era ele que virava o nome do estado, deixando
                # no cadastro estados chamados "88" e "HEA".
                bruto = self._divisoes_cruas.get(f'{sigla}.{div}') or nome_do_estado
                nome_novo = self._nome_do_estado(sigla, bruto)[:100]
                # `get_or_create` e não `create`: dois caminhos podem chegar ao
                # mesmo nome de estado (o nome da fonte e o nome em português
                # apontando para a mesma divisão), e um erro de integridade aqui
                # derrubaria a importação inteira — no PostgreSQL ele ainda
                # aborta a transação e leva junto o lote de cidades.
                estado, _ = ConfigState.objects.get_or_create(
                    country=paises[sigla], name=nome_novo)
                # O ESTADO FICA GUARDADO PELOS DOIS NOMES: o que a fonte usa e o
                # que ele recebeu. Eles podem ser diferentes — o mapa de nomes
                # em português batiza "Prague" como "Praga" na hora de criar —, e
                # a próxima cidade da mesma divisão chega perguntando pelo nome
                # DA FONTE. Guardando só o nome novo, a pergunta não achava nada
                # e o comando tentava criar o estado outra vez: numa instalação
                # do zero isso parava a importação inteira com
                # "UNIQUE constraint failed: configstate.country_id, name" —
                # 249 países criados e ZERO cidades.
                for chave in (normalize_text(estado.name), normalize_text(bruto),
                              normalize_text(nome_do_estado)):
                    if chave:
                        do_pais[chave] = estado
                estados.setdefault(sigla, do_pais)
                estados_reais[sigla] += 1

            # O estado pode ter vindo do mapa de apelidos (só com o id): buscar
            # o nome dele agora, uma vez, é o que fecha a chave de comparação.
            if not getattr(estado, 'name', ''):
                estado = ConfigState.objects.select_related('country').get(id=estado.id)
                do_pais[nome_do_estado] = estado
            chave = (sigla, normalize_text(estado.name), normalize_text(nome))
            chave_ascii = (sigla, normalize_text(estado.name), normalize_text(ascii_))
            if chave in existentes or chave_ascii in existentes:
                ja_tinha += 1
                continue
            existentes.add(chave)
            novas += 1
            por_pais[sigla] = por_pais.get(sigla, 0) + 1
            if not conferir:
                cidade = ConfigCity(state=estado, name=em_portugues_na_criacao(
                    self._pt_cidades, sigla, nome.strip(), estado.name)[:150])
                cidade.name_ascii = normalize_text(cidade.name)
                # A coordenada vem de graça na mesma linha, e é ela que põe a
                # cidade no mapa do roteiro sem precisar perguntar a ninguém. A
                # população, ao lado, é o desempate da busca.
                try:
                    cidade.latitude, cidade.longitude = float(cols[4]), float(cols[5])
                except (TypeError, ValueError):
                    pass
                cidade.populacao = int(cols[14]) if len(cols) > 14 and cols[14].isdigit() else 0
                lote.append(cidade)
                if len(lote) >= 2000:
                    gravar(lote); lote = []
            if o['limite'] and novas >= o['limite']:
                break
        gravar(lote)

        self.stdout.write('')
        self.stdout.write(self.style.MIGRATE_HEADING('Resultado'))
        self.stdout.write(f'  cidades no catálogo antes: {antes}')
        self.stdout.write(f'  já existiam: {ja_tinha}')
        self.stdout.write(f'  sem estado correspondente (puladas): {sem_estado}')
        maiores = sorted(por_pais.items(), key=lambda x: -x[1])[:12]
        if maiores:
            self.stdout.write('  onde mais falta: ' + ', '.join(f'{k} {v}' for k, v in maiores))
        if conferir:
            self.stdout.write(self.style.WARNING(f'  FALTAM {novas} cidades (nada foi gravado).'))
        else:
            self.stdout.write(self.style.SUCCESS(
                f'  {novas} cidades novas — catálogo agora com {ConfigCity.objects.count()}.'))
