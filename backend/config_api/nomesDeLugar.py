"""OS OUTROS NOMES DE UM LUGAR — como se guarda, como se busca.

O catálogo tem UM nome por lugar, vindo das fontes em inglês/local. Quem
trabalha aqui escreve em português, o passageiro escreve como aprendeu, e a
mesma cidade aparece de três jeitos ("Kraków", "Krakow", "Cracóvia"). Este
módulo é o lugar onde os nomes a mais vivem e por onde a busca passa.

DUAS REGRAS QUE NÃO SE NEGOCIAM:

  1. **Nada aqui altera o lugar.** Acrescentar nome é inserir linha numa tabela
     à parte; o país, o estado e a cidade continuam com o mesmo id, o mesmo
     nome e os mesmos vínculos. É o que garante que nenhum roteiro perca a
     cidade dele — são treze FKs apontando para o catálogo.
  2. **Nome repetido não entra duas vezes.** A comparação é pelo normalizado
     (minúsculo, sem acento), então "Munique" e "munique" são o mesmo nome, e
     um nome igual ao principal não vira linha nenhuma (ele já é buscável).
"""
from django.db import IntegrityError, transaction

from .textsearch import normalize_text

#: Quanto se guarda por lugar. O GeoNames traz cidade com oitenta grafias, em
#: todo alfabeto que existe; guardar tudo incharia a tabela sem melhorar busca
#: nenhuma de quem escreve em alfabeto latino.
LIMITE_POR_LUGAR = 25

#: Tamanho da coluna — nome maior que isto é outra coisa (uma frase, um erro).
MAX_TAMANHO = 150


def _campo(lugar):
    """Qual vínculo preencher, pelo tipo do lugar."""
    nome = lugar.__class__.__name__
    return {'ConfigCountry': 'country', 'ConfigState': 'state', 'ConfigCity': 'city'}.get(nome)


def nomes_do_lugar(lugar):
    """As linhas de nome alternativo daquele lugar."""
    from .models import ConfigPlaceName
    campo = _campo(lugar)
    if not campo:
        return ConfigPlaceName.objects.none()
    return ConfigPlaceName.objects.filter(**{campo: lugar})


def serve_como_nome(texto, principal=''):
    """Este texto vira um nome alternativo? Devolve o texto limpo, ou ''.

    Descarta o vazio, o grande demais, o que só tem pontuação e o que é igual ao
    nome principal — este último porque a busca já o encontra, e guardá-lo seria
    uma linha que não muda nada.
    """
    t = ' '.join(str(texto or '').split())
    if not t or len(t) > MAX_TAMANHO:
        return ''
    n = normalize_text(t)
    if not n or not any(c.isalnum() for c in n):
        return ''
    if principal and n == normalize_text(principal):
        return ''
    return t


def acrescentar_nome(lugar, texto, idioma='', fonte='manual'):
    """Acrescenta UM nome ao lugar. Devolve a linha criada, ou None.

    Devolve None quando o nome não serve, quando o lugar já tem aquele nome ou
    quando já chegou ao teto — nunca levanta por isso. Acrescentar nome é uma
    operação de enriquecimento: ela não pode derrubar uma importação inteira
    porque uma cidade tinha um apelido a mais.
    """
    from .models import ConfigPlaceName
    campo = _campo(lugar)
    limpo = serve_como_nome(texto, getattr(lugar, 'name', ''))
    if not campo or not limpo:
        return None
    n = normalize_text(limpo)
    ja = nomes_do_lugar(lugar)
    if ja.filter(name_ascii=n).exists():
        return None
    if ja.count() >= LIMITE_POR_LUGAR:
        return None
    try:
        with transaction.atomic():
            return ConfigPlaceName.objects.create(
                **{campo: lugar}, name=limpo, idioma=(idioma or '')[:12], fonte=fonte)
    except IntegrityError:
        # Corrida com outra importação: o nome já existe, que é o resultado que
        # se queria de qualquer jeito.
        return None


