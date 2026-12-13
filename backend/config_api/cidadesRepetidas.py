"""DUAS LINHAS PARA A MESMA CIDADE — e o que fazer com elas sem perder vínculo.

O catálogo veio de fontes diferentes em épocas diferentes, e algumas cidades
entraram duas vezes com a mesma grafia sem acento: "Barisal" e "Barisāl" no
mesmo distrito de Bangladesh, "Faridpur" e "Farīdpur". Para o banco são dois
nomes diferentes (a restrição de unicidade é `state` + `name`), para quem
procura são duas linhas iguais na lista.

JUNTAR É REAPONTAR, NUNCA APAGAR E DEIXAR O VÍNCULO CAIR. São ONZE chaves
estrangeiras e uma tabela de ligação apontando para a cidade — dia de roteiro,
hotel, lista de passageiros, trecho terrestre, imagem, ônibus… — e quase todas
são `SET_NULL`. Apagar a linha perdedora sem reapontar tira o destino de um
roteiro **em silêncio**, e isso só aparece meses depois num PDF sem a cidade.

Por isso os campos NÃO estão escritos aqui numa lista: eles são descobertos no
próprio Django a cada execução (`_campos_que_apontam`). Uma chave estrangeira
nova criada amanhã por outra pessoa entra sozinha — uma lista fixa envelheceria
em silêncio, que é exatamente o tipo de erro que este módulo existe para evitar.

E O NOME DA PERDEDORA NÃO SE PERDE: ele vira um outro nome da vencedora, então
quem procurava por "Barisāl" continua achando a cidade.
"""
from django.apps import apps
from django.db import transaction
from django.db.models import Count

from .models import ConfigCity


def _campos_que_apontam():
    """Todo campo do sistema que aponta para uma cidade, descoberto agora.

    Devolve pares `(modelo, campo)` — chaves estrangeiras e tabelas de ligação.
    """
    achados = []
    for modelo in apps.get_models():
        for campo in modelo._meta.get_fields():
            if getattr(campo, 'related_model', None) is not ConfigCity:
                continue
            # `concrete` é False numa ligação M2M (ela não tem coluna), e foi
            # justamente a ligação `Itinerary.cities` que ficou de fora quando
            # esta condição pedia `concrete`. Um roteiro perdia as cidades.
            if campo.many_to_many and campo.__class__.__name__ == 'ManyToManyField':
                achados.append((modelo, campo))
            elif getattr(campo, 'concrete', False) and (campo.many_to_one or campo.one_to_one):
                achados.append((modelo, campo))
    return achados


def grupos_repetidos(limite=0):
    """Os grupos de cidades que são a mesma coisa: mesmo estado, mesmo nome
    normalizado. Devolve uma lista de listas de ids."""
    chaves = (ConfigCity.objects.values('state_id', 'name_ascii')
              .annotate(n=Count('id')).filter(n__gt=1).order_by('state_id', 'name_ascii'))
    if limite:
        chaves = chaves[:limite]
    grupos = []
    for k in chaves:
        ids = list(ConfigCity.objects
                   .filter(state_id=k['state_id'], name_ascii=k['name_ascii'])
                   .order_by('id').values_list('id', flat=True))
        if len(ids) > 1:
            grupos.append(ids)
    return grupos


def _quem_fica(ids):
    """A linha que fica: a mais COMPLETA, e o desempate é a mais antiga.

    Mais completa = tem coordenada (o mapa do roteiro depende dela) e população.
    Mais antiga = menor id, que é a que o sistema vem usando há mais tempo e a
    que tem mais chance de já estar escrita em algum roteiro.
    """
    linhas = list(ConfigCity.objects.filter(id__in=ids))
    linhas.sort(key=lambda c: (c.latitude is None, c.populacao == 0, c.id))
    return linhas[0], linhas[1:]


@transaction.atomic
def juntar(vencedora, perdedoras, campos=None):
    """Reaponta tudo para a vencedora, guarda os nomes das outras e as apaga."""
    from .nomesDeLugar import acrescentar_nome

    campos = campos if campos is not None else _campos_que_apontam()
    ids = [c.id for c in perdedoras]
    movidos = 0
    for modelo, campo in campos:
        if modelo is ConfigCity and campo.name == 'state':
            continue
        if campo.many_to_many:
            # Tabela de ligação: quem apontava para a perdedora passa a apontar
            # para a vencedora. `add` não cria par repetido.
            for perdedora in perdedoras:
                for dono in modelo.objects.filter(**{campo.name: perdedora}):
                    getattr(dono, campo.name).add(vencedora)
                    getattr(dono, campo.name).remove(perdedora)
                    movidos += 1
            continue
        movidos += modelo.objects.filter(**{f'{campo.name}__in': ids}).update(
            **{campo.name: vencedora})

    # O NOME DA PERDEDORA VIRA OUTRO NOME DA VENCEDORA: quem procurava por
    # "Barisāl" continua achando. (`acrescentar_nome` já recusa o repetido e o
    # igual ao principal.)
    for perdedora in perdedoras:
        acrescentar_nome(vencedora, perdedora.name, fonte='juntada')
    ConfigCity.objects.filter(id__in=ids).delete()
    return movidos


def juntar_repetidas(limite=0, ao_vivo=None):
    """Junta todos os grupos repetidos. Devolve (grupos, linhas apagadas)."""
    campos = _campos_que_apontam()
    grupos = grupos_repetidos(limite=limite)
    apagadas = 0
    for i, ids in enumerate(grupos, 1):
        vencedora, perdedoras = _quem_fica(ids)
        juntar(vencedora, perdedoras, campos=campos)
        apagadas += len(perdedoras)
        if ao_vivo and i % 20 == 0:
            ao_vivo(i, len(grupos))
    return len(grupos), apagadas
