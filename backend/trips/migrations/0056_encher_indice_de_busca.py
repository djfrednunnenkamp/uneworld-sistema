"""Enche o índice de busca das linhas que JÁ EXISTEM.

Separada da migração que cria a coluna de propósito: criar e preencher são duas
coisas com riscos diferentes, e separadas dá para repetir o preenchimento
sozinho (o comando `recalcular_busca`) sem mexer no esquema.

Desfazer não precisa limpar nada: a coluna inteira sai junto com a migração
anterior, e um índice a mais numa coluna que ninguém lê não atrapalha.
"""
from django.db import migrations

from core.busca_normalizada import preencher_busca


def encher(apps, schema_editor):
    preencher_busca(apps, 'trips', 'Destination', ['name', 'country'])
    preencher_busca(apps, 'trips', 'Trip', ['title'])
    preencher_busca(apps, 'trips', 'Supplier', ['name'])
    preencher_busca(apps, 'trips', 'ListAdditional', ['name'])
    preencher_busca(apps, 'trips', 'CrewRole', ['name'])
    preencher_busca(apps, 'trips', 'Roteiro', ['name'])
    preencher_busca(apps, 'trips', 'PassengerList', ['name'])


class Migration(migrations.Migration):

    dependencies = [
        ('trips', '0055_indice_de_busca'),
    ]

    operations = [
        migrations.RunPython(encher, migrations.RunPython.noop),
    ]
