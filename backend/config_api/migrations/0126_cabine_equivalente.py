"""Cada navio batiza a cabine do seu jeito — a equivalência diz quais são a mesma.

"Balcão Juliet Inferior" num navio e "Varanda Inferior" noutro são o mesmo
produto na hora de vender; sem dizer isso, um roteiro com os dois navios vira
duas linhas de preço para a mesma coisa. O setor passa a apontar para a cabine
do catálogo (Configurações › Cabines de navio), que é o nome que vale.

O que já existe é ligado pelo NOME: setor e cabine do catálogo com o mesmo nome
(ignorando caixa e espaços) já nascem correspondidos, que é o caso comum de quem
partiu da lista padrão. O resto fica em branco, para a tela de correlação.
"""
from django.db import migrations, models
import django.db.models.deletion


def ligar_pelo_nome(apps, schema_editor):
    ConfigShipCabin = apps.get_model('config_api', 'ConfigShipCabin')
    ConfigBoatSector = apps.get_model('config_api', 'ConfigBoatSector')
    catalogo = {c.name.strip().lower(): c.id
                for c in ConfigShipCabin.objects.filter(itinerary__isnull=True)}
    if not catalogo:
        return
    usados = set()          # (navio, cabine do catálogo) — a correspondência é 1 para 1
    for s in ConfigBoatSector.objects.all().order_by('boat_id', 'name'):
        alvo = catalogo.get(s.name.strip().lower())
        if alvo and (s.boat_id, alvo) not in usados:
            usados.add((s.boat_id, alvo))
            s.equivalent_id = alvo
            s.save(update_fields=['equivalent'])


def nada(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ('config_api', '0125_setor_do_navio'),
    ]

    operations = [
        migrations.AddField(
            model_name='configboatsector',
            name='equivalent',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL,
                                    related_name='+', to='config_api.configshipcabin',
                                    verbose_name='Cabine equivalente'),
        ),
        migrations.RunPython(ligar_pelo_nome, nada),
        migrations.AddConstraint(
            model_name='configboatsector',
            constraint=models.UniqueConstraint(condition=models.Q(('equivalent__isnull', False)),
                                               fields=('boat', 'equivalent'),
                                               name='uniq_equivalencia_no_navio'),
        ),
    ]
