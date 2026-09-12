"""O ÍNDICE QUE FAZ A BUSCA DE LUGAR AGUENTAR O PLANETA.

Toda busca de lugar é um `LIKE '%munique%'`, e isso VARRE a tabela: com 240 mil
cidades são ~20 ms por termo (a busca inteira, ~130 ms); com os 5,1 milhões de
lugares habitados do mundo seriam segundos — num campo que busca a cada tecla.

O `pg_trgm` resolve isso: um índice GIN de trigramas que o `LIKE '%x%'` usa como
índice, em vez de varrer. Ele só existe no PostgreSQL (o banco de produção); no
SQLite do desenvolvimento a migração não faz nada, e a busca continua varrendo —
o que é aceitável num catálogo de trabalho, e é o motivo de o índice ser criado
por SQL condicional em vez de `Meta.indexes`.

Duas coisas tinham de andar juntas: este índice e a troca de `icontains` por
`contains` nas consultas (as colunas de nome já são gravadas normalizadas). Com
`icontains`, o Django escreve `UPPER(coluna) LIKE …` — e aí nenhum índice sobre
a coluna serve.
"""
from django.db import migrations

TABELAS = [
    ('config_api_configcity', 'name_ascii'),
    ('config_api_configcity', 'aliases'),
    ('config_api_configstate', 'name_ascii'),
    ('config_api_configcountry', 'name_ascii'),
    ('config_api_configplacename', 'name_ascii'),
]


def criar(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        return
    with schema_editor.connection.cursor() as c:
        c.execute('CREATE EXTENSION IF NOT EXISTS pg_trgm')
        for tabela, coluna in TABELAS:
            c.execute(f'CREATE INDEX IF NOT EXISTS trgm_{tabela}_{coluna} '
                      f'ON {tabela} USING gin ({coluna} gin_trgm_ops)')


def apagar(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        return
    with schema_editor.connection.cursor() as c:
        for tabela, coluna in TABELAS:
            c.execute(f'DROP INDEX IF EXISTS trgm_{tabela}_{coluna}')


class Migration(migrations.Migration):
    dependencies = [('config_api', '0147_configplacename')]
    operations = [migrations.RunPython(criar, apagar)]
