"""DE ONDE VEM O NOME EM PORTUGUÊS — o mapa, gerado uma vez.

O catálogo de lugares nasceu das fontes internacionais: "Munich", "Bavaria",
"Brussels". Quem vende viagem escreve "Munique", "Baviera", "Bruxelas" — e é
esse o nome que tem de aparecer no roteiro, no contrato, na lâmina e na busca.

Este comando NÃO renomeia nada. Ele só produz o MAPA de renomeação:

    python manage.py gerar_nomes_em_portugues
    → config_api/data/nomes_pt.json   (entra no repositório, versionado)

Quem renomeia é `python manage.py nomes_em_portugues --aplicar`, que lê esse
arquivo e não precisa de internet nenhuma.

POR QUE UM ARQUIVO NO MEIO, e não baixar direto no servidor

  1. **O servidor de produção faz exatamente o que o desenvolvimento fez.** O
     GeoNames muda de resposta de um mês para o outro; um arquivo versionado
     não muda. O que foi conferido aqui é o que vai valer lá.
  2. **Dá para CONFERIR antes.** O mapa é um diff no repositório: 2 mil linhas
     de "de → para" que alguém lê. Renomear cidade é mexer no que o cliente vê.
  3. **A aplicação fica barata e repetível**: sem download de 200 MB, sem 19
     milhões de linhas para varrer, sem depender de rede no deploy.

AS FONTES

  · países  — a tabela curada em `config_api/curadoria_pt.py`. São 250 e já
    estavam em português; o que faltava era a variante brasileira ("Vietname"
    → "Vietnã") e alguns erros antigos de digitação.
  · estados e cidades — GeoNames `alternateNamesV2` (204 MB), a única fonte
    gratuita que diz o IDIOMA de cada nome. Fica-se com as linhas `pt`, sem as
    marcadas como históricas ou coloquiais.
  · a curadoria manda sempre: ver `config_api/curadoria_pt.py`.

COMO UM NOME ACHA O LUGAR CERTO

O mesmo cuidado de `importar_nomes_de_lugares`: o GeoNames identifica a cidade
por (país, nome, código de divisão), e o código de divisão vira nome de estado
pelo `admin1CodesASCII`. Nome de cidade repetido dentro do país é resolvido
pelo estado; se continuar ambíguo, a cidade é PULADA. Um nome a menos é um
incômodo — um nome no lugar errado é uma cidade que muda de nome sem ninguém
entender por quê.
"""
import collections
import io
import json
import zipfile
from pathlib import Path

from django.core.management.base import BaseCommand

from config_api.city_aliases import CITY_ALIASES
from config_api.curadoria_pt import BLOQUEIOS, PAISES, TROCAS
from config_api.models import ConfigCity, ConfigCountry, ConfigState
from config_api.nomesDeLugar import casar_estado
from config_api.nomesEmPortugues import CAMINHO_DO_MAPA, serve_como_nome_pt
from config_api.textsearch import normalize_text

GEONAMES = 'https://download.geonames.org/export/dump'

#: Os idiomas que contam como português, do mais específico para o menos.
IDIOMAS_PT = ('pt-br', 'pt')

#: As palavras que só dizem "isto é uma divisão administrativa", em inglês.
#:
#: Tirar ESTAS é ganho: "Varaždin County" → "Varaždin" deixa de ter uma palavra
#: em inglês no meio do cadastro. É por isso que a lista não tem os artigos
#: ("la", "le", "the") nem as preposições, que estão na lista parecida de
#: `nomesDeLugar.PALAVRAS_DE_DIVISAO`: aquela serve para CASAR dois nomes, e
#: aqui o que se faz é ESCOLHER um. Deixar "La" cair transformaria "La
#: Bouëxière" em "Bouëxière" — que não é tradução de nada, é a cidade sem o
#: nome dela.
PALAVRAS_ADMINISTRATIVAS = {
    'region', 'province', 'state', 'department', 'district', 'governorate',
    'prefecture', 'county', 'municipality', 'territory', 'division', 'oblast',
    'autonomous', 'administrative', 'metropolitan', 'voivodeship', 'canton',
}

