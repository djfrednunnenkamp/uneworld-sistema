"""A BUSCA DO SERVIDOR, NA MESMA RÉGUA DO NAVEGADOR.

Pedido do Fred (01/10/2026): *"preciso dessa coluna no banco de dados pra ter
normalizado, pra pesquisa ficar melhor"*.

O PROBLEMA. As listas do sistema filtram no navegador e, desde a unificação da
busca (`Uni_Front/src/utils/busca.js`), casam **pelo começo de cada palavra**:
"ana" acha ANA e ANA MARIA, não ADRIANA. O servidor casava com `icontains` — no
meio da palavra —, então o mesmo termo dava respostas diferentes na lista e no
seletor. E não dava para simplesmente trocar por "começa com" no SQL: o nome do
passageiro vem com prefixo (`1.AFONSO ANTONIO`), e sem a pontuação virar espaço
ANTES de comparar — o que o navegador faz e o SQL não faz — procurar "afonso"
deixaria de achar.

A SAÍDA. Cada cadastro guarda uma coluna com o próprio conteúdo JÁ NORMALIZADO,
na mesma regra do navegador. O banco passa a comparar texto com texto, sem
função nenhuma por linha, e a regra é uma só nas duas pontas.

    full_name   '1.AFONSO ANTONIO / DICK'
    busca       ' 1 afonso antonio dick ana@x.com ... 06930948004 '

COMO SE PROCURA NELA:
  · TEXTO casa no COMEÇO DE UMA PALAVRA — `busca LIKE '% afonso%'`. A coluna
    começa e termina com espaço justamente para a primeira e a última palavra
    entrarem na mesma conta, sem caso especial.
  · NÚMERO casa em QUALQUER POSIÇÃO — quem procura por documento digita o
    pedaço que lembra, não o começo ("9876" acha o celular). Por isso os campos
    com dígito entram também na forma compacta, sem pontuação.

O QUE ESTA COLUNA NÃO É: um índice de velocidade. `LIKE '%…%'` não usa índice
B-tree em banco nenhum; o que ela economiza é a `unaccent()` por coluna por
linha que a busca antiga chamava (dez colunas = dez chamadas por passageiro).
Quando o volume pedir, o caminho é um índice trigram no Postgres — e aí ele se
aplica a esta coluna, que já existe.

CAMPO DE OUTRA TABELA continua pelo caminho antigo (`contratante__full_name`,
`agency__name`): ele não mora nesta linha, e mantê-lo aqui exigiria recalcular o
contrato toda vez que o nome do passageiro mudasse. O filtro soma os dois — o
que esta coluna acha MAIS o que o `icontains` dos campos de fora acha —, então
ninguém some da busca por causa disto.
"""
import re
import unicodedata

from django.db import models
from django.db.models import Q

# Os mesmos de `Uni_Front/src/utils/busca.js` — e é de propósito que os dois
# arquivos digam a mesma coisa em duas línguas: a regra é uma, e quem mexer num
# lado tem o outro escrito do lado para conferir.
_COMBINANTES = re.compile(r'[̀-ͯ]')
_NAO_ALNUM = re.compile(r'[^0-9a-z]+')
_TEM_DIGITO = re.compile(r'\d')

# Menos que isto não é documento nem telefone: é duas teclas que casam com meio
# cadastro (o DDD, o ano, um pedaço de CNPJ). É o mesmo mínimo que a busca
# antiga usava em `core/search.py`.
MINIMO_DE_DIGITOS = 3


def normalizar(valor):
    """'1.AFONSO ANTONIO / DICK' → '1 afonso antonio dick'.

    Tira acento, baixa a caixa e troca TODA pontuação por espaço — é a troca da
    pontuação que faz "afonso" ser começo de palavra em "1.AFONSO".
    """
    if valor is None:
        return ''
    texto = unicodedata.normalize('NFKD', str(valor))
    texto = _COMBINANTES.sub('', texto).lower()
    return _NAO_ALNUM.sub(' ', texto).strip()


def so_numeros(valor):
    """'(51) 99876-5432' → '51998765432'."""
    return ''.join(c for c in str(valor or '') if c.isdigit())


def indice_de_busca(partes):
    """O conteúdo da coluna: o texto normalizado mais a forma compacta de cada
    pedaço que tem número, tudo entre espaços.

    Começa e termina com espaço porque a comparação de texto é `'% ' + termo`:
    sem o espaço da frente, a primeira palavra da linha nunca casaria.
    """
    palavras, numeros = [], []
    for parte in partes:
        if parte is None or parte is False or parte == '':
            continue
        texto = normalizar(parte)
        if not texto:
            continue
        palavras.append(texto)
        if _TEM_DIGITO.search(texto):
            compacto = texto.replace(' ', '')
            if compacto:
                numeros.append(compacto)
    if not palavras:
        return ''
    return ' ' + ' '.join(palavras + numeros) + ' '


