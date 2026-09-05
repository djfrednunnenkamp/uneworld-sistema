"""Permissoes do cadastro de Contatos.

IDEMPOTENTE (05/09): as colunas podem JA EXISTIR.

Duas cadeias de migracao conviveram por dias — a da `main` (cherry-picks
para producao) e a da `develop` — e cada uma ganhou a sua versao destas
permissoes. Ao unir as duas, o grafo passou a ter o par:

    main     users_api/0123_userpermissions_contacts_create_and_more
             users_api/0125_userpermissions_home_content_edit_and_more
    develop  users_api/0126_userpermissions_contacts_create_and_more
             users_api/0126_userpermissions_home_content_edit_and_more

Producao ja tinha aplicado as da main. Ao subir o release, estas aqui
tentaram criar coluna que ja existia e o `migrate` do entrypoint morreu:

    ProgrammingError: column "home_content_edit" of relation
    "users_api_userpermissions" already exists

O container entrava em laco de reinicio e a API ficou fora do ar.

O `AddField` vira estado puro; quem mexe no banco e um RunPython que
pergunta ao banco quais colunas existem e cria apenas as que faltam. Assim
serve aos dois casos: base de producao (nao faz nada) e base nova (cria).
"""
from django.db import migrations, models


def _colunas(schema_editor, tabela):
    with schema_editor.connection.cursor() as cur:
        return {c.name for c in schema_editor.connection.introspection.get_table_description(cur, tabela)}


def criar_o_que_faltar(apps, schema_editor):
    Modelo = apps.get_model('users_api', 'UserPermissions')
    existentes = _colunas(schema_editor, Modelo._meta.db_table)
    for campo in Modelo._meta.local_fields:
        if campo.name in CAMPOS and campo.column not in existentes:
            schema_editor.add_field(Modelo, campo)


CAMPOS = ['contacts_create', 'contacts_delete', 'contacts_edit', 'contacts_view']


class Migration(migrations.Migration):

    dependencies = [
        ('users_api', '0125_userpermissions_require_two_factor_since'),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.AddField(
            model_name='userpermissions',
            name='contacts_create',
            field=models.BooleanField(default=False),
                ),
                migrations.AddField(
            model_name='userpermissions',
            name='contacts_delete',
            field=models.BooleanField(default=False),
                ),
                migrations.AddField(
            model_name='userpermissions',
            name='contacts_edit',
            field=models.BooleanField(default=False),
                ),
                migrations.AddField(
            model_name='userpermissions',
            name='contacts_view',
            field=models.BooleanField(default=False),
                ),
            ],
            database_operations=[
                migrations.RunPython(criar_o_que_faltar, migrations.RunPython.noop),
            ],
        ),
    ]
