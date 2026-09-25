"""Termina o serviço do índice único de CPF — com gente olhando.

A migração `passengers.0037` resolve o que dá sozinha e, se sobrar repetição
entre fichas que TÊM histórico, deixa o índice para depois: um deploy não pode
morrer por causa de dois cadastros repetidos (25/09/2026 — morreu, e o sistema
ficou fora do ar).

Este comando é a outra metade. Sem argumento, ele só CONTA o que encontrou —
como todo comando de limpeza da casa, olhar é de graça e mexer se pede.
Com `--aplicar`, ele limpa e cria o índice; havendo impasse, ele PARA e diz
quais fichas mesclar, porque aqui parar não derruba nada.
"""
from django.core.management.base import BaseCommand, CommandError
from django.db import connection

from passengers.cpf_unico import (CpfsQueSoUmaPessoaResolve, canonizar, decidir,
                                  grupos_repetidos, limpar, repetidos_que_sobraram)
from passengers.models import Passenger

INDICE = 'uniq_cpf_de_passageiro_ativo'


def indice_existe():
    with connection.cursor() as cursor:
        return INDICE in connection.introspection.get_constraints(cursor, Passenger._meta.db_table)


class Command(BaseCommand):
    help = 'Mostra (ou resolve) os CPFs repetidos e cria o índice único que faltou no deploy.'

    def add_arguments(self, parser):
        parser.add_argument('--aplicar', action='store_true',
                            help='Resolve o que dá e cria o índice. Sem isto, só mostra.')

    def handle(self, *args, **opts):
        aplicar = opts['aplicar']
        if indice_existe():
            self.stdout.write(self.style.SUCCESS('O índice único de CPF já está no banco — nada a fazer.'))
            return

        apagar, arquivar, impasses = decidir(grupos_repetidos(Passenger))
        self.stdout.write(f'Repetidos na lixeira, para apagar de vez: {len(apagar)}')
        self.stdout.write(f'Vivos sem histórico, que vão para a lixeira: {len(arquivar)}')
        self.stdout.write(f'Impasses (duas fichas com histórico): {len(impasses)}')
        for cpf, pks in impasses:
            self.stdout.write(f'  · CPF {cpf}: fichas #{", #".join(str(i) for i in pks)}')

        if not aplicar:
            self.stdout.write(self.style.WARNING(
                '\nNada foi alterado. Rode com --aplicar para resolver e criar o índice.'))
            return

        canonizar(Passenger)
        try:
            limpar(Passenger, escrever=self.stdout.write)
        except CpfsQueSoUmaPessoaResolve as erro:
            raise CommandError(str(erro))

        sobraram = repetidos_que_sobraram(Passenger)
        if sobraram:
            raise CommandError(
                'Ainda há CPF repetido entre cadastros ativos — o índice não foi criado:\n'
                + '\n'.join(f'  · CPF {cpf}: fichas #{", #".join(str(i) for i in pks)}'
                            for cpf, pks in sobraram))

        # Pelo NOME, não pela posição: a ordem da lista do `Meta` muda no dia
        # em que alguém acrescentar outra constraint acima desta.
        constraint = next(c for c in Passenger._meta.constraints if c.name == INDICE)
        with connection.schema_editor() as editor:
            editor.add_constraint(Passenger, constraint)
        self.stdout.write(self.style.SUCCESS('Índice único de CPF criado. Um CPF, um cadastro.'))
