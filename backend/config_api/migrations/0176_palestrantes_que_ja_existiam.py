"""OS PALESTRANTES QUE JÁ ESTAVAM ESCRITOS VIRAM A LISTA.

Mesma história da categoria (migração 0174), pelo mesmo motivo: o campo era
texto livre, e a lista precisa NASCER COM O QUE JÁ EXISTE — senão a tela de
Configurações aparece vazia e o primeiro treinamento editado perde o nome de
quem deu a palestra.

Agrupa por nome normalizado (sem espaços nas pontas, ignorando maiúsculas) e
fica a grafia MAIS USADA; empatou, fica a mais antiga. Os treinamentos são
reescritos com a grafia escolhida, para o campo abrir com a pessoa marcada.
"""
from django.db import migrations


def semear(apps, schema_editor):
    Training = apps.get_model('trainings', 'Training')
    Palestrante = apps.get_model('config_api', 'ConfigSpeaker')

    contagem = {}
    for bruto in Training.objects.order_by('id').values_list('speaker', flat=True):
        nome = (bruto or '').strip()
        if not nome:
            continue
        por_grafia = contagem.setdefault(nome.casefold(), {})
        por_grafia[nome] = por_grafia.get(nome, 0) + 1

    escolhida = {chave: max(grafias, key=lambda g: grafias[g]) for chave, grafias in contagem.items()}
    for nome in escolhida.values():
        Palestrante.objects.get_or_create(name=nome[:150])

    for treinamento in Training.objects.exclude(speaker=''):
        certo = escolhida.get((treinamento.speaker or '').strip().casefold())
        if certo and treinamento.speaker != certo[:150]:
            treinamento.speaker = certo[:150]
            treinamento.save(update_fields=['speaker'])


def desfazer(apps, schema_editor):
    """A lista some; o nome em cada treinamento fica — ele é o dado."""
    apps.get_model('config_api', 'ConfigSpeaker').objects.all().delete()


class Migration(migrations.Migration):
    dependencies = [
        ('config_api', '0175_palestrantes'),
        ('trainings', '0001_initial'),
    ]
    operations = [migrations.RunPython(semear, desfazer)]
