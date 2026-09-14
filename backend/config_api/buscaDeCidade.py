"""ACHAR A CIDADE EM MILISSEGUNDOS, NUM CATÁLOGO DE MILHÕES.

O catálogo tem 3,4 milhões de cidades (e passa de 4 com o planeta inteiro). A
busca do campo de cidade era um `LIKE '%texto%'` nessa tabela, mais o mesmo
LIKE na coluna de apelidos, mais dois JOINs com LIKE (estado e país), tudo a
cada tecla. Medido neste catálogo, em SQLite:

    nome contains           520 ms
    apelidos contains       548 ms
    JOIN do estado          251 ms
    JOIN do país            313 ms
    ─────────────────────────────
    a busca inteira       1.300 ms por tecla  (4.500 ms para uma letra só)

O que este módulo faz é trocar a pergunta por outras três, em ordem de custo, e
parar assim que a lista encher.

    prefixo como FAIXA (>= 'mun' e < 'mun￿')       0,6 ms
    contains só nas cidades grandes (pop >= 20 mil)     86 ms
    contains em tudo (a rede de segurança)           1.300 ms

A PRIMEIRA É A QUE MUDA O JOGO, e ela se escreve diferente em cada banco. No
SQLite, `LIKE 'mun%'` é insensível a maiúscula e nenhum índice serve — lá vale
a FAIXA (`>= 'mun' AND < 'mun' + TOPO`), que é o que um B-tree faz: 0,6 ms. No
PostgreSQL a faixa seria errada, porque a comparação é pela collation e não
byte a byte; lá vale o `LIKE 'mun%'`, que o índice de trigramas da migração
0148 atende. Ver `faixa_do_prefixo`. Sem índice novo, e correto nos dois.

A SEGUNDA EXISTE POR CAUSA DE "sao paulo". Quem digita "paulo" não está
digitando um prefixo, e a faixa não acha nada. Mas quem procura pelo meio do
nome quase sempre procura uma cidade conhecida — e "conhecida" tem uma medida
no cadastro: a população. Varrer as 70 mil cidades acima de 20 mil habitantes
custa 86 ms; varrer os 3,4 milhões custa 1,3 s.

A TERCEIRA é a garantia de que nada some: se as duas primeiras não encheram a
página, a busca completa acontece. É rara — e é o preço de achar um vilarejo
pelo meio do nome.

O QUALIFICADOR NÃO ENTRA POR JOIN. "porto portugal" tem dois termos, e o
segundo descreve o PAÍS. Em vez de juntar as três tabelas com LIKE, o termo é
procurado primeiro nas tabelas pequenas (249 países, 4.785 estados) e vira uma
lista de ids de estado — a cidade então é filtrada por `state_id IN (…)`, que é
chave estrangeira indexada. Sai um LIKE sobre milhões e entra um IN sobre uma
lista.
"""
from django.db.models import Q

from .textsearch import normalize_text

#: O fim da faixa do prefixo. Qualquer texto que comece com `t` é maior ou
#: igual a `t` e menor que `t` + este caractere (o maior do Unicode).
TOPO = '\U0010ffff'

#: DE QUE TAMANHO A CIDADE PRECISA SER para entrar na segunda camada.
#:
#: É o corte entre "procuro uma cidade que existe no mapa" e "procuro um
#: vilarejo". Medido: acima de 20 mil habitantes são 70 mil cidades e o
#: `contains` nelas leva 86 ms; acima de 100 mil são 18 mil cidades e 23 ms.
#: Vinte mil é o ponto em que praticamente tudo o que uma agência vende está
#: dentro, e o custo ainda é de dezenas de milissegundos.
PISO_DA_SEGUNDA_CAMADA = 20_000

#: Quantos ids cada camada pode trazer. O ranking e a serialização acontecem
#: depois, sobre este conjunto — e a tela mostra algumas dezenas.
TETO_POR_CAMADA = 400


