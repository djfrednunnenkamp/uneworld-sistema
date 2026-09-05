"""O arredondamento do PREÇO sai de cena.

`rounding_mode`/`rounding_value` arredondavam o preço final do roteiro — regra
errada: o preço é o que é, e mexer nele muda o que a agência vê e o que o cliente
assina. O arredondamento comercial passou a existir só na montagem do
parcelamento do contrato, onde a diferença tem para onde ir (a entrada absorve),
e o passo dele vem do modelo de pagamento (ConfigPaymentPlan.installment_rounding).

As COLUNAS ficam. Apagá-las destruiria o que roteiros antigos gravaram e quebraria
a leitura do histórico de alterações, que ainda mostra esses campos. A migração só
troca os rótulos para dizer que estão descontinuados — nenhum dado é tocado.
"""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [('itineraries', '0119_free_mode_duas_opcoes')]

    operations = [
        migrations.AlterField(
            model_name='itinerarypricingconfig',
            name='rounding_mode',
            field=models.CharField(
                choices=[('none', 'Sem arredondamento'), ('int', 'Inteiro'), ('m5', 'Múltiplo de 5'),
                         ('m10', 'Múltiplo de 10'), ('m50', 'Múltiplo de 50'), ('m100', 'Múltiplo de 100'),
                         ('custom', 'Personalizado')],
                default='none', max_length=8,
                help_text='Não é mais usado: o preço do roteiro não é arredondado. '
                          'O arredondamento das parcelas fica no modelo de pagamento.',
                verbose_name='Arredondamento (descontinuado)'),
        ),
        migrations.AlterField(
            model_name='itinerarypricingconfig',
            name='rounding_value',
            field=models.DecimalField(blank=True, decimal_places=6, max_digits=18, null=True,
                                      verbose_name='Arredondar para múltiplo de (descontinuado)'),
        ),
    ]
