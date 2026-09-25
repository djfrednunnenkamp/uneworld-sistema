"""Um CPF, um cadastro — de verdade, no banco.

A porta do cadastro já recusava repetido, mas isso não limpa o que entrou antes
dela nem obriga quem escreve por fora (a importação de planilha escreve direto
no model). Esta migração canoniza os CPFs, resolve as repetições que dá para
resolver sozinha e então cria o ÍNDICE ÚNICO — a trava que vale para qualquer
caminho, aqui e no servidor.

A regra de quem fica está em `passengers/cpf_unico.py`, com teste. Havendo
repetição que só uma pessoa pode resolver (duas fichas COM histórico), a
migração PARA e diz quais são: é melhor um deploy que para com instrução do que
um banco com duas fichas da mesma pessoa.
"""
from django.db import migrations, models
from django.db.models import Q

from passengers.cpf_unico import canonizar, limpar


def arrumar(apps, schema_editor):
    Passenger = apps.get_model('passengers', 'Passenger')
    quantos = canonizar(Passenger)
    if quantos:
        print(f'\n  · {quantos} CPF(s) reescritos na forma única (000.000.000-00)')
    limpar(Passenger)


def desfazer(apps, schema_editor):
    """Não há o que desfazer: o que foi apagado eram repetições."""


class Migration(migrations.Migration):

    dependencies = [('passengers', '0036_recorte_nao_destrutivo')]

    operations = [
        migrations.RunPython(arrumar, desfazer),
        migrations.AddConstraint(
            model_name='passenger',
            constraint=models.UniqueConstraint(
                fields=['cpf'],
                # Só o que é cadastro DE VERDADE: o excluído está na lixeira (e
                # pode ter o CPF de quem ficou), o rascunho é meio cadastro e o
                # vazio é o estrangeiro, que não tem CPF nenhum.
                condition=~Q(cpf='') & Q(is_deleted=False) & ~Q(status='rascunho'),
                name='uniq_cpf_de_passageiro_ativo',
            ),
        ),
    ]
