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
    preencher_busca(apps, 'agencies', 'Agency', ['name', 'last_name', 'company_name', 'email', 'cnpj', 'cpf', 'responsible', 'city', 'state', 'website', 'phone', 'mobile'])


class Migration(migrations.Migration):

    dependencies = [
        ('agencies', '0023_indice_de_busca'),
    ]

    operations = [
        migrations.RunPython(encher, migrations.RunPython.noop),
    ]
