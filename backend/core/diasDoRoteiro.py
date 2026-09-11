"""Quantos dias tem uma viagem — a mesma conta do front (`utils/diasDoRoteiro.js`).

O dia de embarque e o de desembarque são os dois dias de viagem: quem sai em
22/03 e volta em 11/04 viaja 21 dias, não 20. A conta é `fim - início + 1`; as
NOITES é que são `fim - início`. Um passeio que começa e termina no mesmo dia é
1 dia e 0 noites — nunca zero dia.
"""


def noites_entre(inicio, fim):
    """Noites entre duas datas. None quando não dá para saber."""
    if not inicio or not fim:
        return None
    n = (fim - inicio).days
    return n if n >= 0 else None


def dias_entre(inicio, fim):
    """Dias de viagem — as noites mais o dia do embarque."""
    n = noites_entre(inicio, fim)
    return None if n is None else n + 1


def duracao_em_texto(inicio, fim):
    """"21 dias / 20 noites". Viagem de um dia só não fala de noite nenhuma."""
    dias = dias_entre(inicio, fim)
    if dias is None:
        return ''
    noites = noites_entre(inicio, fim)
    texto = f'{dias} {"dia" if dias == 1 else "dias"}'
    if noites > 0:
        texto += f' / {noites} {"noite" if noites == 1 else "noites"}'
    return texto
