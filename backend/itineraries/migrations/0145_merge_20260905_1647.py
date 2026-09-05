"""Junta os dois caminhos de migração do app `itineraries`.

A develop trouxe as estrelas do hotel (0137_hotel_estrelas) enquanto esta branch
seguia pelo 0137 dos destaques do dia. São dois ramos independentes — nenhum
depende do outro — e o Django se recusa a rodar com duas pontas soltas. Esta
migração não faz nada: ela só diz que, daqui para a frente, o caminho é um só.
"""
from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('itineraries', '0137_hotel_estrelas'),
        ('itineraries', '0144_juntar_cabine_duplicada'),
    ]

    operations = [
    ]
