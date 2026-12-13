"""O catálogo de destaques do dia sai: eles passaram a ser lista do próprio dia.

Ver `itineraries/0139_destaques_como_lista` — é lá que o conteúdo é copiado para
a lista, antes desta remoção. A dependência abaixo garante essa ordem.
"""
from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('config_api', '0133_configdayhighlight'),
        ('itineraries', '0139_destaques_como_lista'),
    ]

    operations = [
        migrations.DeleteModel(name='ConfigDayHighlight'),
    ]
