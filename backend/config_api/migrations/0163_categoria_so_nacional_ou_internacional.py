"""A categoria do roteiro passa a ter DUAS opções: Internacional e Nacional.

Era um cadastro livre, e virou o que todo cadastro livre vira: "Lucho",
"luchofffff", "Categorias de Roteiro" — nomes de teste e enganos convivendo com
os dois valores que a operação de fato usa. A categoria não é um campo de texto
da operadora: ela responde uma pergunta de duas respostas (a viagem sai do país
ou não), e é assim que ela entra em filtro, contrato e site.

Então o cadastro sai de Configurações e as opções passam a ser fixas. O que
estava fora das duas vira **Internacional** — é o valor de quem já tinha
escolhido alguma coisa diferente do padrão, e deixar o roteiro sem categoria
seria perder informação em vez de arrumá-la.

Três coisas mudam de lugar, nesta ordem:
  1. as duas categorias passam a existir (sem duplicar o que já existe);
  2. todo roteiro apontado para outra categoria passa a apontar para
     Internacional, e o TEXTO da categoria gravado nas listas de passageiros
     (`PassengerList.category` é texto, copiado do roteiro) acompanha — senão a
     lista mostraria para sempre uma categoria que não existe mais;
  3. as outras categorias são apagadas.

Reversível no que dá: desfazer recria a tabela vazia dos nomes antigos não faz
sentido (eles eram lixo), então a volta é um `noop` — o dado que importa, a
categoria dos roteiros, continua válido nos dois sentidos.
"""
from django.db import migrations

INTERNACIONAL = 'Internacional'
NACIONAL = 'Nacional'


def so_duas_categorias(apps, schema_editor):
    Categoria = apps.get_model('config_api', 'ConfigItineraryCategory')
    Itinerary = apps.get_model('itineraries', 'Itinerary')
    PassengerList = apps.get_model('trips', 'PassengerList')

    # 1. As duas que ficam. `get_or_create` pelo nome exato; se existir com outra
    #    caixa ("internacional"), ela é reaproveitada em vez de duplicar.
    def garantir(nome):
        achada = next((c for c in Categoria.objects.all() if c.name.strip().lower() == nome.lower()), None)
        if achada:
            if achada.name != nome:
                achada.name = nome
                achada.save(update_fields=['name'])
            return achada
        return Categoria.objects.create(name=nome)

    internacional = garantir(INTERNACIONAL)
    nacional = garantir(NACIONAL)
    ficam = {internacional.pk, nacional.pk}

    # 2. Quem apontava para as outras passa a ser Internacional.
    saindo = list(Categoria.objects.exclude(pk__in=ficam))
    nomes_que_somem = {(c.name or '').strip() for c in saindo}
    if saindo:
        Itinerary.objects.filter(category__in=[c.pk for c in saindo]).update(category=internacional.pk)
        # O texto copiado para as listas segue a mesma sorte: ele foi copiado do
        # roteiro, e uma lista com a categoria "Lucho" depois disto seria uma
        # categoria órfã, que ninguém consegue nem reescolher.
        for nome in nomes_que_somem:
            if nome:
                PassengerList.objects.filter(category=nome).update(category=INTERNACIONAL)

    # 3. E somem.
    Categoria.objects.exclude(pk__in=ficam).delete()


class Migration(migrations.Migration):

    dependencies = [
        ('config_api', '0162_categoria_rodoviario'),
        ('itineraries', '0001_initial'),
        ('trips', '0001_initial'),
    ]

    operations = [
        migrations.RunPython(so_duas_categorias, migrations.RunPython.noop),
    ]
