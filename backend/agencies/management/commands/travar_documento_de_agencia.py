"""Termina o serviço da trava de documento único das agências — com gente olhando.

A migração `agencies.0026` cria os índices sozinha quando o dado permite. Se
sobrar agência VIVA repetida, ela deixa a trava para depois: um deploy não
pode morrer por causa de dois cadastros repetidos (25/09/2026 — morreu, e o
sistema ficou fora do ar).

Este comando é a outra metade. Sem argumento, ele só CONTA o que encontrou —
como todo comando de limpeza da casa, olhar é de graça e mexer se pede. Com
`--aplicar`, ele padroniza a forma dos documentos e cria os índices que
faltam; havendo repetição entre agências vivas, ele PARA e diz quais mesclar,
porque aqui parar não derruba nada.

Ele NÃO apaga nem esconde agência: agência carrega acesso, contrato e
comissão, e juntar duas é decisão de gente, pela tela ("Mesclar").
"""
from django.core.management.base import BaseCommand, CommandError
from django.db import connection

from agencies.documento_unico import (INDICES, canonizar, recado_do_impasse,
                                      repetidos_que_sobraram)
from agencies.models import Agency


def indices_que_faltam():
    with connection.cursor() as cursor:
        existentes = connection.introspection.get_constraints(cursor, Agency._meta.db_table)
    return [campo for campo, nome in INDICES.items() if nome not in existentes]


class Command(BaseCommand):
    help = ('Mostra (ou cria) a trava de CNPJ/CPF único das agências — '
            'um documento, uma agência.')

    def add_arguments(self, parser):
        parser.add_argument('--aplicar', action='store_true',
                            help='Padroniza os documentos e cria os índices. Sem isto, só mostra.')

    def handle(self, *args, **opts):
        faltam = indices_que_faltam()
        if not faltam:
            self.stdout.write(self.style.SUCCESS(
                'A trava de documento único já está no banco — nada a fazer.'))
            return

        sobraram = repetidos_que_sobraram(Agency)
        self.stdout.write(f'Índices que faltam: {", ".join(c.upper() for c in faltam)}')
        self.stdout.write(f'Documentos repetidos entre agências vivas: {len(sobraram)}')
        for campo, doc, ids in sobraram:
            self.stdout.write(f'  · {campo.upper()} {doc}: agências #{", #".join(str(i) for i in ids)}')

        if not opts['aplicar']:
            self.stdout.write(self.style.WARNING(
                '\nNada foi alterado. Rode com --aplicar para padronizar e criar a trava.'))
            return

        mudou = canonizar(Agency)
        if mudou:
            self.stdout.write(f'Documento padronizado em {mudou} cadastro(s).')

        # DE NOVO depois de canonizar: é a canonização que revela as duas
        # grafias do mesmo documento como a repetição que sempre foram.
        sobraram = repetidos_que_sobraram(Agency)
        sujos = {campo for campo, _, _ in sobraram}

        # Pelo NOME, não pela posição: a ordem da lista do `Meta` muda no dia
        # em que alguém acrescentar outra constraint acima destas. E uma
        # coluna suja não segura a outra: cria o que der, cobra o resto.
        por_nome = {c.name: c for c in Agency._meta.constraints}
        criados = [c for c in faltam if c not in sujos]
        if criados:
            with connection.schema_editor() as editor:
                for campo in criados:
                    editor.add_constraint(Agency, por_nome[INDICES[campo]])
        if sobraram:
            raise CommandError(recado_do_impasse(sobraram))
        self.stdout.write(self.style.SUCCESS(
            'Trava criada. Um CNPJ, uma agência.'))