#: PAÍSES QUE NÃO ENTRAM PELA FONTE AUTOMÁTICA — só pela curadoria.
#:
#: Nos países de língua portuguesa o nome do cadastro JÁ É o nome em português,
#: e o que a coluna `pt` do GeoNames oferece ali é ruído de outro cadastro:
#: "Posto da Mata" → "Pasto da Mata", "Barueri" → "Tamboré" (que é um bairro),
#: "São José do Vale do Rio Preto" → "São José do Rio Preto" (que é outra
#: cidade, a 400 km). Nos Estados Unidos e na Índia o problema é outro e o
#: efeito é o mesmo: "San Francisco" → "São Francisco", "Mysuru" → "Mysore"
#: (o nome colonial, justamente o que a Índia trocou).
#:
#: Na América espanhola o problema é o FALSO COGNATO, que é o pior dos três: a
#: fonte traduz o nome próprio palavra por palavra e o resultado parece certo.
#: "Ensenada" (Baja California) vira "Enseada", "Recreo" vira "Recreio",
#: "Resistencia" vira "Resistência", "Presidencia de la Plaza" vira
#: "Presidência da Praça". Nenhuma dessas cidades se chama assim em lugar
#: nenhum — e quem olha a lista não desconfia.
#:
#: O que essas cidades têm de nome em português de verdade — Lisboa, Nova York,
#: Filadélfia, Nova Orleans, Calcutá, Cidade do México, Montevidéu — está em
#: `curadoria_pt.TROCAS`, uma linha por cidade.
PAISES_SO_CURADOS = {
    # língua portuguesa: o nome já é o nome em português
    'BR', 'PT', 'AO', 'MZ', 'CV', 'GW', 'ST', 'TL',
    # língua espanhola: falso cognato
    # (a Espanha fica FORA desta lista: as cidades espanholas têm exônimo
    # português de uso corrente — Sevilha, Saragoça, Corunha, Valência —, o que
    # as da América espanhola não têm.)
    'AR', 'BO', 'CL', 'CO', 'CR', 'CU', 'DO', 'EC', 'GT', 'HN', 'MX',
    'NI', 'PA', 'PE', 'PR', 'PY', 'SV', 'UY', 'VE',
    # ruído de cadastro
    'US', 'IN',
}

#: Letras que o `normalize_text` não desmonta (elas não são letra com acento,
#: são outra letra) e que precisam ser comparadas como se fossem, para saber
#: que "Møre" e "More" são a mesma palavra escrita de dois jeitos.
_LETRAS_TEIMOSAS = str.maketrans({'ø': 'o', 'Ø': 'o', 'đ': 'd', 'Đ': 'd', 'ð': 'd', 'Ð': 'd',
                                  'ł': 'l', 'Ł': 'l', 'ı': 'i', 'İ': 'i', 'ħ': 'h', 'ŋ': 'n',
                                  'æ': 'ae', 'Æ': 'ae', 'œ': 'oe', 'Œ': 'oe', 'ß': 'ss',
                                  'þ': 'th', 'Þ': 'th',
                                  # Apóstrofo e hífen viram espaço: o mesmo nome
                                  # aparece "Qal‘ah", "Qal'ah" e "Qal ah" em
                                  # cadastros diferentes, e nenhuma das três é
                                  # uma tradução das outras.
                                  "'": ' ', '’': ' ', '‘': ' ', '`': ' ', '´': ' ',
                                  '.': ' ', '-': ' '})


#: A OUTRA forma de escrever a mesma letra: em duas.
#:
#: Quem não tem o trema no teclado escreve "Eckeroe" por "Eckerö", "Gueessing"
#: por "Güssing", "Aabybro" por "Åbybro" — é convenção alemã e escandinava, não
#: é tradução. A fonte devolve essas formas na coluna `pt`, e elas passavam
#: pelo teste de parecença (mesma inicial, letras quase iguais) como se fossem
#: o nome português da cidade. Comparar com a expansão é o que as reconhece.
_EXPANSOES = {'ä': 'ae', 'ö': 'oe', 'ü': 'ue', 'å': 'aa', 'ø': 'oe', 'æ': 'ae',
              'œ': 'oe', 'ß': 'ss', 'Ä': 'ae', 'Ö': 'oe', 'Ü': 'ue', 'Å': 'aa'}


def _so_as_letras(texto):
    return ' '.join(normalize_text(str(texto or '').translate(_LETRAS_TEIMOSAS)).split())


def _mesma_palavra(a, b):
    """É o mesmo nome, mudando só acento, hífen, apóstrofo — ou a letra de sinal
    escrita em duas?

    A expansão é letra a letra e OPCIONAL em cada uma: "Vårdö" aparece como
    "Vardoe" (o å virou 'a' e o ö virou 'oe', na mesma palavra), e exigir a
    expansão nas duas — ou em nenhuma — não reconheceria isso. Por isso a
    comparação monta um molde em que cada letra de sinal aceita as duas formas.
    """
    import re
    x = _so_as_letras(a)
    if not x:
        return False
    y = _so_as_letras(b)
    if x == y:
        return True
    molde = []
    for c in _so_as_letras(str(a or '').lower()):
        molde.append(c)
    # O molde é construído sobre o texto ORIGINAL (é lá que as letras de sinal
    # ainda existem), traduzindo cada uma para "uma forma ou a outra".
    molde = []
    for c in str(a or '').lower():
        dupla = _EXPANSOES.get(c)
        simples = _so_as_letras(c)
        if dupla:
            molde.append('(?:%s|%s)' % (re.escape(simples), re.escape(dupla)))
        elif simples:
            molde.append(re.escape(simples))
        elif c in ' -\'’‘`´.':
            molde.append(' ?')
    return bool(re.fullmatch(''.join(molde), y))


