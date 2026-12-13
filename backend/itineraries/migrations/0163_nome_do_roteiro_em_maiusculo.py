"""O NOME DO ROTEIRO PASSA A SER MAIÚSCULO — inclusive os que já existem.

Pedido do Fred (23/09/2026). O nome do roteiro é o que aparece em tudo o que
sai da casa — lista de passageiros, contrato, PDF, voucher, etiqueta — e vinha
de vários caminhos (tela, importação, "montar com IA", duplicação), cada um com
a caixa que a pessoa digitou naquele dia. A partir daqui o `save()` normaliza;
esta migração acerta o que já estava gravado.

DUAS COISAS QUE ELA NÃO FAZ, de propósito:

· NÃO MEXE NO SLUG. `slugify` já minúscula tudo, então "China Imperial" e
  "CHINA IMPERIAL" dão o mesmo endereço — nenhuma URL pública quebra. É também
  por isso que dá para normalizar sem avisar ninguém.

· NÃO MEXE NO NOME GUARDADO DENTRO DE CONTRATO. Ali o nome é parte de um
  documento que alguém assinou, e documento assinado não se reescreve. O que
  ela atualiza é a FOTO PUBLICADA (`published_data`), que é vitrine: é de lá
  que o site público lê o título, e deixá-la para trás faria o mesmo roteiro
  aparecer de dois jeitos.

O `upper()` do Python trata acento corretamente ("são paulo" → "SÃO PAULO"), o
que o `UPPER()` do SQLite não faz — por isso a conta é feita em Python, e não
num UPDATE só.
"""
from django.db import migrations


def em_maiusculo(apps, schema_editor):
    Itinerary = apps.get_model('itineraries', 'Itinerary')
    mudados = []
    for r in Itinerary.objects.all().only('id', 'name', 'published_data').iterator():
        novo = (r.name or '').strip().upper()
        foto = r.published_data
        foto_nova = None
        if isinstance(foto, dict) and foto.get('name'):
            candidato = str(foto['name']).strip().upper()
            if candidato != foto['name']:
                foto_nova = {**foto, 'name': candidato}
        if novo != r.name or foto_nova is not None:
            r.name = novo
            if foto_nova is not None:
                r.published_data = foto_nova
            mudados.append(r)
        if len(mudados) >= 500:
            Itinerary.objects.bulk_update(mudados, ['name', 'published_data'])
            mudados = []
    if mudados:
        Itinerary.objects.bulk_update(mudados, ['name', 'published_data'])


def voltar(apps, schema_editor):
    """Não há volta: a caixa original de cada nome não foi guardada em lugar
    nenhum. A migração reversa existe para não travar um `migrate` para trás —
    ela não desfaz o que não dá para desfazer."""


class Migration(migrations.Migration):

    dependencies = [
        ('itineraries', '0162_sem_aereo_e_do_roteiro'),
    ]

    operations = [
        migrations.RunPython(em_maiusculo, voltar),
    ]
