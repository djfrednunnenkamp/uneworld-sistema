"""Um pedido passa a levar VÁRIOS documentos.

Quem precisa do RG e do passaporte manda um link só, e o cliente resolve tudo
numa sentada. A ordem importa: primeiro os campos novos, depois o que já existe
é copiado para eles, e só então os antigos saem — apagar antes perderia os
pedidos em aberto (o cliente está com o link na mão neste exato momento).
"""
from django.db import migrations, models


def para_lista(apps, schema_editor):
    Pedido = apps.get_model('passengers', 'DocumentRequest')
    for p in Pedido.objects.all().iterator():
        p.doc_types = [p.doc_type] if p.doc_type else []
        p.save(update_fields=['doc_types'])
        if p.document_id:
            p.documents.add(p.document_id)


def de_volta_para_um(apps, schema_editor):
    Pedido = apps.get_model('passengers', 'DocumentRequest')
    for p in Pedido.objects.all().iterator():
        p.doc_type = (p.doc_types or [''])[0]
        primeiro = p.documents.first()
        p.document = primeiro
        p.save(update_fields=['doc_type', 'document'])


class Migration(migrations.Migration):

    dependencies = [
        ('passengers', '0027_passengerdocument_origin_and_more'),
    ]

    operations = [
        migrations.AddField(
            model_name='documentrequest',
            name='doc_types',
            field=models.JSONField(default=list, verbose_name='Documentos pedidos'),
        ),
        migrations.AddField(
            model_name='documentrequest',
            name='documents',
            field=models.ManyToManyField(blank=True, related_name='+', to='passengers.passengerdocument',
                                         verbose_name='Documentos recebidos'),
        ),
        migrations.RunPython(para_lista, de_volta_para_um),
        migrations.RemoveField(model_name='documentrequest', name='doc_type'),
        migrations.RemoveField(model_name='documentrequest', name='document'),
    ]
