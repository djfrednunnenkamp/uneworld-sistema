"""A categoria do TREM entra no cadastro.

O sistema já falava de "Transporte ferroviário" — é a categoria que separa o
custo de trem do de navio (os dois usam a mesma cabine; ver
`utils/itineraryPricing.js::itemCtx` e `TRAIN_CATEGORY`) —, mas ela nunca foi
semeada em `ConfigCostCategory`. E as sub-abas do pop-up de custo só oferecem o
que EXISTE no cadastro: o eixo Trem abria sem a aba da cabine, com "Outros"
sozinho, e o custo de trem só podia ser lançado pelo caminho comprido.

`get_or_create` porque a casa pode já ter criado a categoria à mão, e a volta
não apaga nada: o vínculo dos custos com a categoria é por NOME.
"""
from django.db import migrations

NOVAS = ['Transporte ferroviário']


def seed(apps, schema_editor):
    Cat = apps.get_model('config_api', 'ConfigCostCategory')
    for name in NOVAS:
        Cat.objects.get_or_create(name=name)


class Migration(migrations.Migration):

    dependencies = [
        ('config_api', '0160_taxas_padrao'),
    ]

    operations = [
        migrations.RunPython(seed, migrations.RunPython.noop),
    ]
