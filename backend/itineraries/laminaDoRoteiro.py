"""O QUE ESTÁ NO AR HOJE — lâminas e vídeos dos Anexos do roteiro.

Cada anexo (lâmina `kind='blocking'` ou vídeo `kind='video'`) pode ter uma
JANELA — `promo_from`..`promo_until`, as duas pontas opcionais e inclusivas:

    de 02/10 até 04/10     → o intervalo exato (a agenda de campanhas montada
                             com semanas de antecedência);
    só "até 22/09"         → começa a valer agora e termina naquele dia;
    só "a partir de 02/10" → começa naquele dia e vale até alguém tirar.

Na AGENDA (pop-up do card Anexos) os anexos com a mesma janela formam um
PERÍODO, e os sem janela formam o grupo SEMPRE. A regra de um dia, que vale
para lâminas e para vídeos SEPARADAMENTE:

    1. há período cobrindo o dia → no ar, TODOS os daquele(s) período(s);
    2. senão                     → no ar, todos os do grupo Sempre;
    3. sem ninguém em Sempre     → a primeira da lista (menor `order`), para a
                                   agência nunca ficar sem cartaz.

Até 14/09/2026 era UMA lâmina só (a promoção mais acima, senão a primeira da
lista). O Fred decidiu que o período mostra todas as suas lâminas — "essas duas
lâminas, esses dois vídeos, de X a X" — e, fora dos períodos, todas as de Sempre.

A regra mora aqui, num lugar só, porque a galeria da operadora e a tela do
roteiro precisam responder a mesma coisa. O espelho no front é
`Uni_Front/src/utils/laminaQueVale.js`; a galeria faz a mesma conta em SQL
(`GalleryImageViewSet._operadora_restrict`).
"""
from django.utils import timezone


def _dia(valor):
    "Aceita date, datetime ou 'AAAA-MM-DD'."
    if valor is None or valor == '':
        return None
    if isinstance(valor, str):
        from datetime import date
        try:
            return date.fromisoformat(valor[:10])
        except ValueError:
            return None
    if hasattr(valor, 'hour'):          # datetime
        return valor.date()
    return valor


def _campo(lamina, nome):
    return lamina.get(nome) if isinstance(lamina, dict) else getattr(lamina, nome, None)


def janela_da_promocao(lamina):
    "(início, fim) da promoção — cada ponta pode ser None (sem limite daquele lado)."
    return _dia(_campo(lamina, 'promo_from')), _dia(_campo(lamina, 'promo_until'))


def tem_promocao(lamina):
    "A lâmina foi marcada como promocional (tem pelo menos uma ponta)?"
    inicio, fim = janela_da_promocao(lamina)
    return inicio is not None or fim is not None


def promocao_no_prazo(lamina, hoje=None):
    "Hoje está DENTRO da janela? (os dois dias das pontas contam)"
    inicio, fim = janela_da_promocao(lamina)
    if inicio is None and fim is None:
        return False
    hoje = hoje or timezone.localdate()
    if inicio is not None and hoje < inicio:
        return False
    if fim is not None and hoje > fim:
        return False
    return True


def _ordem(lamina):
    return _campo(lamina, 'order') or 0


def _id(lamina):
    return _campo(lamina, 'id') or 0


def no_ar(itens, hoje=None):
    """Os anexos (de UM kind) no ar no dia, na ordem da lista — [] se não há nenhum.

    Período cobrindo o dia ganha: todos os dele. Sem período, todos os de Sempre
    (sem janela). Sem ninguém em Sempre, o primeiro da lista."""
    lista = sorted((l for l in (itens or [])), key=lambda l: (_ordem(l), _id(l)))
    if not lista:
        return []
    hoje = hoje or timezone.localdate()
    no_periodo = [l for l in lista if promocao_no_prazo(l, hoje)]
    if no_periodo:
        return no_periodo
    sempre = [l for l in lista if not tem_promocao(l)]
    return sempre or lista[:1]


def lamina_que_vale(laminas, hoje=None):
    """A PRIMEIRA lâmina no ar hoje — ou None se o roteiro não tem nenhuma.
    (Resumo de uma linha; o que a agência vê é a lista inteira de `no_ar`.)"""
    lista = no_ar(laminas, hoje)
    return lista[0] if lista else None


def ids_no_ar(itinerary, kind='blocking', hoje=None):
    "Atalho para um roteiro do banco."
    return [l.id for l in no_ar(list(itinerary.images.filter(kind=kind, day__isnull=True)), hoje)]
