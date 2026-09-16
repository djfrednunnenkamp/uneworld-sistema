"""As duas taxas que todo roteiro cobra viram categoria.

A aba Taxa do pop-up de custo oferecia as categorias genéricas (Taxas, Seguro,
Documentação, Vistos), e as duas que a casa lança em TODO roteiro — a taxa da
operadora e a taxa aérea — não estavam ali: saíam escritas à mão na descrição,
cada roteiro do seu jeito ("UNE", "TAXA AÉREO", "Taxa aéreo (POA e SÃO)"), sem
nada que as agrupasse num relatório.

Como categoria elas viram sub-aba (a fila do eixo Taxa sai de
`utils/categoriasDoCusto.js::SUBABAS_POR_EIXO`) e a descrição volta a ser o que
ela é: o nome daquela taxa naquele roteiro.

`get_or_create` porque a casa pode já ter criado uma delas à mão — e a volta
não apaga nada: categoria apagada por engano levaria junto o vínculo (que é por
NOME) dos custos já lançados.
"""
from django.db import migrations

NOVAS = ['Taxa UNE', 'Taxa aérea']


def seed(apps, schema_editor):
    Cat = apps.get_model('config_api', 'ConfigCostCategory')
    for name in NOVAS:
        Cat.objects.get_or_create(name=name)


class Migration(migrations.Migration):

    dependencies = [
        ('config_api', '0159_aiprompt'),
    ]

    operations = [
        migrations.RunPython(seed, migrations.RunPython.noop),
    ]
