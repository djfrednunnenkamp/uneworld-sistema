"""O DESCONTO "SEM O AÉREO" VIRA UM VALOR DO ROTEIRO.

Ele era de cada SAÍDA, com o argumento de que o bilhete de cada cidade custa o
que custa. Na prática a operadora anuncia um desconto só, e ter um por saída
obrigava a repetir o mesmo número em todo aeroporto — com a divergência entre
eles esperando para acontecer (Fred, 23/09/2026).

A ORDEM AQUI É O QUE IMPORTA: primeiro o campo novo nasce, depois os valores são
COPIADOS, e só então a coluna velha some. Na ordem que o `makemigrations` gerou
(remover antes de adicionar), o dado de quem já tinha desconto lançado ia embora
sem ninguém perceber.

Qual valor fica, quando as saídas têm valores diferentes: o da PRIMEIRA saída
(a de menor `order`) que tem valor — é a que a tela mostrava em cima. As outras
ficam no log da migração, para quem precisar conferir depois.
"""
import logging

from django.db import migrations, models

logger = logging.getLogger(__name__)


def subir_para_o_roteiro(apps, schema_editor):
    Itinerary = apps.get_model('itineraries', 'Itinerary')
    Departure = apps.get_model('itineraries', 'ItineraryDeparture')

    divergentes = []
    for roteiro in Itinerary.objects.all().only('id', 'name'):
        saidas = list(
            Departure.objects.filter(itinerary_id=roteiro.id)
                     .exclude(without_air_value=None)
                     .order_by('order', 'id')
                     .values('without_air_value', 'without_air_currency', 'without_air_note')
        )
        if not saidas:
            continue
        escolhida = saidas[0]
        Itinerary.objects.filter(pk=roteiro.id).update(
            without_air_value=escolhida['without_air_value'],
            without_air_currency=escolhida['without_air_currency'] or '',
            without_air_note=escolhida['without_air_note'] or '',
        )
        valores = {str(s['without_air_value']) for s in saidas}
        if len(valores) > 1:
            divergentes.append((roteiro.id, sorted(valores)))

    for rid, valores in divergentes:
        logger.warning('Roteiro #%s tinha descontos "sem o aéreo" diferentes por saída (%s); '
                       'ficou o da primeira.', rid, ', '.join(valores))


def voltar_para_as_saidas(apps, schema_editor):
    """Devolve o valor do roteiro para TODAS as saídas dele — é o mais perto do
    estado anterior que dá para chegar: qual saída tinha qual valor não existe
    mais para ser consultado."""
    Itinerary = apps.get_model('itineraries', 'Itinerary')
    Departure = apps.get_model('itineraries', 'ItineraryDeparture')
    for r in Itinerary.objects.exclude(without_air_value=None).only(
            'id', 'without_air_value', 'without_air_currency', 'without_air_note'):
        Departure.objects.filter(itinerary_id=r.id).update(
            without_air_value=r.without_air_value,
            without_air_currency=r.without_air_currency,
            without_air_note=r.without_air_note,
        )


class Migration(migrations.Migration):

    dependencies = [
        ('itineraries', '0161_remove_itinerary_capacity'),
    ]

    operations = [
        migrations.AddField(
            model_name='itinerary',
            name='without_air_value',
            field=models.DecimalField(blank=True, decimal_places=2, max_digits=12, null=True, verbose_name='Desconto sem o aéreo'),
        ),
        migrations.AddField(
            model_name='itinerary',
            name='without_air_currency',
            field=models.CharField(blank=True, default='', max_length=3, verbose_name='Moeda do desconto sem o aéreo'),
        ),
        migrations.AddField(
            model_name='itinerary',
            name='without_air_note',
            field=models.CharField(blank=True, default='', max_length=200, verbose_name='Observação do sem o aéreo'),
        ),
        migrations.RunPython(subir_para_o_roteiro, voltar_para_as_saidas),
        migrations.RemoveField(model_name='itinerarydeparture', name='without_air_value'),
        migrations.RemoveField(model_name='itinerarydeparture', name='without_air_currency'),
        migrations.RemoveField(model_name='itinerarydeparture', name='without_air_note'),
    ]
