"""Importação de passageiros por CSV.

Mesmo desenho do importador de agências: lê o arquivo, ANALISA linha a linha
(sem gravar nada) para a tela mostrar a prévia, e só grava quando a pessoa
confirma. A leitura genérica do CSV mora em core/csv_import.py.

Como um passageiro é reconhecido como "já cadastrado", nesta ordem:
  1. CPF (documento forte — é o que o sistema usa para não duplicar pessoa);
  2. e-mail (único no cadastro);
  3. nome completo + data de nascimento (dois "João Silva" são comuns; dois
     nascidos no mesmo dia, não).
Sem nenhum dos três, a linha entra como nova — é o melhor que dá para afirmar.
"""
import csv
import io
import re
from datetime import datetime

from django.db import IntegrityError, transaction
from django.utils import timezone

from core.csv_import import ImportError_, fold, parse_csv_bytes  # noqa: F401 (ImportError_ é reexportado)
from fornecedores.normalize import format_cpf, only_digits, validate_cpf
from .cpf_unico import canonico

from .models import Passenger

# Colunas do modelo de importação, na ordem em que saem no arquivo exportado —
# o que se exporta é reimportável sem editar nada.
CANON_COLUMNS = [
    ('full_name',   'Nome completo'),
    ('email',       'E-mail'),
    ('cpf',         'CPF'),
    ('rg',          'RG'),
    ('birth_date',  'Data de nascimento'),
    ('gender',      'Gênero'),
    ('profession',  'Profissão'),
    ('nationality', 'Nacionalidade'),
    ('is_foreign',  'Estrangeiro?'),
    ('phone1',      'Telefone'),
    ('mobile',      'Celular'),
    ('passport',    'Passaporte'),
    ('passport_expiry', 'Validade do passaporte'),
    ('notes',       'Observações'),
]

# Cabeçalhos aceitos (normalizados: minúsculo, sem acento). Vale a pena ser
# generoso aqui: a planilha vem de qualquer lugar.
HEADER_ALIASES = {
    'nome completo': 'full_name', 'nome': 'full_name', 'passageiro': 'full_name',
    'nome do passageiro': 'full_name', 'full name': 'full_name',
    'email': 'email', 'e mail': 'email', 'e-mail': 'email',
    'cpf': 'cpf', 'cpf do passageiro': 'cpf', 'documento': 'cpf',
    'rg': 'rg', 'identidade': 'rg',
    'data de nascimento': 'birth_date', 'nascimento': 'birth_date',
    'dt nascimento': 'birth_date', 'data nascimento': 'birth_date', 'aniversario': 'birth_date',
    'genero': 'gender', 'sexo': 'gender',
    'profissao': 'profession', 'ocupacao': 'profession',
    'nacionalidade': 'nationality',
    'estrangeiro': 'is_foreign', 'estrangeiro?': 'is_foreign', 'e estrangeiro': 'is_foreign',
    'telefone': 'phone1', 'telefone 1': 'phone1', 'fone': 'phone1', 'telefone fixo': 'phone1',
    'telefone 2': 'phone2',
    'celular': 'mobile', 'whatsapp': 'mobile', 'telemovel': 'mobile',
    'passaporte': 'passport', 'numero do passaporte': 'passport',
    'validade do passaporte': 'passport_expiry', 'validade passaporte': 'passport_expiry',
    'observacoes': 'notes', 'observacao': 'notes', 'obs': 'notes',
}

CAMPOS_TEXTO = ['full_name', 'rg', 'gender', 'profession', 'nationality',
                'phone1', 'phone2', 'mobile', 'passport', 'notes']

SIM = {'sim', 's', 'yes', 'y', 'true', '1', 'x', 'estrangeiro'}


def texto_do_html(html):
    """A observação vira TEXTO no CSV.

    O campo é escrito no editor do sistema e guarda HTML; uma planilha com
    `<p>` e `&nbsp;` no meio não serve para ninguém. Mesma regra do front
    (`utils/textoDoHtml.js`): tag vira espaço, entidade comum volta a ser
    caractere, espaço sobrando some."""
    import html as _html
    import re
    texto = re.sub(r'<[^>]*>', ' ', str(html or ''))
    return re.sub(r'\s+', ' ', _html.unescape(texto)).strip()


def _cortar(s, n):
    return (s or '')[:n]


