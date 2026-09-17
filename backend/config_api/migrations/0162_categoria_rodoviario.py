"""A categoria do ÔNIBUS entra no cadastro.

`Rodoviário` é o nome que o sistema já usa para o eixo do ônibus
(`utils/itineraryPricing.js::ROAD_CATEGORY`, e é ele que faz `itemCtx` levar o
custo para a aba Rodoviário), mas a categoria nunca foi semeada: as sub-abas só
oferecem o que existe no cadastro, e o eixo abria com categorias emprestadas —
um custo lançado ali como "Transporte terrestre" ia parar na aba Terrestre.

`Transporte terrestre` continua existindo e não muda de significado: o que já
foi lançado com ela fica exatamente onde está.
"""
from django.db import migrations

NOVAS = ['Rodoviário']


def seed(apps, schema_editor):
    Cat = apps.get_model('config_api', 'ConfigCostCategory')
    for name in NOVAS:
        Cat.objects.get_or_create(name=name)


class Migration(migrations.Migration):

    dependencies = [
        ('config_api', '0161_categoria_ferroviario'),
    ]

    operations = [
        migrations.RunPython(seed, migrations.RunPython.noop),
    ]
