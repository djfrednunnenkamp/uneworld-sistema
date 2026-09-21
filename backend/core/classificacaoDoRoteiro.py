"""PARA QUE TIPO DE ROTEIRO ESTE CADASTRO SERVE.

O roteiro se classifica por CATEGORIA (nacional ou internacional), por
MODALIDADE (produto próprio, bloqueios, saídas regulares) e por ORIGEM (produto
da casa ou de parceiro). Vários cadastros das Configurações precisam dizer a
quais deles eles valem — os modelos de pagamento (um bloqueio de parceiro tem
entrada maior e menos parcelas) e o esqueleto de valores (um internacional
próprio não tem as mesmas taxas de um nacional de parceiro).

É a MESMA pergunta, então é uma função só. Quando ela morava dentro do arquivo
dos modelos de pagamento, a segunda tela que precisou dela ia copiá-la com uma
diferença — e duas regras parecidas divergindo em silêncio é exatamente como um
cadastro some do roteiro sem ninguém saber por quê.

LISTA VAZIA quer dizer "qualquer um": é o padrão, e é o que mantém funcionando
tudo o que foi cadastrado antes de a classificação existir.
"""


def serve_ao_roteiro(cadastro, modalidade, origem, categoria=None, tipo=None):
    """Este cadastro serve a um roteiro desta modalidade, origem, categoria e tipo?

    `categoria` e `tipo` são opcionais: quem não classifica por eles (os modelos
    de pagamento) chama com dois argumentos, como sempre chamou.
    """
    kinds = list(getattr(cadastro, 'product_kinds', None) or [])
    origins = list(getattr(cadastro, 'product_origins', None) or [])
    cats = list(getattr(cadastro, 'categories', None) or [])
    tipos = list(getattr(cadastro, 'trip_types', None) or [])
    if kinds and modalidade not in kinds:
        return False
    if origins and origem not in origins:
        return False
    if cats and (categoria or '') not in cats:
        return False
    if tipos and (tipo or '') not in tipos:
        return False
    return True


def quao_especifico(cadastro):
    """Quantos eixos este cadastro restringe (0 = serve a qualquer roteiro).

    Serve para DESEMPATAR: tendo dois esqueletos que atendem o mesmo roteiro,
    ganha o que foi cadastrado para o caso mais específico — um feito só para
    "Internacional · próprio · UneWorld" descreve melhor aquele roteiro do que
    um genérico que atende a tudo.
    """
    return sum(1 for campo in ('product_kinds', 'product_origins', 'categories', 'trip_types')
               if list(getattr(cadastro, campo, None) or []))