#: DE QUE TAMANHO A CIDADE PRECISA SER para aceitar um nome COMPLETAMENTE
#: diferente do atual.
#:
#: "Beijing" → "Pequim" e "Naples" → "Nápoles" são o que se quer, e não se
#: parecem em nada com o nome de origem: é assim que exônimo funciona. Só que a
#: coluna `pt` do GeoNames, nas cidades pequenas, não é tradução nenhuma — é o
#: nome oficial italiano, o nome do povoado vizinho ou a grafia de outro
#: cadastro. Foi assim que apareceu "San Rocco" → "Roccamontepiano", que é
#: OUTRO lugar, no meio de 188 vilarejos italianos renomeados sem ganho nenhum.
#:
#: A régua é o tamanho porque é o tamanho que separa os dois casos: cidade
#: grande tem nome em português de verdade (alguém já precisou dele); vilarejo
#: de mil habitantes não tem, e o que a fonte oferece é ruído. Abaixo do piso, o
#: nome novo só passa se for reconhecivelmente A MESMA PALAVRA ("L'Aquila" →
#: "Áquila", "Teramo" → "Téramo").
PISO_DE_POPULACAO = 100_000

#: O TAMANHO MÍNIMO PARA UM NOME ESCRITO À MÃO VALER.
#:
#: A curadoria e a lista de apelidos da casa falam por NOME ("Philadelphia",
#: "Venice"), e nome de cidade se repete: além da Filadélfia da Pensilvânia
#: existem Philadelphias no Mississippi, em Nova York e no Tennessee, com
#: mil habitantes cada. Escrever "Filadélfia" nas quatro seria criar três
#: cidades que não existem. Abaixo deste tamanho, o nome que casou é homônimo
#: e o lugar fica como está.
PISO_DE_HOMONIMO = 15_000

#: Quanto dois nomes têm de se parecer, abaixo do piso, para o novo valer.
PARECENCA_MINIMA = 0.78


#: O INVÓLUCRO ADMINISTRATIVO EM INGLÊS — o que sobra depois da fonte.
#:
#: Boa parte dos estados do catálogo não é um nome em inglês: é um nome próprio
#: dentro de uma embalagem inglesa. "Barcelona Province", "County Cork",
#: "Metropolitan City of Bari", "Bolívar Department", "Larissa Prefecture" — o
#: nome do lugar ali é Barcelona, Cork, Bari, Bolívar, Larissa. O GeoNames não
#: tem nome em português para esses (são 638 sem par e 293 sem tradução), e não
#: precisa ter: tirar a embalagem não depende de fonte nenhuma.
#:
#: E é o que deixa o catálogo COERENTE. A fonte já entregou "Adana" para "Adana
#: Province" e "Aichi" para "Aichi Prefecture"; sem esta regra, a Turquia
#: ficaria com 78 províncias limpas e duas em inglês, e a Espanha com
#: "Andaluzia" ao lado de "Barcelona Province".
_ENVELOPES_NO_FIM = (
    ' City Municipality', ' Province', ' County', ' District', ' Governorate', ' Prefecture',
    ' Regional Unit', ' Autonomous Region', ' Metropolitan Region',
    ' Voivodeship', ' Municipality', ' Division', ' Department', ' Region',
)
_ENVELOPES_NO_COMECO = (
    'Metropolitan City of ', 'Autonomous City Of ', 'Province of ', 'Canton of ',
    'County of ', 'Governorate of ', 'District of ', 'Department of ',
    'Prefecture of ', 'Region of ', 'City of ', 'County ', 'Department de ',
)


def sem_o_envelope(nome):
    """O nome próprio, sem a embalagem administrativa inglesa. '' se não há.

    Uma embalagem por vez e só se sobrar nome: "Free State" (África do Sul) não
    é um "State" chamado "Free", e é justamente por isso que o que sobra tem de
    ser um nome de verdade — a curadoria cuida do resto (ver
    `curadoria_pt.BLOQUEIOS`).
    """
    t = original = ' '.join(str(nome or '').split())
    # Embalagem dupla existe: "Akmenė District Municipality" tem duas, e tirar
    # uma só deixaria "Akmenė District" — inglês do mesmo jeito.
    for _ in range(3):
        antes = t
        for fim in _ENVELOPES_NO_FIM:
            if t.endswith(fim) and len(t) > len(fim) + 2:
                t = t[:-len(fim)].strip(' ,-')
                break
        else:
            for comeco in _ENVELOPES_NO_COMECO:
                if t.startswith(comeco) and len(t) > len(comeco) + 2:
                    t = t[len(comeco):].strip(' ,-')
                    break
        if t == antes:
            break
    return t if t != original else ''


def _curado(tabela, sigla, nome):
    """O que a curadoria diz sobre este lugar.

    A chave pode ser só o nome ("Vietname") ou o nome com o país à frente
    ("AT|Vienna"). A segunda forma existe porque nome de cidade se repete pelo
    mundo: "Vienna" é Viena na Áustria e é uma cidadezinha em seis estados
    americanos, e trocar as seis por "Viena" seria inventar seis Vienas.
    """
    return tabela.get(f'{(sigla or "").upper()}|{nome}', tabela.get(nome))


