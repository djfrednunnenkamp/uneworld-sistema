"""O roteiro passa a ter transporte FERROVIÁRIO, e a linha de veículo diz qual é.

Mesma ideia do lado das Configurações: trem e navio compartilham a tabela porque
compartilham tudo o que importa — cabine, data de embarque, preço. `kind`
separa as duas abas.
"""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('itineraries', '0128_bagagem_do_roteiro'),
    ]

    operations = [
        migrations.AddField(
            model_name='itinerary',
            name='has_trem',
            field=models.BooleanField(default=False, verbose_name='Transporte ferroviário (Trem)'),
        ),
        migrations.AddField(
            model_name='itineraryboat',
            name='kind',
            field=models.CharField(db_index=True, default='navio', max_length=10, verbose_name='Tipo'),
        ),
    ]
