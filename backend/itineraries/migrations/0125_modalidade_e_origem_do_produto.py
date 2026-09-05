"""O interruptor "produto próprio da UneWorld" vira duas perguntas separadas:
a MODALIDADE (produto próprio, bloqueios, saídas regulares) e a ORIGEM
(UneWorld ou parceiros).

A ordem das operações importa: os campos novos nascem PRIMEIRO, a origem é
copiada do interruptor antigo (`True` → UneWorld, `False` → parceiros) e só
então ele é apagado. Invertida, a migração jogaria fora a única informação que
existia sobre quem opera cada roteiro.
"""
from django.db import migrations, models
from core.migracoes import operacao_descarregar_gatilhos


def copiar_origem(apps, schema_editor):
    Itinerary = apps.get_model('itineraries', 'Itinerary')
    Itinerary.objects.filter(is_own_product=False).update(product_origin='parceiros')
    Itinerary.objects.filter(is_own_product=True).update(product_origin='uneworld')


def voltar_origem(apps, schema_editor):
    Itinerary = apps.get_model('itineraries', 'Itinerary')
    Itinerary.objects.filter(product_origin='parceiros').update(is_own_product=False)
    Itinerary.objects.filter(product_origin='uneworld').update(is_own_product=True)


class Migration(migrations.Migration):

    dependencies = [
        ('itineraries', '0124_remove_destaque_do_roteiro'),
    ]

    operations = [
        migrations.AddField(
            model_name='itinerary',
            name='product_kind',
            field=models.CharField(choices=[('proprio', 'Produto próprio'), ('bloqueios', 'Bloqueios'), ('saidas_regulares', 'Saídas regulares')], default='proprio', max_length=20, verbose_name='Modalidade'),
        ),
        migrations.AddField(
            model_name='itinerary',
            name='product_origin',
            field=models.CharField(choices=[('uneworld', 'Produto UneWorld'), ('parceiros', 'Parceiros')], default='uneworld', max_length=12, verbose_name='Origem do produto'),
        ),
        migrations.RunPython(copiar_origem, voltar_origem),
        # PostgreSQL: ver a nota longa em config_api/0125_setor_do_navio.py. O
        # RunPython acima escreve LINHAS desta tabela e o ALTER abaixo vem na
        # mesma transacao — as checagens de FK ficam pendentes e o banco recusa
        # com "pending trigger events". Isto esvazia a fila. Inofensivo quando
        # nao ha nada pendente.
        operacao_descarregar_gatilhos(),
        migrations.RemoveField(
            model_name='itinerary',
            name='is_own_product',
        ),
    ]
