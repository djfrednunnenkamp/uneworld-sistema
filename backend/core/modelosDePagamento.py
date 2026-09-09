"""A QUEM CADA MODELO DE PAGAMENTO SERVE — e o que acontece quando ele muda.

Duas regras que o sistema aplica em dois lugares (ao criar o roteiro e ao salvar
o modelo nas Configurações). Ficam aqui, juntas, porque elas se explicam uma
pela outra — e porque regra de negócio dentro da view é regra que a próxima
tela copia com uma diferença.

1. SERVIR. O mesmo pacote não se paga do mesmo jeito em toda parte: bloqueio de
   parceiro costuma ter entrada maior e menos parcelas do que produto próprio.
   Cada modelo diz para que modalidade e para que origem ele vale; lista VAZIA
   quer dizer "qualquer" (é o padrão e o que preserva os modelos antigos).

2. SEGUIR. A cópia que vive no roteiro continua ligada ao modelo (`_cfgId`):
   mudar o modelo nas Configurações muda essa cópia. Até a pessoa editar a
   forma DENTRO do roteiro — aí aquele roteiro passa a ter a versão dele
   (`_vinculado: False`) e não muda mais junto. É o mesmo vínculo vivo do hotel
   do catálogo e da cláusula do contrato.
"""

def plano_serve(plano, modalidade, origem):
    """O modelo serve a um roteiro desta modalidade e desta origem?"""
    kinds = list(getattr(plano, 'product_kinds', None) or [])
    origins = list(getattr(plano, 'product_origins', None) or [])
    if kinds and modalidade not in kinds:
        return False
    if origins and origem not in origins:
        return False
    return True


def segue_o_modelo(item, plano_id):
    """Esta cópia do roteiro acompanha aquele modelo?

    `_vinculado` ausente conta como SIM: as cópias criadas antes desta regra
    nasceram de um modelo e ninguém as editou desde então — o contrário
    (tratá-las como soltas) deixaria o vínculo valendo só para o que for criado
    de agora em diante.
    """
    if not isinstance(item, dict):
        return False
    if item.get('_cfgId') != plano_id:
        return False
    return item.get('_vinculado') is not False


def aplicar_modelo(item, foto):
    """A cópia atualizada: os campos do modelo por cima, o que é DO ROTEIRO
    preservado.

    O arredondamento e o `_uid` não vêm do modelo — o arredondamento é do
    roteiro (aba Pagamentos) e o `_uid` é a identidade daquela linha na tela.
    """
    novo = dict(item)
    novo.update(foto)
    for campo in ('down_payment_rounding', 'installment_rounding', '_uid'):
        if campo in item:
            novo[campo] = item[campo]
    novo['_vinculado'] = True
    return novo
