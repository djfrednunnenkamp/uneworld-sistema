"""JUNTA AS DUAS PONTAS DO GRAFO DE MIGRAÇÕES.

Duas frentes mexeram no mesmo app ao mesmo tempo — as cláusulas padrão removidas
(`0141_clausulas_padrao_removidas`) e o grupo do usuário
(`0141_grupo_a_partir_dos_departamentos`) —, e cada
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
        ('users_api', '0141_clausulas_padrao_removidas'),
        ('users_api', '0141_grupo_a_partir_dos_departamentos'),
    ]

    operations = [
    ]
