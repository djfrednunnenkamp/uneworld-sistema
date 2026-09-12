"""O NOME EM PORTUGUÊS TAMBÉM NA FOTO DO ROTEIRO PUBLICADO.

Publicar um roteiro tira uma foto dele (`published_data`), e é a foto que a
vitrine pública lê — de propósito: mexer no roteiro depois de publicado não
pode mudar o que o cliente já viu.

Só que o nome do lugar não é conteúdo do roteiro. É a mesma cidade, escrita
como se escreve aqui. Sem esta migração, o roteiro publicado antes da troca
(ver `config_api/0153_nomes_em_portugues`) continuaria dizendo "Brussels" para
sempre — ou até alguém republicá-lo, o que mudaria de uma vez tudo o que ele
tem de pendente.

O que se faz é cirúrgico: cada nome de lugar da foto é relido do catálogo PELO
ID que a própria foto guarda ao lado dele. Nada mais é tocado — não se
republica, não se recalcula preço, não se mexe em "tem alteração não
publicada".
"""
from django.db import migrations


def nomes_de_agora(apps, schema_editor):
    from config_api.nomesEmPortugues import atualizar_fotos_publicadas
    atualizar_fotos_publicadas(
        apps.get_model('itineraries', 'Itinerary'),
        {'pais': apps.get_model('config_api', 'ConfigCountry'),
         'estado': apps.get_model('config_api', 'ConfigState'),
         'cidade': apps.get_model('config_api', 'ConfigCity')})


class Migration(migrations.Migration):
    dependencies = [
        ('itineraries', '0152_clausulas_padrao_removidas'),
        ('config_api', '0153_nomes_em_portugues'),
    ]

    operations = [
        # Para trás não há o que fazer: quem desfaz a renomeação
        # (`migrate config_api 0152`) devolve os nomes antigos ao catálogo, e a
        # foto se relê do catálogo. Rodar isto de novo depois basta.
        migrations.RunPython(nomes_de_agora, migrations.RunPython.noop),
    ]
