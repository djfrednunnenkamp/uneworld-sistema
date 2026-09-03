"""Normalização de texto para busca insensível a acento e caixa.

'México' / 'Mexico' / 'MÉXICO' → 'mexico'. Usado para preencher colunas
`name_ascii` (busca) e para normalizar o termo pesquisado, de modo que a busca
funcione igual com ou sem acento — em qualquer banco (SQLite/Postgres/MySQL)."""
import re
import unicodedata


def normalize_text(s):
    if not s:
        return ''
    s = unicodedata.normalize('NFKD', str(s))
    s = ''.join(c for c in s if not unicodedata.combining(c))
    return s.casefold().strip()


# Separadores entre os pedaços de uma busca: espaço, vírgula, ponto e vírgula e
# barra. É o que as pessoas digitam ao juntar cidade e país — "Porto Portugal",
# "Porto, Portugal", "Porto/Portugal".
_SEPARADORES = re.compile(r'[\s,;/]+')


def search_terms(q, limite=4):
    """Quebra a busca em termos normalizados, sem repetir e sem vazio.

    Quem procura uma cidade escreve "Porto, Portugal" — cidade E país na mesma
    linha. Comparar a frase inteira com o nome da cidade nunca acha nada, então
    a busca compara TERMO A TERMO: cada pedaço precisa bater em alguma coisa
    (nome, apelido, estado ou país). O limite existe para uma frase enorme não
    virar uma consulta com dezenas de junções.
    """
    vistos = []
    for pedaco in _SEPARADORES.split(normalize_text(q)):
        pedaco = pedaco.strip()
        if pedaco and pedaco not in vistos:
            vistos.append(pedaco)
    return vistos[:limite]