def ids_que_casam(termo, tipo):
    """Ids dos lugares de um tipo cujo NOME ALTERNATIVO casa com o termo.

    Fica separado da consulta principal de propósito: juntar a tabela de nomes
    na consulta das cidades obrigaria a um DISTINCT sobre 138 mil linhas a cada
    tecla. Aqui é uma varredura numa tabela pequena, e o resultado entra como
    uma lista de ids.

    O casamento é o MESMO do nome principal (ver `buscaDeLugar._casa`): termo de
    até dois caracteres tem de ser palavra inteira, senão "RS" acharia toda
    cidade que tem "rs" no meio.
    """
    from django.db.models import Q

    from .models import ConfigPlaceName
    campo = {'pais': 'country_id', 'estado': 'state_id', 'cidade': 'city_id'}.get(tipo)
    if not campo:
        return []
    t = normalize_text(termo)
    if not t:
        return []
    # Sem o `i`: a coluna já é normalizada, e é assim que o índice de trigramas
    # do Postgres entra na jogada (ver `buscaDeLugar._casa`).
    if len(t) <= 2:
        cond = (Q(name_ascii__startswith=t) | Q(name_ascii__contains=f' {t} ')
                | Q(name_ascii__endswith=f' {t}'))
    else:
        cond = Q(name_ascii__contains=t)
    return list(ConfigPlaceName.objects.filter(cond, **{f'{campo}__isnull': False})
                .values_list(campo, flat=True)[:4000])


def por_utilidade(nomes, principal):
    """Ordena os candidatos pelo que alguém REALMENTE digitaria.

    A lista do GeoNames vem em ordem alfabética, e cortar os primeiros vinte e
    cinco dela é um sorteio: Zürich ficou com "Cirihe", "Cjurikh" e "Su-la-sie"
    — transliterações do russo, do mongol e do chinês — enquanto "Zurique",
    que é o nome que alguém aqui escreve, ficou de fora do corte.

    A régua é a PARECENÇA com o nome principal, e o COMEÇO pesa mais que o
    resto: "Zurique" e "Zürich" começam iguais, "Cjurikh" não — embora a conta
    de semelhança bruta dê empate entre os dois (as mesmas letras, em outra
    ordem). Empate desempata pelo mais curto, que costuma ser o nome de uso e
    não a forma oficial estendida.

    Não é filtro — nada é descartado por isto. É só a ORDEM em que os nomes
    entram, para que o corte, quando houver, caia no que ninguém procuraria.
    """
    from difflib import SequenceMatcher
    base = normalize_text(principal)

    def prefixo(a, b):
        i = 0
        while i < min(len(a), len(b)) and a[i] == b[i]:
            i += 1
        return i

    def nota(t):
        n = normalize_text(t)
        return (-prefixo(base, n) * 2 - SequenceMatcher(None, base, n).ratio() * 3, len(n))
    return sorted(nomes, key=nota)


def ids_com_nome_exato(q, tipo):
    """Ids dos lugares cujo OUTRO NOME é exatamente o que foi escrito.

    Sem isto, escrever "Colônia" trazia primeiro as Colonias dos Estados Unidos
    (que se chamam assim) e Köln — cujo nome alternativo é exatamente "Colônia"
    — aparecia depois, no meio de uma lista alfabética. Quem escreve o nome
    inteiro de um lugar quer AQUELE lugar; um nome alternativo exato vale tanto
    quanto o nome principal exato.
    """
    from .models import ConfigPlaceName
    campo = {'pais': 'country_id', 'estado': 'state_id', 'cidade': 'city_id'}.get(tipo)
    n = normalize_text(q)
    if not campo or not n:
        return []
    return list(ConfigPlaceName.objects.filter(name_ascii=n, **{f'{campo}__isnull': False})
                .values_list(campo, flat=True)[:200])


