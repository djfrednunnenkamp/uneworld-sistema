"""JUNTA AS DUAS PONTAS DO GRAFO DE MIGRAÇÕES.

Duas frentes mexeram no mesmo app ao mesmo tempo — o grupo do usuário (`0140_configteam`) e o catálogo de
lugares em português (`0154_pais_duplicado_sai`) —, e cada
uma deixou a sua última migração como "a última". O Django não escolhe entre
elas: ele PARA, com "Conflicting migrations detected; multiple leaf nodes", e
quem para junto é o `migrate` do deploy (o `entrypoint.sh` roda com `set -e`).

Esta migração não faz nada. Ela só declara as duas como dependência, dizendo
qual é a ponta única daqui para a frente. É o que o `makemigrations --merge`
gera, e é o caminho normal quando duas branches se encontram.
"""
from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('config_api', '0140_configteam'),
        ('config_api', '0154_pais_duplicado_sai'),
    ]

    operations = [
    ]
