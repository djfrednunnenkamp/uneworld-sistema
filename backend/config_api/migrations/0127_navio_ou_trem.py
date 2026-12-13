"""Trem entra pelo mesmo caminho do navio: um `kind` no veículo e na cabine.

Trem e navio são a mesma coisa para o sistema — veículo com cabines, que entra
no roteiro com data de embarque e cujas cabines viram linha de preço. Duplicar
tabela, serializer e tela duplicaria também as FKs de preço, contrato e reserva
que apontam para a cabine; o `kind` evita tudo isso.

O que já existe é navio: o default cuida disso sem passada de dados.
"""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('config_api', '0126_cabine_equivalente'),
    ]

    operations = [
        migrations.AddField(
            model_name='configboat',
            name='kind',
            field=models.CharField(choices=[('navio', 'Navio'), ('trem', 'Trem')], db_index=True,
                                   default='navio', max_length=10, verbose_name='Tipo'),
        ),
        migrations.AddField(
            model_name='configshipcabin',
            name='kind',
            field=models.CharField(choices=[('navio', 'Navio'), ('trem', 'Trem')], db_index=True,
                                   default='navio', max_length=10, verbose_name='Tipo'),
        ),
        migrations.AlterModelOptions(
            name='configboat',
            options={'ordering': ['name'], 'verbose_name': 'Navio/trem', 'verbose_name_plural': 'Navios e trens'},
        ),
        migrations.AlterModelOptions(
            name='configshipcabin',
            options={'ordering': ['kind', 'category', 'name'], 'verbose_name': 'Categoria de cabine',
                     'verbose_name_plural': 'Categorias de cabine'},
        ),
        migrations.RemoveConstraint(model_name='configshipcabin', name='uniq_global_cabin'),
        migrations.AddConstraint(
            model_name='configshipcabin',
            constraint=models.UniqueConstraint(condition=models.Q(('itinerary__isnull', True)),
                                               fields=('kind', 'category', 'name'), name='uniq_global_cabin'),
        ),
    ]
