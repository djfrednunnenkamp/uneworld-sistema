"""OS NOMES QUE JÁ ESTÃO NO BANCO TAMBÉM.

A regra nova vale para o que se grava daqui em diante; os cadastros antigos
continuariam com "josé da silva" ao lado de "MARIA SOUZA" até alguém abrir cada
um e salvar. Esta migração passa por todos uma vez.

Roda no deploy, junto das outras — é o que faz a regra valer no servidor sem
ninguém precisar lembrar de rodar nada. Só toca no que muda: quem já está
maiúsculo não é reescrito.

`bulk_update` de propósito: são os nomes de todo o cadastro, e cada `save()`
dispararia um registro no log do sistema. O log é para o que alguém faz; isto é
uma regra do sistema se aplicando a si mesma.
"""
from django.db import migrations


def _maiusculo(texto):
    return ' '.join(str(texto or '').split()).upper()


def subir(apps, schema_editor):
    Passenger = apps.get_model('passengers', 'Passenger')
    lote = []
    for p in Passenger.objects.all().only('id', 'first_name', 'last_name', 'full_name').iterator(chunk_size=2000):
        novo = (_maiusculo(p.first_name), _maiusculo(p.last_name), _maiusculo(p.full_name))
        if novo != (p.first_name, p.last_name, p.full_name):
            p.first_name, p.last_name, p.full_name = novo
            lote.append(p)
        if len(lote) >= 2000:
            Passenger.objects.bulk_update(lote, ['first_name', 'last_name', 'full_name'])
            lote = []
    if lote:
        Passenger.objects.bulk_update(lote, ['first_name', 'last_name', 'full_name'])


def descer(apps, schema_editor):
    """Não há volta: a caixa original não fica guardada em lugar nenhum.

    Deixar a migração irreversível seria pior — travaria um `migrate` para trás
    por causa de uma coluna de texto. Ela simplesmente não desfaz."""


class Migration(migrations.Migration):
    dependencies = [('passengers', '0030_foto_em_espera')]
    operations = [migrations.RunPython(subir, descer)]
