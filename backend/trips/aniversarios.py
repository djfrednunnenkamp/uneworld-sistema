"""QUEM FAZ ANIVERSÁRIO DURANTE A VIAGEM.

Pedido do Fred (01/10/2026): *"um pop-up que me dá uma lista de passageiros que
têm aniversário só nas viagens — eu escolho o mês de 2027 e vejo todas as
pessoas que vão estar de aniversário naquele mês e qual viagem elas vão estar
participando"*.

É uma pergunta de OPERAÇÃO, não de cadastro: não interessa quem faz anos em
abril, interessa quem faz anos **dentro de uma viagem nossa** — essa pessoa vai
estar longe de casa no dia, e é a casa que precisa combinar o bolo com o hotel.

A CONTA É A MESMA DO NAVEGADOR (`Uni_Front/src/utils/aniversario.js`), e é de
propósito que os dois arquivos digam a mesma coisa em duas línguas: a régua é
uma só, e quem mexer num lado tem o outro escrito ao lado para conferir.

QUEM NASCEU EM 29/02 só faz aniversário na viagem que passa por um 29/02.
Antecipar para 28/02 seria a casa inventando uma data que a pessoa não
escolheu — e o 29 existe de verdade a cada quatro anos.
"""
from datetime import date, timedelta


def aniversario_na_viagem(nascimento, inicio, fim):
    """`{'data', 'dia', 'total', 'idade'}` do aniversário que cai DENTRO da
    viagem, ou `None`.

    `dia` é 1-based (o dia 1 é o da partida) e `idade` é quantos anos a pessoa
    completa naquele dia.
    """
    if not nascimento or not inicio or not fim or fim < inicio:
        return None
    total = (fim - inicio).days + 1
    for passo in range(total):
        dia_corrido = inicio + timedelta(days=passo)
        if (dia_corrido.month, dia_corrido.day) == (nascimento.month, nascimento.day):
            return {'data': dia_corrido, 'dia': passo + 1, 'total': total,
                    'idade': dia_corrido.year - nascimento.year}
    return None


def periodo_do_mes(ano, mes):
    """O primeiro e o último dia do mês — o período que o pop-up abre."""
    primeiro = date(ano, mes, 1)
    ultimo = date(ano + (mes == 12), (mes % 12) + 1, 1) - timedelta(days=1)
    return primeiro, ultimo
