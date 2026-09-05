"""Ajudantes de migração que precisam saber em QUAL banco estão rodando.

O sistema roda em PostgreSQL no servidor e em SQLite no desenvolvimento e nos
testes. Quase tudo é igual nos dois — mas nem tudo, e a diferença só aparece
quando a migração roda do zero (um banco de teste, uma instalação nova).
"""
from django.db import migrations


def descarregar_gatilhos(apps, schema_editor):
    """Esvazia as checagens de chave estrangeira PENDENTES (só no PostgreSQL).

    No Postgres as checagens de FK são DEFERRABLE INITIALLY DEFERRED: uma
    migração que MEXE EM LINHAS e logo depois faz um ALTER TABLE na mesma
    tabela, na mesma transação, esbarra em

        cannot ALTER TABLE "…" because it has pending trigger events

    `SET CONSTRAINTS ALL IMMEDIATE` obriga as checagens a acontecerem agora e
    libera o ALTER. No SQLite não existe fila de gatilho — e a instrução nem é
    SQL válido lá: rodá-la quebrava a criação do banco de TESTE com
    `near "SET": syntax error`. Por isso a pergunta pelo vendor.
    """
    if schema_editor.connection.vendor == 'postgresql':
        schema_editor.execute('SET CONSTRAINTS ALL IMMEDIATE')


def operacao_descarregar_gatilhos():
    """A operação pronta para entrar na lista de `operations`."""
    return migrations.RunPython(descarregar_gatilhos, migrations.RunPython.noop)
