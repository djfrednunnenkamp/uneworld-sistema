"""Quanto se desconta quando o passageiro não quer a passagem.

É por SAÍDA: o bilhete de cada cidade custa o que custa, e descontar o mesmo de
quem sai de Curitiba e de quem sai do Rio seria inventar um número. Vazio = não
se vende sem o aéreo naquela saída.
"""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('itineraries', '0130_custo_de_opcional'),
    ]

    operations = [
        migrations.AddField(
            model_name='itinerarydeparture',
            name='without_air_value',
            field=models.DecimalField(decimal_places=2, max_digits=12, null=True, blank=True,
                                      verbose_name='Desconto sem o aéreo'),
        ),
        migrations.AddField(
            model_name='itinerarydeparture',
            name='without_air_currency',
            field=models.CharField(blank=True, default='', max_length=3, verbose_name='Moeda do desconto'),
        ),
        migrations.AddField(
            model_name='itinerarydeparture',
            name='without_air_note',
            field=models.CharField(blank=True, default='', max_length=200, verbose_name='Observação'),
        ),
    ]
