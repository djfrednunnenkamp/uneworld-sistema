"""CORTAR A FOTO DO DOCUMENTO SEM CORTAR O ARQUIVO.

Pedido do Fred (24/09/2026): "tenho que poder cortar a foto, e isso não pode ser
destrutivo — o sistema guarda a imagem grande e, quando for expor, faz o corte
pelo metadado".

A coluna guarda um RETÂNGULO em frações da imagem ({x, y, w, h}, 0 a 1). Vazio
— que é como todos os documentos de hoje nascem — quer dizer "imagem inteira",
então nada muda para quem já existe: a migração só acrescenta a coluna.

`db_default={}` porque um servidor com código antigo continua inserindo
documento sem saber desta coluna enquanto o deploy não termina (é a regra da
casa para todo campo NOT NULL novo).
"""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('passengers', '0035_nacionalidade_nasce_vazia'),
    ]

    operations = [
        migrations.AddField(
            model_name='passengerdocument',
            name='recorte',
            field=models.JSONField(blank=True, db_default={}, default=dict, verbose_name='Recorte da imagem'),
        ),
    ]
