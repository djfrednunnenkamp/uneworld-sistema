"""LISTAS DE PASSAGEIROS QUE FICARAM SEM ROTEIRO.

Fred, 25/09/2026: *"tu tava criando roteiros e ele cria a lista automática e os
vouchers; daí tu apagou os roteiros, só que não apagou os vouchers nem a lista
de passageiros"*.

A causa foi corrigida (`itineraries/signals.py::lista_vinculada_vai_junto`):
apagar o roteiro de vez agora leva a lista para a lixeira. Este comando é para
o que JÁ ficou para trás.

Ele NÃO apaga nada: manda para a LIXEIRA, de onde dá para restaurar. E não faz
nada sem `--aplicar` — o padrão é só mostrar o que faria, porque uma varredura
que mexe em dezenas de listas de uma vez merece ser lida antes.

    manage.py listas_orfas                      # mostra todas as órfãs
    manage.py listas_orfas --prefixo ZZ --vazias  # recorta
    manage.py listas_orfas --prefixo ZZ --vazias --aplicar
"""
from django.core.management.base import BaseCommand
from django.utils import timezone

from trips.models import PassengerList


class Command(BaseCommand):
    help = 'Mostra (e, com --aplicar, manda para a lixeira) as listas de passageiros sem roteiro.'

    def add_arguments(self, parser):
        parser.add_argument('--prefixo', default='',
                            help='Só as listas cujo nome começa com isto (ex.: ZZ).')
        parser.add_argument('--vazias', action='store_true',
                            help='Só as que não têm nenhum passageiro.')
        parser.add_argument('--aplicar', action='store_true',
                            help='Manda para a lixeira. Sem isto, só mostra.')

    def handle(self, *args, **opts):
        prefixo = (opts['prefixo'] or '').strip().upper()
        vivas = (PassengerList.objects.filter(is_deleted=False)
                 .prefetch_related('roteiros', 'list_enrollments'))
        alvo = []
        for pl in vivas:
            if pl.roteiros.count():
                continue
            if prefixo and not (pl.name or '').strip().upper().startswith(prefixo):
                continue
            inscritos = pl.list_enrollments.count()
            if opts['vazias'] and inscritos:
                continue
            alvo.append((pl, inscritos))

        if not alvo:
            self.stdout.write('Nenhuma lista órfã com esse recorte.')
            return

        self.stdout.write(f'{len(alvo)} lista(s) sem roteiro:')
        for pl, inscritos in sorted(alvo, key=lambda t: t[0].pk):
            marca = f'  · {inscritos} passageiro(s)' if inscritos else ''
            self.stdout.write(f'  #{pl.pk}  {pl.name}{marca}')

        if not opts['aplicar']:
            self.stdout.write(self.style.WARNING(
                '\nEnsaio: nada foi alterado. Rode de novo com --aplicar para mandá-las à lixeira.'))
            return

        ids = [pl.pk for pl, _ in alvo]
        n = PassengerList.objects.filter(pk__in=ids).update(
            is_deleted=True, deleted_at=timezone.now())
        self.stdout.write(self.style.SUCCESS(f'\n{n} lista(s) na lixeira (dá para restaurar).'))
        self.stdout.write(f'ids: {ids}')
