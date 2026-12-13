"""O GUIA É O NÚMERO 1 DA LISTA.

Pedido do Fred (01/10/2026), olhando a lista 27: *"o guia aparece em primeiro na
lista, mas ele não é o número um, ele é o 40. Sempre que o guia for botado na
lista, ele vira o número um e reorganiza toda a lista nos números certos — e
isso vale lá pros PDFs também"*.

O número que a tela e os PDFs mostram não é um campo: é a POSIÇÃO da inscrição
na lista (`ListEnrollment.Meta.ordering = ['order_in_list', 'enrolled_at']`).
A tela já põe a acomodação da equipe técnica no topo, mas a NUMERAÇÃO continuava
na ordem de chegada — por isso o guia aparecia em primeiro com o número 24.

Por isso a regra mora aqui, no próprio `order_in_list`, e não em cada lugar que
desenha um número. A tela, o PDF da lista, o voucher, as etiquetas, o "Copiar
dados" e qualquer exportação futura leem a mesma ordem, e nenhum deles precisa
saber desta regra. Consertar a numeração em seis lugares seria garantir que o
sétimo nasça errado.

A ORDEM:
  1. o GUIA (a função "Guia" da Equipe Técnica desta viagem);
  2. o resto da EQUIPE TÉCNICA (motorista, auxiliar…) — é a mesma regra que a
     tela já usa para pôr a acomodação da equipe no topo;
  3. todo mundo, na ordem em que entrou na lista.

Quem não é equipe segue na ORDEM DE CHEGADA (`enrolled_at`), que é a ordem que a
lista sempre teve — `order_in_list` nunca foi editável por ninguém, só gravado no
momento em que a pessoa entrou. E a ordem é reescrita DENSA (0, 1, 2…), sem
buracos e sem o `0` de fábrica que várias inscrições carregavam (elas se
desempatavam por `enrolled_at`, o que funcionava por acidente até alguém precisar
de uma ordem de verdade).

É de propósito que a ordem seja CALCULADA da chegada, e não empurrada a partir da
ordem anterior: assim a regra é reversível (desmarcar o guia devolve a pessoa ao
lugar dela, em vez de deixá-la em primeiro para sempre, porque o lugar antigo não
estaria guardado em parte nenhuma) e idempotente (rodar duas vezes não mexe em
nada, então chamá-la à toa não gera linha de auditoria).
"""
from django.db import transaction


def ids_do_papel_de_guia():
    """Os ids das funções chamadas "Guia" — sem acento e sem caixa, porque o
    catálogo é editável e já houve "GUIA" e "Guia" convivendo."""
    from core.search import strip_accents
    from .models import CrewRole
    return {r.id for r in CrewRole.objects.all()
            if strip_accents(r.name or '').strip().lower() == 'guia'}


def _posto(inscricao, guia_ids):
    """0 = guia, 1 = resto da equipe técnica, 2 = os demais."""
    papeis = {r.id for r in inscricao.crew_roles.all()}
    if not papeis:
        return 2
    return 0 if (papeis & guia_ids) else 1


@transaction.atomic
def ordenar_com_guia_primeiro(passenger_list):
    """Regrava `order_in_list` da lista inteira com o guia em primeiro.

    Devolve quantas linhas mudaram de lugar (0 quando já estava certo — e é o
    caso comum, então chamar isto à toa é barato).
    """
    from .models import ListEnrollment

    inscricoes = list(passenger_list.list_enrollments.prefetch_related('crew_roles').all())
    if not inscricoes:
        return 0

    guia_ids = ids_do_papel_de_guia()
    # A chegada é a base; o `id` desempata quem entrou no mesmo instante (uma
    # criação em lote grava várias linhas dentro do mesmo microssegundo).
    ordenadas = sorted(
        inscricoes,
        key=lambda i: (_posto(i, guia_ids), i.enrolled_at, i.id),
    )

    mudaram = []
    for nova_posicao, inscricao in enumerate(ordenadas):
        if inscricao.order_in_list != nova_posicao:
            inscricao.order_in_list = nova_posicao
            mudaram.append(inscricao)
    if mudaram:
        ListEnrollment.objects.bulk_update(mudaram, ['order_in_list'])
    return len(mudaram)


