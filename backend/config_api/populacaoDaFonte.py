"""A POPULAÇÃO DE UMA CIDADE SÓ VALE SE A FONTE A CONFIRMAR PARA AQUELE LUGAR.

O catálogo apareceu com a população de uma cidade repetida em todas as suas
homônimas do mesmo país. Medido: **doze** "Porto Alegre" no Brasil — Roraima,
Paraná, Acre, Bahia, Pará, Maranhão… —, todas com 1.488.252 habitantes, que é a
do Rio Grande do Sul. Quarenta e seis "Riverside" no mundo com os 317.261 da
Califórnia. Três "São Paulo" em Portugal com os mesmos 2.728.

QUEM PAGA É A BUSCA, e é por isso que isto importa. A população é o desempate:
é ela que faz "munique" achar Munique e não Muñique, um povoado de trezentos
habitantes. Com a população copiada, **todo vilarejo homônimo vira cidade
grande** — e é literalmente o que se via ao escrever "porto": uma lista com doze
"Porto Alegre" antes do Porto.

NÃO FOI O IMPORTADOR QUE ESCREVEU ISSO. Ele grava a população da própria linha
do GeoNames, e há teste dos dois caminhos e da sequência do deploy
(`tests_populacao_da_fonte.py`). O estrago é de uma passagem avulsa, de antes —
mas o que impede de voltar não é saber de onde veio: é o catálogo se conferir.

COMO SE CONFERE, e por que a coordenada é a prova

    MESMO NOME a menos de 50 km          →  vale o número DA FONTE
    nada assim por perto                 →  o lugar é pequeno demais: ZERO
    sem coordenada + nome ÚNICO no país  →  vale o número da fonte
    sem coordenada + nome repetido       →  não dá para saber qual: ZERO

Casar só pelo NOME não serve de prova, e é aí que está a sutileza: o nome é
justamente o que foi copiado. Procurar "Aldeia Nova" na fonte acha a de Beja
(4.040 habitantes) e confirmaria as outras onze — que é o erro, não a correção.
A coordenada é de cada lugar; o nome é de todos eles.

MAS A COORDENADA NÃO PODE SER COBRADA POR IGUALDADE EXATA — e isso custou caro
para aprender. A primeira versão exigia o número idêntico e **zerou Porto Alegre
do Rio Grande do Sul**: a coordenada dela no catálogo é -30,0324999, vinda do
geocodificador que preencheu as cidades antigas, e a do GeoNames é -30,03306.
Sessenta metros de diferença, e a cidade "não existia" para a fonte. Por isso o
que vale é PROXIMIDADE: a menos de dois quilômetros é o mesmo lugar; a dois mil
e quinhentos, como o Pôrto Alegre do Acre, não é.

E o nome volta como REDE, não como prova: a menos de cinquenta quilômetros, com
o mesmo nome, ainda é o mesmo lugar — é o que cobre a cidade cuja coordenada no
cadastro aponta para um ponto qualquer do município.

ZERO NÃO É MENTIRA: é "não sabemos quanta gente mora". O sistema já trata assim
quem tem zero, e mentir para cima é o que estragou a busca.

QUEM ENTRA NA CONFERÊNCIA. Quem declara 500 habitantes ou mais (a fonte pode
contradizê-lo) e quem declara ZERO (não há o que perder: só pode subir). Quem
declara um número pequeno mas não nulo fica como está — ver abaixo.

O CORTE DOS 500 HABITANTES. A fonte padrão é o `cities500`, que garante conter
todo lugar com mais de 500 habitantes — e é só sobre esses que ela pode dizer
"não conheço, logo é pequeno". Quem declara menos de 500 fica como está: a fonte
não o contradiz, e o número está abaixo de qualquer decisão que o sistema tome
(o piso da busca é vinte mil).
"""
from django.db.models import Count, Q

from .models import ConfigCity
from .textsearch import normalize_text

#: Até quanto a fonte não pode contradizer ninguém (ver o cabeçalho).
PISO_DA_FONTE = 500

