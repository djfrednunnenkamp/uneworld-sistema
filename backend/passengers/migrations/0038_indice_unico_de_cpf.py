"""...e agora o ÍNDICE ÚNICO de CPF, numa transação só dele.

Separado da limpeza (`0037`) porque o Postgres não constrói índice sobre uma
tabela com eventos de gatilho pendentes — e o `DELETE` da limpeza deixa os dele
pendentes até o fim da transação. Duas migrações, duas transações: quando esta
começa, a limpeza já está confirmada e a tabela está quieta.

╔══════════════════════════════════════════════════════════════════════════╗
║  ESTA MIGRAÇÃO NÃO DERRUBA O SERVIDOR. NUNCA.                            ║
╚══════════════════════════════════════════════════════════════════════════╝

O índice é uma melhoria de integridade; o sistema no ar é tudo. O banco viveu
anos sem ele e nenhuma hora a mais sem ele paga o site fechado. Então:

  · antes de criar, PERGUNTA se o dado permite (`repetidos_que_sobraram`) — não
    se descobre a repetição pelo `IntegrityError` no meio de um deploy;
  · sobrando repetição, o índice FICA PARA DEPOIS, com o recado no log;
  · qualquer erro do banco na criação também vira recado. `atomic = False` é o
    que torna isso possível: sem ele, o erro deixaria a transação abortada e o
    Django não conseguiria nem gravar que a migração passou.

Quem termina o serviço é uma pessoa: `python manage.py travar_cpf_unico
--aplicar`, depois de mesclar as fichas repetidas pela tela.

O ESTADO do Django registra a constraint nas duas situações (por isso o
`SeparateDatabaseAndState`): o model a tem no `Meta`, e é dele que o
`makemigrations` fala. Condicional é só o lado do BANCO.
"""
from django.db import migrations, models
from django.db.models import Q

from passengers.cpf_unico import repetidos_que_sobraram

INDICE = 'uniq_cpf_de_passageiro_ativo'

CONSTRAINT = models.UniqueConstraint(
    fields=['cpf'],
    # Só o que é cadastro DE VERDADE: o excluído está na lixeira (e pode ter o
    # CPF de quem ficou), o rascunho é meio cadastro e o vazio é o estrangeiro,
    # que não tem CPF nenhum.
    condition=~Q(cpf='') & Q(is_deleted=False) & ~Q(status='rascunho'),
    name=INDICE,
)


def _ja_tem_o_indice(schema_editor, tabela):
    with schema_editor.connection.cursor() as cursor:
        return INDICE in schema_editor.connection.introspection.get_constraints(cursor, tabela)


def por_o_indice(apps, schema_editor):
    """Cria o índice único — se, e só se, o banco já puder recebê-lo."""
    Passenger = apps.get_model('passengers', 'Passenger')
    if _ja_tem_o_indice(schema_editor, Passenger._meta.db_table):
        return
    sobraram = repetidos_que_sobraram(Passenger)
    if sobraram:
        lista = '\n'.join(f'      · CPF {cpf}: fichas #{", #".join(str(i) for i in pks)}'
                          for cpf, pks in sobraram)
        print('\n  ! o índice único de CPF FICOU PARA DEPOIS — ainda há repetição:'
              f'\n{lista}'
              '\n    Junte cada par pela tela de Passageiros ("mesclar duplicados") e rode'
              '\n    `python manage.py travar_cpf_unico --aplicar`. O sistema segue de pé.')
        return
    try:
        schema_editor.add_constraint(Passenger, CONSTRAINT)
    except Exception as erro:      # noqa: BLE001 — o sistema no ar vem antes do índice
        print(f'\n  ! o índice único de CPF não pôde ser criado agora ({erro!r}).'
              '\n    O sistema sobe assim mesmo; rode `python manage.py travar_cpf_unico'
              '\n    --aplicar` para criá-lo.')


def tirar_o_indice(apps, schema_editor):
    Passenger = apps.get_model('passengers', 'Passenger')
    if _ja_tem_o_indice(schema_editor, Passenger._meta.db_table):
        schema_editor.remove_constraint(Passenger, CONSTRAINT)


class Migration(migrations.Migration):
    # Sem transação: um erro aqui não pode abortar a transação em que o Django
    # grava que a migração passou.
    atomic = False

    dependencies = [('passengers', '0037_cpf_unico')]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[migrations.RunPython(por_o_indice, tirar_o_indice)],
            state_operations=[migrations.AddConstraint(
                model_name='passenger', constraint=CONSTRAINT)],
        ),
    ]
