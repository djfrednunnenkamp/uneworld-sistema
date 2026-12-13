"""Os "Inclusos" (etiquetas do pop-up) viram itens da lista "Incluso no pacote".

Passou a haver um lugar só para essa informação. Onde o roteiro JÁ tem a lista
escrita, ela fica como está: é mais específica que as etiquetas ("Passagem aérea
internacional em classe econômica" diz mais que "Aéreo"), e sobrepor as duas só
duplicaria a mesma coisa em palavras diferentes.

A conversão acontece onde a lista está VAZIA — ali as etiquetas eram a única
informação, e sem isto o roteiro ficaria sem nada na tela.

Os campos `inclusions`/`inclusion_counts` NÃO são apagados: continuam no banco,
sem tela, caso seja preciso recuperar algo depois.
"""
from django.db import migrations


def _escapar(t):
    return str(t).replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')


def converter(apps, schema_editor):
    Itinerary = apps.get_model('itineraries', 'Itinerary')
    for it in Itinerary.objects.prefetch_related('inclusions'):
        if (it.info_included or '').strip():
            continue                      # já tem lista: ela manda
        chips = list(it.inclusions.all())
        if not chips:
            continue
        contas = it.inclusion_counts or {}
        linhas = []
        for c in chips:
            try:
                qtd = max(1, int(contas.get(str(c.id), 1)))
            except (TypeError, ValueError):
                qtd = 1
            attr = f' data-qtd="{qtd}"' if qtd > 1 else ''
            linhas.append(f'<li{attr}>{_escapar(c.name)}</li>')
        it.info_included = '<ul>' + ''.join(linhas) + '</ul>'
        it.save(update_fields=['info_included'])


def desfazer(apps, schema_editor):
    """Não há volta automática: a lista pode ter sido editada à mão depois. As
    etiquetas continuam no banco, então nada se perdeu."""


class Migration(migrations.Migration):
    dependencies = [('itineraries', '0117_itinerary_map_close_route')]
    operations = [migrations.RunPython(converter, desfazer)]
