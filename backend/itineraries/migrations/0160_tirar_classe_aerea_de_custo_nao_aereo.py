"""O CUSTO TERRESTRE QUE VIROU AÉREO.

O pop-up de custo punha a classe aérea padrão (a estrelinha de Configurações ›
Classes aéreas) em TODO custo novo, fosse de que aba fosse. A classe sozinha
basta para a aba Valores chamar o custo de aéreo — o custo lançado no Terrestre
sumia de lá e aparecia no Aéreo. O pop-up foi corrigido; aqui se desfaz o que
ele já gravou.

Quem sai: custo com classe aérea, SEM saída aérea, cuja categoria não é de aéreo
e cuja descrição não fala de aéreo/voo/passagem. O custo lançado no Aéreo nasce
com a categoria "Aéreo" (o "Aplica a" impõe), então não entra aqui. Tirar a
classe não muda preço nenhum: ela não entra na conta, só na classificação.
"""
import re

from django.db import migrations

PALAVRAS_DE_AEREO = re.compile(r'a[eé]re|voo|v[oô]o|passage|bilhete|flight|airline|cia\.? a', re.IGNORECASE)


def tirar_classe(apps, schema_editor):
    Custo = apps.get_model('itineraries', 'ItineraryCostItem')
    suspeitos = Custo.objects.filter(flight_class__isnull=False, flight_departure__isnull=True)
    ids = [c.id for c in suspeitos.only('id', 'category', 'description')
           if not PALAVRAS_DE_AEREO.search(c.category or '') and not PALAVRAS_DE_AEREO.search(c.description or '')]
    if ids:
        Custo.objects.filter(id__in=ids).update(flight_class=None)
    print(f'\n    custos não aéreos que tinham classe aérea: {len(ids)}')


class Migration(migrations.Migration):
    dependencies = [
        ('itineraries', '0159_rateio_por_quarto'),
    ]
    operations = [
        migrations.RunPython(tirar_classe, migrations.RunPython.noop),
    ]
