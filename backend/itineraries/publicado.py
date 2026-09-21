"""A versão do roteiro que vale PARA O RESTO DO SISTEMA: a foto publicada.

────────────────────────────────────────────────────────────────────────────
A REGRA, EM UMA FRASE: editar o roteiro não muda nada fora dele; publicar muda.

O roteiro é um documento em edição. Enquanto ele não é publicado, o que está na
tela é rascunho — inclusive quando o roteiro JÁ ESTÁ no ar e está sendo
retocado, que é o caso do selo "Público · pendente". Quem consome o roteiro de
fora (a lista de passageiros, o contrato, o voucher, a lâmina, o site) tem de
ver a última versão PUBLICADA, senão uma saída de voo acrescentada "para ver
como fica" aparece na lista de passageiros no mesmo segundo — que foi o defeito
que deu origem a este módulo.

O idioma já existia espalhado — `(itin.published_data or {}).get(...)` em
reservas, capacidade, contratos —, sempre reescrito à mão e sempre com o mesmo
par de armadilhas. Ele mora aqui agora, uma vez só.

AS DUAS ARMADILHAS, E O QUE ESTE MÓDULO FAZ COM ELAS:

1. "Nunca publicou" é diferente de "publicou vazio". Roteiro que nunca foi
   publicado não tem versão a respeitar: cai no estado vivo, senão uma lista
   recém-criada nasceria sem datas e sem aeroportos, à espera de uma publicação
   que pode não vir tão cedo. Já um roteiro publicado SEM saídas de voo publicou
   um conjunto vazio — e vazio é uma resposta, não uma lacuna: aí não se cai no
   vivo nunca, senão a regra inteira se desfaz justamente no caso que ela existe
   para cobrir.

2. "A foto não guarda isso" é uma terceira resposta, e não pode virar "vazio".
   A foto dos VALORES (`pricing_snapshot`) é montada dentro de um `try` na
   publicação: quando falha, a chave não existe, e roteiros publicados antes de
   ela existir também não a têm. Confundir isso com "publicou vazio" APAGARIA os
   aeroportos e o ônibus da lista de quem publicou há um ano. Por isso as
   funções daqui devolvem `NAO_PUBLICADO` nesse caso — quem chama entende
   "mantenha o que já tem".
────────────────────────────────────────────────────────────────────────────
"""


class _NaoPublicado:
    """A foto não guarda esse dado — não é vazio, é ausência de resposta."""
    def __repr__(self):  # pragma: no cover - só ajuda a depurar
        return 'NAO_PUBLICADO'

    def __bool__(self):
        return False


NAO_PUBLICADO = _NaoPublicado()


def foto(itinerary):
    """A foto publicada do roteiro, ou `None` quando não existe uma.

    `None` significa "não há versão publicada" — e, por tudo o que está escrito
    no topo, quem chama deve então usar o estado vivo. Um roteiro despublicado
    guarda a foto antiga no banco, mas ela não vale mais: quem tirou do ar
    tirou do ar para todo mundo.
    """
    if itinerary is None:
        return None
    if not getattr(itinerary, 'is_published', False):
        return None
    return getattr(itinerary, 'published_data', None) or None


def foto_de_valores(itinerary):
    """A foto dos VALORES (`pricing_snapshot`) de dentro da foto publicada.

    É onde moram as coisas que não são campos do roteiro mas coleções dele:
    saídas da aba Voo, bloqueios de disponibilidade, custos, hotéis. Devolve
    `NAO_PUBLICADO` quando a foto existe mas não a guarda (ver armadilha 2).
    """
    f = foto(itinerary)
    if f is None:
        return None
    valores = f.get('pricing_snapshot')
    if not isinstance(valores, dict):
        return NAO_PUBLICADO
    return valores


def valor(itinerary, campo, *, vivo=NAO_PUBLICADO):
    """Um campo do roteiro como a última publicação o congelou.

    `vivo` é o que devolver quando não há versão publicada — normalmente o
    valor do próprio objeto. Sem foto e sem `vivo`, devolve `NAO_PUBLICADO`.
    """
    f = foto(itinerary)
    if f is None:
        return vivo
    if campo not in f:
        return NAO_PUBLICADO
    return f[campo]


def campo(itinerary, nome, padrao=None):
    """O jeito curto de ler UM campo do roteiro como o sistema deve vê-lo.

    Publicado → o valor da foto (inclusive vazio, que é resposta). Nunca
    publicado → o valor vivo. Foto sem a chave (publicação anterior ao campo) →
    o valor vivo também: um campo que não existia não foi publicado vazio, ele
    simplesmente não existia, e mostrar nada no lugar do que a tela mostra seria
    inventar um apagamento.
    """
    vivo = getattr(itinerary, nome, padrao) if itinerary is not None else padrao
    v = valor(itinerary, nome, vivo=vivo)
    return vivo if v is NAO_PUBLICADO else v


def colecao_de_valores(itinerary, chave):
    """Uma coleção de dentro da foto dos valores (ex.: 'departures').

    Devolve a lista publicada, `None` quando o roteiro não tem foto, ou
    `NAO_PUBLICADO` quando a foto não guarda essa coleção.
    """
    valores = foto_de_valores(itinerary)
    if valores is None or valores is NAO_PUBLICADO:
        return valores
    itens = valores.get(chave)
    if itens is None:
        return NAO_PUBLICADO
    return itens if isinstance(itens, list) else NAO_PUBLICADO
