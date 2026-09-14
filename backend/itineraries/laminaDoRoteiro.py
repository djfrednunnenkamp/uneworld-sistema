"""O QUE ESTÁ NO AR — lâminas e vídeos dos Anexos do roteiro.

Cada anexo (lâmina `kind='blocking'` ou vídeo `kind='video'`) é NORMAL ou está
numa PROMOÇÃO. Promoção é a JANELA `promo_from`..`promo_until` (as duas pontas
opcionais e inclusivas) mais duas escolhas:

    promo_hides_laminas → enquanto ela está no ar, as lâminas NORMAIS somem;
    promo_hides_videos  → idem para os vídeos normais.

Anexos com a mesma janela, o mesmo `promo_label` e as mesmas escolhas formam
UMA promoção no pop-up "Agenda" do card Anexos.

A regra de um dia, para cada tipo (lâmina ou vídeo):

    no ar = os desse tipo em promoção no prazo
          + os NORMAIS desse tipo — a menos que alguma promoção no prazo
            (de qualquer tipo) peça para escondê-los.

O caso do Fred: "promoção com duas lâminas; a lâmina normal some; quando a
promoção termina, ela volta" — promoção com as duas lâminas e esconder lâminas
ligado. Promoção que só SOMA (aparece junto das normais) é a mesma coisa com o
esconder desligado.

Sem nada no ar, sem promoção escondendo e sem nenhum normal (todos os anexos
têm janela e nenhuma vale hoje), fica o primeiro da lista — a agência nunca fica
sem cartaz por descuido. Se uma promoção esconde as normais de propósito, vale
o que ela manda, mesmo que não sobre nada.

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


ESCONDE = {'blocking': 'promo_hides_laminas', 'video': 'promo_hides_videos'}


def esconde_normais(anexos, kind, hoje=None):
    "Alguma promoção no prazo (de qualquer tipo) esconde os normais deste tipo?"
    hoje = hoje or timezone.localdate()
    campo = ESCONDE.get(kind)
    if not campo:
        return False

    def pede(a):
        valor = _campo(a, campo)
        # Foto publicada antiga (dict sem o campo): vale a regra de antes — a
        # promoção esconde os normais do PRÓPRIO tipo.
        return (_campo(a, 'kind') or kind) == kind if valor is None else bool(valor)
    return any(promocao_no_prazo(a, hoje) and pede(a) for a in (anexos or []))


def no_ar(anexos, kind='blocking', hoje=None):
    """Os anexos do tipo `kind` no ar no dia, na ordem da lista — [] se nenhum.

    `anexos` pode trazer os dois tipos (é o que permite uma promoção de vídeo
    esconder as lâminas normais); os de outro tipo só contam para isso."""
    hoje = hoje or timezone.localdate()
    todos = [a for a in (anexos or [])]
    lista = sorted((a for a in todos if (_campo(a, 'kind') or kind) == kind), key=lambda a: (_ordem(a), _id(a)))
    if not lista:
        return []
    em_promocao = [a for a in lista if promocao_no_prazo(a, hoje)]
    normais = [a for a in lista if not tem_promocao(a)]
    escondidas = esconde_normais(todos, kind, hoje)
    no_ar_hoje = em_promocao + ([] if escondidas else normais)
    if not no_ar_hoje and not escondidas and not normais:
        return lista[:1]
    return sorted(no_ar_hoje, key=lambda a: (_ordem(a), _id(a)))


def lamina_que_vale(laminas, hoje=None):
    """A PRIMEIRA lâmina no ar — ou None se o roteiro não tem nenhuma.
    (Resumo de uma linha; o que a agência vê é a lista inteira de `no_ar`.)"""
    lista = no_ar(laminas, 'blocking', hoje)
    return lista[0] if lista else None


def ids_no_ar(itinerary, kind='blocking', hoje=None):
    "Atalho para um roteiro do banco."
    anexos = list(itinerary.images.filter(kind__in=('blocking', 'video'), day__isnull=True))
    return [a.id for a in no_ar(anexos, kind, hoje)]
