"""O CATÁLOGO DE LUGARES PASSA A FALAR PORTUGUÊS.

Esta é a migração que faz a troca acontecer no servidor sem ninguém digitar
nada: o deploy roda `migrate` (ver `entrypoint.sh`), e ela lê o mapa versionado
(`config_api/data/nomes_pt.json`) e troca o nome principal de país, estado e
cidade pelo nome em português.

POR QUE UMA MIGRAÇÃO, e não um comando que alguém lembra de rodar

Porque o front e o back sobem juntos e o catálogo é de ambos: um servidor
atualizado com o catálogo em inglês mostraria "Brussels" no roteiro que aqui já
diz "Bruxelas". Migração é o único passo que o deploy já garante.

O QUE ELA MEXE

Uma coluna: `name` (e o `name_ascii`, que é o mesmo nome normalizado para a
busca). O `id` não muda, o vínculo não muda — são treze chaves estrangeiras
apontando para este catálogo e todas continuam apontando para a MESMA LINHA. O
nome antigo não se perde: vira apelido do lugar, e é por ele que a busca por
"Brussels" continua achando Bruxelas. As regras, com o porquê de cada uma,
estão em `config_api/nomesEmPortugues.py`.

  · Rodar de novo não faz nada (o mapa é lido por nome atual).
  · Banco vazio (teste, instalação nova) não faz nada.
  · Nome novo que já pertence a outra linha do mesmo escopo é PULADO — juntar
    duas linhas seria mexer em vínculo, que é o que não se pode fazer aqui.
  · `migrate config_api 0152` desfaz, pelo mesmo mapa ao contrário.
"""
from django.db import migrations


def _modelos(apps):
    return {'pais': apps.get_model('config_api', 'ConfigCountry'),
            'estado': apps.get_model('config_api', 'ConfigState'),
            'cidade': apps.get_model('config_api', 'ConfigCity'),
            'nome_de_lugar': apps.get_model('config_api', 'ConfigPlaceName')}


def para_portugues(apps, schema_editor):
    from config_api.nomesEmPortugues import aplicar
    aplicar(_modelos(apps))


def de_volta(apps, schema_editor):
    from config_api.nomesEmPortugues import aplicar
    aplicar(_modelos(apps), desfazer=True)


class Migration(migrations.Migration):
    dependencies = [
        ('config_api', '0152_nome_anterior_do_lugar'),
    ]

    operations = [
        migrations.RunPython(para_portugues, de_volta),
    ]
