"""OS OUTROS NOMES DOS LUGARES, BAIXADOS DA INTERNET.

O catálogo tem um nome por lugar, na língua da fonte: "Munich", "Bavaria",
"Netherlands". Quem trabalha aqui escreve "Munique", "Baviera", "Holanda" — e
não achava nada. Este comando vai buscar os nomes alternativos de graça, em
fontes públicas, e os acrescenta ao catálogo.

    python manage.py importar_nomes_de_lugares --paises
    python manage.py importar_nomes_de_lugares --cidades
    python manage.py importar_nomes_de_lugares --estados --so BR,IT,PT,ES,FR

O QUE ELE **NÃO** FAZ, e isto é o ponto mais importante deste arquivo: ele não
cria, não renomeia, não move e não apaga NENHUM país, estado ou cidade. Ele só
insere linhas em `ConfigPlaceName`. São treze chaves estrangeiras apontando
para o catálogo (dias de roteiro, hotéis, listas de passageiros, trechos
terrestres…) e todas continuam apontando para as mesmas linhas, com os mesmos
ids. Rodar este comando não pode fazer um roteiro perder a cidade dele.

AS FONTES

  · países  — `mledoze/countries` (o mesmo de onde o catálogo já nasceu): traz
    o nome oficial, as grafias alternativas e as traduções em uma dúzia de
    línguas. 250 linhas, um arquivo de 130 kB.
  · cidades — GeoNames `cities500` (toda cidade com mais de 500 habitantes,
    ~200 mil — praticamente o catálogo inteiro): a coluna `alternatenames` é
    exatamente o que se quer, e o arquivo tem 13 MB. `--fonte cities15000`
    (3 MB) pega só as grandes, quando se quer uma passada rápida.
  · estados — `alternateNamesV2` (195 MB), filtrado pelos ~4 mil identificadores
    de divisão que o `admin1CodesASCII` dá. É UM download em vez de 250 arquivos
    por país (que passariam de 1 GB), e vem com o IDIOMA de cada nome, então dá
    para ficar só com o que alguém digita aqui. `--so BR,IT` limita a alguns
    países, mas o normal é rodar sem limite: o arquivo é o mesmo.

COMO UM NOME ACHA O LUGAR CERTO

Casar pelo nome é o que pode dar errado: existem 6.376 pares (país, nome) com
mais de uma cidade. Por isso o casamento usa o ESTADO como desempate — o código
de divisão do GeoNames vira nome de estado por `admin1CodesASCII.txt`, e o nome
do estado tem de bater com o nosso. Continuou ambíguo? O lugar é PULADO. Um
nome a menos é um incômodo; um nome no lugar errado é uma cidade achada por
engano no meio de um roteiro.
"""
import io
import zipfile

from django.core.management.base import BaseCommand

from config_api.models import ConfigCity, ConfigCountry, ConfigState
from config_api.nomesDeLugar import acrescentar_varios, casar_estado
from config_api.textsearch import normalize_text

GEONAMES = 'https://download.geonames.org/export/dump'
#: O mesmo arquivo em dois endereços — o `raw.githubusercontent` devolve 503
#: quando está congestionado, e a etapa inteira se perde por causa disso.
PAISES_JSON = 'https://raw.githubusercontent.com/mledoze/countries/master/dist/countries.json'
PAISES_JSON_ESPELHO = 'https://cdn.jsdelivr.net/gh/mledoze/countries@master/dist/countries.json'

#: As traduções que valem a pena. Guardar chinês e russo em alfabeto próprio não
#: ajuda quem digita aqui, e gastaria o teto de nomes por lugar.
IDIOMAS = ['por', 'spa', 'eng', 'ita', 'fra', 'deu', 'nld']


def _latino(texto):
    """Só nomes que alguém consegue DIGITAR aqui.

    O GeoNames traz a mesma cidade em árabe, chinês, cirílico e coreano. Não é
    lixo — é inútil para quem escreve num teclado brasileiro, e cada um desses
    ocuparia uma das doze vagas de nome do lugar."""
    t = str(texto or '').strip()
    if not t or '://' in t:
        return ''
    letras = [c for c in t if c.isalpha()]
    if not letras:
        return ''
    # `normalize_text` tira acento; o que sobra tem de ser ASCII para o nome ser
    # de alfabeto latino.
    if not normalize_text(''.join(letras)).isascii():
        return ''
    return t


