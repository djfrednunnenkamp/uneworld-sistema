"""A categoria do roteiro passa a vir de Configurações › Categorias de Roteiro.

Ela vinha de `ConfigListCategory` — o cadastro "Categoria de Acomodações", que é
das listas de passageiros. A tela "Categorias de Roteiro" existia, dava para
cadastrar nela, e nada no sistema lia o que era cadastrado ali: quem criava a
categoria não a via aparecer no roteiro.

Trocar o destino da chave sem mais nada apontaria os IDs antigos para linhas de
OUTRA tabela — cada roteiro apareceria com uma categoria trocada. Então aqui a
gente leva os nomes junto: para cada categoria em uso, a mesma categoria é
criada (se ainda não existir) no cadastro certo, e o roteiro passa a apontar
para ela. Ninguém perde a categoria que tinha, e ela aparece na tela que a
promete.
"""
from django.db import migrations, models
import django.db.models.deletion


def levar_as_categorias(apps, schema_editor):
    Itinerary = apps.get_model('itineraries', 'Itinerary')
    Nova = apps.get_model('config_api', 'ConfigItineraryCategory')
    Velha = apps.get_model('config_api', 'ConfigListCategory')

    nomes = dict(Velha.objects.values_list('id', 'name'))
    ja_existem = {c.name: c for c in Nova.objects.all()}
    for it in Itinerary.objects.exclude(category_id=None).only('id', 'category_id'):
        nome = (nomes.get(it.category_id) or '').strip()
        if not nome:
            continue
        destino = ja_existem.get(nome)
        if destino is None:
            destino = Nova.objects.create(name=nome)
            ja_existem[nome] = destino
        Itinerary.objects.filter(pk=it.pk).update(category_nova_id=destino.id)


def devolver_as_categorias(apps, schema_editor):
    """O caminho de volta, pelo nome — o mesmo critério da ida."""
    Itinerary = apps.get_model('itineraries', 'Itinerary')
    Nova = apps.get_model('config_api', 'ConfigItineraryCategory')
    Velha = apps.get_model('config_api', 'ConfigListCategory')

    nomes = dict(Nova.objects.values_list('id', 'name'))
    ja_existem = {c.name: c for c in Velha.objects.all()}
    for it in Itinerary.objects.exclude(category_nova_id=None).only('id', 'category_nova_id'):
        nome = (nomes.get(it.category_nova_id) or '').strip()
        if not nome:
            continue
        destino = ja_existem.get(nome)
        if destino is None:
            destino = Velha.objects.create(name=nome)
            ja_existem[nome] = destino
        Itinerary.objects.filter(pk=it.pk).update(category_id=destino.id)


class Migration(migrations.Migration):

    dependencies = [
        ('config_api', '0120_delete_confighighlight_delete_configitinerarytype_and_more'),
        ('itineraries', '0146_itinerary_down_payment_rounding_and_more'),
    ]

    operations = [
        migrations.AddField(
            model_name='itinerary',
            name='category_nova',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL,
                                    related_name='itinerarios_em_migracao',
                                    to='config_api.configitinerarycategory', verbose_name='Categoria'),
        ),
        migrations.RunPython(levar_as_categorias, devolver_as_categorias),
        migrations.RemoveField(model_name='itinerary', name='category'),
        migrations.RenameField(model_name='itinerary', old_name='category_nova', new_name='category'),
        migrations.AlterField(
            model_name='itinerary',
            name='category',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL,
                                    related_name='itineraries',
                                    to='config_api.configitinerarycategory', verbose_name='Categoria'),
        ),
    ]
