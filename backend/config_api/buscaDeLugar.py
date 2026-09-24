"""QUEM DIGITA UM LUGAR NÃO SABE EM QUE NÍVEL ELE ESTÁ.

Os campos de lugar (país emissor, cidade de nascimento, naturalidade…) pediam
o país, depois o estado, depois a cidade — três passos e três listas, e quem
preenche precisava saber de antemão em que país fica a cidade que vai escrever.
Fora do sistema, na página do link que o passageiro recebe, isso é pior ainda:
a pessoa está com o documento na mão, no celular, e só quer escrever o que está
escrito ali.

Aqui a pergunta é uma só: a pessoa escreve um pedaço do que sabe — "porto",
"porto portugal", "rs", "sao paulo brasil" — e a resposta vem com os lugares
que casam, **em qualquer nível**: país, estado ou cidade. Quem escolhe o nível é
quem escolhe a linha.

A regra de casar é a mesma da busca de cidades (`textsearch.search_terms`):
TODOS os termos precisam bater em alguma coisa, e cada termo pode ser o nome do
lugar, o apelido, o estado ou o país. "porto portugal" não pode devolver Porto
Alegre.
"""
from django.db.models import Case, IntegerField, Q, Value, When

from .nomesDeLugar import ids_com_nome_exato, ids_que_casam
from .textsearch import normalize_text, search_terms

NIVEIS = ('pais', 'estado', 'cidade')


def _por_termos(base, termos, onde):
    for t in termos:
        base = base.filter(onde(t))
    return base


def _ordenado(achados, campo, termos, q, campos_de_sigla=(), ids_exatos=(), campo_do_pais=None):
    """Quem escreve "porto" quer o Porto, não Aguçadoura (que fica no distrito do
    Porto). Sem ranking a lista sai em ordem alfabética e o lugar procurado
    aparece na página três. A ordem é: o nome exato, depois quem COMEÇA com o
    que foi escrito, depois o resto — e o alfabeto só desempata."""
    from .buscaDeCidade import PISO_DA_SEGUNDA_CAMADA

    inteiro = normalize_text(q)
    primeiro = termos[0]
    # A SIGLA escrita por inteiro é o casamento mais forte que existe: quem
    # digita "RS" quer o Rio Grande do Sul, não a primeira cidade do alfabeto
    # num estado qualquer da Sérvia (cujo código de país também é RS).
    proprio = Q(**{f'{campo}__exact': inteiro}) | Q(**{f'{campo}__exact': primeiro})
    for c in campos_de_sigla:
        proprio |= Q(**{f'{c}__iexact': primeiro})
    # Nome ALTERNATIVO exato também casa: quem escreve "Colônia" quer Köln, não
    # a Colonia do Uruguai (ver `ids_com_nome_exato`).
    qualquer = (proprio | Q(id__in=list(ids_exatos))) if ids_exatos else proprio

    # MAS ELE NÃO VALE TANTO QUANTO O NOME PRÓPRIO DE OUTRA CIDADE DE VERDADE.
    #
    # É a mesma regra do combobox de cidade (`CityViewSet`), e está aqui porque
    # as duas portas têm de responder igual — é o que
    # `tests_lugar_em_todo_lugar.py` cobra. O GeoNames traz lixo na lista de
    # nomes alternativos: "Cancun" aparece como outro nome de CHANGCHUN (5,7
    # milhões de habitantes), e como tudo que era exato empatava no mesmo nível,
    # a população decidia e Cancún (888 mil) vinha depois.
    #
    # O PISO é o que impede a regra de atropelar o caso oposto: "Muñique" é um
    # povoado de trezentos habitantes cujo nome, sem acento, é exatamente
    # "munique", e ele não pode tirar Munique da frente. O apelido de uma cidade
    # de verdade vale mais que o nome próprio de um lugarejo.
    #
    # País e estado não têm população no cadastro e ficam com os dois níveis de
    # sempre.
    tem_populacao = hasattr(achados.model, 'populacao')
    if tem_populacao:
        exatos = [When(proprio & Q(populacao__gte=PISO_DA_SEGUNDA_CAMADA), then=Value(0)),
                  When(qualquer, then=Value(1))]
        fora = Value(2)
    else:
        exatos = [When(qualquer, then=Value(0))]
        fora = Value(1)
    ordem = ['_exato', '_comeca']
    # O PAÍS DA CASA DESEMPATA ANTES DO TAMANHO (Fred, 24/09/2026): digitando
    # "sa", quem preenche um documento daqui procura Salvador ou São Paulo, e
    # não Sanaa. Entra DEPOIS do nome exato e de quem começa com o termo — a
    # precisão do que foi escrito continua mandando, senão "porto portugal"
    # traria Porto Alegre.
    anotacoes = {}
    if campo_do_pais:
        anotacoes['_casa'] = Case(
            When(**{f'{campo_do_pais}__iexact': PAIS_DA_CASA}, then=Value(0)),
            default=Value(1), output_field=IntegerField())
        ordem.append('_casa')
    # O DESEMPATE É O TAMANHO DO LUGAR, e não o alfabeto.
    #
    # Com o catálogo do mundo (3,4 milhões de lugares), nome igual deixou de ser
    # exceção: "munique" bate exatamente em Muñique, um povoado espanhol de
    # trezentos habitantes, e Munich ficava atrás porque "Munich" vem depois de
    # "Muñique" no alfabeto. Quem escreve o nome de uma cidade quer a cidade —
    # e, entre duas de mesmo nome, quase sempre a maior.
    if tem_populacao:
        achados = achados.order_by()
        ordem.append('-populacao')
    ordem.append(campo[:-6] if campo.endswith('_ascii') else campo)
    return achados.annotate(
        **anotacoes,
        _exato=Case(*exatos, default=fora, output_field=IntegerField()),
        _comeca=Case(*([When(id__in=list(ids_exatos), then=Value(0))] if ids_exatos else []),
                     When(**{f'{campo}__startswith': primeiro}, then=Value(0)),
                     default=Value(1), output_field=IntegerField()),
    ).order_by(*ordem)


