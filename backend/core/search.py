"""Busca insensível a ACENTO (além de caixa) para os filtros da API.

Estratégia por banco:
  • SQLite (dev)  — registramos uma função Python `unaccent()` na conexão.
  • PostgreSQL    — usa a extensão `unaccent` (ver migration UnaccentExtension).
  • MySQL/MariaDB — a collation padrão (utf8mb4_*_ci) já é accent-insensitive,
                    então o transform vira no-op.

Detalhe importante: o termo pesquisado é normalizado (sem acento) em PYTHON e
o transform `Unaccent` é aplicado só na COLUNA (não é bilateral). Assim
`unaccent()` é chamada uma única vez por campo no SQL — evitando um bug do
bridge sqlite3 do CPython quando a mesma função aparece duas vezes na cláusula.
"""
import unicodedata

from django.db.models import CharField, F, Q, TextField, Transform, Value
from django.db.models.functions import Replace
from django.db.backends.signals import connection_created
from django.dispatch import receiver
from rest_framework.filters import SearchFilter


def strip_accents(value):
    """'São Paulo' → 'Sao Paulo'. Usada como função SQL `unaccent` no SQLite e
    para normalizar o termo pesquisado em Python."""
    if value is None:
        return None
    return ''.join(
        ch for ch in unicodedata.normalize('NFKD', str(value))
        if unicodedata.category(ch) != 'Mn'
    )


@receiver(connection_created)
def _register_sqlite_unaccent(sender, connection, **kwargs):
    # SQLite não tem unaccent(); criamos uma função equivalente em Python para
    # que a busca ignore acento também em desenvolvimento.
    if connection.vendor == 'sqlite':
        connection.connection.create_function('unaccent', 1, strip_accents)


def _registrar_nas_conexoes_ja_abertas():
    """O sinal acima só pega conexão NOVA — e a ordem dos imports não é nossa.

    Quem importa este módulo depois de a conexão existir (o runner de testes
    abre o banco antes de carregar as rotas, por exemplo) ficava com uma conexão
    SQLite sem `unaccent()`, e a busca estourava "no such function: unaccent" —
    em teste, e em dev na primeira requisição. Registrar aqui também torna o
    módulo seguro de importar em qualquer momento.
    """
    from django.db import connections
    for nome in connections:
        conexao = connections[nome]
        if conexao.vendor == 'sqlite' and conexao.connection is not None:
            conexao.connection.create_function('unaccent', 1, strip_accents)


_registrar_nas_conexoes_ja_abertas()


class Unaccent(Transform):
    """Aplica unaccent() na coluna. No MySQL/MariaDB é no-op (a collation padrão
    já ignora acento e não existe a função unaccent())."""
    function = 'unaccent'
    lookup_name = 'unaccent'

    def as_mysql(self, compiler, connection):
        return compiler.compile(self.lhs)


CharField.register_lookup(Unaccent)
TextField.register_lookup(Unaccent)


class AccentInsensitiveSearchFilter(SearchFilter):
    """SearchFilter do DRF, mas ignorando acentos além de maiúsc/minúsc.

    • O termo pesquisado é normalizado (sem acento) em Python.
    • A coluna recebe o transform __unaccent antes do lookup textual.
    Resultado: 'mexico' casa 'México' e vice-versa, sem depender do banco."""

    def get_search_terms(self, request):
        return [strip_accents(t) for t in super().get_search_terms(request)]

    def construct_search(self, field_name, queryset):
        base = super().construct_search(field_name, queryset)
        # base termina em __icontains / __istartswith / __iexact (ou é só o nome
        # do campo quando ele já traz um lookup próprio). Full-text (@) e regex
        # ($) não ganham unaccent.
        for suffix in ('__icontains', '__istartswith', '__iexact'):
            if base.endswith(suffix):
                return base[: -len(suffix)] + '__unaccent' + suffix
        return base

    # ── Documentos e telefones: procurar SÓ pelos números ──────────────────
    # Ninguém digita "93.553.980/0001-30"; digita "93553980". Como a coluna
    # guarda o CNPJ formatado, o `icontains` normal não acha nada — e a tela
    # respondia "nenhum resultado" para o documento certo. Quando o ViewSet
    # declara `search_number_fields`, os números do que foi digitado também são
    # procurados nesses campos com a pontuação removida.
    NUMERO_MINIMO = 3          # menos que isso casaria meio cadastro
    PONTUACAO = ('.', '-', '/', '(', ')', ' ')

    def filter_queryset(self, request, queryset, view):
        """O caminho NOVO, quando o cadastro tem a coluna normalizada; o de
        sempre, quando não tem.

        Os dois convivem de propósito: a coluna vai entrando cadastro por
        cadastro, e quem ainda não a tem continua se comportando exatamente como
        hoje — nenhuma busca piora enquanto a migração não chega nela."""
        if _tem_coluna_de_busca(queryset.model):
            return self._pela_coluna(request, queryset, view)
        base = super().filter_queryset(request, queryset, view)
        campos = getattr(view, 'search_number_fields', None) or []
        if not campos:
            return base
        digitos = ''.join(c for t in self.get_search_terms(request) for c in t if c.isdigit())
        if len(digitos) < self.NUMERO_MINIMO:
            return base

        anotacoes, condicao = {}, Q()
        for i, campo in enumerate(campos):
            alias = f'_so_numeros_{i}'
            expressao = F(campo)
            for sinal in self.PONTUACAO:
                expressao = Replace(expressao, Value(sinal), Value(''))
            anotacoes[alias] = expressao
            condicao |= Q(**{f'{alias}__contains': digitos})

        ids = list(queryset.annotate(**anotacoes).filter(condicao).values_list('pk', flat=True)[:500])
        if not ids:
            return base
        return base | queryset.filter(pk__in=ids)


    def _pela_coluna(self, request, queryset, view):
        """Cada pedaço do que foi digitado tem de aparecer — na coluna desta
        linha OU num campo de outra tabela (`contratante__full_name`), que não
        mora aqui e continua pelo caminho antigo.

        A soma é de propósito: o campo de fora só ACRESCENTA resultado, nunca
        tira. Ninguém some da busca por causa desta mudança."""
        from .busca_normalizada import condicao_de_busca
        termos = self.get_search_terms(request)
        if not termos:
            return queryset
        de_fora = [c.lstrip('^=@$') for c in getattr(view, 'search_fields', ()) if '__' in c]
        for termo in termos:
            condicao = condicao_de_busca('busca', termo)
            if not condicao:
                continue
            for campo in de_fora:
                condicao |= Q(**{f'{campo}__unaccent__icontains': strip_accents(termo)})
            queryset = queryset.filter(condicao)
        # Campo de outra tabela pode ser multivalorado (M2M) e repetir a linha.
        return queryset.distinct() if de_fora else queryset


