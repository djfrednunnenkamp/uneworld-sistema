"""Confere a ligação com o OnlyOffice e diz, em português, o que está quebrado.

    python manage.py conferir_onlyoffice

Serve para responder ao "entre em contato com o administrador" que o editor
mostra quando o documento não grava. O porquê de cada conferência está em
`itineraries/onlyoffice_conferencia.py`.

Sai com código 1 quando alguma conferência falha, para poder ser usado num
healthcheck ou num script de deploy.
"""
import sys

from django.core.management.base import BaseCommand

from itineraries.onlyoffice_conferencia import conferir

MARCA = {True: 'ok   ', False: 'FALHA', None: '-    '}


class Command(BaseCommand):
    help = 'Confere a ligação com o OnlyOffice Document Server (os dois sentidos).'

    def add_arguments(self, parser):
        parser.add_argument('--timeout', type=int, default=30,
                            help='Segundos de espera por cada resposta (padrão: 30).')

    def handle(self, *args, **options):
        # O console do Windows costuma vir em cp1252, e aí um "não" no meio de um
        # diagnóstico derruba a ferramenta de diagnóstico. Trocar o caractere é
        # melhor que estourar: quem roda isto está com algo quebrado já.
        try:
            sys.stdout.reconfigure(errors='replace')
        except Exception:
            pass
        resultados = conferir(timeout=options['timeout'])
        for titulo, ok, detalhe in resultados:
            if ok is False:
                estilo = self.style.ERROR
            elif ok is True:
                estilo = self.style.SUCCESS
            else:
                estilo = self.style.WARNING
            self.stdout.write(f'{estilo(MARCA[ok])} {titulo}: {detalhe}')

        # O veredito distingue o que impede EDITAR do que impede só as
        # MINIATURAS. Um diagnóstico que grita "não vai funcionar" por causa de
        # uma miniatura manda consertar o que não está quebrado — e, na segunda
        # vez, ninguém mais acredita nele.
        so_miniaturas = {'Django -> Document Server (miniaturas)'}
        quebrado = {t for t, ok, _ in resultados if ok is False}
        impede_editar = quebrado - so_miniaturas

        self.stdout.write('')
        if impede_editar:
            self.stdout.write(self.style.ERROR(
                'A edição de Word/Excel/PowerPoint NÃO vai funcionar assim. '
                'Conserte o que está marcado como FALHA — as variáveis ficam no '
                '.env do backend, ao lado do docker-compose.'))
            raise SystemExit(1)
        if quebrado:
            self.stdout.write(self.style.WARNING(
                'A edição funciona. O que falhou afeta só as MINIATURAS dos '
                'documentos (o Django é que não alcança o Document Server) — os '
                'arquivos abrem, editam e salvam normalmente.'))
            raise SystemExit(1)
        self.stdout.write(self.style.SUCCESS('Ligação com o OnlyOffice completa nos dois sentidos.'))
