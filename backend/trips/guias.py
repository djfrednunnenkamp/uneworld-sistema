"""QUEM É GUIA DESTA LISTA — a regra, num lugar só.

Ser guia é de duas formas, e as duas contam (a mesma régua da página Guias):

  1. a pessoa é guia no CADASTRO (`Passenger.is_guide`) — guia de profissão;
  2. ou recebeu a função "Guia" NESTA viagem, na Equipe Técnica da inscrição.

A segunda existe justamente para quem guia uma viagem sem ser guia de
profissão. Ela já foi esquecida uma vez: a viagem tinha guia na tela e o
voucher saía sem a linha do guia acompanhante.

Isto virou um arquivo próprio quando a mesma pergunta passou a ser feita em
dois lugares que decidem coisas diferentes: a CAPA do voucher (quem aparece
como acompanhante) e a PORTA do material do guia (quem consegue abrir o link).
Duas cópias da regra é uma que fica para trás — e aqui a que ficasse para trás
trancaria o guia do lado de fora, ou abriria a porta para quem não devia.
"""


def guias_da_lista(passenger_list):
    """Os passageiros que são guias desta lista, sem repetir, na ordem da lista.

    Inscrição cancelada não conta: quem saiu da viagem não guia a viagem — e,
    do lado da porta, não abre o material dela.
    """
    from core.search import strip_accents
    from trips.models import CrewRole

    guia_ids = {r.id for r in CrewRole.objects.all()
                if strip_accents(r.name or '').lower() == 'guia'}
    inscricoes = (passenger_list.list_enrollments
                  .exclude(enrollment_status='cancelado')
                  .filter(passenger__isnull=False)
                  .select_related('passenger')
                  .prefetch_related('crew_roles'))
    vistos, saida = set(), []
    for e in inscricoes:
        p = e.passenger
        if p.id in vistos:
            continue
        if not (p.is_guide or any(r.id in guia_ids for r in e.crew_roles.all())):
            continue
        vistos.add(p.id)
        saida.append(p)
    return saida
