"""Quem já podia compartilhar ganha a permissão nova de gerar link externo.

`documentos_public_link` nasceu separada de `documentos_share` — abrir um
arquivo para a internet é decisão de outro tamanho que passá-lo a um colega.
Mas quem já tinha o botão de link não pode perdê-lo numa atualização: a
permissão nova começa ligada exatamente para quem já compartilhava.
"""
from django.db import migrations


def conceder(apps, schema_editor):
    UserPermissions = apps.get_model('users_api', 'UserPermissions')
    UserPermissions.objects.filter(documentos_share=True).update(documentos_public_link=True)


def revogar(apps, schema_editor):
    UserPermissions = apps.get_model('users_api', 'UserPermissions')
    UserPermissions.objects.update(documentos_public_link=False)


class Migration(migrations.Migration):
    dependencies = [('users_api', '0127_userpermissions_documentos_empresa_edit_any_and_more')]
    operations = [migrations.RunPython(conceder, revogar)]
