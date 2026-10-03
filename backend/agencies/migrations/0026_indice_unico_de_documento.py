"""...e agora A TRAVA: um CNPJ (ou um CPF), uma agência — no banco.

Pedido do Fred (03/10/2026): *"só pode ter um CNPJ na lista de agências, nunca
pode ter dois iguais — eu preciso que tu faça esse bloqueio no banco de
dados"*. Até aqui quem recusava era só a porta do cadastro
(`AgencySerializer`), e porta não vale para quem escreve POR FORA: a
importação de planilha fala direto com o model.

São DOIS índices, um por coluna, porque o documento da agência mora em `cnpj`
ou em `cpf` conforme o tipo de pessoa. Os dois ignoram o que não é cadastro de
verdade: vazio, lixeira e rascunho.

╔══════════════════════════════════════════════════════════════════════════╗
║  ESTA MIGRAÇÃO NÃO DERRUBA O SERVIDOR. NUNCA.                            ║
╚══════════════════════════════════════════════════════════════════════════╝

O índice é uma melhoria de integridade; o sistema no ar é tudo. O banco viveu
anos sem ele e nenhuma hora a mais sem ele paga o site fechado (25/09/2026: um
índice igual a este matou o `migrate`, e o `entrypoint.sh` roda com `set -e` —
o container foi junto). Então:

  · antes de criar, PERGUNTA se o dado permite (`repetidos_que_sobraram`) — não
    se descobre a repetição pelo `IntegrityError` no meio de um deploy;
  · sobrando repetição, o índice FICA PARA DEPOIS, com o recado no log;
  · qualquer erro do banco na criação também vira recado. `atomic = False` é o
    que torna isso possível: sem ele, o erro deixaria a transação abortada e o
    Django não conseguiria nem gravar que a migração passou;
  · e ela NÃO APAGA NEM ESCONDE AGÊNCIA NENHUMA para abrir caminho. Agência
    carrega acesso, contrato e comissão: juntar duas é decisão de gente, pela
    tela ("Mesclar"), nunca de uma migração rodando sozinha num deploy.

Quem termina o serviço é uma pessoa: `python manage.py
travar_documento_de_agencia --aplicar`, depois de mesclar as repetidas.

O ESTADO do Django registra as constraints nas duas situações (por isso o
`SeparateDatabaseAndState`): o model as tem no `Meta`, e é dele que o
`makemigrations` fala. Condicional é só o lado do BANCO.
"""
from django.db import migrations, models
from django.db.models import Q

from agencies.documento_unico import INDICES, recado_do_impasse, repetidos_que_sobraram

CONSTRAINTS = {
    campo: models.UniqueConstraint(
        fields=[campo],
        condition=~Q(**{campo: ''}) & Q(is_deleted=False) & ~Q(status='rascunho'),
        name=nome,
    )
    for campo, nome in INDICES.items()
}


def _ja_tem(schema_editor, tabela, nome):
    with schema_editor.connection.cursor() as cursor:
        return nome in schema_editor.connection.introspection.get_constraints(cursor, tabela)


def por_os_indices(apps, schema_editor):
    """Cria os índices únicos — se, e só se, o banco já puder recebê-los."""
    Agency = apps.get_model('agencies', 'Agency')
    tabela = Agency._meta.db_table
    faltando = [c for c, nome in INDICES.items() if not _ja_tem(schema_editor, tabela, nome)]
    if not faltando:
        return
    # UMA COLUNA SUJA NÃO SEGURA A OUTRA. O CNPJ repetido é problema do índice
    # do CNPJ; o do CPF, que está limpo, entra na hora — adiar os dois juntos
    # seria deixar de proteger o que já dava para proteger.
    sobraram = [s for s in repetidos_que_sobraram(Agency) if s[0] in faltando]
    sujos = {campo for campo, _, _ in sobraram}
    for campo in faltando:
        if campo in sujos:
            continue
        try:
            schema_editor.add_constraint(Agency, CONSTRAINTS[campo])
        except Exception as erro:      # noqa: BLE001 — o sistema no ar vem antes do índice
            print(f'\n  ! o índice único de {campo.upper()} de agência não pôde ser criado '
                  f'agora ({erro!r}).'
                  '\n    O sistema sobe assim mesmo; rode `python manage.py'
                  '\n    travar_documento_de_agencia --aplicar` para criá-lo.')
    if sobraram:
        print('\n  ! a trava de documento único das agências FICOU PARA DEPOIS:\n'
              + recado_do_impasse(sobraram)
              + '\n    O sistema segue de pé.')


def tirar_os_indices(apps, schema_editor):
    Agency = apps.get_model('agencies', 'Agency')
    tabela = Agency._meta.db_table
    for campo, nome in INDICES.items():
        if _ja_tem(schema_editor, tabela, nome):
            schema_editor.remove_constraint(Agency, CONSTRAINTS[campo])


class Migration(migrations.Migration):
    # Sem transação: um erro aqui não pode abortar a transação em que o Django
    # grava que a migração passou.
    atomic = False

    dependencies = [('agencies', '0025_documento_de_agencia_numa_forma_so')]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[migrations.RunPython(por_os_indices, tirar_os_indices)],
            state_operations=[
                migrations.AddConstraint(model_name='agency', constraint=CONSTRAINTS['cnpj']),
                migrations.AddConstraint(model_name='agency', constraint=CONSTRAINTS['cpf']),
            ],
        ),
    ]
