"""Os destaques do dia deixam de vir de um cadastro e passam a ser LISTA DO DIA.

Eles nascem da viagem que se está montando ("Dia do parque" só existe porque
este roteiro passa num parque). Obrigar a cadastrar antes de escrever atravanca
quem está no meio do trabalho — mesma escolha das atrações de um navio.

O que já estava vinculado vem junto, virando texto na lista do próprio dia.
"""
from django.db import migrations, models


def m2m_para_lista(apps, schema_editor):
    ItineraryDay = apps.get_model('itineraries', 'ItineraryDay')
    for dia in ItineraryDay.objects.all():
        nomes = list(dia.highlights.order_by('name').values_list('name', flat=True))
        if nomes:
            dia.highlights_lista = nomes
            dia.save(update_fields=['highlights_lista'])


def lista_para_m2m(apps, schema_editor):
    """Caminho de volta: cada texto vira (ou reencontra) um item do catálogo."""
    ItineraryDay = apps.get_model('itineraries', 'ItineraryDay')
    ConfigDayHighlight = apps.get_model('config_api', 'ConfigDayHighlight')
    for dia in ItineraryDay.objects.all():
        for nome in (dia.highlights_lista or []):
            item, _ = ConfigDayHighlight.objects.get_or_create(name=str(nome)[:60])
            dia.highlights.add(item)


class Migration(migrations.Migration):

    dependencies = [
        ('itineraries', '0138_destaques_do_dia'),
    ]

    operations = [
        migrations.AddField(
            model_name='itineraryday',
            name='highlights_lista',
            field=models.JSONField(blank=True, default=list, verbose_name='Destaques do dia'),
        ),
        migrations.RunPython(m2m_para_lista, lista_para_m2m),
        migrations.RemoveField(model_name='itineraryday', name='highlights'),
        migrations.RenameField(model_name='itineraryday', old_name='highlights_lista', new_name='highlights'),
    ]