def parse_datas(raw):
    """Aceita dd/mm/aaaa, aaaa-mm-dd e o serial de data do Excel.

    O serial existe porque o Excel converte data em número ao salvar em CSV:
    45.000 é 2023-03-15, não um ano. Sem tratar isso, a data vira erro ou, pior,
    entra errada."""
    s = (raw or '').strip()
    if not s:
        return None, ''
    if re.fullmatch(r'\d{4,6}', s):          # serial do Excel
        try:
            base = datetime(1899, 12, 30)
            return (base + timezone.timedelta(days=int(s))).date(), ''
        except Exception:
            return None, 'data inválida'
    for formato in ('%d/%m/%Y', '%Y-%m-%d', '%d-%m-%Y', '%d/%m/%y'):
        try:
            return datetime.strptime(s, formato).date(), ''
        except ValueError:
            continue
    return None, 'data inválida (use dd/mm/aaaa)'


def normalize_row(raw):
    """Linha crua → dict normalizado + avisos. Não toca no banco."""
    n = {c: '' for c, _ in CANON_COLUMNS}
    avisos = []

    for campo in CAMPOS_TEXTO:
        n[campo] = _cortar((raw.get(campo) or '').strip(), 200)

    n['email'] = (raw.get('email') or '').strip().lower()
    if n['email'] and '@' not in n['email']:
        avisos.append('e-mail sem "@" — será ignorado.')
        n['email'] = ''

    cpf_cru = only_digits(raw.get('cpf') or '')
    if cpf_cru:
        if validate_cpf(cpf_cru):
            n['cpf'] = cpf_cru
        else:
            avisos.append('CPF inválido — será ignorado.')

    n['birth_date'], erro_data = parse_datas(raw.get('birth_date'))
    if erro_data:
        avisos.append(f'Nascimento: {erro_data}.')
    n['passport_expiry'], erro_val = parse_datas(raw.get('passport_expiry'))
    if erro_val:
        avisos.append(f'Validade do passaporte: {erro_val}.')

    n['is_foreign'] = fold(raw.get('is_foreign') or '') in SIM
    # A NACIONALIDADE VEM DA PLANILHA, OU NÃO VEM (Fred, 24/09/2026). Quem não
    # marcou "estrangeiro" ganhava 'BRASILEIRA' de brinde — e era esse palpite
    # que fazia a ficha importada abrir com a identidade meio preenchida por
    # ninguém. Coluna em branco entra em branco, e a tela cobra depois.
    return n, avisos


def analyze_rows(raw_rows):
    """Diz o que vai acontecer com cada linha, SEM gravar nada.

    Devolve (results, counts). Cada result traz a ação ('new' | 'update' |
    'duplicate' | 'error'), o que casou e por quê — é o que a tela desenha."""
    # Índices em memória: com 5.000 linhas, uma consulta por linha seria
    # 15.000 idas ao banco.
    por_cpf, por_email, por_nome_data = {}, {}, {}
    for pk, cpf, email, nome, nasc in Passenger.objects.filter(is_deleted=False).values_list(
            'pk', 'cpf', 'email', 'full_name', 'birth_date'):
        if cpf:
            por_cpf.setdefault(only_digits(cpf), pk)
        if email:
            por_email.setdefault(email.strip().lower(), pk)
        if nome and nasc:
            por_nome_data.setdefault((fold(nome), nasc), pk)

    vistos_cpf, vistos_email, vistos_nome = set(), set(), set()
    results = []
    counts = {'total': 0, 'new': 0, 'update': 0, 'duplicate': 0, 'error': 0}

    for i, raw in enumerate(raw_rows, start=1):
        counts['total'] += 1
        n, avisos = normalize_row(raw)
        erros = []

        if raw.get('_ncols'):
            achou, esperado = raw['_ncols']
            erros.append(f'A linha tem {achou} colunas e o cabeçalho tem {esperado} — '
                         'os valores ficariam trocados de campo.')
        if not n['full_name']:
            erros.append('Sem nome — é o mínimo para cadastrar alguém.')

        acao, casou_com, casou_por = 'new', None, ''
        if not erros:
            chave_nome = (fold(n['full_name']), n['birth_date']) if n['birth_date'] else None
            if n['cpf'] and n['cpf'] in por_cpf:
                acao, casou_com, casou_por = 'update', por_cpf[n['cpf']], 'CPF'
            elif n['email'] and n['email'] in por_email:
                acao, casou_com, casou_por = 'update', por_email[n['email']], 'e-mail'
            elif chave_nome and chave_nome in por_nome_data:
                acao, casou_com, casou_por = 'update', por_nome_data[chave_nome], 'nome + nascimento'
            # Repetido DENTRO do próprio arquivo (não no banco).
            elif ((n['cpf'] and n['cpf'] in vistos_cpf)
                  or (n['email'] and n['email'] in vistos_email)
                  or (chave_nome and chave_nome in vistos_nome)):
                acao = 'duplicate'
                avisos.append('Já aparece antes neste mesmo arquivo.')

            if n['cpf']:
                vistos_cpf.add(n['cpf'])
            if n['email']:
                vistos_email.add(n['email'])
            if chave_nome:
                vistos_nome.add(chave_nome)

        if erros:
            acao = 'error'
        counts[acao] += 1
        results.append({
            'line': i, 'raw': raw, 'normalized': n, 'action': acao,
            'existing_id': casou_com, 'matched_by': casou_por,
            'errors': erros, 'warnings': avisos,
        })
    return results, counts