def acrescentar_varios(lugar, textos, idioma='', fonte='manual'):
    """Vários nomes de uma vez, para as importações.

    O caminho de um em um custa três consultas por nome — com 26 mil cidades
    isso vira meia hora de banco. Aqui é UMA consulta para saber o que já
    existe e UMA inserção para o resto; `ignore_conflicts` cobre a corrida com
    outra importação rodando junto.

    Devolve quantos entraram.
    """
    from .models import ConfigPlaceName
    campo = _campo(lugar)
    if not campo:
        return 0
    principal = getattr(lugar, 'name', '')
    limpos = {}
    for t in por_utilidade(list(textos), principal):
        limpo = serve_como_nome(t, principal)
        if limpo:
            limpos.setdefault(normalize_text(limpo), limpo)
    if not limpos:
        return 0

    ja = set(nomes_do_lugar(lugar).values_list('name_ascii', flat=True))
    vagas = LIMITE_POR_LUGAR - len(ja)
    if vagas <= 0:
        return 0
    novos = [ConfigPlaceName(**{campo: lugar}, name=texto, name_ascii=n,
                             idioma=(idioma or '')[:12], fonte=fonte)
             for n, texto in limpos.items() if n not in ja][:vagas]
    if not novos:
        return 0
    ConfigPlaceName.objects.bulk_create(novos, ignore_conflicts=True)
    return len(novos)


#: Palavras que só dizem "isto é uma divisão administrativa" e mudam de fonte
#: para fonte: o GeoNames diz "Tibet", o catálogo diz "Tibet Autonomous
#: Region"; um diz "Lisboa", o outro "Lisbon District". Tirar essas palavras dos
#: dois lados é o que faz os dois nomes se encontrarem.
PALAVRAS_DE_DIVISAO = {
    'region', 'regiao', 'province', 'provincia', 'state', 'estado', 'department',
    'departamento', 'district', 'distrito', 'governorate', 'prefecture', 'county',
    'oblast', 'krai', 'okrug', 'republic', 'republica', 'autonomous', 'autonoma',
    'municipality', 'municipio', 'canton', 'canton', 'territory', 'territorio',
    'special', 'administrative', 'metropolitan', 'city', 'cidade', 'of', 'de', 'do',
    'da', 'the', 'la', 'le', 'el', 'sheng', 'shi', 'zizhiqu', 'ken', 'do',
}


def miolo_do_nome(nome):
    """O nome da divisão sem as palavras que só dizem que ela é uma divisão.

    "Tibet Autonomous Region" e "Tibet" viram a mesma coisa; "Canton of Valais"
    e "Valais" também. Serve para CASAR nomes de fontes diferentes — nunca para
    gravar: o que se guarda é sempre o nome como ele veio.
    """
    palavras = [p for p in normalize_text(nome).split() if p not in PALAVRAS_DE_DIVISAO]
    return ' '.join(palavras)


def casar_estado(nome_de_fora, por_nome):
    """Acha o estado do catálogo que corresponde a um nome de fora.

    `por_nome` é o dicionário {nome normalizado: estado} daquele país, já
    incluindo os outros nomes. A ordem é do mais seguro para o menos:

      1. o nome igual;
      2. o miolo do nome igual ao miolo de um (e só um) estado — "Tibet" acha
         "Tibet Autonomous Region", mas um miolo que serve a dois estados não
         acha nenhum.

    Devolve None quando não dá para ter certeza. Pendurar cidade no estado
    errado é pior que deixá-la de fora: ninguém percebe.
    """
    alvo = normalize_text(nome_de_fora)
    if not alvo:
        return None
    direto = por_nome.get(alvo)
    if direto is not None:
        return direto
    miolo = miolo_do_nome(nome_de_fora)
    if not miolo:
        return None
    candidatos = {id(v): v for k, v in por_nome.items() if miolo_do_nome(k) == miolo}
    return next(iter(candidatos.values())) if len(candidatos) == 1 else None
