"""Traz os grupos e os vínculos que já existiam no cadastro de Contatos.

===========================================================================
POR QUE ESTA MIGRAÇÃO EXISTE
===========================================================================
O grupo da pessoa mudou de lugar: era o DEPARTAMENTO do cadastro de Contatos
(`contacts.ContactDepartment`), e passou a ser `config_api.ConfigTeam` +
`UserPermissions.team`.

Sem esta migração o trabalho já feito seria perdido: os seis grupos ("Time de
FIT", "Time de Comercial", "Time Cruzeiros", "Online e Infotera", "Grupos",
"Gestores") teriam de ser recadastrados à mão, e as vinte pessoas religadas uma
por uma. Como a pessoa de contato JÁ aponta para o usuário (`ContactPerson.user`,
o vínculo criado em 05/09), o caminho está todo aí — é só percorrê-lo.

===========================================================================
O QUE ELA FAZ, E O QUE NÃO FAZ
===========================================================================
FAZ:
  · cria um `ConfigTeam` por departamento não excluído, preservando o nome e a
    ordem;
  · liga cada usuário ao grupo do departamento em que a pessoa dele estava.

NÃO FAZ:
  · não apaga nada de `contacts` — as tabelas antigas ficam com o histórico;
  · não mexe em quem já tem grupo (rodar de novo não desfaz escolha posterior);
  · não inventa vínculo: pessoa de contato sem usuário associado é ignorada,
    porque não há a quem ligar o grupo. Hoje é o caso de uma só, o Artur
    Fernando — ele precisa de conta, ou de entrar na página por outro caminho.

A volta (`reverse`) desliga os usuários dos grupos e apaga os grupos que esta
migração criou. Os departamentos originais nunca foram tocados, então voltar é
seguro.
"""
from django.db import migrations


def trazer_os_grupos(apps, schema_editor):
    ContactDepartment = apps.get_model('contacts', 'ContactDepartment')
    ContactPerson = apps.get_model('contacts', 'ContactPerson')
    ConfigTeam = apps.get_model('config_api', 'ConfigTeam')
    UserPermissions = apps.get_model('users_api', 'UserPermissions')

    time_do_departamento = {}
    for dep in ContactDepartment.objects.filter(is_deleted=False):
        nome = (dep.name or '').strip()
        if not nome:
            continue
        # `get_or_create` pelo nome: se alguém já criou o grupo à mão antes de a
        # migração rodar, ele é reaproveitado em vez de duplicado.
        time, _ = ConfigTeam.objects.get_or_create(
            name=nome, defaults={'order': dep.order or 0})
        time_do_departamento[dep.id] = time.id

    if not time_do_departamento:
        return

    pessoas = (ContactPerson.objects
               .filter(is_deleted=False, user__isnull=False)
               .values('user_id', 'department_id', 'order'))
    # Uma pessoa em dois departamentos é possível no cadastro antigo; vale o de
    # menor ordem, que é o que a página mostrava primeiro.
    escolhido = {}
    for p in sorted(pessoas, key=lambda x: (x['order'] or 0, x['user_id'])):
        time_id = time_do_departamento.get(p['department_id'])
        if time_id and p['user_id'] not in escolhido:
            escolhido[p['user_id']] = time_id

    for user_id, time_id in escolhido.items():
        # `team__isnull=True`: não sobrescreve grupo já escolhido.
        UserPermissions.objects.filter(user_id=user_id, team__isnull=True).update(team_id=time_id)


def desfazer(apps, schema_editor):
    ContactDepartment = apps.get_model('contacts', 'ContactDepartment')
    ConfigTeam = apps.get_model('config_api', 'ConfigTeam')
    UserPermissions = apps.get_model('users_api', 'UserPermissions')

    nomes = set(
        (n or '').strip()
        for n in ContactDepartment.objects.filter(is_deleted=False).values_list('name', flat=True)
        if (n or '').strip()
    )
    if not nomes:
        return
    ids = list(ConfigTeam.objects.filter(name__in=nomes).values_list('id', flat=True))
    UserPermissions.objects.filter(team_id__in=ids).update(team=None)
    ConfigTeam.objects.filter(id__in=ids).delete()


class Migration(migrations.Migration):

    dependencies = [
        ('users_api', '0140_userpermissions_settings_teams_delete_and_more'),
        ('config_api', '0140_configteam'),
        # A migração 0002 é a que criou o vínculo pessoa→usuário, sem o qual não
        # haveria a quem ligar o grupo.
        ('contacts', '0002_contactperson_user_region'),
    ]

    operations = [
        migrations.RunPython(trazer_os_grupos, desfazer),
    ]
