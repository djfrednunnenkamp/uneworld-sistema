"""Um CPF, um cadastro — primeiro a LIMPEZA do que já está no banco.

A porta do cadastro já recusava repetido, mas isso não limpa o que entrou antes
dela nem obriga quem escreve por fora (a importação de planilha escreve direto
no model). Aqui os CPFs são canonizados e as repetições que dá para resolver
sozinha são resolvidas. O ÍNDICE ÚNICO vem na migração seguinte — e a separação
NÃO é organização, é o conserto de um servidor derrubado:

╔══════════════════════════════════════════════════════════════════════════╗
║  APAGAR LINHAS E CRIAR ÍNDICE NA MESMA TRANSAÇÃO NÃO FUNCIONA NO         ║
║  POSTGRES.                                                               ║
╚══════════════════════════════════════════════════════════════════════════╝

Deploy de 25/09/2026, no servidor de produção:

    · CPF 390.071.979-91: apagado de vez o passageiro #118 (estava na lixeira)
    · CPF 687.653.047-72: apagado de vez o passageiro #125 (estava na lixeira)
    psycopg2.errors.ObjectInUse: cannot CREATE INDEX "passengers_passenger"
    because it has pending trigger events

Cada migração roda dentro de UMA transação. O `DELETE` deixa as checagens de
chave estrangeira (os gatilhos das tabelas que apontam para o passageiro)
pendentes até o fim dela, e o Postgres se recusa a construir um índice sobre
uma tabela nesse estado. O `migrate` morreu, o `entrypoint.sh` roda com
`set -e`, o container foi junto e o sistema ficou fora do ar.

O SQLite não tem essa regra — por isso a migração passava no desenvolvimento e
só caía no servidor. **Toda migração que MEXE NO DADO e depois CRIA ÍNDICE
nessa mesma tabela tem de ser duas migrações.**

A regra de quem fica está em `passengers/cpf_unico.py`, com teste.
"""
from django.db import migrations

from passengers.cpf_unico import canonizar, limpar


def arrumar(apps, schema_editor):
    """Canoniza e resolve o que dá. Qualquer tropeço vira recado, não queda.

    Sobrando repetição que só uma pessoa resolve (duas fichas COM histórico),
    ela fica anotada no log e o índice da migração seguinte espera por ela —
    um deploy não pode fechar o sistema por causa de dois cadastros repetidos.
    """
    Passenger = apps.get_model('passengers', 'Passenger')
    try:
        quantos = canonizar(Passenger)
        if quantos:
            print(f'\n  · {quantos} CPF(s) reescritos na forma única (000.000.000-00)')
        limpar(Passenger, parar_no_impasse=False)
    except Exception as erro:      # noqa: BLE001 — a subida do sistema vem antes
        print(f'\n  ! a limpeza de CPFs repetidos não terminou ({erro!r}).'
              '\n    O sistema sobe assim mesmo; rode `python manage.py travar_cpf_unico`'
              '\n    para ver o que falta.')


def desfazer(apps, schema_editor):
    """Não há o que desfazer: o que foi apagado eram repetições."""


class Migration(migrations.Migration):

    dependencies = [('passengers', '0036_recorte_nao_destrutivo')]

    operations = [
        migrations.RunPython(arrumar, desfazer),
    ]