def _casa_com_nomes(t, tipo, campos_do_nome, campos_de_sigla):
    """O casamento normal, MAIS os outros nomes do lugar.

    "Holanda" não está em nenhuma coluna de Netherlands — está na tabela de
    nomes alternativos. A busca dos ids acontece à parte (ver
    `nomesDeLugar.ids_que_casam`): juntar aquela tabela na consulta das cidades
    obrigaria a um DISTINCT sobre 138 mil linhas a cada tecla."""
    cond = _casa(t, campos_do_nome, campos_de_sigla)
    ids = ids_que_casam(t, tipo)
    return (cond | Q(id__in=ids)) if ids else cond


def _casa(t, campos_do_nome, campos_de_sigla):
    """Onde um termo pode bater.

    O casamento é SEM o `i` de "insensível a maiúscula" de propósito: as colunas
    de nome já são normalizadas (minúsculas, sem acento) quando gravadas, então
    `contains` devolve exatamente o mesmo que `icontains` — e é a forma que o
    índice de trigramas do Postgres consegue usar. Com `icontains` o banco
    escreve `UPPER(coluna) LIKE …`, que não casa com índice nenhum e obriga a
    varrer a tabela inteira a cada tecla. As SIGLAS continuam com `iexact`:
    elas não são normalizadas ("BR", "SP").

    Termo CURTO (uma ou duas letras) não pode ser procurado no meio das
    palavras: "rs" traria "Ilhas Marshall". Mas ele também não pode exigir o
    começo do nome — "do", "da", "de" são palavras inteiras no meio de "Rio
    Grande do Sul", e exigindo o começo a busca por "rio grande do sul" não
    achava NADA (enquanto "rio grande sul" achava). Então, para o termo curto, o
    que vale é a PALAVRA inteira: no começo, no meio (entre espaços) ou no fim.
    """
    cond = Q()
    for c in campos_do_nome:
        if len(t) <= 2:
            cond |= (Q(**{f'{c}__startswith': t})
                     | Q(**{f'{c}__contains': f' {t} '})
                     | Q(**{f'{c}__endswith': f' {t}'}))
        else:
            cond |= Q(**{f'{c}__contains': t})
    for c in campos_de_sigla:
        cond |= Q(**{f'{c}__iexact': t})
    return cond


#: O país onde a operadora vive. Quem preenche um documento aqui está quase
#: sempre falando do Brasil, e é por isso que ele abre as listas e ganha o
#: desempate. Pelo CÓDIGO ISO, que não muda — o nome já foi traduzido uma vez.
PAIS_DA_CASA = 'BR'


def _sugestoes_iniciais(niveis, limite, pais_fixo=None):
    """O que mostrar quando o campo ABRE, antes de alguém digitar.

    Pedido do Fred (24/09/2026): "quando eu clicar no campo, ele já abre o
    dropdown, e as primeiras opções têm que ser do Brasil". Um campo que só
    responde depois da primeira letra obriga a adivinhar o que ele aceita — e,
    num formulário de documento, o país é o Brasil em quase todas as vezes.

    Não é filtro: digitar continua procurando o mundo inteiro.
    """
    from .models import ConfigCity, ConfigCountry, ConfigState

    sigla = (pais_fixo or PAIS_DA_CASA).upper()
    limite = max(1, min(int(limite or 8), 30))
    saida = []

    if 'pais' in niveis and not pais_fixo:
        # O país da casa primeiro; depois os demais em ordem, para a lista
        # aberta já servir a quem procura outro.
        casa = list(ConfigCountry.objects.filter(code__iexact=sigla))
        outros = list(ConfigCountry.objects.exclude(code__iexact=sigla).order_by('name')[:limite])
        saida += [{'nivel': 'pais', 'id': c.id, 'pais': c.name, 'sigla_pais': c.code or ''}
                  for c in (casa + outros)[:limite]]

    if 'estado' in niveis:
        estados = (ConfigState.objects.select_related('country')
                   .filter(country__code__iexact=sigla).order_by('name')[:limite])
        saida += [{'nivel': 'estado', 'id': s.id, 'estado': s.name, 'uf': s.code or '',
                   'pais': s.country.name, 'sigla_pais': s.country.code or ''}
                  for s in estados]

    if 'cidade' in niveis:
        # As maiores primeiro: numa lista sem busca, "Aba…" não ajuda ninguém.
        cidades = (ConfigCity.objects.select_related('state__country')
                   .filter(state__country__code__iexact=sigla)
                   .order_by('-populacao', 'name')[:limite])
        saida += [{'nivel': 'cidade', 'id': c.id, 'cidade': c.name,
                   'estado': c.state.name if c.state_id else '',
                   'uf': (c.state.code or '') if c.state_id else '',
                   'pais': c.state.country.name if c.state_id else '',
                   'sigla_pais': (c.state.country.code or '') if c.state_id else ''}
                  for c in cidades]

    return saida