def faixa_do_prefixo(campo, termo):
    """A condição "começa com" — escrita do jeito que USA O ÍNDICE DAQUELE BANCO.

    São dois bancos com problemas opostos, e a mesma forma não serve nos dois.

    NO SQLITE (desenvolvimento), a FAIXA. `LIKE 'mun%'` ali é insensível a
    maiúscula por padrão, então nenhum índice sobre a coluna serve; já
    `name_ascii >= 'mun' AND name_ascii < 'mun' + TOPO` é uma faixa, e faixa é
    exatamente o que um B-tree faz. A comparação do SQLite é binária, então a
    faixa é *exatamente* "começa com" — medido, 0,6 ms.

    NO POSTGRESQL (produção), o `LIKE 'mun%'` — e a faixa seria ERRADA. Lá `<` e
    `>=` comparam pela COLLATION do banco, não byte a byte: fora do locale C a
    ordem linguística ignora espaço e pontuação e trata caractere desconhecido
    (o TOPO daqui é um deles) de um jeito que a faixa deixa de significar
    "começa com" — podendo trazer o que não começa e, se o caractere for
    ignorado na comparação, não trazer NADA. O `LIKE 'mun%'` não depende de
    collation nenhuma, e tem índice: o GIN de trigramas da migração
    `0148_indice_de_busca_de_lugar` cobre as cinco colunas de nome (`aliases`
    incluída), e o `pg_trgm` atende `LIKE` com qualquer padrão.

    Não dá para MEDIR o lado do Postgres aqui — o desenvolvimento é SQLite. Por
    isso a escolha não é pela velocidade medida: é pela forma que não pode estar
    ERRADA em cada banco.
    """
    from django.db import connection

    if connection.vendor == 'postgresql':
        return Q(**{f'{campo}__startswith': termo})
    return Q(**{f'{campo}__gte': termo, f'{campo}__lt': termo + TOPO})


def estados_que_casam(termo):
    """Ids de estado que o termo descreve — pelo estado ou pelo país dele.

    As duas tabelas são pequenas (4.785 estados, 249 países), então isto é uma
    consulta de microssegundos que substitui dois JOINs com LIKE sobre milhões
    de linhas. Devolve `None` quando o termo não descreve lugar nenhum — e aí
    ele só pode ser o nome da cidade.
    """
    from .models import ConfigState

    t = normalize_text(termo)
    if not t:
        return None
    curto = len(t) <= 2
    porNome = (Q(name_ascii=t) if curto else Q(name_ascii__contains=t))
    porPais = (Q(country__name_ascii=t) if curto else Q(country__name_ascii__contains=t))
    ids = set(ConfigState.objects
              .filter(porNome | porPais | Q(code__iexact=t) | Q(country__code__iexact=t))
              .values_list('id', flat=True)[:6000])
    return ids or None


def _apelidos(termo, prefixo):
    """Ids de cidade cujo OUTRO NOME casa com o termo (`ConfigPlaceName`).

    Em `prefixo=True` a consulta é uma faixa — a mesma ideia do nome principal,
    e o mesmo ganho: a tabela tem 342 mil linhas e o índice a resolve em menos
    de um milissegundo.
    """
    from .models import ConfigPlaceName

    t = normalize_text(termo)
    if not t:
        return set()
    cond = faixa_do_prefixo('name_ascii', t) if prefixo else Q(name_ascii__contains=t)
    return set(ConfigPlaceName.objects.filter(cond, city_id__isnull=False)
               .values_list('city_id', flat=True)[:4000])


def _condicao(termo, estados, apelidos, prefixo):
    """Onde um termo pode bater, numa camada."""
    t = normalize_text(termo)
    if prefixo:
        cond = faixa_do_prefixo('name_ascii', t) | faixa_do_prefixo('aliases', t)
    elif len(t) <= 2:
        # Termo de uma ou duas letras não pode ser procurado no meio da palavra
        # ("rs" traria "Ilhas Marshall"): vale a palavra inteira.
        cond = (Q(name_ascii__startswith=t) | Q(name_ascii__contains=f' {t} ')
                | Q(name_ascii__endswith=f' {t}'))
    else:
        cond = Q(name_ascii__contains=t) | Q(aliases__contains=t)
    if estados:
        cond |= Q(state_id__in=estados)
    if apelidos:
        cond |= Q(id__in=apelidos)
    return cond


