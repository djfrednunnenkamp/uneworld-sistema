"""Conserta fornecedores cujo NOME guardou a linha inteira do CSV.

Um arquivo com cabeçalho separado por ";" e linhas separadas por "," passou
pelo importador antigo: o csv devolvia uma coluna só e a linha inteira foi
gravada no campo Nome —

    A-ROSA CRUISES,Ativo,Operadora,,ROSTOCK,ALEMANHA,,,A-ROSA FLUSSSCHIFF GMBH,,339

Este comando desfaz isso: separa a linha de novo e devolve cada pedaço ao seu
campo. Só preenche campo que está VAZIO — nada que alguém tenha digitado depois
é sobrescrito. Por padrão só MOSTRA o que faria; grave com --aplicar.

    python manage.py consertar_nomes_de_fornecedor            # simulação
    python manage.py consertar_nomes_de_fornecedor --aplicar  # grava
"""
import csv
import io

from django.core.management.base import BaseCommand
from django.db import transaction

from fornecedores.models import Fornecedor
from fornecedores.normalize import normalize_status, normalize_category, only_digits

# A ordem em que o arquivo veio (a mesma da exportação, com o "Cod" no fim).
COLUNAS = ['name', 'status', 'category', 'airline_abbr', 'city', 'country',
           'cpf', 'cnpj', 'company_name', 'supplier_network', 'code']


def desmontar(nome):
    """A linha crua vira {campo: valor}, ou None se não parecer uma linha de CSV."""
    if not nome or nome.count(',') < 3:
        return None
    try:
        campos = next(csv.reader(io.StringIO(nome)))
    except (csv.Error, StopIteration):
        return None
    # Menos de 6 pedaços não é a linha inteira — é um nome com vírgulas mesmo.
    if len(campos) < 6 or not (campos[0] or '').strip():
        return None
    return {c: (campos[i].strip() if i < len(campos) else '') for i, c in enumerate(COLUNAS)}


class Command(BaseCommand):
    help = 'Devolve a cada campo o que ficou preso no nome do fornecedor (importação com separador trocado).'

    def add_arguments(self, parser):
        parser.add_argument('--aplicar', action='store_true', help='Grava (sem isto, só mostra).')
        parser.add_argument('--mostrar', type=int, default=10, help='Quantos exemplos listar.')

    def handle(self, *args, **op):
        aplicar, mostrar = op['aplicar'], op['mostrar']
        alvos, exemplos = [], []
        for f in Fornecedor.objects.all().iterator():
            dados = desmontar(f.name)
            if not dados:
                continue
            mudanca = {'name': dados['name']}
            # Só preenche o que está vazio: quem editou à mão depois manda.
            if not (f.status or '').strip() and dados['status']:
                mudanca['status'] = normalize_status(dados['status']) or f.status
            if not (f.category or '').strip() and dados['category']:
                mudanca['category'] = normalize_category(dados['category']) or f.category
            for campo in ('airline_abbr', 'city', 'country', 'company_name', 'supplier_network'):
                if not (getattr(f, campo, '') or '').strip() and dados[campo]:
                    mudanca[campo] = dados[campo]
            # Documento: só com dígitos e no tamanho certo (11/14) — o resto do
            # sistema conta com isso. Documento preenchido também diz o tipo da
            # pessoa, que nasce 'juridica' por padrão.
            for campo, tamanho, tipo in (('cpf', 11, 'fisica'), ('cnpj', 14, 'juridica')):
                digitos = only_digits(dados[campo])
                if not (getattr(f, campo, '') or '').strip() and len(digitos) == tamanho:
                    mudanca[campo] = digitos
                    mudanca['person_type'] = tipo
            alvos.append((f, mudanca))
            if len(exemplos) < mostrar:
                exemplos.append(f'  {f.name[:70]}\n    → {mudanca}')

        self.stdout.write(f'Fornecedores com a linha do CSV presa no nome: {len(alvos)}')
        for e in exemplos:
            self.stdout.write(e)
        if not alvos:
            return
        if not aplicar:
            self.stdout.write(self.style.WARNING('Simulação — nada foi gravado. Rode com --aplicar para valer.'))
            return
        with transaction.atomic():
            campos = set()
            for f, mudanca in alvos:
                for k, v in mudanca.items():
                    setattr(f, k, v)
                    campos.add(k)
            Fornecedor.objects.bulk_update([f for f, _ in alvos], sorted(campos), batch_size=500)
        self.stdout.write(self.style.SUCCESS(f'{len(alvos)} fornecedor(es) corrigido(s).'))
