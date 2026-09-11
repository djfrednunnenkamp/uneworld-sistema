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
  · cidades — GeoNames `cities15000` (toda cidade com mais de 15 mil
    habitantes, ~26 mil): a coluna `alternatenames` é exatamente o que se quer.
    3 MB. Cidade menor que isso não costuma entrar em roteiro, e o arquivo com
    tudo passa de 400 MB — o que seria dor de deploy, e não é o caso aqui.
  · estados — GeoNames por país (`BR.zip`, `IT.zip`…), filtrando as linhas de
    divisão administrativa. São alguns MB por país, então vem com `--so`: quem
    vende Itália não precisa baixar a Indonésia.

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
from config_api.nomesDeLugar import acrescentar_varios
from config_api.textsearch import normalize_text

GEONAMES = 'https://download.geonames.org/export/dump'
PAISES_JSON = 'https://raw.githubusercontent.com/mledoze/countries/master/dist/countries.json'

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
        p.add_argument('--tudo', action='store_true', help='Países + cidades (estados precisam de --so).')

    # ── infra ────────────────────────────────────────────────────────────────
    def _baixar(self, url, binario=False):
        import requests
        self.stdout.write(f'  baixando {url.split("/")[-1]}…')
        r = requests.get(url, timeout=180, headers={'User-Agent': 'UneWorld/1.0 (catalogo de lugares)'})
        r.raise_for_status()
        return r.content if binario else r.text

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
        dados = json.loads(self._baixar(PAISES_JSON))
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
    def importar_cidades(self, so=()):
        self.stdout.write(self.style.MIGRATE_HEADING('Cidades'))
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
        for cols in self._linhas_do_zip(f'{GEONAMES}/cities15000.zip', 'cities15000.txt'):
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
    def importar_estados(self, so):
        self.stdout.write(self.style.MIGRATE_HEADING('Estados'))
        novos = 0
        for sigla in so:
            estados = {normalize_text(s.name): s for s in
                       ConfigState.objects.filter(country__code__iexact=sigla)}
            if not estados:
                self.stdout.write(f'  {sigla}: nenhum estado no catálogo, pulando.')
                continue
            try:
                linhas = self._linhas_do_zip(f'{GEONAMES}/{sigla.upper()}.zip', f'{sigla.upper()}.txt')
                for cols in linhas:
                    # feature class 'A' + código ADM1 = divisão de primeiro nível.
                    if len(cols) < 12 or cols[6] != 'A' or cols[7] != 'ADM1' or not cols[3]:
                        continue
                    alvo = estados.get(normalize_text(cols[1])) or estados.get(normalize_text(cols[2]))
                    if not alvo:
                        continue
                    bons = [a for a in (_latino(x) for x in cols[3].split(',')[:40]) if a]
                    novos += acrescentar_varios(alvo, bons, '', 'geonames')
            except Exception as e:   # noqa: BLE001 — um país que falhou não derruba os outros
                self.stdout.write(self.style.WARNING(f'  {sigla}: {type(e).__name__} — pulado.'))
        self.stdout.write(self.style.SUCCESS(f'  {novos} nomes novos de estado.'))
        return novos

    def handle(self, *a, **o):
        so = tuple(s.strip().upper() for s in (o['so'] or '').split(',') if s.strip())
        fez = False
        if o['paises'] or o['tudo']:
            self.importar_paises(); fez = True
        if o['estados']:
            if not so:
                self.stdout.write(self.style.ERROR('--estados precisa de --so (ex.: --so BR,IT,PT).'))
            else:
                self.importar_estados(so); fez = True
        if o['cidades'] or o['tudo']:
            self.importar_cidades(so); fez = True
        if not fez:
            self.stdout.write('Nada a fazer. Use --paises, --estados --so XX, --cidades ou --tudo.')
