"""Gratuidade: duas opções que querem dizer alguma coisa.

'individual' ("Tratado individualmente") nunca teve regra própria — nem no
servidor nem na tela. Some, e quem estava nele passa a 'absorbed', que é o que
ele significava na prática: os pagantes financiam quem vai de graça.

Sem risco de perder informação: 'individual' e 'absorbed' produziam exatamente o
mesmo resultado (nenhum — a gratuidade não entrava em conta nenhuma até aqui).
"""
from django.db import migrations, models
from core.migracoes import operacao_descarregar_gatilhos


def individual_vira_absorvido(apps, schema_editor):
    Config = apps.get_model('itineraries', 'ItineraryPricingConfig')
    Config.objects.filter(free_mode='individual').update(free_mode='absorbed')


def voltar(apps, schema_editor):
    # Volta é no-op de propósito: 'absorbed' é o destino correto e não há como
    # saber quem era 'individual' antes (nem faria diferença no cálculo).
    pass


class Migration(migrations.Migration):

    dependencies = [('itineraries', '0118_inclusos_viram_lista')]

    operations = [
        migrations.RunPython(individual_vira_absorvido, voltar),
        # PostgreSQL: ver a nota longa em config_api/0125_setor_do_navio.py. O
        # RunPython acima escreve LINHAS desta tabela e o ALTER abaixo vem na
        # mesma transacao — as checagens de FK ficam pendentes e o banco recusa
        # com "pending trigger events". Isto esvazia a fila. Inofensivo quando
        # nao ha nada pendente.
        operacao_descarregar_gatilhos(),
        migrations.AlterField(
            model_name='itinerarypricingconfig',
            name='free_mode',
            field=models.CharField(choices=[('absorbed', 'Pagantes financiam os gratuitos'),
                                            ('excluded', 'Cortesia do fornecedor (não gera custo)')],
                                   default='absorbed', max_length=12,
                                   verbose_name='Tratamento dos gratuitos'),
        ),
    ]