#: Quantas cidades de mesmo nome, mesmo país e MESMA população bastam para
#: dizer que houve cópia. Duas podem ser coincidência; três com o mesmo número
#: exato, acima de 500 habitantes, não são.
REPETICOES_QUE_DENUNCIAM = 3


def grupos_suspeitos():
    """O sinal BARATO que decide se vale baixar a fonte.

    Uma consulta no próprio catálogo, sem internet: grupos de três ou mais
    cidades do mesmo país, mesmo nome e exatamente a mesma população acima do
    piso. É o dedo digital da cópia.

    SÓ CONTA QUEM TEM COORDENADA, e não é detalhe: a pergunta do sinal é "há
    trabalho que eu consiga fazer?", e cidade sem coordenada esta conferência
    nunca zera — não há prova de que o lugar seja pequeno (ver o cabeçalho).
    Contando-as, o sinal ficaria aceso para sempre e a etapa baixaria a fonte em
    toda subida para não poder mudar nada.
    """
    return (ConfigCity.objects
            .filter(populacao__gte=PISO_DA_FONTE, latitude__isnull=False)
            .values('state__country_id', 'name_ascii', 'populacao')
            .annotate(n=Count('id'))
            .filter(n__gte=REPETICOES_QUE_DENUNCIAM)
            .count())


#: A que distância, COM O MESMO NOME, ainda é o mesmo lugar. A mesma cidade
#: descrita por duas fontes difere em metros; cinquenta quilômetros dão folga
#: para o cadastro que guarda um ponto qualquer do município, e continuam longe
#: dos dois mil e quinhentos que separam o Porto Alegre do Rio Grande do Sul do
#: Pôrto Alegre do Acre.
PERTO_COM_O_MESMO_NOME_EM_KM = 50.0

#: O lado da célula da grade, em graus. A busca olha a célula do ponto e as
#: oito ao redor, então a célula precisa cobrir o raio: meio grau são ~55 km, e
#: é o que evita comparar cada cidade com as 235 mil linhas da fonte.
CELULA = 0.5


def _km(lat1, lon1, lat2, lon2):
    """Distância aproximada em quilômetros (plana, que a esta escala basta)."""
    import math
    dy = (lat1 - lat2) * 111.32
    dx = (lon1 - lon2) * 111.32 * math.cos(math.radians((lat1 + lat2) / 2))
    return math.hypot(dx, dy)


def indices_da_fonte(linhas):
    """Da fonte para duas tabelas: uma GRADE por coordenada e uma por nome.

    `linhas` é o que `importar_cidades_do_mundo._linhas` devolve — uma lista de
    colunas do GeoNames por vez. A tabela por nome guarda o CONJUNTO de
    populações daquele nome no país: mais de um valor significa que o nome não
    diz de qual lugar se trata.
    """
    grade, por_nome = {}, {}
    for c in linhas:
        if len(c) < 15 or c[6] != 'P':
            continue
        sigla = (c[8] or '').upper()
        try:
            lat, lon = float(c[4]), float(c[5])
        except (TypeError, ValueError):
            continue
        pop = int(c[14]) if c[14].isdigit() else 0
        nomes = {normalize_text(c[1]), normalize_text(c[2])}
        grade.setdefault((sigla, int(lat / CELULA), int(lon / CELULA)), []).append(
            (lat, lon, pop, nomes))
        for nome in nomes:
            # O LUGAR, não o número: dois nomes que caem no mesmo ponto são uma
            # resposta só; em pontos diferentes, são duas.
            por_nome.setdefault((sigla, nome), set()).add((round(lat, 4), round(lon, 4), pop))
    return grade, por_nome


def _e_o_mesmo_nome(nome, apelidos, nomes_da_fonte):
    """O nome do catálogo e o da fonte descrevem o mesmo lugar?

    Os apelidos entram porque o catálogo está em PORTUGUÊS e a fonte não:
    "Munique" não é "Munich", mas a coluna `aliases` da cidade guarda o nome
    internacional justamente para casos assim.
    """
    if nome in nomes_da_fonte:
        return True
    return bool(apelidos) and any(n and n in apelidos for n in nomes_da_fonte)


