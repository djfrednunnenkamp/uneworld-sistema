"""Leitura de CSV para as telas de importação.

O mesmo leitor servia agências e fornecedores em CÓPIAS separadas — e cada
planilha do mundo real traz uma variação nova (BOM do Excel, latin-1, ponto e
vírgula, cabeçalho com acento perdido). Corrigir isso em dois lugares e esquecer
o terceiro é questão de tempo, então ele mora aqui.

O que é genérico fica neste módulo; o que é do cadastro (quais colunas existem,
como normalizar cada campo) continua no importador de cada app.
"""
import csv
import io
import re
import unicodedata

MAX_BYTES = 12 * 1024 * 1024   # 12 MB
MAX_ROWS = 200_000


class ImportError_(Exception):
    """Erro de leitura do arquivo — a mensagem vai direto para a tela."""


def fold(texto):
    """Minúsculas, sem acento e sem espaço sobrando."""
    s = unicodedata.normalize('NFKD', str(texto or ''))
    s = ''.join(c for c in s if not unicodedata.combining(c))
    return re.sub(r'\s+', ' ', s).strip().lower()


def fold_header(h):
    """`fold` + remove o que não for [a-z0-9? ] — tolera cabeçalho com acento
    perdido no caminho ("RazÃ£o Social" → "razao social")."""
    f = fold(h)
    f = re.sub(r'[^a-z0-9? ]', '', f)
    return re.sub(r'\s+', ' ', f).strip()


def _e_subsequencia(curto, longo):
    """Todas as letras de `curto` aparecem em `longo`, na ordem."""
    it = iter(longo)
    return all(c in it for c in curto)


MAX_LETRAS_PERDIDAS = 3


def campo_do_cabecalho(h, aliases):
    """O campo canônico de um cabeçalho — MESMO com o acento perdido.

    O arquivo exportado de outro sistema às vezes chega com os acentos
    quebrados ("Raz�o Social", "Comiss�o", "Endere�o"): o byte vira o caractere
    de substituição e some na limpeza, então "razao social" não bate com
    "razo social" — e a coluna era ignorada EM SILÊNCIO. A agência entrava sem
    razão social, sem comissão e sem endereço, e ninguém via o porquê.

    Quando o nome limpo não é conhecido, ele é procurado como SUBSEQUÊNCIA dos
    apelidos (faltando até 3 letras) e só vale se a resposta for uma só —
    "conta" e "contato" continuam distintos (o nome exato ganha) e um palpite
    ambíguo é descartado.
    """
    f = fold_header(h)
    if not f:
        return None
    campo = aliases.get(f)
    if campo:
        return campo
    achados = {c for apelido, c in aliases.items()
               if 0 < len(apelido) - len(f) <= MAX_LETRAS_PERDIDAS and _e_subsequencia(f, apelido)}
    return achados.pop() if len(achados) == 1 else None


def detect_delimiter(sample):
    counts = {d: sample.count(d) for d in (';', ',', '\t', '|')}
    best = max(counts, key=counts.get)
    return best if counts[best] > 0 else ','


def parse_csv_bytes(data, aliases, obrigatorias=(), erro_obrigatorias=''):
    """bytes → (rows, mapping).

    `rows` são dicts {campo canônico: valor cru}; `mapping` diz qual cabeçalho
    original virou cada campo. `aliases` mapeia cabeçalho normalizado → campo.
    `obrigatorias` é o conjunto de campos sem os quais o arquivo não serve (basta
    UM deles estar presente).
    """
    if data is None:
        raise ImportError_('Arquivo vazio.')
    if len(data) > MAX_BYTES:
        raise ImportError_('Arquivo muito grande (máx. 12 MB).')
    try:
        text = data.decode('utf-8-sig')
    except UnicodeDecodeError:
        text = data.decode('latin-1')
    text = text.replace('\r\n', '\n').replace('\r', '\n')
    if not text.strip():
        raise ImportError_('Arquivo vazio.')

    reader = csv.reader(io.StringIO(text), delimiter=detect_delimiter(text.split('\n', 1)[0]))
    try:
        header = next(reader)
    except StopIteration:
        raise ImportError_('Arquivo sem cabeçalho.')

    col_field, mapping = [], {}
    for h in header:
        field = campo_do_cabecalho(h, aliases)
        col_field.append(field)
        if field and field not in mapping:
            mapping[field] = (h or '').strip()

    if obrigatorias and not any(f in mapping for f in obrigatorias):
        raise ImportError_(erro_obrigatorias or 'O arquivo não tem as colunas esperadas.')

    rows = []
    ncols = len(header)
    for values in reader:
        if not any((v or '').strip() for v in values):
            continue                      # linha totalmente vazia
        raw = {}
        for i, field in enumerate(col_field):
            if not field:
                continue
            val = values[i] if i < len(values) else ''
            if field not in raw:          # a 1ª coluna reconhecida vence
                raw[field] = val
        # Número de colunas diferente do cabeçalho: aspas ou separador sobrando
        # no meio do texto. Os valores estão DESLOCADOS (o nome cai no campo do
        # e-mail), então é melhor recusar a linha do que gravar lixo — quem
        # analisa transforma `_ncols` em erro.
        if len(values) != ncols:
            raw['_ncols'] = (len(values), ncols)
        rows.append(raw)
        if len(rows) > MAX_ROWS:
            raise ImportError_(f'Arquivo excede o limite de {MAX_ROWS} linhas.')
    return rows, mapping