def condicao_de_busca(campo, termo):
    """A regra, para UM termo: começo de palavra, ou qualquer posição se o termo
    for só número (documento, telefone, o pedaço da reserva).

    Termo com letras E números ("uw20260451") também procura em qualquer
    posição: ele veio de um código, e código se digita por pedaço.
    """
    t = normalizar(termo)
    if not t:
        return Q()
    if _TEM_DIGITO.search(t):
        compacto = t.replace(' ', '')
        # DOIS DÍGITOS NÃO SÃO UM DOCUMENTO. "51" casaria com o DDD de meio
        # cadastro, com o ano de qualquer data e com o pedaço de qualquer CNPJ —
        # a busca antiga já se protegia disso (`NUMERO_MINIMO`), e perder essa
        # guarda aqui faria a lista responder "achei trezentos" para quem digitou
        # duas teclas. Abaixo do mínimo vale a regra do texto: começo de palavra,
        # que ainda acha o telefone que COMEÇA em 51.
        if len(compacto) < MINIMO_DE_DIGITOS and compacto.isdigit():
            return Q(**{f'{campo}__contains': f' {t}'})
        condicao = Q(**{f'{campo}__contains': t})
        if compacto != t:
            condicao |= Q(**{f'{campo}__contains': compacto})
        return condicao
    # `contains` e não `icontains`: a coluna já está em minúsculas e sem acento,
    # e o termo também — um `UPPER()` por linha aqui seria trabalho para nada.
    return Q(**{f'{campo}__contains': f' {t}'})


class ComBuscaNormalizada(models.Model):
    """Dá ao modelo a coluna `busca` e a obrigação de mantê-la.

    Quem herda declara `CAMPOS_DE_BUSCA` — os mesmos campos que o `search_fields`
    do ViewSet procura, menos os de outra tabela (`__`), que não moram aqui.
    """

    # `db_default` porque a coluna nasce NOT NULL e o servidor ANTIGO continua
    # inserindo linhas enquanto a migração sobe (a lição do upload de lâmina).
    busca = models.TextField('Índice de busca', default='', blank=True, db_default='', editable=False)

    CAMPOS_DE_BUSCA = ()

    class Meta:
        abstract = True

    def valores_de_busca(self):
        """O que entra no índice. Sobrescreva para somar o que não é campo
        simples (uma propriedade, um rótulo pronto)."""
        return [getattr(self, nome, '') for nome in self.CAMPOS_DE_BUSCA]

    def montar_indice_de_busca(self):
        return indice_de_busca(self.valores_de_busca())

    def save(self, *args, **kwargs):
        """O índice é refeito em TODA gravação — e entra no `update_fields`
        quando ele vem.

        Sem isso, gravar só um campo (`save(update_fields=['full_name'])`)
        recalcularia o índice em memória e NÃO o gravaria: o nome mudava e a
        busca continuava achando pelo nome velho. É a mesma armadilha que o
        `full_name` do passageiro já documenta."""
        self.busca = self.montar_indice_de_busca()
        campos = kwargs.get('update_fields')
        if campos is not None:
            campos = set(campos)
            campos.add('busca')
            kwargs['update_fields'] = campos
        super().save(*args, **kwargs)


def recalcular_busca(queryset, lote=2000):
    """Refaz o índice de um conjunto, em lotes. Usada pela migração e pelo
    comando de manutenção — nunca linha a linha, que numa tabela grande seria
    uma consulta por registro."""
    modelo = queryset.model
    total = 0
    pks = list(queryset.values_list('pk', flat=True))
    for i in range(0, len(pks), lote):
        objetos = list(modelo.objects.filter(pk__in=pks[i:i + lote]))
        for o in objetos:
            o.busca = o.montar_indice_de_busca()
        modelo.objects.bulk_update(objetos, ['busca'])
        total += len(objetos)
    return total


def preencher_busca(apps, app_label, modelo, campos, lote=2000):
    """Enche a coluna das linhas QUE JÁ EXISTEM, para uma migração.

    Usa o modelo HISTÓRICO (`apps.get_model`), que não tem os métodos da classe
    — por isso a lista de campos vem escrita na própria migração: é o que faz
    ela continuar rodando igual daqui a dois anos, mesmo que o modelo mude.

    Em lotes e com `bulk_update`: numa tabela grande, uma gravação por linha
    seria uma consulta por registro — e migração que demora demais derruba o
    contêiner no deploy.
    """
    M = apps.get_model(app_label, modelo)
    pks = list(M.objects.values_list('pk', flat=True))
    total = 0
    for i in range(0, len(pks), lote):
        objetos = list(M.objects.filter(pk__in=pks[i:i + lote]))
        for o in objetos:
            o.busca = indice_de_busca([getattr(o, c, '') for c in campos])
        M.objects.bulk_update(objetos, ['busca'])
        total += len(objetos)
    return total