def _parecido(a, b):
    """Os dois nomes são a mesma palavra escrita de outro jeito?

    A conta é a de sempre (semelhança de sequência), com uma exigência a mais:
    o começo tem de bater. "Casalbordino-Miracoli" e "Casalbordino" se parecem
    muito e mesmo assim um não é tradução do outro — mas o corte de população
    já cuida desse caso; o começo igual é o que impede "San Rocco" de virar
    "Roccamontepiano" por conter a mesma sílaba.
    """
    from difflib import SequenceMatcher
    x, y = _so_as_letras(a), _so_as_letras(b)
    if not x or not y or x[0] != y[0]:
        return False
    return SequenceMatcher(None, x, y).ratio() >= PARECENCA_MINIMA


def _quanto_de_acento(texto):
    """Quantas letras do nome NÃO são ascii puro — é o desempate entre duas
    grafias da mesma palavra: a que conserva os sinais ganha."""
    return sum(1 for c in str(texto or '') if ord(c) > 127)


class Command(BaseCommand):
    help = 'Gera config_api/data/nomes_pt.json — o mapa de nomes em português (precisa de internet).'

    def add_arguments(self, p):
        p.add_argument('--fonte', default='cities500',
                       help='Arquivo de cidades do GeoNames (cities500 é o padrão; cities15000 para uma passada rápida).')
        p.add_argument('--cache', default='',
                       help='Pasta onde guardar/reaproveitar os arquivos baixados (o alternateNamesV2 tem 204 MB).')
        p.add_argument('--saida', default='', help='Onde gravar o mapa (padrão: config_api/data/nomes_pt.json).')
        p.add_argument('--mesmo-assim', action='store_true',
                       help='Gera mesmo com o catálogo já renomeado (leia o aviso antes).')

    # ── a trava ──────────────────────────────────────────────────────────────
    def _catalogo_esta_original(self):
        """O MAPA SÓ PODE SER GERADO COM O CATÁLOGO AINDA EM INGLÊS.

        O mapa é uma lista de "de → para" lida pelo nome ATUAL do lugar. Gerado
        depois da renomeação, ele sai errado de duas maneiras, e as duas são
        silenciosas:

          · **incompleto** — o que já está em português não entra, e o arquivo
            deixa de servir para um banco novo (o do servidor, numa instalação
            limpa);
          · **perigoso** — com os nomes bons já ocupados, a fonte passa a casar
            com o que sobrou. Medido, numa geração feita por engano: "Bru", um
            vilarejo belga, virava "Bruxelas"; "Gamburg" virava "Hamburgo";
            "Copenhague" voltava a "Copenhaga".

        A marca de que a renomeação já aconteceu está no banco: as linhas de
        nome anterior (`fonte='renomeacao'`). Havendo alguma, este comando para
        e diz como voltar.
        """
        from config_api.models import ConfigPlaceName
        quantas = ConfigPlaceName.objects.filter(fonte='renomeacao').count()
        if not quantas:
            return True
        self.stderr.write(self.style.ERROR(
            f'O catálogo JÁ ESTÁ RENOMEADO ({quantas} nomes anteriores guardados).\n'
            'Gerar o mapa agora produziria um arquivo incompleto e com trocas erradas\n'
            '("Bru" → "Bruxelas" foi uma delas). Volte o catálogo primeiro:\n\n'
            '    python manage.py nomes_em_portugues --desfazer-do-banco\n'
            '    python manage.py gerar_nomes_em_portugues\n'
            '    python manage.py nomes_em_portugues --aplicar\n\n'
            'Se souber o que está fazendo, repita com --mesmo-assim.'))
        return False

    # ── download, com cache opcional ─────────────────────────────────────────
    def _arquivo(self, nome):
        import urllib.request
        if self.cache:
            destino = self.cache / nome
            if destino.exists():
                self.stdout.write(f'  {nome} (do cache)')
                return destino
            self.cache.mkdir(parents=True, exist_ok=True)
        else:
            import tempfile
            destino = Path(tempfile.mkstemp(suffix=nome)[1])
        self.stdout.write(f'  baixando {nome}…')
        urllib.request.urlretrieve(f'{GEONAMES}/{nome}', destino)
        return destino

    def _linhas(self, nome, interno=None):
        caminho = self._arquivo(nome)
        if not nome.endswith('.zip'):
            with open(caminho, encoding='utf-8') as fh:
                for linha in fh:
                    yield linha.rstrip('\n').split('\t')
            return
        with zipfile.ZipFile(caminho) as z:
            with z.open(interno or nome.replace('.zip', '.txt')) as fh:
                for linha in io.TextIOWrapper(fh, encoding='utf-8'):
                    yield linha.rstrip('\n').split('\t')

    # ── o nome em português de cada lugar do GeoNames ────────────────────────
    def _nomes_pt(self, interessam):
        """geonameid → nome em português, só para os ids que interessam.

        O arquivo tem 19 milhões de linhas e todos os idiomas do mundo; ele é
        lido de passagem, uma linha por vez, e só as de português entram.

        A escolha, quando o lugar tem vários nomes em português:

          · fora o HISTÓRICO (o nome que a cidade tinha: "Leningrado") e o
            COLOQUIAL (apelido: "Cidade Maravilhosa") — nenhum dos dois é o
            nome do lugar hoje;
          · o marcado como PREFERIDO na fonte vem primeiro;
          · `pt-br` ganha de `pt` quando os dois existem;
          · empate resolve pelo mais curto, que costuma ser o nome de uso
            ("Teerã" e não "Teerão").
        """
        achados = collections.defaultdict(list)
        for c in self._linhas('alternateNamesV2.zip', 'alternateNamesV2.txt'):
            if len(c) < 4 or not c[1].isdigit():
                continue
            idioma = c[2].lower()
            if idioma not in IDIOMAS_PT:
                continue
            g = int(c[1])
            if g not in interessam:
                continue
            historico = len(c) > 7 and c[7] == '1'
            coloquial = len(c) > 6 and c[6] == '1'
            if historico or coloquial:
                continue
            preferido = len(c) > 4 and c[4] == '1'
            achados[g].append((0 if idioma == 'pt-br' else 1, 0 if preferido else 1, len(c[3]), c[3]))
        return {g: sorted(v)[0][3] for g, v in achados.items() if v}

    # ── o catálogo, só o pedaço que interessa ──────────────────────────────
    def _estados_do_catalogo(self):
        """Todos os estados, por país. São 4 mil — cabem na memória à vontade."""
        estados = collections.defaultdict(dict)
        for s in ConfigState.objects.select_related('country').iterator(chunk_size=2000):
            sigla = (s.country.code or '').upper()
            if sigla:
                estados[sigla][normalize_text(s.name)] = (s.id, s.name)
        return estados

    def _cidades_do_catalogo(self, nomes):
        """As cidades do catálogo que se chamam algum destes nomes.

        O catálogo tem 3,4 MILHÕES de cidades; carregá-lo inteiro para casar
        com as 22 mil que têm nome em português custaria mais de um giga de
        memória — num comando que roda na máquina de quem desenvolve. Aqui a
        pergunta é ao contrário: o GeoNames diz de quais nomes se trata, e o
        banco devolve só as linhas desses nomes (a coluna `name_ascii` é
        indexada). O `IN` vai em pedaços porque lista gigante em consulta é
        problema no SQLite e no Postgres.
        """
        achadas = collections.defaultdict(list)
        nomes = [n for n in nomes if n]
        for i in range(0, len(nomes), 2000):
            pedaco = nomes[i:i + 2000]
            campos = (ConfigCity.objects.filter(name_ascii__in=pedaco)
                      .values_list('id', 'name', 'name_ascii', 'state__name',
                                   'state__name_ascii', 'state__country__code'))
            for cid, nome, nome_a, est, est_a, sigla in campos.iterator(chunk_size=5000):
                if sigla:
                    achadas[((sigla or '').upper(), nome_a)].append((cid, nome, est, est_a or ''))
        return achadas

    # ── o mapa ───────────────────────────────────────────────────────────────
    def handle(self, *a, **o):
        if not o['mesmo_assim'] and not self._catalogo_esta_original():
            return
        self.cache = Path(o['cache']).expanduser() if o['cache'] else None
        fonte = o['fonte']

        self.stdout.write(self.style.MIGRATE_HEADING('GeoNames'))
        # divisões: 'BR.27' → nome do estado lá; e o geonameid da divisão.
        divisao_nome, divisao_id = {}, {}
        for c in self._linhas('admin1CodesASCII.txt'):
            if len(c) >= 4 and c[3].isdigit():
                divisao_nome[c[0]] = c[2] or c[1]
                divisao_id[int(c[3])] = (c[0], c[1], c[2])
        # cidades do corte escolhido: geonameid → (nome, ascii, país, divisão,
        # outros nomes, população)
        doGeo = {}
        for c in self._linhas(f'{fonte}.zip', f'{fonte}.txt'):
            if len(c) >= 15:
                doGeo[int(c[0])] = (c[1], c[2], c[8], c[10], c[3], int(c[14] or 0))
        self.stdout.write(f'  {len(doGeo)} cidades em {fonte} · {len(divisao_id)} divisões')
        pt = self._nomes_pt(set(doGeo) | set(divisao_id))
        self.stdout.write(f'  {len(pt)} lugares com nome em português')

        self.stdout.write(self.style.MIGRATE_HEADING('Catálogo'))
        estados = self._estados_do_catalogo()
        # Por quais nomes procurar a cidade no banco: o principal, o sem
        # acento e alguns alternativos (o catálogo às vezes guardou "Praha"
        # onde o GeoNames diz "Prague" — o encontro está na lista de
        # alternativos).
        procurar = set()
        for g, (nome, ascii_, sigla, div, alternativos, _pop) in doGeo.items():
            if not pt.get(g) and not _curado(TROCAS, (sigla or '').upper(), nome):
                continue
            procurar.add(normalize_text(nome))
            procurar.add(normalize_text(ascii_))
            for alt in (alternativos or '').split(',')[:10]:
                procurar.add(normalize_text(alt))
        cidades = self._cidades_do_catalogo(sorted(procurar))
        self.stdout.write(f'  {sum(len(v) for v in estados.values())} estados · '
                          f'{sum(len(v) for v in cidades.values())} cidades candidatas')

        saida = {'paises': [], 'estados': [], 'cidades': []}
        contas = collections.Counter()
        # Duas divisões do GeoNames podem casar com o mesmo estado daqui (a
        # cidade-estado e a região em volta, por exemplo). A primeira vale.
        ja_no_mapa = set()

        # ── países: a tabela inteira, não só o que muda ─────────────────────
        #
        # São os 249, inclusive os que já estão certos aqui. A renomeação acha o
        # país pela SIGLA (o nome é o que se quer trocar), então o nome que está
        # no servidor não importa: cada sigla recebe o nome da tabela venha de
        # onde vier o catálogo. Um mapa com apenas o que muda AQUI deixaria um
        # servidor que tenha "Netherlands" preso no inglês para sempre.
        #
        # `de` é o nome de agora e serve para ler o diff; quem manda é `para`.
        for pais in ConfigCountry.objects.exclude(code='').order_by('code'):
            novo = PAISES.get((pais.code or '').upper())
            if novo:
                saida['paises'].append({'sigla': pais.code.upper(), 'de': pais.name,
                                        'para': novo, 'fonte': 'curado'})

        # ── estados ─────────────────────────────────────────────────────────
        for g, (codigo, nome, ascii_) in sorted(divisao_id.items()):
            sigla = codigo.split('.')[0].upper()
            do_pais = estados.get(sigla)
            if not do_pais:
                continue
            alvo = casar_estado(nome, do_pais) or casar_estado(ascii_, do_pais)
            if not alvo:
                contas['estado sem par no catálogo'] += 1
                continue
            atual = alvo[1]
            novo, origem = self._decidir(atual, pt.get(g), sigla=sigla)
            if not novo:
                contas[f'estado {origem}'] += 1
                continue
            chave = (sigla, normalize_text(atual))
            if chave in ja_no_mapa:
                contas['estado repetido no mapa'] += 1
                continue
            ja_no_mapa.add(chave)
            saida['estados'].append({'sigla': sigla, 'de': atual, 'para': novo, 'fonte': origem})

        # ── cidades ─────────────────────────────────────────────────────────
        for g, (nome, ascii_, sigla, div, alternativos, populacao) in sorted(doGeo.items()):
            novo_bruto = pt.get(g)
            sigla = (sigla or '').upper()
            if not novo_bruto and not _curado(TROCAS, sigla, nome):
                continue
            achados = (cidades.get((sigla, normalize_text(nome)))
                       or cidades.get((sigla, normalize_text(ascii_))) or [])
            if not achados:
                # O catálogo às vezes guarda a cidade com outro nome que não o
                # principal do GeoNames ("Praha" aqui, "Prague" lá). O encontro
                # está na própria lista de nomes alternativos.
                for alt in (alternativos or '').split(',')[:40]:
                    achados = cidades.get((sigla, normalize_text(alt))) or []
                    if achados:
                        break
            if len(achados) > 1:
                # Nome repetido dentro do país: quem desempata é o estado. O
                # `casar_estado` tolera a diferença de fonte para fonte
                # ("canton of Zürich" aqui, "Zurich" lá).
                doGeoEstado = divisao_nome.get(f'{sigla}.{div}', '')
                if doGeoEstado:
                    porNome = {x[3]: x for x in achados}
                    escolhido = casar_estado(doGeoEstado, porNome)
                    achados = [escolhido] if escolhido else achados
            if len(achados) != 1:
                contas['cidade ambígua'] += 1
                continue
            cid, atual, estado, _ = achados[0]
            if sigla in PAISES_SO_CURADOS and not _curado(TROCAS, sigla, atual):
                contas['cidade de país só curado'] += 1
                continue
            # O piso de homônimo (ver `PISO_DE_HOMONIMO`) só faz sentido quando
            # existe homônimo: onde o país tem UMA cidade com aquele nome, não
            # há o que confundir, e exigir tamanho ali só deixava de fora os
            # lugares pequenos e únicos — a cidade do Vaticano, com oitocentos
            # habitantes, ficava sem o nome em português por causa das quatro
            # Philadelphias dos Estados Unidos.
            quantas = len(achados) if len(achados) > 1 else len(
                cidades.get((sigla, normalize_text(atual))) or [1])
            novo, origem = self._decidir(atual, novo_bruto, populacao, sigla,
                                         homonimos=quantas)
            if not novo:
                contas[f'cidade {origem}'] += 1
                continue
            saida['cidades'].append({'sigla': sigla, 'estado': estado, 'de': atual,
                                     'para': novo, 'fonte': origem})

        # ── os apelidos que a casa já escreveu à mão ────────────────────────
        #
        # `city_aliases.CITY_ALIASES` é a lista dos destinos que esta agência
        # vende, com o nome em português escrito por quem trabalha aqui. Ela
        # existe desde antes deste comando (servia para ACHAR a cidade pelo
        # nome em português); usada aqui, ela passa a dizer também como a
        # cidade se CHAMA. Vale mais que o GeoNames por definição, e alcança o
        # que o corte de população deixa fora: Veneza tem 51 mil habitantes no
        # cadastro, e é Veneza.
        ja = {(x['sigla'], normalize_text(x['de'])) for x in saida['cidades']}
        dos_apelidos = 0
        for ingles, trecho_do_pais, nomes_pt in CITY_ALIASES:
            # A MAIOR, E UMA SÓ. O trecho do país é um pedaço de texto ("Su",
            # "It", "Unidos") e ele casa mais do que devia: "Su" está em
            # "África do Sul", "It" está em "Haiti". Foi assim que uma Geneva
            # sul-africana de mil habitantes e uma Turin haitiana quase viraram
            # Genebra e Turim. Para ACRESCENTAR apelido isso era inofensivo
            # (ver `city_aliases.apply_aliases`); para RENOMEAR, não é.
            #
            # Então: das que casam, vale a mais populosa, e só se ela tiver
            # tamanho de cidade conhecida. Veneza tem 51 mil habitantes no
            # cadastro; a Geneva da África do Sul tem mil.
            candidatas = (ConfigCity.objects
                          .filter(name_ascii=normalize_text(ingles),
                                  state__country__name__icontains=trecho_do_pais)
                          .select_related('state__country').order_by('-populacao')[:1])
            for cidade in candidatas:
                if cidade.populacao < PISO_DE_HOMONIMO:
                    continue
                sigla = (cidade.state.country.code or '').upper()
                novo_nome = serve_como_nome_pt(nomes_pt[0], cidade.name)
                if not novo_nome or (sigla, normalize_text(cidade.name)) in ja:
                    continue
                ja.add((sigla, normalize_text(cidade.name)))
                saida['cidades'].append({'sigla': sigla, 'estado': cidade.state.name,
                                         'de': cidade.name, 'para': novo_nome, 'fonte': 'apelidos'})
                dos_apelidos += 1
        if dos_apelidos:
            self.stdout.write(f'  {dos_apelidos} cidades vieram da lista de apelidos da casa')

        # ── estados que sobraram com a embalagem inglesa ────────────────────
        #
        # A província italiana, a irlandesa e a espanhola se chamam como a
        # capital delas ("Metropolitan City of Florence"), e a capital acabou
        # de ganhar nome em português na passada anterior. Usar o mesmo nome é
        # o que deixa o cadastro coerente: Florença fica em Florença, não em
        # "Florence".
        renomeadas = {(x['sigla'], normalize_text(x['de'])): x['para'] for x in saida['cidades']}
        propostas, do_envelope = [], 0
        for estado in (ConfigState.objects.select_related('country')
                       .order_by('country__code', 'name').iterator(chunk_size=2000)):
            sigla = (estado.country.code or '').upper()
            if (sigla, normalize_text(estado.name)) in ja_no_mapa:
                continue
            nu = sem_o_envelope(estado.name)
            if not nu:
                continue
            nu = renomeadas.get((sigla, normalize_text(nu)), nu)
            novo, origem = self._decidir(estado.name, nu, sigla=sigla)
            if not novo:
                contas[f'envelope {origem}'] += 1
                continue
            propostas.append((sigla, estado.name, novo, origem))

        # NOME QUE JÁ É DE OUTRO ESTADO DO MESMO PAÍS não entra. Na Argentina,
        # "Autonomous City Of Buenos Aires" e "Buenos Aires Province" viravam
        # os dois "Buenos Aires" — e o catálogo não pode ter dois estados de
        # mesmo nome no mesmo país. Quem resolve esses é a curadoria, com o
        # nome certo para cada um.
        quantos = collections.Counter((sig, normalize_text(nome)) for sig, _, nome, _ in propostas)
        existentes = {(sig, normalize_text(nome)) for sig, nome in
                      ConfigState.objects.values_list('country__code', 'name')}
        # …e com os que a passada do GeoNames já propôs: em Bangladesh,
        # "Barisal Division" (pela fonte) e "Barisal District" (pela embalagem)
        # chegavam os dois a "Barisal".
        existentes |= {(x['sigla'], normalize_text(x['para'])) for x in saida['estados']}
        for sigla, atual, novo, origem in propostas:
            chave = (sigla, normalize_text(novo))
            if quantos[chave] > 1 or chave in existentes:
                contas['envelope colidiria com outro estado'] += 1
                continue
            ja_no_mapa.add((sigla, normalize_text(atual)))
            saida['estados'].append({'sigla': sigla, 'de': atual, 'para': novo,
                                     'fonte': 'envelope' if origem == 'geonames' else origem})
            do_envelope += 1
        if do_envelope:
            self.stdout.write(f'  {do_envelope} estados perderam a embalagem inglesa')

        # ── a curadoria que nenhuma passada alcançou ────────────────────────
        #
        # A tabela escrita à mão vale SEMPRE, e as passadas anteriores só a
        # consultam para os lugares que elas encontraram: um estado sem par no
        # GeoNames e sem embalagem inglesa — "Ontario", "Tasmania", "New South
        # Wales" — não passava por nenhuma delas, e o nome curado ficava no
        # arquivo sem efeito. Esta passada fecha isso: para cada nome escrito à
        # mão, o lugar é procurado direto no catálogo.
        curados = 0
        for chave, nome_novo in sorted(TROCAS.items()):
            if '|' not in chave:
                continue
            sigla, atual = chave.split('|', 1)
            sigla = sigla.upper()
            if (sigla, normalize_text(atual)) in ja_no_mapa:
                continue
            estado = (ConfigState.objects.filter(country__code__iexact=sigla,
                                                 name_ascii=normalize_text(atual)).first())
            if estado is not None and estado.name != nome_novo:
                ja_no_mapa.add((sigla, normalize_text(atual)))
                saida['estados'].append({'sigla': sigla, 'de': estado.name,
                                         'para': nome_novo, 'fonte': 'curado'})
                curados += 1
                continue
            doNome = ConfigCity.objects.filter(state__country__code__iexact=sigla,
                                               name_ascii=normalize_text(atual))
            # Mesmo critério da passada das cidades: o piso só vale contra
            # HOMÔNIMO. Cidade única no país entra pelo nome curado, por menor
            # que ela seja.
            if doNome.count() > 1:
                doNome = doNome.filter(populacao__gte=PISO_DE_HOMONIMO)
            cidade = doNome.select_related('state').order_by('-populacao').first()
            if cidade is None or cidade.name == nome_novo:
                continue
            if (sigla, normalize_text(cidade.name)) in {
                    (x['sigla'], normalize_text(x['de'])) for x in saida['cidades']}:
                continue
            saida['cidades'].append({'sigla': sigla, 'estado': cidade.state.name,
                                     'de': cidade.name, 'para': nome_novo, 'fonte': 'curado'})
            curados += 1
        if curados:
            self.stdout.write(f'  {curados} lugares vieram só da curadoria')

        destino = Path(o['saida']) if o['saida'] else CAMINHO_DO_MAPA
        destino.parent.mkdir(parents=True, exist_ok=True)
        for chave in saida:
            saida[chave].sort(key=lambda x: (x.get('sigla', ''), x.get('estado', ''), x['de']))
        cabeca = {
            '_leia': ('Mapa de renomeação para português. Gerado por "manage.py '
                      'gerar_nomes_em_portugues"; aplicado por "manage.py nomes_em_portugues". '
                      'Curadoria em config_api/curadoria_pt.py.'),
            'fonte_das_cidades': fonte,
        }
        destino.write_text(json.dumps({**cabeca, **saida}, ensure_ascii=False, indent=1) + '\n',
                           encoding='utf-8')

        self.stdout.write(self.style.MIGRATE_HEADING('Mapa'))
        self.stdout.write(f"  países {len(saida['paises'])} · estados {len(saida['estados'])} · "
                          f"cidades {len(saida['cidades'])}")
        for motivo, n in sorted(contas.items()):
            self.stdout.write(f'  ({motivo}: {n})')
        self.stdout.write(self.style.SUCCESS(f'  gravado em {destino}'))

    def _decidir(self, atual, doGeoNames, populacao=None, sigla='', homonimos=1):
        """O nome que vale para este lugar, e de onde ele veio.

        A ordem é sempre a mesma: a mão humana primeiro (`TROCAS`), a recusa
        depois (`BLOQUEIOS`), a fonte por último. Devolve (None, motivo) quando
        não há o que renomear.
        """
        mao = _curado(TROCAS, sigla, atual)
        if mao:
            if homonimos > 1 and populacao is not None and populacao < PISO_DE_HOMONIMO:
                return None, 'homônimo pequeno de nome curado'
            return (mao, 'curado') if mao != atual else (None, 'já em português')
        if not doGeoNames:
            return None, 'sem nome em português'
        recusados = _curado(BLOQUEIOS, sigla, atual) or ()
        recusados = (recusados,) if isinstance(recusados, str) else tuple(recusados)
        if any(normalize_text(r) == normalize_text(doGeoNames) for r in recusados):
            return None, 'recusado pela curadoria'
        # A MESMA PALAVRA, ESCRITA DE OUTRO JEITO — quem tem mais acento ganha.
        #
        # "Varaždin County" tem em português "Varazdin": a mesma palavra com os
        # diacríticos perdidos no caminho, mais a tradução de "County" (que é
        # ganho de verdade). "Møre og Romsdal" tem "More og Romsdal", e aí não
        # há ganho nenhum — é só perda. Nos dois casos o nome que vale é o que
        # conserva a grafia: "Varaždin" e "Møre og Romsdal". Na mão contrária
        # vale o mesmo critério: "Bogota" → "Bogotá" é ganho, e passa.
        nosso = ' '.join(p for p in atual.split()
                         if normalize_text(p) not in PALAVRAS_ADMINISTRATIVAS) or atual
        if _mesma_palavra(nosso, doGeoNames):
            melhor = max((nosso, doGeoNames), key=_quanto_de_acento)
            return (melhor, 'geonames') if melhor != atual else (None, 'já em português')
        limpo = serve_como_nome_pt(doGeoNames, atual)
        if not limpo:
            return None, 'já em português'
        if populacao is not None and populacao < PISO_DE_POPULACAO and not _parecido(atual, limpo):
            return None, 'vilarejo com nome sem parecença'
        return limpo, 'geonames'