class Command(BaseCommand):
    help = 'Baixa nomes alternativos de países, estados e cidades e os acrescenta ao catálogo.'

    def add_arguments(self, p):
        p.add_argument('--paises', action='store_true', help='Traduções e grafias dos países.')
        p.add_argument('--estados', action='store_true', help='Nomes das divisões (exige --so).')
        p.add_argument('--cidades', action='store_true', help='Nomes das cidades acima de 15 mil habitantes.')
        p.add_argument('--so', default='', help='Limita a estes países (siglas ISO separadas por vírgula).')
        p.add_argument('--fonte', default='cities500',
                       help='Arquivo de cidades do GeoNames (cities500, cities1000, cities5000, cities15000).')
        p.add_argument('--tudo', action='store_true', help='Países, estados e cidades — o catálogo inteiro.')
        p.add_argument('--conferir', action='store_true',
                       help='Só a impressão digital do catálogo (para comparar antes e depois).')

    # ── infra ────────────────────────────────────────────────────────────────
    def _baixar(self, url, binario=False, tentativas=4):
        """Baixa, e TENTA DE NOVO quando a rede tropeça.

        Não é hipótese: numa subida de teste o GitHub devolveu 503
        ("Backend.max_conn reached") no arquivo de países e a etapa inteira se
        perdeu. São minutos de download; perdê-los por um segundo ruim é o que
        deixa o catálogo pela metade.
        """
        import time

        import requests
        self.stdout.write(f'  baixando {url.split("/")[-1]}…')
        for tentativa in range(1, tentativas + 1):
            try:
                r = requests.get(url, timeout=180,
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

    def _linhas_do_zip(self, url, nome_interno):
        dados = self._baixar(url, binario=True)
        with zipfile.ZipFile(io.BytesIO(dados)) as z:
            with z.open(nome_interno) as fh:
                for linha in io.TextIOWrapper(fh, encoding='utf-8'):
                    if linha and not linha.startswith('#'):
                        yield linha.rstrip('\n').split('\t')

    # ── países ───────────────────────────────────────────────────────────────
    def importar_paises(self):
        import json
        self.stdout.write(self.style.MIGRATE_HEADING('Países'))
        try:
            dados = json.loads(self._baixar(PAISES_JSON))
        except Exception:                                # noqa: BLE001
            self.stdout.write(self.style.WARNING('  tentando o espelho…'))
            dados = json.loads(self._baixar(PAISES_JSON_ESPELHO))
        por_sigla = {c.code.upper(): c for c in ConfigCountry.objects.exclude(code='')}
        novos = 0
        for item in dados:
            pais = por_sigla.get((item.get('cca2') or '').upper())
            if not pais:
                continue
            candidatos = [item.get('name', {}).get('common'), item.get('name', {}).get('official')]
            candidatos += list(item.get('altSpellings') or [])
            for lang in IDIOMAS:
                t = (item.get('translations') or {}).get(lang) or {}
                candidatos += [t.get('common'), t.get('official')]
            bons = [n for n in (_latino(x) for x in candidatos) if n]
            # Em LOTE de propósito: importação não é alguém mexendo numa regra,
            # e o log do sistema é para o que alguém faz (ver audit/tracking.py).
            novos += acrescentar_varios(pais, bons, '', 'paises')
        self.stdout.write(self.style.SUCCESS(f'  {novos} nomes novos em {len(por_sigla)} países.'))
        return novos

    # ── mapa código de divisão → nome do estado ──────────────────────────────
    def _mapa_de_divisoes(self):
        """'BR.27' → 'sao paulo'. É o que desempata cidade de nome repetido.

        Este vem em texto puro (não é zip): são 4 mil linhas, não valia
        compactar."""
        mapa = {}
        for linha in self._baixar(f'{GEONAMES}/admin1CodesASCII.txt').splitlines():
            cols = linha.split('\t')
            if len(cols) >= 3:
                mapa[cols[0]] = normalize_text(cols[2] or cols[1])
        return mapa

    # ── cidades ──────────────────────────────────────────────────────────────
    def importar_cidades(self, so=(), fonte='cities500'):
        self.stdout.write(self.style.MIGRATE_HEADING(f'Cidades ({fonte})'))
        divisoes = self._mapa_de_divisoes()

        # O catálogo inteiro na memória, agrupado por (país, nome normalizado):
        # é uma consulta só, contra 138 mil idas ao banco.
        por_chave = {}
        campos = ConfigCity.objects.values_list('id', 'name_ascii', 'state__name_ascii',
                                                'state__country__code')
        for cid, nome, estado, pais in campos.iterator(chunk_size=5000):
            if not pais:
                continue
            por_chave.setdefault(((pais or '').upper(), nome), []).append((cid, estado or ''))

        novos = ambiguas = casadas = 0
        for cols in self._linhas_do_zip(f'{GEONAMES}/{fonte}.zip', f'{fonte}.txt'):
            if len(cols) < 12:
                continue
            nome, ascii_, alternativos, pais, div = cols[1], cols[2], cols[3], cols[8], cols[10]
            if so and pais.upper() not in so:
                continue
            if not alternativos:
                continue
            alternativas = [a for a in (_latino(x) for x in alternativos.split(',')[:40]) if a]
            candidatos = (por_chave.get((pais.upper(), normalize_text(nome)))
                          or por_chave.get((pais.upper(), normalize_text(ascii_))) or [])
            if not candidatos:
                # O catálogo às vezes guarda a cidade com OUTRO nome que não o
                # principal do GeoNames: "Genève" aqui, "Geneva" lá. Nesse caso o
                # encontro está na própria lista de alternativos — e sem esta
                # segunda tentativa a cidade ficava sem nome nenhum.
                for alt in alternativas:
                    achados = por_chave.get((pais.upper(), normalize_text(alt)))
                    if achados:
                        candidatos = achados
                        break
            if len(candidatos) > 1:
                doGeo = divisoes.get(f'{pais}.{div}', '')
                candidatos = [c for c in candidatos if doGeo and c[1] == doGeo]
            if len(candidatos) != 1:
                ambiguas += 1
                continue
            cidade = ConfigCity.objects.filter(id=candidatos[0][0]).only('id', 'name').first()
            if not cidade:
                continue
            casadas += 1
            # O nome do GeoNames também entra: quando o catálogo guarda "Genève",
            # "Geneva" é justamente o que falta para quem escreve em inglês.
            novos += acrescentar_varios(cidade, [nome, ascii_] + alternativas, '', 'geonames')
        self.stdout.write(self.style.SUCCESS(
            f'  {novos} nomes novos em {casadas} cidades ({ambiguas} puladas por ambiguidade).'))
        return novos

    # ── estados ──────────────────────────────────────────────────────────────
    #: Idiomas que valem a pena guardar de um nome de divisão. 'abbr' é a sigla
    #: ("SP", "NY"); o vazio é o nome local sem língua declarada.
    IDIOMAS_DE_NOME = {'', 'pt', 'pt-br', 'es', 'en', 'it', 'fr', 'de', 'nl', 'abbr', 'link'} - {'link'}

    def importar_estados(self, so=()):
        """Nomes das divisões de primeiro nível — de TODOS os países.

        O caminho por país (`BR.zip`, `IT.zip`…) precisaria de 250 downloads e
        mais de 1 GB. Aqui é um arquivo só: o `admin1CodesASCII` diz o
        IDENTIFICADOR de cada divisão, e o `alternateNamesV2` — que é grande,
        mas se lê de passagem — traz os nomes dela em cada língua. Fica-se só
        com as linhas dos identificadores que interessam.
        """
        import os
        import tempfile

        self.stdout.write(self.style.MIGRATE_HEADING('Estados'))

        # 1. identificador da divisão → o estado que temos aqui
        por_id = {}
        estados = {}
        for s in ConfigState.objects.select_related('country').iterator(chunk_size=2000):
            sigla = (s.country.code or '').upper()
            if not so or sigla in so:
                estados.setdefault(sigla, {})[normalize_text(s.name)] = s
        for linha in self._baixar(f'{GEONAMES}/admin1CodesASCII.txt').splitlines():
            cols = linha.split('\t')
            if len(cols) < 4:
                continue
            sigla = cols[0].split('.')[0].upper()
            do_pais = estados.get(sigla)
            if not do_pais:
                continue
            alvo = casar_estado(cols[1], do_pais) or casar_estado(cols[2], do_pais)
            if alvo and cols[3].isdigit():
                por_id[int(cols[3])] = alvo
        self.stdout.write(f'  {len(por_id)} divisões casadas com o catálogo.')
        if not por_id:
            return 0

        # 2. o arquivo grande, lido de passagem e jogado fora em seguida
        dados = self._baixar(f'{GEONAMES}/alternateNamesV2.zip', binario=True)
        caminho = tempfile.mkstemp(suffix='.zip')[1]
        try:
            with open(caminho, 'wb') as fh:
                fh.write(dados)
            del dados
            candidatos = {}
            with zipfile.ZipFile(caminho) as z:
                with z.open('alternateNamesV2.txt') as fh:
                    for linha in io.TextIOWrapper(fh, encoding='utf-8'):
                        cols = linha.rstrip('\n').split('\t')
                        if len(cols) < 4 or not cols[1].isdigit():
                            continue
                        alvo = por_id.get(int(cols[1]))
                        if not alvo:
                            continue
                        # coluna 7 = histórico: nome que a divisão TINHA. Guardar
                        # ajuda quem procura pelo nome antigo, mas não na frente.
                        if cols[2] not in self.IDIOMAS_DE_NOME:
                            continue
                        nome = _latino(cols[3])
                        if nome:
                            candidatos.setdefault(alvo.id, (alvo, []))[1].append(nome)
        finally:
            os.unlink(caminho)

        novos = 0
        for alvo, nomes in candidatos.values():
            novos += acrescentar_varios(alvo, nomes, '', 'geonames')
        self.stdout.write(self.style.SUCCESS(
            f'  {novos} nomes novos em {len(candidatos)} estados.'))
        return novos

    # ── a prova de que nada mudou ────────────────────────────────────────────
    def conferir(self):
        """A IMPRESSÃO DIGITAL DO CATÁLOGO — para rodar antes e depois.

        São treze chaves estrangeiras apontando para país, estado e cidade, e um
        roteiro que perde a cidade não avisa ninguém. Esta é a forma de provar,
        em produção e em dois segundos, que a importação não mexeu em nada:
        rode antes, rode depois, compare a linha.
        """
        import hashlib
        h = hashlib.sha256()
        contas = {}
        for modelo, campos in ((ConfigCountry, ('id', 'name', 'code')),
                               (ConfigState, ('id', 'name', 'code', 'country_id')),
                               (ConfigCity, ('id', 'name', 'state_id'))):
            n = 0
            for linha in modelo.objects.order_by('id').values_list(*campos).iterator(chunk_size=5000):
                h.update(str(linha).encode()); n += 1
            contas[modelo.__name__] = n
        from config_api.models import ConfigPlaceName
        self.stdout.write(f"  países {contas['ConfigCountry']} · estados {contas['ConfigState']} · "
                          f"cidades {contas['ConfigCity']} · outros nomes {ConfigPlaceName.objects.count()}")
        self.stdout.write(self.style.SUCCESS(f'  impressão digital: {h.hexdigest()}'))
        return h.hexdigest()

    def handle(self, *a, **o):
        if o['conferir']:
            self.stdout.write(self.style.MIGRATE_HEADING('Catálogo'))
            self.conferir()
            return
        so = tuple(s.strip().upper() for s in (o['so'] or '').split(',') if s.strip())
        fez = False
        if o['paises'] or o['tudo']:
            self.importar_paises(); fez = True
        if o['estados'] or o['tudo']:
            self.importar_estados(so); fez = True
        if o['cidades'] or o['tudo']:
            self.importar_cidades(so, o['fonte']); fez = True
        if not fez:
            self.stdout.write('Nada a fazer. Use --paises, --estados, --cidades ou --tudo.')
