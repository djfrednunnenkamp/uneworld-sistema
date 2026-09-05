"""O custo pode ser de um OPCIONAL (adicional vendido à parte).

A lista "Opcionais" das Informações do Roteiro é HTML, e cada item já carrega um
`data-id` estável — é por ele que o custo se liga, com o nome do lado para
sobreviver ao adicional ser renomeado ou apagado (mesma solução da acomodação).

Custo de opcional não entra no preço do pacote: quem compra o pacote não paga
por ele. Quem quiser o adicional paga à parte, por pessoa.
"""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('itineraries', '0129_trem_no_roteiro'),
    ]

    operations = [
        migrations.AddField(
            model_name='itinerarycostitem',
            name='optional_id',
            field=models.CharField(blank=True, db_index=True, default='', max_length=64,
                                   verbose_name='Opcional (id do item)'),
        ),
        migrations.AddField(
            model_name='itinerarycostitem',
            name='optional_label',
            field=models.CharField(blank=True, default='', max_length=200, verbose_name='Opcional (nome)'),
        ),
    ]
