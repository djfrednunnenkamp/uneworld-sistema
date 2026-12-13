"""Os dois cadastros de categoria viram UM: Categorias do Roteiro.

Existiam lado a lado `ConfigItineraryCategory` ("Categorias de Roteiro") e
`ConfigListCategory` (que a tela chamava de "Categoria de Acomodações" e
alimentava a categoria da lista de passageiros). Classificavam a mesma coisa — a
viagem —, e a lista, que nasce do roteiro, já herdava a categoria dele. Dois
cadastros para a mesma ideia divergem no primeiro cadastro novo, e ninguém sabe
em qual dos dois escrever.

Aqui os nomes do cadastro das listas são levados para o do roteiro (sem duplicar
o que já existe com o mesmo nome) e a tabela antiga é apagada. A categoria já
gravada nas listas é TEXTO (`PassengerList.category`), então nada nelas se
perde: o cadastro só oferece as opções.
"""
from django.db import migrations


def juntar_os_dois_cadastros(apps, schema_editor):
    Doroteiro = apps.get_model('config_api', 'ConfigItineraryCategory')
    DasListas = apps.get_model('config_api', 'ConfigListCategory')

    ja_existem = {c.name.strip().lower() for c in Doroteiro.objects.all()}
    novos = []
    for c in DasListas.objects.all():
        nome = (c.name or '').strip()
        if nome and nome.lower() not in ja_existem:
            ja_existem.add(nome.lower())
            novos.append(Doroteiro(name=nome))
    Doroteiro.objects.bulk_create(novos)


def separar_de_novo(apps, schema_editor):
    """Voltando, o cadastro das listas renasce com uma cópia de tudo: não dá para
    saber quais nomes vieram de lá, e devolvê-lo vazio deixaria as listas sem
    opção nenhuma."""
    Doroteiro = apps.get_model('config_api', 'ConfigItineraryCategory')
    DasListas = apps.get_model('config_api', 'ConfigListCategory')
    existentes = {c.name.strip().lower() for c in DasListas.objects.all()}
    DasListas.objects.bulk_create([
        DasListas(name=c.name[:100]) for c in Doroteiro.objects.all()
        if c.name.strip().lower() not in existentes
    ])


class Migration(migrations.Migration):

    dependencies = [
        # O roteiro já precisa ter saído da tabela antiga (0147) para ela poder cair.
        ('itineraries', '0147_categoria_do_roteiro_vem_do_cadastro_certo'),
        ('config_api', '0139_configjobrole_por_regiao'),
    ]

    operations = [
        migrations.RunPython(juntar_os_dois_cadastros, separar_de_novo),
        migrations.DeleteModel(name='ConfigListCategory'),
        migrations.AlterModelOptions(
            name='configitinerarycategory',
            options={'ordering': ['name'], 'verbose_name': 'Categoria do Roteiro'},
        ),
    ]
