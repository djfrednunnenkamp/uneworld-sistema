"""ENDIREITAR O DOCUMENTO — os quatro cantos viram um retângulo.

Pedido do Fred (25/09/2026): *"eu queria não só reenquadrar, mas colocar os
pontos nos cantos e daí ele formatar a foto pra ficar chapada, pra conseguir
ver todas as informações"*. É a foto do RG na mesa, tirada de lado: a moldura
retangular não resolve, porque o documento não é um retângulo NA FOTO — é um
quadrilátero qualquer.

A conta é a de sempre em processamento de imagem (homografia): existe uma
transformação que leva os quatro cantos marcados para os quatro cantos de um
retângulo, e ela é definida por oito números. Com eles, o PIL desenha a imagem
corrigida (`Image.transform(..., PERSPECTIVE, ...)`).

SEM DEPENDÊNCIA NOVA. Resolver oito equações com oito incógnitas é eliminação
de Gauss — trinta linhas — e trazer NumPy (ou, pior, OpenCV) para isso seria
dezenas de megabytes na imagem do servidor para uma conta que cabe aqui.

╔══════════════════════════════════════════════════════════════════════════╗
║  O ARQUIVO NÃO É TOCADO. Como o corte.                                   ║
╚══════════════════════════════════════════════════════════════════════════╝

Os quatro pontos são guardados em FRAÇÕES da imagem, ao lado do documento
(`PassengerDocument.recorte`), e a correção acontece na hora de servir — a
mesma regra do recorte (`core/recorte.py`), pelo mesmo motivo: quem marcou os
cantos pode ter marcado errado, e a foto original é a única cópia que existe.
"""
from __future__ import annotations

#: A ordem dos cantos, sempre: noroeste, nordeste, sudeste, sudoeste.
#: (é a ordem em que a tela os desenha, e trocá-la viraria a imagem do avesso)
ORDEM = ('NO', 'NE', 'SE', 'SO')


def _resolver(matriz, livres):
    """Eliminação de Gauss com pivotamento parcial. Devolve None quando o
    sistema não tem solução — quatro pontos em cima da mesma linha, por
    exemplo, que é o que acontece quando alguém arrasta todos para um canto."""
    n = len(matriz)
    m = [linha[:] + [livres[i]] for i, linha in enumerate(matriz)]
    for coluna in range(n):
        # O maior pivô da coluna: sem isso, um zero no lugar errado derruba a conta.
        melhor = max(range(coluna, n), key=lambda l: abs(m[l][coluna]))
        if abs(m[melhor][coluna]) < 1e-9:
            return None
        m[coluna], m[melhor] = m[melhor], m[coluna]
        pivo = m[coluna][coluna]
        for linha in range(coluna + 1, n):
            fator = m[linha][coluna] / pivo
            if fator:
                for c in range(coluna, n + 1):
                    m[linha][c] -= fator * m[coluna][c]
    saida = [0.0] * n
    for coluna in range(n - 1, -1, -1):
        soma = sum(m[coluna][c] * saida[c] for c in range(coluna + 1, n))
        saida[coluna] = (m[coluna][n] - soma) / m[coluna][coluna]
    return saida


def coeficientes(destino, origem):
    """Os oito números que o PIL pede.

    `destino` são os cantos do RETÂNGULO de saída e `origem` os cantos marcados
    na foto — nesta ordem porque o PIL percorre a imagem de saída e pergunta,
    para cada ponto dela, de onde tirar a cor (é o contrário do que a intuição
    sugere, e inverter os dois devolve a imagem espremida ao contrário).
    """
    matriz, livres = [], []
    for (xd, yd), (xo, yo) in zip(destino, origem):
        matriz.append([xd, yd, 1, 0, 0, 0, -xd * xo, -yd * xo])
        livres.append(xo)
        matriz.append([0, 0, 0, xd, yd, 1, -xd * yo, -yd * yo])
        livres.append(yo)
    return _resolver(matriz, livres)


def em_pixels(cantos, largura, altura):
    """Os quatro pontos (frações) na medida da imagem."""
    return [(p[0] * largura, p[1] * altura) for p in cantos]


def _dist(a, b):
    return ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5


def tamanho_da_saida(pontos, teto=6000):
    """O retângulo que os quatro pontos viram.

    Cada lado do documento aparece na foto com DUAS medidas (a de cima e a de
    baixo, a da esquerda e a da direita), porque ele está inclinado. Fica-se
    com a MAIOR de cada par: encolher para a menor jogaria fora resolução de
    uma metade da foto, e o documento está quase sempre no limite do que dá
    para ler.
    """
    no, ne, se, so = pontos
    largura = max(_dist(no, ne), _dist(so, se))
    altura = max(_dist(no, so), _dist(ne, se))
    largura, altura = max(1, round(largura)), max(1, round(altura))
    # Teto de sanidade: quatro pontos quase colineares pedem uma imagem
    # gigantesca, e o servidor não vai alocar isso por causa de um arrasto.
    maior = max(largura, altura)
    if maior > teto:
        escala = teto / maior
        largura, altura = max(1, round(largura * escala)), max(1, round(altura * escala))
    return largura, altura


def e_inteiro(cantos, folga=0.004):
    """Os quatro cantos estão nos quatro cantos da foto? (então não há o que
    endireitar — e guardar isso seria guardar "nada")"""
    if not cantos or len(cantos) != 4:
        return True
    alvo = ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0))
    return all(abs(p[0] - a[0]) <= folga and abs(p[1] - a[1]) <= folga
               for p, a in zip(cantos, alvo))


def endireitar(img, cantos):
    """A imagem com a perspectiva corrigida — ou ela mesma, se não der.

    Não dar é um caso real: quatro pontos em cima de uma linha não descrevem
    documento nenhum. Melhor a foto torta do que um borrão.
    """
    from PIL import Image
    pontos = em_pixels(cantos, img.width, img.height)
    largura, altura = tamanho_da_saida(pontos)
    coefs = coeficientes([(0, 0), (largura, 0), (largura, altura), (0, altura)], pontos)
    if coefs is None:
        return img
    return img.transform((largura, altura), Image.PERSPECTIVE, coefs, Image.BICUBIC)
