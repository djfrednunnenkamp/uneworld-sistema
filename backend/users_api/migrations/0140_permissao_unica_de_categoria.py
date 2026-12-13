"""A permissão da seção que sumiu vai junto — sem tirar acesso de ninguém.

Com os dois cadastros de categoria virando um (config_api/0140), a permissão
`settings_list_categories_*` deixa de ter tela. Quem tinha só ela ficaria sem
mexer em categoria nenhuma, então cada permissão é somada à equivalente de
`settings_itinerary_categories_*` antes de os campos caírem.
"""
from django.db import migrations, models

SUFIXOS = ['view', 'edit', 'delete', 'bulk_delete', 'bulk_import', 'export']


def somar_na_permissao_que_ficou(apps, schema_editor):
    Perms = apps.get_model('users_api', 'UserPermissions')
    for sufixo in SUFIXOS:
        antiga, nova = f'settings_list_categories_{sufixo}', f'settings_itinerary_categories_{sufixo}'
        Perms.objects.filter(**{antiga: True, nova: False}).update(**{nova: True})


def nao_da_para_separar(apps, schema_editor):
    """Voltando, todo mundo recebe na permissão antiga o que tem na que ficou:
    depois da soma não há como saber quem tinha qual — e é melhor devolver a mais
    do que deixar alguém sem a tela que acabou de voltar."""
    Perms = apps.get_model('users_api', 'UserPermissions')
    for sufixo in SUFIXOS:
        antiga, nova = f'settings_list_categories_{sufixo}', f'settings_itinerary_categories_{sufixo}'
        Perms.objects.filter(**{nova: True}).update(**{antiga: True})


class Migration(migrations.Migration):

    dependencies = [
        ('users_api', '0139_userpermissions_job_role_states'),
    ]

    operations = [
        migrations.RunPython(somar_na_permissao_que_ficou, nao_da_para_separar),
        *[migrations.RemoveField(model_name='userpermissions', name=f'settings_list_categories_{s}')
          for s in SUFIXOS],
    ]