def _tem_coluna_de_busca(modelo):
    """O modelo guarda o índice normalizado? (herda `ComBuscaNormalizada`)."""
    from .busca_normalizada import ComBuscaNormalizada
    try:
        return issubclass(modelo, ComBuscaNormalizada)
    except TypeError:
        return False


class SeletorSearchFilter(AccentInsensitiveSearchFilter):
    """O mesmo filtro, aceitando também `?q=` como nome do que foi digitado.

    Os seletores do front (roteiro, fornecedor, usuário) mandam `q` — é o nome
    que eles já usam nas buscas do sistema (`/api/config/…?q=`, o seletor de
    usuário). O `search` do DRF continua valendo: quem já chama assim não muda
    nada. Sem os dois nomes, o seletor que busca no SERVIDOR precisaria de um
    parâmetro diferente por tela, e a primeira que esquecesse voltaria a baixar
    o catálogo inteiro — calada, porque o filtro é ignorado em silêncio.
    """
    PARAM_ALTERNATIVO = 'q'

    def get_search_terms(self, request):
        termos = super().get_search_terms(request)
        # `search` manda quando vem preenchido; `q` só entra se ele não veio.
        if termos or not request.query_params.get(self.PARAM_ALTERNATIVO):
            return termos
        from rest_framework.fields import CharField as DRFCharField
        from rest_framework.filters import search_smart_split
        valor = DRFCharField(trim_whitespace=False, allow_blank=True).run_validation(
            request.query_params.get(self.PARAM_ALTERNATIVO, ''))
        return [strip_accents(t) for t in search_smart_split(valor)]


def busca_de_catalogo(queryset, termo, campos):
    """Busca de catálogo: ignora ACENTO e aceita VÁRIAS palavras, em qualquer ordem.

    Para os `get_queryset` que filtram `?q=` à mão, fora do SearchFilter do DRF
    (aeroportos, companhias). Dois defeitos que ela conserta de uma vez:

      · ACENTO — `Q(name__icontains=q)` não acha "São Paulo" com "sao paulo", e
        833 dos 8.806 aeroportos têm acento no nome ou na cidade. O seletor
        dizia "nenhum aeroporto encontrado" para aeroporto cadastrado, que é o
        pior jeito de errar: quem procura conclui que o dado não existe.
      · VÁRIAS PALAVRAS — "guarulhos sao paulo" é uma substring só para o
        `icontains` e nunca casa, porque nome e cidade são colunas diferentes.
        Aqui cada palavra digitada tem de aparecer em ALGUM dos campos, o que
        também estreita a busca conforme se digita, em vez de alargá-la.

    O termo é normalizado em Python e o `__unaccent` vai na coluna — a mesma
    divisão do `AccentInsensitiveSearchFilter` (ver o comentário no topo).
    """
    for palavra in strip_accents(termo).split():
        condicao = Q()
        for campo in campos:
            condicao |= Q(**{f'{campo}__unaccent__icontains': palavra})
        queryset = queryset.filter(condicao)
    return queryset
