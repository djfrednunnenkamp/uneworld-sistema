"""Montagem do parcelamento do contrato — REGRA ÚNICA.

Tudo em CENTAVOS INTEIROS. Dinheiro em float é o caminho conhecido para a soma
das parcelas não fechar com o total (0,1 + 0,2 ≠ 0,3), e aqui a soma TEM de
fechar: é o valor que o cliente assina.

Duas situações, e elas se comportam de formas diferentes de propósito:

1. **Com entrada** — **todas as parcelas ficam iguais**, arredondadas para o
   passo escolhido (do centavo ao R$ 1.000), e **toda a diferença vai para a
   entrada**:

       parcela  = arredonda((total − entrada) ÷ n)
       entrada  = total − parcela × n

   Se as parcelas sobem, a entrada desce; se descem, a entrada sobe. O total
   contratado NUNCA muda — o arredondamento é de apresentação das parcelas, não
   um desconto nem um acréscimo. Vale também a conta que o cliente faz para
   conferir: parcela × n + entrada = total, no centavo, inclusive com o passo de
   R$ 0,01 (1.285,99 com entrada e 10 parcelas dá dez parcelas de 109,31, não
   nove de 109,31 e uma de 109,30).

2. **Sem entrada** — não há onde compensar, então **não existe arredondamento
   comercial**: divide-se o total pelas parcelas e o resto em centavos vai, um a
   um, para as primeiras parcelas. Inventar uma entrada ou mostrar uma parcela
   "redonda" que não soma o total seria mentir sobre o contrato.

O front-end tem a MESMA regra (`Uni_Front/src/utils/parcelamento.js`) para
mostrar a prévia enquanto se digita; o servidor é quem manda — ele recalcula e
recusa gravar um contrato cuja soma não feche (ver ContractSerializer).
"""
from decimal import Decimal, ROUND_HALF_UP

CEM = Decimal('100')


def para_centavos(valor):
    """Decimal/str/float em reais → centavos inteiros (meio para cima)."""
    if valor in (None, ''):
        return 0
    d = valor if isinstance(valor, Decimal) else Decimal(str(valor))
    if not d.is_finite():
        return 0
    return int((d * CEM).quantize(Decimal('1'), rounding=ROUND_HALF_UP))


def para_reais(centavos):
    """Centavos inteiros → Decimal com 2 casas (o que vai para o banco)."""
    return (Decimal(int(centavos)) / CEM).quantize(Decimal('0.01'))


def _arredonda_para_passo(centavos, passo):
    """Múltiplo de `passo` mais próximo (empate para cima)."""
    if passo <= 1:
        # Passo de um centavo: ainda é arredondamento — truncar aqui roubava um
        # centavo de cada parcela e jogava tudo na entrada.
        return int(Decimal(centavos).quantize(Decimal('1'), rounding=ROUND_HALF_UP))
    q, r = divmod(int(centavos), int(passo))
    return (q + 1) * passo if r * 2 >= passo else q * passo


def _sem_arredondamento(total_c, entrada_c, n):
    """Divide o restante e espalha o resto em centavos nas PRIMEIRAS parcelas.

    Determinístico de propósito: o mesmo contrato dá sempre as mesmas parcelas, e
    a soma bate no centavo."""
    restante = total_c - entrada_c
    if restante < 0:
        # Entrada maior que o total (contrato ainda pela metade, valor apagado da
        # acomodação…): parcela negativa não existe. Zera as parcelas e deixa a
        # inconsistência à vista — a tela mostra a diferença e o servidor recusa
        # gravar, que é melhor do que inventar um número que parece certo.
        return {'entrada_c': entrada_c, 'parcelas_c': [0] * n, 'arredondado': False,
                'ajuste_c': 0, 'passo_c': 1}
    base, resto = divmod(restante, n) if n else (0, 0)
    parcelas = [base + (1 if i < resto else 0) for i in range(n)]
    return {
        'entrada_c': entrada_c,
        'parcelas_c': parcelas,
        'arredondado': False,
        'ajuste_c': 0,
        'passo_c': 1,
    }


def montar_parcelamento(total_c, entrada_c, parcelas, passo_c=1):
    """Devolve {entrada_c, parcelas_c[], arredondado, ajuste_c, passo_c}.

    `total_c`/`entrada_c`/`passo_c` em centavos; `parcelas` = quantidade.
    `ajuste_c` = quanto a entrada mudou por causa do arredondamento (0 = nada).
    """
    total_c = int(total_c or 0)
    entrada_c = max(0, int(entrada_c or 0))
    n = max(0, int(parcelas or 0))
    passo_c = max(1, int(passo_c or 1))

    if n == 0:
        # Sem parcelas não há o que dividir: o que existe é a entrada.
        return {'entrada_c': entrada_c, 'parcelas_c': [], 'arredondado': False,
                'ajuste_c': 0, 'passo_c': passo_c}

    # Sem entrada não há onde compensar: divide e espalha os centavos.
    if entrada_c <= 0:
        return _sem_arredondamento(total_c, entrada_c, n)

    restante = total_c - entrada_c
    if restante <= 0:
        return _sem_arredondamento(total_c, entrada_c, n)

    def tentar(passo):
        """Parcelas iguais nesse passo, com a entrada absorvendo a diferença.

        None quando o passo não cabe — R$ 1.023 em 24 vezes não tem como ter
        parcela múltipla de R$ 50."""
        parcela = _arredonda_para_passo(Decimal(restante) / n, passo)
        # Arredondar para cima pode comer a entrada inteira: desce um passo por vez.
        while parcela > passo and total_c - parcela * n < 0:
            parcela -= passo
        entrada_nova = total_c - parcela * n
        if parcela <= 0 or entrada_nova < 0:
            return None
        return {
            'entrada_c': entrada_nova,
            'parcelas_c': [parcela] * n,
            'arredondado': True,
            'ajuste_c': entrada_nova - entrada_c,
            'passo_c': passo,
        }

    # O passo comercial é uma preferência, não uma promessa: quando ele não cabe,
    # o que NÃO se abre mão é das parcelas iguais — cai para o centavo, que é o
    # arredondamento mais fino que existe em reais. Espalhar centavos pelas
    # primeiras parcelas quebraria a conferência do cliente (parcela × n +
    # entrada = total), e é justamente para isso que existe a entrada.
    return tentar(passo_c) or tentar(1) or _sem_arredondamento(total_c, entrada_c, n)


def soma_confere(total_c, entrada_c, parcelas_c):
    """entrada + parcelas == total, no centavo."""
    return int(entrada_c or 0) + sum(int(p) for p in (parcelas_c or [])) == int(total_c or 0)