EDITAVEIS = ['full_name', 'email', 'cpf', 'rg', 'birth_date', 'gender', 'profession',
             'nationality', 'is_foreign', 'phone1', 'phone2', 'mobile', 'passport',
             'passport_expiry', 'notes']


def motivo_da_trava(erro, n):
    """A frase da linha que bateu numa trava do banco — em vez do texto cru do
    Postgres/SQLite, o que a pessoa precisa corrigir na planilha."""
    texto = str(erro).lower()
    if 'email' in texto and n.get('email'):
        return (f'O e-mail {n["email"]} já pertence a outro passageiro (ativo ou na lixeira). '
                'Corrija o e-mail ou deixe em branco.')
    if 'cpf' in texto and n.get('cpf'):
        return f'O CPF {n["cpf"]} já pertence a outro passageiro.'
    return 'Não foi possível gravar esta linha: ela repete um dado único de outro passageiro.'


def apply_rows(raw_rows, mode, user, progress=None):
    """Aplica a importação. mode ∈ {'create','upsert','all','delete'} — mesma
    semântica de agências (ver agencies/importer.py), inclusive a gravação em
    LOTES (é o commit de cada lote que faz as linhas aparecerem na tela durante
    o trabalho) e o uso da LIXEIRA nos modos que apagam.
    """
    POR_LOTE = 200
    lote = [None]

    def abrir_lote():
        if lote[0] is None:
            lote[0] = transaction.atomic()
            lote[0].__enter__()

    def fechar_lote(erro=None):
        if lote[0] is not None:
            ctx, lote[0] = lote[0], None
            ctx.__exit__(type(erro) if erro else None, erro, None)

    tocados = set()
    results, _counts = analyze_rows(raw_rows)
    summary = {'total': len(results), 'created': 0, 'updated': 0, 'deleted': 0,
               'skipped': 0, 'duplicated': 0, 'errors': 0, 'error_rows': []}

    total = len(results)
    if progress:
        progress(0, total or 1)

    def gravar(r, n, acao):
        """Grava UMA linha. Roda dentro de um savepoint (ver o laço): um erro
        de banco aqui desfaz só esta linha, e não a importação inteira."""
        if mode == 'delete':
            if acao != 'update':
                summary['skipped'] += 1
                return
            obj = Passenger.objects.filter(pk=r['existing_id'], is_deleted=False).first()
            if not obj:
                summary['skipped'] += 1
                return
            obj.is_deleted = True
            obj.deleted_at = timezone.now()
            obj.save(update_fields=['is_deleted', 'deleted_at'])
            summary['deleted'] += 1
            return

        if acao == 'update':
            if mode not in ('upsert', 'all'):
                summary['skipped'] += 1
                return
            obj = Passenger.objects.filter(pk=r['existing_id'], is_deleted=False).first()
            if not obj:
                obj = Passenger()
            for campo in EDITAVEIS:
                valor = n[campo]
                # Campo vazio na planilha NÃO apaga o que já está cadastrado:
                # quem exporta, edita uma coluna e reimporta não deve perder
                # o resto do cadastro.
                if valor in ('', None) and campo != 'is_foreign':
                    continue
                setattr(obj, campo, valor)
            obj.save()
            tocados.add(obj.pk)
            summary['updated'] += 1
            return

        if acao == 'duplicate' and mode == 'create':
            summary['duplicated'] += 1
            summary['skipped'] += 1
            return

        # LINHA REPETIDA NO MESMO ARQUIVO NÃO VIRA A SEGUNDA FICHA. Fora
        # do modo `create`, a linha marcada como 'duplicate' caía aqui e
        # era CRIADA — um cadastro novo com o CPF de quem acabou de entrar,
        # que é exatamente o que o índice único do banco proíbe hoje
        # (`passengers/cpf_unico.py`). Ela passa a ATUALIZAR quem já entrou
        # por este mesmo CPF; sem CPF (repetida por e-mail ou nome), segue
        # o caminho de antes.
        cpf_canon = canonico(n['cpf']) if n['cpf'] else ''
        if cpf_canon:
            ja = Passenger.objects.filter(cpf=cpf_canon, is_deleted=False).first()
            if ja is not None:
                for campo in EDITAVEIS:
                    valor = n[campo]
                    if valor in ('', None) and campo != 'is_foreign':
                        continue
                    setattr(ja, campo, valor)
                ja.save()
                tocados.add(ja.pk)
                summary['updated'] += 1
                if acao == 'duplicate':
                    summary['duplicated'] += 1
                return

        obj = Passenger(**{c: n[c] for c in EDITAVEIS})
        obj.save()
        tocados.add(obj.pk)
        summary['created'] += 1
        if acao == 'duplicate':
            summary['duplicated'] += 1

    try:
        for indice, r in enumerate(results, start=1):
            if (indice - 1) % POR_LOTE == 0:
                fechar_lote()
            abrir_lote()
            if progress and (indice % 20 == 0 or indice == total):
                progress(indice, total)

            n, acao = r['normalized'], r['action']
            if acao == 'error':
                summary['errors'] += 1
                summary['error_rows'].append({'line': r['line'], 'name': n.get('full_name', ''),
                                              'errors': r['errors']})
                continue

            # UMA LINHA RUIM NÃO DERRUBA AS OUTRAS (29/09). O e-mail do passageiro
            # é único no banco — inclusive contra quem está na LIXEIRA —, e a
            # importação só tratava o CPF repetido: uma linha com o e-mail de
            # outro cadastro estourava o IntegrityError e o job inteiro falhava
            # ("Erro: Importando 161 passageiros… UNIQUE constraint failed").
            # Agora cada linha grava num savepoint; a que bate na trava vira
            # erro dela, com o motivo, e as demais seguem.
            try:
                with transaction.atomic():
                    gravar(r, n, acao)
            except IntegrityError as e:
                summary['errors'] += 1
                summary['error_rows'].append({'line': r['line'], 'name': n.get('full_name', ''),
                                              'errors': [motivo_da_trava(e, n)]})

        fechar_lote()

        # 'all' (substituir lista): quem não veio no arquivo vai para a lixeira.
        if mode == 'all':
            sobrando = list(Passenger.objects.filter(is_deleted=False)
                            .exclude(pk__in=tocados).values_list('pk', flat=True))
            for i in range(0, len(sobrando), POR_LOTE):
                with transaction.atomic():
                    for pk in sobrando[i:i + POR_LOTE]:
                        obj = Passenger.objects.filter(pk=pk, is_deleted=False).first()
                        if not obj:
                            continue
                        obj.is_deleted = True
                        obj.deleted_at = timezone.now()
                        obj.save(update_fields=['is_deleted', 'deleted_at'])
                        summary['deleted'] += 1
                if progress:
                    progress(total + min(i + POR_LOTE, len(sobrando)), total + len(sobrando))
    except Exception as e:
        fechar_lote(e)
        raise

    return summary


def ler_csv(data):
    """bytes → (rows, mapping) com os cabeçalhos de passageiro."""
    return parse_csv_bytes(
        data, HEADER_ALIASES, obrigatorias=('full_name',),
        erro_obrigatorias='Coluna "Nome completo" não encontrada no arquivo.')


def escrever_csv(passageiros):
    """Passageiros → CSV no MESMO formato do modelo de importação."""
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=';')
    w.writerow([rotulo for _campo, rotulo in CANON_COLUMNS])
    for p in passageiros:
        w.writerow([
            p.full_name,
            p.email or '',
            format_cpf(only_digits(p.cpf)) if p.cpf else '',
            p.rg,
            p.birth_date.strftime('%d/%m/%Y') if p.birth_date else '',
            p.gender,
            p.profession,
            p.nationality,
            'Sim' if p.is_foreign else 'Não',
            p.phone1,
            p.mobile,
            p.passport,
            p.passport_expiry.strftime('%d/%m/%Y') if p.passport_expiry else '',
            texto_do_html(p.notes),
        ])
    return buf.getvalue()