def ids_das_cidades(termos, base, limite=60, piso=PISO_DA_SEGUNDA_CAMADA):
    """Os ids das cidades que casam com TODOS os termos, em camadas.

    `base` é o queryset de partida (já com os filtros de contexto, se houver).
    Devolve uma lista de ids — o ranking e a serialização acontecem fora, sobre
    um conjunto pequeno.
    """
    termos = [normalize_text(t) for t in termos if normalize_text(t)]
    if not termos:
        return []

    # As tabelas pequenas, uma vez por termo.
    estados = {t: estados_que_casam(t) for t in termos}

    def buscar(prefixo, so_grandes):
        achados = base.filter(populacao__gte=piso) if so_grandes else base
        for t in termos:
            achados = achados.filter(
                _condicao(t, estados[t], _apelidos(t, prefixo), prefixo))
        # PELA POPULAÇÃO, E SÓ DEPOIS O CORTE. A camada traz no máximo algumas
        # centenas de ids, e quem decide quais é esta ordem: procurando "sao
        # paulo", o termo "sao" e o termo "paulo" são satisfeitos por QUALQUER
        # cidade do estado de São Paulo (é assim que "porto portugal" acha o
        # Porto), então a camada casa centenas de cidades — e, cortando sem
        # ordenar, São Paulo ficava de fora e a lista abria em "Assis".
        return list(achados.order_by('-populacao').values_list('id', flat=True)[:TETO_POR_CAMADA])

    vistos, ids = set(), []

    def juntar(novos):
        for i in novos:
            if i not in vistos:
                vistos.add(i)
                ids.append(i)

    # O ATALHO: O NOME EXATO, E ELE ENTRA NA FRENTE.
    #
    # Quem terminou de escrever "munique" já disse o que queria, e existe uma
    # cidade com esse nome — procurar mais é trabalho para ninguém. A pergunta é
    # uma igualdade sobre coluna indexada (meio milissegundo), e é o que separa
    # "achei" de "vou varrer o catálogo": sem ela, todo nome inteiro caía na
    # varredura, porque nome inteiro casa com pouca coisa e a lista nunca
    # "enchia".
    #
    # Os ids dele vão PARA DENTRO da lista, e primeiro. Só checar que existe não
    # basta — e isso não é teoria: "rio de janeiro" abria em "Demétrio
    # Ribeiro". O "de" não é prefixo de nada e o Rio não entrava na camada do
    # prefixo; como a cidade exata existia, a busca parava ali e devolvia o que
    # a camada tinha conseguido casar.
    frase = ' '.join(termos)
    exatos = list(base.filter(name_ascii=frase).order_by('-populacao')
                  .values_list('id', flat=True)[:TETO_POR_CAMADA])
    juntar(exatos)

    # 1ª: o prefixo, pelo índice (sub-milissegundo).
    juntar(buscar(prefixo=True, so_grandes=False))
    if exatos:
        return ids
    # 2ª: o meio do nome, só nas cidades que alguém conhece.
    if len(ids) < limite:
        juntar(buscar(prefixo=False, so_grandes=True))
    # 3ª: a rede de segurança — o catálogo inteiro.
    #
    # A PERGUNTA AQUI NÃO É "a lista encheu?", É "ACHOU ALGUMA COISA?". Encher a
    # página é vaidade: quem escreve "munique" quer Munique, e varrer 3,4
    # milhões de linhas para completar sessenta vagas com cidades que ninguém
    # pediu custava um segundo e meio em toda busca por nome inteiro. A
    # varredura fica para o caso em que as duas primeiras não acharam NADA — o
    # vilarejo procurado pelo meio do nome, que é raro e é o único em que ela
    # ganha alguma coisa.
    if not ids:
        juntar(buscar(prefixo=False, so_grandes=False))
    return ids
