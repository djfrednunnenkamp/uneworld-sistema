"""O destaque do dia deixa de ser texto solto e vira LISTA vinda de um catálogo.

O campo nasceu como um texto por dia; o uso mostrou que um dia tem mais de um
destaque ("Dia do parque" + "Show noturno") e que eles se repetem entre roteiros.
Aqui o que já foi escrito é levado para o catálogo — ninguém perde o que digitou —
e o campo antigo sai.
"""
from django.db import migrations, models


def texto_para_catalogo(apps, schema_editor):
    ItineraryDay = apps.get_model('itineraries', 'ItineraryDay')
    ConfigDayHighlight = apps.get_model('config_api', 'ConfigDayHighlight')
    for dia in ItineraryDay.objects.exclude(highlight='').only('id', 'highlight'):
        nome = (dia.highlight or '').strip()[:60]
        if not nome:
            continue
        item, _ = ConfigDayHighlight.objects.get_or_create(name=nome)
        dia.highlights.add(item)


def de_volta(apps, schema_editor):
    """O caminho de volta guarda o PRIMEIRO destaque — o campo antigo só cabia um."""
    ItineraryDay = apps.get_model('itineraries', 'ItineraryDay')
    for dia in ItineraryDay.objects.all():
        primeiro = dia.highlights.order_by('name').first()
        if primeiro:
            dia.highlight = primeiro.name[:60]
            dia.save(update_fields=['highlight'])


class Migration(migrations.Migration):

    dependencies = [
        ('config_api', '0133_configdayhighlight'),
        ('itineraries', '0137_itineraryday_highlight'),
    ]

    operations = [
        migrations.AddField(
            model_name='itineraryday',
            name='highlights',
            field=models.ManyToManyField(blank=True, related_name='days', to='config_api.configdayhighlight', verbose_name='Destaques do dia'),
        ),
        migrations.RunPython(texto_para_catalogo, de_volta),
        migrations.RemoveField(
            model_name='itineraryday',
            name='highlight',
        ),
    ]