def proxima_ordem(passenger_list):
    """O fim da fila. Quem entra agora entra DEPOIS de quem já está.

    Existe porque a criação de inscrição pela tela não gravava `order_in_list`:
    a linha nova nascia com o `0` de fábrica e se desempatava por `enrolled_at`.
    Funcionava enquanto todo mundo era 0; numa lista já numerada, o 0 jogaria o
    recém-chegado para o TOPO — na frente do guia.
    """
    ultima = passenger_list.list_enrollments.order_by('-order_in_list').first()
    return (ultima.order_in_list + 1) if ultima else 0


# ── A ORDEM QUE SE VÊ NA TELA ────────────────────────────────────────────────
#
# `order_in_list` (acima) é a ordem das INSCRIÇÕES. A tela da lista não desenha
# nessa ordem: ela AGRUPA POR ACOMODAÇÃO, e os grupos têm uma ordem própria.
# Quem monta isso no front é `utils/ordemVisivelDaLista.js` — e a regra está
# escrita duas vezes, aqui e lá, porque são dois donos diferentes: lá, a tela e
# os PDFs da lista; aqui, os VOUCHERS, que o servidor monta prontos
# (`vouchers/build.py`).
#
# Pedido do Fred (02/10/2026): *"os vouchers seguem a mesma organização, a mesma
# ordem de quartos da lista de passageiros, e dentro dos quartos a mesma ordem
# dos passageiros — pra ficar corrido um com o outro"*. Antes, o voucher saía
# com TODOS os quartos de casal primeiro e todo o resto depois, e a tela ainda
# ordenava os quartos pelo alfabeto: conferir voucher contra lista era pular de
# um lado para o outro do papel.
#
# A ORDEM DOS GRUPOS (a mesma de lá, e pelos mesmos motivos):
#   1. quem ainda NÃO TEM QUARTO — é o trabalho que falta, e trabalho que falta
#      fica onde se bate o olho;
#   2. os grupos que têm EQUIPE TÉCNICA (é onde está o guia);
#   3. os demais, na ordem em que as inscrições vêm (`order_in_list`).
# Dentro do grupo, a ordem das inscrições — que é a que a lista mostra.
#
# `trips/tests_ordem_do_voucher.py` trava as duas pontas.


def grupos_visiveis(inscricoes):
    """Os grupos da lista, na ordem em que a TELA os desenha.

    Cada grupo é `{'chave': <acomodação>, 'inscricoes': [...]}`; a chave vazia é
    o grupo de quem ainda não tem quarto. As inscrições devem chegar já
    ordenadas por `order_in_list` — esta função não reordena DENTRO do grupo.
    """
    grupos = []
    por_chave = {}
    for inscricao in inscricoes:
        chave = (inscricao.accommodation or '').strip()
        grupo = por_chave.get(chave)
        if grupo is None:
            grupo = {'chave': chave, 'inscricoes': []}
            por_chave[chave] = grupo
            grupos.append(grupo)
        grupo['inscricoes'].append(inscricao)

    def posto(grupo):
        if not grupo['chave']:
            return 0
        # `crew_roles.all()` para aproveitar o prefetch de quem chamou: um
        # `.exists()` por grupo seria uma consulta por quarto.
        return 1 if any(i.crew_roles.all() for i in grupo['inscricoes']) else 2

    # `sorted` é estável: grupos do mesmo posto não trocam entre si, então a
    # ordem em que apareceram — a do servidor, com o guia em primeiro — fica.
    return sorted(grupos, key=posto)


def ordem_visivel(inscricoes):
    """As inscrições na ordem em que a lista as mostra, de cima para baixo."""
    return [i for grupo in grupos_visiveis(inscricoes) for i in grupo['inscricoes']]
