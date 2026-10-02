"""Refaz o índice de busca dos cadastros.

Quando usar: depois de uma importação em massa, de um `queryset.update()` ou de
qualquer caminho que grave sem passar pelo `save()` do modelo — e sempre que a
REGRA de normalização mudar (aí o índice de todo mundo está escrito na régua
antiga).

Rodar à toa é barato e seguro: o índice é derivado, então recalcular só pode
devolver o mesmo valor. Nada do cadastro é tocado.
"""
from django.apps import apps as djapps
from django.core.management.base import BaseCommand

from core.busca_normalizada import ComBuscaNormalizada, recalcular_busca


def modelos_com_busca():
    """Todo modelo do sistema que guarda o índice — sem lista escrita à mão,
    que é o tipo de lista que fica para trás quando alguém acrescenta um
    cadastro novo."""
    return sorted(
        (m for m in djapps.get_models()
         if issubclass(m, ComBuscaNormalizada) and not m._meta.abstract),
        key=lambda m: f'{m._meta.app_label}.{m.__name__}',
    )


class Command(BaseCommand):
    help = 'Refaz a coluna de índice de busca (core/busca_normalizada.py).'

    def add_arguments(self, parser):
        parser.add_argument('--modelo', help='Só este, no formato app.Modelo (ex.: passengers.Passenger).')
        parser.add_argument('--lote', type=int, default=2000, help='Linhas por gravação (padrão 2000).')

    def handle(self, *args, **opcoes):
        alvo = (opcoes.get('modelo') or '').lower()
        total = 0
        for M in modelos_com_busca():
            nome = f'{M._meta.app_label}.{M.__name__}'
            if alvo and alvo != nome.lower():
                continue
            n = recalcular_busca(M.objects.all(), lote=opcoes['lote'])
            total += n
            self.stdout.write(f'  {nome:34} {n:>8} linhas')
        if alvo and not total:
            self.stderr.write(f'Nenhum modelo chamado "{opcoes["modelo"]}" guarda índice de busca.')
            return
        self.stdout.write(self.style.SUCCESS(f'Índice refeito em {total} linhas.'))
