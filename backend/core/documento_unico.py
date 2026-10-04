"""UM DOCUMENTO, UM CADASTRO — e o que fazer com quem chegou em segundo.

QUEM SALVA PRIMEIRO FICA COM A FICHA (Fred, 03/10/2026). O cadastro novo —
passageiro ou agência — salva sozinho como RASCUNHO enquanto se digita, e
rascunho é PRIVADO de quem o começou: duas pessoas podem estar, ao mesmo tempo,
cadastrando a mesma pessoa sem uma enxergar a outra. Rascunho não reserva o
documento; o que vale é o salvamento de verdade.

Só que aí a segunda clica em Finalizar e o documento já é de alguém. Responder
"já existe" e parar é jogar fora o trabalho dela: ela digitou endereço,
telefone, passaporte — e nada disso está na ficha que venceu. Por isso o erro
sai ESTRUTURADO: além da mensagem no campo (que o pinta de vermelho, como
qualquer erro), ele leva um bloco `duplicado` dizendo QUEM é o dono da ficha e
se dá para JUNTAR as duas.

A tela usa esse bloco para abrir o pop-up "este cadastro já existe — juntar os
dados?" (`JuntarCadastroModal`), que preenche na ficha vencedora o que falta
nela e pergunta, campo a campo, só o que diverge. O rascunho vira a ficha
vencedora completada e some.

O bloco só vem com `pode_juntar` quando a ficha que venceu é VISÍVEL para quem
está salvando: juntar é escrever nela, e usuário de agência não escreve na
ficha de outra agência (nem fica sabendo o que tem lá).
"""
import re

from rest_framework import serializers


def grafias_do_documento(valor):
    """As formas de escrever o MESMO documento que podem estar gravadas.

    A coluna guarda o que foi DIGITADO, e ninguém digita igual duas vezes: o
    mesmo CPF está no banco como "069.309.480-04" e como "06930948004".
    Comparar só com o texto recebido deixa a conferência passar por cima do
    cadastro que existe — e criar o segundo. Comparar `__in` com as grafias
    ainda usa o índice do campo, que uma normalização em SQL jogaria fora.
    """
    digitos = re.sub(r'\D', '', valor or '')
    formas = {valor, digitos}
    if len(digitos) == 11:
        formas.add(f'{digitos[:3]}.{digitos[3:6]}.{digitos[6:9]}-{digitos[9:]}')
    elif len(digitos) == 14:
        formas.add(f'{digitos[:2]}.{digitos[2:5]}.{digitos[5:8]}/{digitos[8:12]}-{digitos[12:]}')
    return [f for f in formas if f]


# Onde o bloco fica pendurado até o `core/drf_exceptions.py` o colocar na
# resposta. NÃO dá para mandá-lo dentro do `ValidationError`: o DRF passa todo
# o `detail` pelo `_get_error_details`, que transforma CADA folha em texto —
# `False` virava a string "False", que em JavaScript é verdadeira, e a tela
# ofereceria juntar justamente nos casos em que juntar é proibido.
CHAVE_NO_PEDIDO = '_bloco_do_duplicado'


def bloco_do_duplicado(registro, nome, campo, pode_juntar):
    """O que a tela precisa saber sobre a ficha que já tem este documento."""
    excluido = bool(getattr(registro, 'is_deleted', False))
    return {
        'id':       registro.pk,
        'nome':     nome,
        'campo':    campo,
        'excluido': excluido,
        # Juntar é escrever na ficha que venceu: só quando ela é visível para
        # quem está salvando e está viva (a excluída se REATIVA, não se junta).
        'pode_juntar': bool(pode_juntar) and not excluido,
    }


def marcar_duplicado(request, campo, registro, nome, pode_juntar):
    """Pendura o bloco sem levantar nada — para quem precisa escolher a forma
    da própria mensagem (um `validate_<campo>`, que já põe o erro na chave
    certa sozinho)."""
    if request is not None:
        setattr(request, CHAVE_NO_PEDIDO,
                bloco_do_duplicado(registro, nome, campo, pode_juntar))


def recusar_duplicado(campo, mensagem, registro, nome, pode_juntar, request=None):
    """Recusa o salvamento DIZENDO com quem é o choque.

    A mensagem vai pelo caminho normal (acende o campo de vermelho, como
    qualquer erro de validação); o bloco vai pendurado no `request`, e o
    tratador de erros (`core/drf_exceptions.py`) o devolve inteiro, com os
    tipos de verdade, ao lado dela.
    """
    marcar_duplicado(request, campo, registro, nome, pode_juntar)
    raise serializers.ValidationError({campo: [mensagem]})