def buscar_lugares(q, niveis=NIVEIS, limite=8, pais_fixo=None):
    """Lugares que casam com `q`, agrupados por nível.

    `niveis` diz quais entram (o campo "só país" não oferece cidade).
    `pais_fixo` restringe tudo a um país (o campo de cidade brasileira).
    Devolve uma lista de dicionários prontos para a tela, do nível mais amplo
    para o mais específico — país, estado, cidade —, cada um com o CAMINHO
    inteiro, porque "Porto" sozinho não diz qual dos Portos é.
    """
    from .models import ConfigCountry, ConfigState, ConfigCity

    termos = search_terms(q)
    if not termos:
        return _sugestoes_iniciais(niveis, limite, pais_fixo)
    limite = max(1, min(int(limite or 8), 25))
    saida = []

    if 'pais' in niveis and not pais_fixo:
        achados = _por_termos(ConfigCountry.objects.all(), termos,
                              lambda t: _casa_com_nomes(t, 'pais', ['name_ascii'], ['code']))
        saida += [{'nivel': 'pais', 'id': c.id, 'pais': c.name, 'sigla_pais': c.code or ''}
                  for c in _ordenado(achados, 'name_ascii', termos, q, ['code'],
                                     ids_com_nome_exato(q, 'pais'), campo_do_pais='code')[:limite]]

    if 'estado' in niveis:
        base = ConfigState.objects.select_related('country')
        if pais_fixo:
            base = base.filter(country__code__iexact=pais_fixo)
        achados = _por_termos(base, termos, lambda t: _casa_com_nomes(
            t, 'estado', ['name_ascii', 'country__name_ascii'], ['code', 'country__code']))
        saida += [{'nivel': 'estado', 'id': s.id, 'estado': s.name, 'uf': s.code or '',
                   'pais': s.country.name, 'sigla_pais': s.country.code or ''}
                  for s in _ordenado(achados, 'name_ascii', termos, q, ['code'],
                                     ids_com_nome_exato(q, 'estado'), campo_do_pais='country__code')[:limite]]

    if 'cidade' in niveis:
        from .buscaDeCidade import ids_das_cidades

        base = ConfigCity.objects.select_related('state__country')
        if pais_fixo:
            base = base.filter(state__country__code__iexact=pais_fixo)
        # A CIDADE É A CARA DESTA BUSCA, e é ela que custa: país e estado são
        # tabelas de centenas/milhares de linhas, e cidade são 3,4 milhões. O
        # filtro que ficava aqui — LIKE '%texto%' no nome, nos apelidos e em
        # dois JOINs — levava 1,3 segundo por tecla. Quem acha agora é
        # `buscaDeCidade`, em camadas: pelo índice primeiro, pelas cidades
        # grandes depois, e o catálogo inteiro só quando não se achou nada.
        achados = base.filter(id__in=ids_das_cidades(termos, base, limite=limite))
        saida += [{'nivel': 'cidade', 'id': c.id, 'cidade': c.name,
                   'estado': c.state.name if c.state_id else '',
                   'uf': (c.state.code or '') if c.state_id else '',
                   'pais': c.state.country.name if c.state_id else '',
                   'sigla_pais': (c.state.country.code or '') if c.state_id else ''}
                  for c in _ordenado(achados, 'name_ascii', termos, q, ['state__code'],
                                     ids_com_nome_exato(q, 'cidade'), campo_do_pais='state__country__code')[:limite]]

    return saida


def niveis_do_campo(tipo, subtipo=''):
    """Que níveis um campo de documento oferece — a mesma tabela nos dois lados.

    `country_only` só aceita país; `country_state` para no estado; o padrão vai
    até a cidade; e o campo de cidade brasileira é a cidade, presa ao Brasil.
    """
    if tipo == 'brazil_city':
        return ('cidade',), 'BR'
    if tipo != 'country':
        return (), None
    if subtipo == 'country_only':
        return ('pais',), None
    if subtipo == 'country_state':
        return ('pais', 'estado'), None
    return NIVEIS, None