def _da_fonte(grade, sigla, lat, lon, nome, apelidos=''):
    """O lugar da fonte que corresponde a este ponto: `(distância, chave, população)`.

    PRECISA SER O MESMO PONTO **E** O MESMO NOME. Só a proximidade não basta, e
    a razão é grande: o catálogo tem 3,4 milhões de lugares e a fonte tem 235
    mil. Todo vilarejo a um quilômetro de uma cidade da fonte herdaria a
    população dela — trocaríamos um erro de cópia por outro, na direção
    contrária. O nome é o que diz que os dois pontos são a mesma coisa.
    """
    celula_lat, celula_lon = int(lat / CELULA), int(lon / CELULA)
    achado = None
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            for flat, flon, pop, nomes in grade.get((sigla, celula_lat + dy, celula_lon + dx), ()):
                if not _e_o_mesmo_nome(nome, apelidos, nomes):
                    continue
                d = _km(lat, lon, flat, flon)
                if d <= PERTO_COM_O_MESMO_NOME_EM_KM and (achado is None or d < achado[0]):
                    achado = (d, (sigla, flat, flon), pop)
    return achado


def _pelo_nome(por_nome, sigla, cidade, nome_anterior):
    """A população do lugar, perguntada pelos nomes em que se pode confiar.

    Dois nomes, nesta ordem, e o primeiro que aponta para UM ÚNICO lugar
    responde:

      1. o nome PRINCIPAL da cidade;
      2. o nome que ela tinha ANTES de o catálogo ser traduzido — a linha
         `fonte='renomeacao'`, que é o próprio catálogo dizendo "isto aqui era
         Beijing". É o que reconecta "Pequim" à fonte, que não conhece esse
         nome.

    QUALQUER OUTRO APELIDO FICA DE FORA, e isso não é excesso de zelo: os 336
    mil nomes vindos do GeoNames trazem ruído, e o ruído estraga a resposta.
    Medido: Pequim tem "Beixin" entre os nomes alternativos, que é uma outra
    cidade chinesa — perguntando por todos os nomes, as duas apareciam, a
    resposta virava ambígua e Pequim ficava sem população. O mesmo ruído que
    faz "cancun" achar Changchun (ver o item do ranking no guia).

    A coluna `aliases` também não entra: ela guarda vários nomes juntos,
    separados por espaço ("nova iorque york new city"), e não dá para saber onde
    um termina e o outro começa — fatiada em palavras, "york" casa com York da
    Pensilvânia.
    """
    for nome in (cidade.name_ascii, nome_anterior):
        lugares = por_nome.get((sigla, nome), ()) if nome else ()
        if len(lugares) == 1:
            return next(iter(lugares))[2]
    return None


