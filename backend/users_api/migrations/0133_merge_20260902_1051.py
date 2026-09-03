"""Junta os dois caminhos de migração que existiam ao mesmo tempo.

O `main` seguiu de um lado (site editável, treinamentos, contatos, vídeo em
storage público) e este ramo do outro (roteiro, cabines, opcionais…). Ninguém
mexeu na mesma tabela: esta migração não faz nada — ela só diz ao Django que os
dois caminhos voltam a ser um só a partir daqui.
"""
from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('users_api', '0125_userpermissions_home_content_edit_and_more'),
        ('users_api', '0132_remove_dicas_regras_valores_docs'),
    ]

    operations = [
    ]
