"""OS ITENS DE LISTA QUE JÁ EXISTEM GANHAM id.

Fred, 24/09/2026: "tenho dois opcionais no roteiro, vou nos Valores pôr o preço
deles e a aba Opcionais não aparece. Se eu adicionar um opcional à mão, aparece;
se importei com IA, não".

A causa: cada item das listas do roteiro carrega um `data-id`, e é por ele que
o custo dos Valores › Opcionais aponta para o opcional que precifica. Quem
escreve pela tela sempre teve id; quem escreve de fora (a importação com IA, um
template antigo, a duplicação) entregava `<li>` cru. Sem id não há opcional que
um custo possa apontar, e a aba — que só existe quando há — não aparecia.

A partir de agora o `save()` do roteiro garante o id (`core/listasDoRoteiro.py`).
Esta migração acerta o que já estava gravado, que é o caso do Fred: os itens
estão lá, visíveis na tela, só sem a identidade que os liga ao resto.

O QUE ELA NÃO FAZ: não mexe em item que JÁ tem id. Trocá-lo quebraria
exatamente o que ele liga — o custo ficaria apontando para um opcional que
deixou de existir, e o trecho do Dia a Dia perderia o dono.
"""
from django.db import migrations

from core.listasDoRoteiro import CAMPOS_DE_LISTA, garantir_ids


def por_ids(apps, schema_editor):
    Itinerary = apps.get_model('itineraries', 'Itinerary')
    mudados = []
    for r in Itinerary.objects.all().only('id', *CAMPOS_DE_LISTA).iterator():
        mexeu = False
        for campo in CAMPOS_DE_LISTA:
            atual = getattr(r, campo, '') or ''
            if not atual:
                continue
            novo = garantir_ids(atual)
            if novo != atual:
                setattr(r, campo, novo)
                mexeu = True
        if mexeu:
            mudados.append(r)
        if len(mudados) >= 300:
            Itinerary.objects.bulk_update(mudados, list(CAMPOS_DE_LISTA))
            mudados = []
    if mudados:
        Itinerary.objects.bulk_update(mudados, list(CAMPOS_DE_LISTA))


def voltar(apps, schema_editor):
    """Não há volta: quais itens tinham id antes não foi guardado em lugar
    nenhum — e tirar os ids de todos quebraria os custos que acabaram de
    encontrar o opcional deles. A reversa existe para não travar um `migrate`
    para trás."""


class Migration(migrations.Migration):

    dependencies = [
        ('itineraries', '0163_nome_do_roteiro_em_maiusculo'),
    ]

    operations = [
        migrations.RunPython(por_ids, voltar),
    ]
