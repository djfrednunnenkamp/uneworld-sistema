"""UMA FORMA SÓ PARA O DOCUMENTO DA AGÊNCIA — o passo antes da trava.

O campo guarda o que foi DIGITADO, e as duas portas escrevem diferente: a TELA
grava "12.345.678/0001-95" (o `CnpjInput` formata) e a IMPORTAÇÃO de planilha
grava "12345678000195" (`_normalize_document` devolve só dígitos). Para um
índice único essas são duas agências — a mesma empresa cabia duas vezes, uma
por cada porta.

Esta migração reescreve todos os documentos na forma pontuada, que é a que se
lê. O índice vem na SEGUINTE (`0026`), e separado de propósito: o Postgres não
constrói índice sobre uma tabela com eventos de gatilho pendentes, e os
`UPDATE` daqui deixam os dele pendentes até o fim da transação. Duas
migrações, duas transações: quando a outra começa, esta já está confirmada e a
tabela está quieta (foi esta a lição de `passengers.0037`/`0038`).

╔══════════════════════════════════════════════════════════════════════════╗
║  ESTA MIGRAÇÃO NÃO APAGA NADA E NÃO DERRUBA O SERVIDOR.                  ║
╚══════════════════════════════════════════════════════════════════════════╝

Ela só reescreve a PONTUAÇÃO do documento — nenhuma linha some, nenhum dígito
muda. E, se mesmo assim der errado, o erro vira recado e a subida continua: o
`entrypoint.sh` roda o `migrate` com `set -e`, e uma migração que estoura leva
o container junto (25/09/2026 — levou, e o sistema ficou fora do ar). Sem a
canonização, a `0026` simplesmente encontra as duas grafias, entende que ainda
há repetição e deixa o índice para depois. O sistema sobe nos dois casos.
"""
from django.db import migrations

from agencies.documento_unico import canonizar


def numa_forma_so(apps, schema_editor):
    Agency = apps.get_model('agencies', 'Agency')
    try:
        mudou = canonizar(Agency)
    except Exception as erro:      # noqa: BLE001 — o sistema no ar vem antes da pontuação
        print(f'\n  ! não deu para padronizar o documento das agências agora ({erro!r}).'
              '\n    O sistema sobe assim mesmo; rode `python manage.py'
              '\n    travar_documento_de_agencia --aplicar` depois.')
        return
    if mudou:
        print(f'\n  · documento de agência padronizado em {mudou} cadastro(s).')


def desfazer(apps, schema_editor):
    """Não há o que desfazer: a pontuação certa não é um estrago."""


class Migration(migrations.Migration):
    # Sem transação: um erro aqui não pode abortar a transação em que o Django
    # grava que a migração passou.
    atomic = False

    dependencies = [('agencies', '0024_encher_indice_de_busca')]

    operations = [migrations.RunPython(numa_forma_so, desfazer)]
