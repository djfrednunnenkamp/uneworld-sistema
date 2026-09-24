"""APAGA A NACIONALIDADE QUE O SISTEMA PREENCHEU SOZINHO.

Até 24/09/2026 o campo tinha `default='BRASILEIRA'` e a importação de planilha
completava com o mesmo texto quem não estivesse marcado como estrangeiro. Quem
nasceu assim carrega uma nacionalidade que NINGUÉM informou — e, num campo de
identidade, isso é pior do que o vazio: vazio a tela cobra (é obrigatório e tem
estrela); preenchido por ninguém passa por conferido, e é assim que sai no
bilhete.

O CÓDIGO JÁ NÃO FAZ MAIS ISSO (`passengers/models.py` e `importer.py`, migração
0035). Este comando é para o que ficou para trás, e ele NÃO roda sozinho: não há
como olhar a coluna e saber se "BRASILEIRA" veio do padrão ou da planilha de uma
agência que escreveu isso mesmo. Quem sabe é quem importou — por isso a decisão
é de quem chama, e `--conferir` mostra o estrago antes de qualquer coisa.

    manage.py limpar_nacionalidade_automatica --conferir
    manage.py limpar_nacionalidade_automatica --valor BRASILEIRA
    manage.py limpar_nacionalidade_automatica --valor Brasil --valor BRASILEIRA

Nada é apagado sem `--valor`: sem ele o comando só conta.
"""
from django.core.management.base import BaseCommand
from django.db.models import Count

from passengers.models import Passenger

#: O que o SISTEMA escrevia quando ninguém informou nada. Não é a lista do que
#: pode ser apagado — é o palpite razoável para quem não passar `--valor`.
DO_SISTEMA = ('BRASILEIRA', 'Brasileira')


class Command(BaseCommand):
    help = 'Apaga a nacionalidade preenchida automaticamente (ver --conferir).'

    def add_arguments(self, parser):
        parser.add_argument('--valor', action='append', default=[],
                            help='Valor exato a apagar (pode repetir). Sem isto, só conta.')
        parser.add_argument('--conferir', action='store_true',
                            help='Mostra quantos há de cada nacionalidade e não grava nada.')

    def handle(self, *args, **opts):
        vivos = Passenger.objects.filter(is_deleted=False)

        self.stdout.write('Nacionalidade dos passageiros (só os vivos):')
        for linha in (vivos.values('nationality')
                           .annotate(quantos=Count('id')).order_by('-quantos')):
            valor, n = linha['nationality'], linha['quantos']
            marca = '  ← o sistema escrevia este' if valor in DO_SISTEMA else ''
            self.stdout.write(f'  {n:>6}  {valor or "(em branco)"}{marca}')

        alvos = opts['valor'] or []
        if opts['conferir'] or not alvos:
            self.stdout.write(self.style.WARNING(
                '\nNada foi alterado. Para apagar, repita com --valor "<o texto exato>".'))
            return

        apagados = vivos.filter(nationality__in=alvos).update(nationality='')
        self.stdout.write(self.style.SUCCESS(
            f'\n{apagados} passageiro(s) ficaram sem nacionalidade — '
            'a tela passa a cobrar o campo de quem abrir a ficha.'))
