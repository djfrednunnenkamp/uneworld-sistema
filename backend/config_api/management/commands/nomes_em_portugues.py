"""RENOMEIA O CATÁLOGO PARA PORTUGUÊS — e prova que nada perdeu o vínculo.

    python manage.py nomes_em_portugues --conferir    # não grava nada
    python manage.py nomes_em_portugues --aplicar
    python manage.py nomes_em_portugues --desfazer
    python manage.py nomes_em_portugues --impressao-digital

É o comando que roda no SERVIDOR. Ele não usa internet: lê o mapa versionado
(`config_api/data/nomes_pt.json`, gerado por `gerar_nomes_em_portugues`) e
troca o nome principal de país, estado e cidade pelo nome em português.

O que ele mexe e o que ele não mexe está escrito em `config_api/nomesEmPortugues.py`
— vale a pena ler antes de rodar. Em uma linha: muda a coluna `name`, guarda o
nome antigo como apelido e não toca em id, em vínculo nem em mais nada.

A MESMA COISA ACONTECE SOZINHA NO DEPLOY (migração
`0152_nomes_em_portugues`). Este comando existe para três coisas: conferir
antes, rodar de novo depois de atualizar o mapa, e desfazer.

--impressao-digital é a prova de que o vínculo está intacto: ela resume os ids
e os vínculos do catálogo (não os nomes). Rode antes e depois — o número tem de
ser o MESMO. Se mudou, alguma linha mudou de estado, de país ou de id, e aí não
é renomeação, é outra coisa.
"""
from django.core.management.base import BaseCommand
from django.db import transaction

from config_api.models import ConfigCity, ConfigCountry, ConfigPlaceName, ConfigState
from config_api.nomesEmPortugues import (aplicar, atualizar_fotos_publicadas, carregar_mapa,
                                         desfazer_pelos_apelidos)

MODELOS = {'pais': ConfigCountry, 'estado': ConfigState, 'cidade': ConfigCity,
           'nome_de_lugar': ConfigPlaceName}


def impressao_digital():
    """O resumo dos IDs e VÍNCULOS do catálogo — de propósito, sem os nomes.

    A renomeação muda nomes; se ela mudar mais do que isso, é erro. Como esta
    conta ignora o nome, ela dá o mesmo resultado antes e depois — e qualquer
    diferença é sinal de que algo saiu do lugar."""
    import hashlib
    h = hashlib.sha256()
    contas = {}
    for modelo, campos in ((ConfigCountry, ('id', 'code')),
                           (ConfigState, ('id', 'country_id', 'code')),
                           (ConfigCity, ('id', 'state_id'))):
        n = 0
        for linha in modelo.objects.order_by('id').values_list(*campos).iterator(chunk_size=20000):
            h.update(str(linha).encode())
            n += 1
        contas[modelo.__name__] = n
    return h.hexdigest(), contas


class Command(BaseCommand):
    help = 'Troca o nome principal de países, estados e cidades pelo nome em português.'

    def add_arguments(self, p):
        p.add_argument('--conferir', action='store_true', help='Mostra o que faria, sem gravar.')
        p.add_argument('--aplicar', action='store_true', help='Renomeia.')
        p.add_argument('--desfazer', action='store_true',
                       help='Volta os nomes de antes, pelo mapa ao contrário.')
        p.add_argument('--desfazer-do-banco', action='store_true',
                       help='Volta os nomes pelo que está guardado no banco (não depende do mapa).')
        p.add_argument('--impressao-digital', action='store_true',
                       help='Só o resumo de ids e vínculos (para comparar antes/depois).')
        p.add_argument('--sem-fotos', action='store_true',
                       help='Não atualiza o nome dos lugares na foto dos roteiros publicados.')
        p.add_argument('--mapa', default='', help='Outro arquivo de mapa.')
        p.add_argument('--detalhar', type=int, default=0,
                       help='Imprime as N primeiras trocas de cada nível.')

    def handle(self, *a, **o):
        if o['impressao_digital']:
            digital, contas = impressao_digital()
            self.stdout.write(f"  países {contas['ConfigCountry']} · estados {contas['ConfigState']} · "
                              f"cidades {contas['ConfigCity']}")
            self.stdout.write(self.style.SUCCESS(f'  impressão digital: {digital}'))
            return

        if o['desfazer_do_banco']:
            with transaction.atomic():
                desfazer_pelos_apelidos(MODELOS, conferir=o['conferir'], relatar=self.stdout.write)
                if not o['sem_fotos']:
                    atualizar_fotos_publicadas(self._roteiro(), MODELOS, conferir=o['conferir'],
                                               relatar=self.stdout.write)
            return

        if not (o['conferir'] or o['aplicar'] or o['desfazer']):
            self.stdout.write(self.style.WARNING(
                'Escolha: --conferir (só olhar), --aplicar ou --desfazer.'))
            return

        mapa = carregar_mapa(o['mapa'] or None)
        total = sum(len(v) for v in mapa.values())
        if not total:
            self.stdout.write(self.style.WARNING(
                'O mapa está vazio (config_api/data/nomes_pt.json). '
                'Gere-o com "manage.py gerar_nomes_em_portugues".'))
            return
        sentido = 'DESFAZENDO' if o['desfazer'] else ('CONFERINDO' if o['conferir'] else 'APLICANDO')
        self.stdout.write(self.style.MIGRATE_HEADING(f'{sentido} — {total} nomes no mapa'))

        antes, _ = impressao_digital()
        so_conferir = o['conferir'] and not (o['aplicar'] or o['desfazer'])
        with transaction.atomic():
            relatorio = aplicar(MODELOS, mapa=mapa, conferir=so_conferir,
                                desfazer=o['desfazer'], relatar=self.stdout.write)
            if not o['sem_fotos']:
                atualizar_fotos_publicadas(self._roteiro(), MODELOS, conferir=so_conferir,
                                           relatar=self.stdout.write)

        if o['detalhar']:
            for nivel, r in relatorio.items():
                for ident, de, para in r['renomeados'][:o['detalhar']]:
                    self.stdout.write(f'    {nivel[:6]} #{ident}: {de} → {para}')
        for nivel, r in relatorio.items():
            for texto in r['conflitos'][:20]:
                self.stdout.write(self.style.WARNING(f'    conflito ({nivel}): {texto} — pulado'))

        depois, contas = impressao_digital()
        igual = antes == depois
        self.stdout.write(self.style.SUCCESS('  vínculos intactos (impressão digital igual).') if igual
                          else self.style.ERROR('  ATENÇÃO: a impressão digital mudou — confira.'))
        self.stdout.write(f"  catálogo: {contas['ConfigCountry']} países · {contas['ConfigState']} "
                          f"estados · {contas['ConfigCity']} cidades")

    def _roteiro(self):
        from itineraries.models import Itinerary
        return Itinerary