def conferir(linhas, aplicar=True, ao_vivo=None, lote=2000):
    """Confere a população de todo o catálogo contra a fonte.

    Com `aplicar=False` só conta — é o que o `--conferir` do preparo usa.
    Devolve um dicionário com o que aconteceu.
    """
    from .models import ConfigState

    grade, por_nome = indices_da_fonte(linhas)
    # O país de cada estado, de uma vez: são milhares de estados contra milhões
    # de cidades, e perguntar por cidade seria uma consulta por linha.
    siglas = {i: (c or '').upper() for i, c in
              ConfigState.objects.values_list('id', 'country__code')}

    # O NOME QUE CADA CIDADE TINHA ANTES DA TRADUÇÃO, de uma consulta só: é ele
    # que reconecta "Pequim" à fonte, que a chama de "Beijing". São 3.618
    # linhas — nada perto do catálogo.
    from .models import ConfigPlaceName
    nome_anterior = dict(ConfigPlaceName.objects.filter(city__isnull=False, fonte='renomeacao')
                         .values_list('city_id', 'name_ascii'))

    conta = {'conferidas': 0, 'ja_certas': 0, 'corrigidas': 0, 'zeradas': 0}
    pendentes, vistas = [], 0

    def gravar():
        if pendentes and aplicar:
            ConfigCity.objects.bulk_update(pendentes, ['populacao'], batch_size=1000)
        pendentes.clear()

    # QUEM ENTRA: quem diz ter 500+ (a fonte pode desmenti-lo) e quem diz ZERO
    # (não há o que perder — só pode subir). Quem diz um número pequeno mas não
    # nulo fica de fora: a fonte padrão não o conhece e não pode contradizê-lo.
    de_interesse = Q(populacao__gte=PISO_DA_FONTE) | Q(populacao=0)
    # UM LUGAR DA FONTE ALIMENTA UMA CIDADE SÓ, e é a mais próxima dele.
    #
    # Sem isso, país pequeno quebra a regra: Cabo Verde tem SETE lugares
    # chamados "Achadinha", todos dentro dos cinquenta quilômetros do único
    # "Achadinha" da fonte — e os sete ficavam com os mesmos 7.359 habitantes,
    # que é precisamente a cópia que se está desfazendo. A mais perto é aquele
    # lugar; as outras são outros lugares, e a fonte não as conhece.
    disputa, guardadas = {}, {}
    for cidade in (ConfigCity.objects.filter(de_interesse)
                   .only('id', 'state_id', 'populacao', 'latitude', 'longitude', 'name_ascii', 'aliases')
                   .iterator(chunk_size=5000)):
        conta['conferidas'] += 1
        vistas += 1
        sigla = siglas.get(cidade.state_id, '')
        if cidade.latitude is not None and cidade.longitude is not None:
            achado = _da_fonte(grade, sigla, float(cidade.latitude), float(cidade.longitude),
                               cidade.name_ascii, cidade.aliases)
            if achado is not None:
                distancia, lugar, pop = achado
                guardadas[cidade.id] = (lugar, pop, cidade.populacao)
                if lugar not in disputa or distancia < disputa[lugar][0]:
                    disputa[lugar] = (distancia, cidade.id)
                if ao_vivo and vistas % 50000 == 0:
                    ao_vivo(vistas)
                continue
            # A fonte não tem, naquele ponto, nenhum lugar com este nome. A
            # coordenada PROVA que o lugar não está entre os que a fonte
            # conhece — logo é pequeno. Isso desmente quem dizia ser grande.
            certo = 0 if cidade.populacao >= PISO_DA_FONTE else cidade.populacao
        else:
            # SEM COORDENADA NÃO HÁ PROVA DE QUE O LUGAR SEJA PEQUENO — aqui só
            # se pode SUBIR, nunca zerar.
            #
            # É a lição de Munique. As cidades antigas do catálogo não têm
            # coordenada, e o nome delas está em PORTUGUÊS: "munique" não existe
            # no GeoNames, que a chama de "Munich". Zerando o que o nome não
            # confirma, Munique, Lisboa, Pequim e Nova York — as cidades que o
            # sistema mais usa — foram todas a zero de uma vez.
            #
            # Por isso a pergunta aqui é feita com TODOS os nomes do lugar (o
            # principal e os alternativos, que é onde "munich" está guardado), e
            # ela só é respondida quando todos apontam para o mesmo número.
            certo = _pelo_nome(por_nome, sigla, cidade, nome_anterior.get(cidade.id))
            if certo is None:
                certo = cidade.populacao
        if certo == cidade.populacao:
            conta['ja_certas'] += 1
            continue
        conta['zeradas' if certo == 0 else 'corrigidas'] += 1
        cidade.populacao = certo
        pendentes.append(cidade)
        if len(pendentes) >= lote:
            gravar()
        if ao_vivo and vistas % 50000 == 0:
            ao_vivo(vistas)

    # E agora a disputa: quem estava mais perto fica com o número do lugar; as
    # outras não são aquele lugar.
    for city_id, (lugar, pop, atual) in guardadas.items():
        certo = pop if disputa[lugar][1] == city_id else (
            0 if atual >= PISO_DA_FONTE else atual)
        if certo == atual:
            conta['ja_certas'] += 1
            continue
        conta['zeradas' if certo == 0 else 'corrigidas'] += 1
        pendentes.append(ConfigCity(id=city_id, populacao=certo))
        if len(pendentes) >= lote:
            gravar()
    gravar()
    return conta
