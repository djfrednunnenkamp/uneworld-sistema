"""Saem quatro campos da aba Informações do Roteiro: Dicas de Viagem, Regras
Promoção, Informações sobre Valores e Documentos Obrigatórios — com os modelos
de texto deles.

Os MODELOS são linhas de uma tabela compartilhada (ItineraryFieldTemplate, uma
por campo): apagar a coluna do roteiro não os levaria junto, e eles ficariam
apontando para um campo que não existe mais. Por isso a limpeza é explícita, e
acontece ANTES de remover as colunas — enquanto as chaves estrangeiras ainda
existem para o banco desfazer o vínculo.

O conteúdo saiu antes para backup-antes-de-remover/ (8 textos de roteiro e 1
modelo).
"""

from django.db import migrations, models
from core.migracoes import operacao_descarregar_gatilhos


CAMPOS = ['tips', 'promo_rules', 'values', 'required_docs']


def apagar_modelos(apps, schema_editor):
    """Os modelos de texto dos quatro campos — sem dono a partir daqui."""
    Modelo = apps.get_model('itineraries', 'ItineraryFieldTemplate')
    Modelo.objects.filter(field__in=CAMPOS).delete()


class Migration(migrations.Migration):

    dependencies = [
        ('itineraries', '0126_rotulo_a_experiencia'),
    ]

    operations = [
        migrations.RunPython(apagar_modelos, migrations.RunPython.noop),
        # PostgreSQL: ver a nota longa em config_api/0125_setor_do_navio.py. O
        # RunPython acima escreve LINHAS desta tabela e o ALTER abaixo vem na
        # mesma transacao — as checagens de FK ficam pendentes e o banco recusa
        # com "pending trigger events". Isto esvazia a fila. Inofensivo quando
        # nao ha nada pendente.
        operacao_descarregar_gatilhos(),
        migrations.RemoveField(
            model_name='itinerary',
            name='info_promo_rules',
        ),
        migrations.RemoveField(
            model_name='itinerary',
            name='info_promo_rules_template',
        ),
        migrations.RemoveField(
            model_name='itinerary',
            name='info_promo_rules_template_linked',
        ),
        migrations.RemoveField(
            model_name='itinerary',
            name='info_required_docs',
        ),
        migrations.RemoveField(
            model_name='itinerary',
            name='info_required_docs_template',
        ),
        migrations.RemoveField(
            model_name='itinerary',
            name='info_required_docs_template_linked',
        ),
        migrations.RemoveField(
            model_name='itinerary',
            name='info_tips',
        ),
        migrations.RemoveField(
            model_name='itinerary',
            name='info_tips_template',
        ),
        migrations.RemoveField(
            model_name='itinerary',
            name='info_tips_template_linked',
        ),
        migrations.RemoveField(
            model_name='itinerary',
            name='info_values',
        ),
        migrations.RemoveField(
            model_name='itinerary',
            name='info_values_template',
        ),
        migrations.RemoveField(
            model_name='itinerary',
            name='info_values_template_linked',
        ),
        migrations.AlterField(
            model_name='itineraryfieldtemplate',
            name='field',
            field=models.CharField(choices=[('general', 'A experiência'), ('included', 'Incluso no Pacote'), ('not_included', 'Não Incluso no Pacote'), ('optionals', 'Opcionais'), ('documents', 'Documentos Necessários'), ('insurance', 'Seguros'), ('extras', 'Extras'), ('lamina', 'Texto informativo da lâmina'), ('flights', 'Observações dos Voos'), ('hotels', 'Observações dos Hotéis'), ('accommodation', 'Observações dos Valores'), ('terrestre', 'Observações do Terrestre'), ('boat', 'Observações do Barco'), ('weather', 'Clima Previsto'), ('what_to_bring', 'O Que Levar')], db_index=True, max_length=20, verbose_name='Campo'),
        ),
    ]
