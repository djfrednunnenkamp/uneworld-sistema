"""PARA QUE TIPO DE ROTEIRO ESTE CADASTRO SERVE.

O roteiro se classifica por MODALIDADE (produto próprio, bloqueios, saídas
regulares) e por ORIGEM (produto da casa ou de parceiro). Vários cadastros das
Configurações precisam dizer a quais deles eles valem — os modelos de pagamento
(um bloqueio de parceiro tem entrada maior e menos parcelas) e as taxas padrão
(um produto de parceiro não carrega as mesmas taxas do próprio).

É a MESMA pergunta, então é uma função só. Quando ela morava dentro do arquivo
dos modelos de pagamento, a segunda tela que precisou dela ia copiá-la com uma
diferença — e duas regras parecidas divergindo em silêncio é exatamente como um
cadastro some do roteiro sem ninguém saber por quê.

LISTA VAZIA quer dizer "qualquer um": é o padrão, e é o que mantém funcionando
tudo o que foi cadastrado antes de a classificação existir.
"""


def serve_ao_roteiro(cadastro, modalidade, origem):
    """Este cadastro serve a um roteiro desta modalidade e desta origem?"""
    kinds = list(getattr(cadastro, 'product_kinds', None) or [])
    origins = list(getattr(cadastro, 'product_origins', None) or [])
    if kinds and modalidade not in kinds:
        return False
    if origins and origem not in origins:
        return False
    return True
