"""Congela a tabela de taxas dos contratos que já tinham gateway escolhido.

Sem isto eles continuariam lendo a tabela viva para sempre — a próxima
renegociação de adquirência reescreveria o líquido de vendas antigas.

O que se congela aqui é a tabela de HOJE: o sistema nunca guardou histórico de
taxas, então não há como recuperar a que valia no dia de cada contrato. É o
melhor disponível, e a partir daqui cada venda nova nasce com a sua própria.
`frozen_at` fica nulo nestes para deixar claro que a foto é retroativa.
"""
from django.db import migrations


def congelar(apps, schema_editor):
    Contract = apps.get_model('contracts', 'Contract')
    GatewayFee = apps.get_model('config_api', 'GatewayFee')

    tabelas = {}
    for fee in GatewayFee.objects.select_related('brand', 'gateway'):
        tabelas.setdefault(fee.gateway_id, {}) \
               .setdefault(str(fee.installments), {})[fee.brand.name] = str(fee.percent)

    for c in Contract.objects.filter(payment_gateway__isnull=False,
                                     card_fee_snapshot__isnull=True).select_related('payment_gateway'):
        c.card_fee_snapshot = {
            'gateway_id': c.payment_gateway_id,
            'gateway_name': c.payment_gateway.name,
            'frozen_at': None,          # retroativo: não é a taxa do dia da venda
            'fees': tabelas.get(c.payment_gateway_id, {}),
        }
        c.save(update_fields=['card_fee_snapshot'])


def descongelar(apps, schema_editor):
    """Volta atrás: limpa só as fotos retroativas (frozen_at nulo)."""
    Contract = apps.get_model('contracts', 'Contract')
    for c in Contract.objects.filter(card_fee_snapshot__isnull=False):
        if (c.card_fee_snapshot or {}).get('frozen_at') is None:
            c.card_fee_snapshot = None
            c.save(update_fields=['card_fee_snapshot'])


class Migration(migrations.Migration):
    dependencies = [
        ('contracts', '0041_contract_card_fee_snapshot'),
        ('config_api', '0001_initial'),
    ]
    operations = [migrations.RunPython(congelar, descongelar)]
