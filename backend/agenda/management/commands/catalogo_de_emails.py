"""Gera o catálogo dos e-mails do sistema: planilha, JSON e as telas de cada um.

    python manage.py catalogo_de_emails                 # em docs/emails/
    python manage.py catalogo_de_emails --saida /tmp/x  # noutro lugar

O que sai:
  · `catalogo-de-emails.xlsx` — a planilha, com a FOTO de cada e-mail embutida,
    o nome, a descrição, como ele é disparado e quem recebe.
  · `catalogo-de-emails.csv`  — o mesmo, sem as fotos (para abrir em qualquer lugar).
  · `catalogo-de-emails.json` — o mesmo, para quem for ler por programa.
  · `html/<chave>.html`       — o e-mail montado com dados de exemplo.
  · `png/<chave>.png`         — a foto (gerada à parte; ver o README ao lado).

A lista vive em `agenda/catalogo_de_emails.py` e cada item RENDERIZA o e-mail
chamando a função de verdade — o retrato nunca é uma cópia velha do template.
"""
import csv
import json
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand

from agenda.catalogo_de_emails import EMAILS, renderizar
from agenda.preferencias_de_email import POR_CHAVE


def _liga_desliga(item):
    """As duas colunas que dizem de quem é o e-mail: se dá para recusá-lo e o
    que é preciso poder ver para recebê-lo."""
    chaves = item['preferencia']
    chaves = (chaves,) if isinstance(chaves, str) else tuple(chaves or ())
    prefs = [POR_CHAVE[c] for c in chaves if c in POR_CHAVE]
    if not prefs:
        return '—', '—'
    if all(p['sempre'] for p in prefs):
        return 'Não — ' + prefs[0]['motivo'], '—'
    nomes = ', '.join(f'“{p["nome"]}”' for p in prefs if not p['sempre'])
    onde = ('Sim, em Minha conta › Notificações (ou pelo administrador, em Usuários › Editar perfil): '
            + nomes)
    permissoes = sorted({perm for p in prefs for perm in p['permissoes']})
    return onde, (', '.join(permissoes) if permissoes else 'nenhuma (é de todo mundo)')

COLUNAS = ['Foto', 'E-mail', 'Descrição', 'Como é disparado', 'Quem recebe',
           'Pode ser desligado?', 'Precisa de qual permissão', 'Assunto', 'Função que envia']


class Command(BaseCommand):
    help = 'Monta a planilha/JSON com todos os e-mails do sistema (com a foto de cada um).'

    def add_arguments(self, parser):
        parser.add_argument('--saida', default='', help='Pasta de saída (padrão: docs/emails/).')

    def handle(self, *args, **opts):
        destino = Path(opts['saida']) if opts['saida'] else Path(settings.BASE_DIR).parent / 'docs' / 'emails'
        (destino / 'html').mkdir(parents=True, exist_ok=True)
        (destino / 'png').mkdir(parents=True, exist_ok=True)

        linhas = []
        for item in EMAILS:
            assunto, html = renderizar(item)
            (destino / 'html' / f"{item['chave']}.html").write_text(html, encoding='utf-8')
            desligar, permissao = _liga_desliga(item)
            linhas.append({
                'chave': item['chave'],
                'nome': item['nome'],
                'descricao': item['descricao'],
                'disparo': item['disparo'],
                'quem_recebe': item['quem_recebe'],
                'pode_desligar': desligar,
                'permissao': permissao,
                'assunto': assunto,
                'funcao': item['funcao'],
                'html': f"html/{item['chave']}.html",
                'png': f"png/{item['chave']}.png",
            })

        (destino / 'catalogo-de-emails.json').write_text(
            json.dumps(linhas, ensure_ascii=False, indent=2), encoding='utf-8')

        with open(destino / 'catalogo-de-emails.csv', 'w', newline='', encoding='utf-8-sig') as fh:
            escritor = csv.writer(fh, delimiter=';')
            escritor.writerow(COLUNAS)
            for l in linhas:
                escritor.writerow([l['png'], l['nome'], l['descricao'], l['disparo'],
                                   l['quem_recebe'], l['pode_desligar'], l['permissao'],
                                   l['assunto'], l['funcao']])

        feito = self._planilha(destino, linhas)
        self.stdout.write(self.style.SUCCESS(
            f"{len(linhas)} e-mails em {destino}"
            + ('' if feito else '\n(planilha .xlsx não gerada: falta o openpyxl — `pip install openpyxl`)')))

    def _planilha(self, destino, linhas):
        """A planilha com as fotos embutidas. Sem openpyxl, o CSV já saiu."""
        try:
            from openpyxl import Workbook
            from openpyxl.drawing.image import Image as ImagemXlsx
            from openpyxl.styles import Alignment, Font, PatternFill
            from openpyxl.utils import get_column_letter
        except ImportError:
            return False

        wb = Workbook()
        ws = wb.active
        ws.title = 'E-mails do sistema'
        ws.append(COLUNAS)
        for i, coluna in enumerate(COLUNAS, start=1):
            c = ws.cell(row=1, column=i)
            c.font = Font(bold=True, color='FFFFFF')
            c.fill = PatternFill('solid', fgColor='1E293B')
            c.alignment = Alignment(vertical='center')
        larguras = [42, 34, 62, 62, 32, 54, 30, 46, 44]
        for i, w in enumerate(larguras, start=1):
            ws.column_dimensions[get_column_letter(i)].width = w
        ws.freeze_panes = 'B2'

        for n, l in enumerate(linhas, start=2):
            ws.cell(row=n, column=2, value=l['nome'])
            ws.cell(row=n, column=3, value=l['descricao'])
            ws.cell(row=n, column=4, value=l['disparo'])
            ws.cell(row=n, column=5, value=l['quem_recebe'])
            ws.cell(row=n, column=6, value=l['pode_desligar'])
            ws.cell(row=n, column=7, value=l['permissao'])
            ws.cell(row=n, column=8, value=l['assunto'])
            ws.cell(row=n, column=9, value=l['funcao'])
            for col in range(2, 10):
                ws.cell(row=n, column=col).alignment = Alignment(wrap_text=True, vertical='top')

            foto = destino / l['png']
            if foto.exists():
                img = ImagemXlsx(str(foto))
                # A foto entra reduzida a uma altura fixa: a linha da planilha
                # acompanha, e as dez ficam do mesmo tamanho.
                altura_alvo = 260
                escala = altura_alvo / img.height
                img.height = altura_alvo
                img.width = int(img.width * escala)
                ws.add_image(img, f'A{n}')
                ws.row_dimensions[n].height = altura_alvo * 0.78
                ws.column_dimensions['A'].width = max(larguras[0], img.width / 7)
            else:
                ws.cell(row=n, column=1, value='(sem foto — rode o script de captura)')

        wb.save(destino / 'catalogo-de-emails.xlsx')
        return True
