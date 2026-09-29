"""AS CATEGORIAS QUE JÁ ESTAVAM ESCRITAS VIRAM A LISTA.

O campo "Categoria" do treinamento era texto livre. Ao trocá-lo por uma escolha
em lista (pedido do Fred, 29/09/2026), a lista precisa NASCER COM O QUE JÁ
EXISTE — senão o primeiro cadastro a ser editado perde a categoria que alguém
escreveu, e a tela de Configurações aparece vazia num sistema que já usava
categorias.

O agrupamento é por nome NORMALIZADO (sem espaços nas pontas, comparando sem
diferenciar maiúsculas): "Vendas", "vendas" e "Vendas " são a mesma coisa para
quem lê a tela, e criar três linhas seria começar a lista já suja. Fica a
grafia da primeira ocorrência, e os treinamentos são apontados para ela — assim
o campo do cadastro casa com uma opção da lista, em vez de cair no "(fora da
lista)".
"""
from django.db import migrations


def semear(apps, schema_editor):
    Training = apps.get_model('trainings', 'Training')
    Categoria = apps.get_model('config_api', 'ConfigTrainingCategory')

    # Nome normalizado -> grafia que fica. Entre "Vendas" e "vendas", fica a
    # MAIS USADA (é a que a casa escreve de verdade); empatou, fica a mais
    # antiga. Deixar a ordem do banco decidir daria um resultado diferente a
    # cada execução — e migração que muda de resultado não dá para conferir.
    contagem = {}
    for bruto in Training.objects.order_by('id').values_list('category', flat=True):
        nome = (bruto or '').strip()
        if not nome:
            continue
        por_grafia = contagem.setdefault(nome.casefold(), {})
        por_grafia[nome] = por_grafia.get(nome, 0) + 1

    escolhida = {}
    for chave, grafias in contagem.items():
        escolhida[chave] = max(grafias, key=lambda g: grafias[g])

    for nome in escolhida.values():
        Categoria.objects.get_or_create(name=nome[:80])

    # E os treinamentos passam a escrever a MESMA grafia da lista.
    #
    # A comparação é feita AQUI, em Python, e não no banco: o valor gravado
    # pode ter espaço sobrando ("vendas "), e `iexact` no banco não apara
    # espaço — a linha ficaria de fora e o cadastro abriria sem opção
    # escolhida. São poucos treinamentos; a clareza vale mais que a consulta.
    for treinamento in Training.objects.exclude(category=''):
        certo = escolhida.get((treinamento.category or '').strip().casefold())
        if certo and treinamento.category != certo[:80]:
            treinamento.category = certo[:80]
            treinamento.save(update_fields=['category'])


def desfazer(apps, schema_editor):
    """A lista some; o texto de cada treinamento fica onde está — ele é o dado."""
    apps.get_model('config_api', 'ConfigTrainingCategory').objects.all().delete()


class Migration(migrations.Migration):
    dependencies = [
        ('config_api', '0173_categorias_de_treinamento'),
        ('trainings', '0001_initial'),
    ]
    operations = [migrations.RunPython(semear, desfazer)]
