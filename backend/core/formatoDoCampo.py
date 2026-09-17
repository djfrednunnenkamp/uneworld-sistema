"""COMO CADA CAMPO DE DOCUMENTO SE COMPORTA AO SER DIGITADO.

Um número de passaporte é "AB123456" — maiúsculo, sem espaço. Um RG é só
dígitos e pontuação. Um nome de mãe é texto livre, do jeito que a pessoa
escreve. Sem dizer isso em lugar nenhum, o mesmo campo chegava de dez jeitos
diferentes: "ab 123 456", "Ab123456 ", "12.345.678-9" e "123456789" convivendo
na mesma coluna — e quem confere do lado de cá tinha de normalizar de cabeça.

Agora cada campo de texto do tipo de documento diz três coisas: que CARACTERES
aceita, se aceita ESPAÇO e em que CAIXA grava. A regra é aplicada enquanto a
pessoa digita (para ela ver o que está acontecendo) e de novo NO SERVIDOR ao
gravar — a página do link está fora do sistema, e regra que só existe na tela
não é regra.

Limpar, e não recusar: quem cola "12.345.678-9" num campo só de dígitos fica com
"123456789" em vez de um erro em vermelho. O que se perde ali é pontuação que o
próprio campo disse não querer.
"""
import re

# O que o campo aceita além de espaço e pontuação.
CHARSETS = [
    ('livre', 'Como digitar'),
    ('letras', 'Só letras'),
    ('numeros', 'Só números'),
    ('alfanumerico', 'Letras e números (sem pontuação)'),
]
CAIXAS = [
    ('livre', 'Como digitar'),
    ('upper', 'TUDO MAIÚSCULO'),
    ('lower', 'tudo minúsculo'),
]

# Letras com acento contam como letra (José, Ñuñoa) — por isso a faixa À-ÿ.
_SO_LETRAS = re.compile(r'[^A-Za-zÀ-ÿ ]')
_SO_NUMEROS = re.compile(r'[^0-9 ]')
_SO_ALFANUM = re.compile(r'[^A-Za-z0-9À-ÿ ]')


def aplicar_formato(texto, charset='livre', permite_espaco=True, caixa='livre'):
    """O texto como o campo o quer. Nunca levanta erro: limpa e devolve."""
    s = '' if texto is None else str(texto)
    if charset == 'letras':
        s = _SO_LETRAS.sub('', s)
    elif charset == 'numeros':
        s = _SO_NUMEROS.sub('', s)
    elif charset == 'alfanumerico':
        s = _SO_ALFANUM.sub('', s)
    if not permite_espaco:
        # Sem espaço: os que já existiam somem (não viram "_" nem "-").
        s = re.sub(r'\s+', '', s)
    else:
        # Com espaço: espaços repetidos viram um só, e as pontas não contam.
        s = re.sub(r'[ \t]{2,}', ' ', s).strip()
    if caixa == 'upper':
        s = s.upper()
    elif caixa == 'lower':
        s = s.lower()
    return s


def formato_do_campo(campo):
    """A regra de um `CustomDocField`, pronta para `aplicar_formato`."""
    return {
        'charset': getattr(campo, 'charset', 'livre') or 'livre',
        'permite_espaco': bool(getattr(campo, 'allow_spaces', True)),
        'caixa': getattr(campo, 'text_case', 'livre') or 'livre',
    }


# ── O DESENHO DO CAMPO ──────────────────────────────────────────────────────
# "Dois números, um espaço (ou nada), depois só número." As regras de cima dizem
# o que o campo aceita; o desenho diz a FORMA dele. É uma lista de pedaços, na
# ordem: cada um diz o que aceita (número, letra, letra ou número, espaço, texto
# fixo) e quantos (exatamente N, de N a M, ou "o resto" — `max: "livre"`).
# Lista vazia = campo sem desenho, que é como todo campo nasce.
#
# O espelho desta régua é `utils/formatoDoCampo.js`: os dois montam a MESMA
# expressão, senão a tela aceita o que o servidor recusa (ou pior, o contrário).
_CLASSE = {
    'digito': '[0-9]',
    'letra': '[A-Za-zÀ-ÿ]',
    'alfanumerico': '[A-Za-z0-9À-ÿ]',
    'espaco': '[ ]',
    'qualquer': '.',
}


def _limites(p):
    try:
        minimo = max(0, int(p.get('min', 1) or 0))
    except (TypeError, ValueError):
        minimo = 0
    bruto = p.get('max', minimo)
    if bruto == 'livre':
        return minimo, None
    try:
        maximo = max(minimo, int(bruto if bruto not in (None, '') else minimo))
    except (TypeError, ValueError):
        maximo = minimo
    return minimo, maximo


def regex_do_padrao(pedacos):
    partes = []
    for p in (pedacos or []):
        if not isinstance(p, dict):
            continue
        minimo, maximo = _limites(p)
        tipo = p.get('tipo')
        base = f"(?:{re.escape(str(p.get('texto') or ''))})" if tipo == 'fixo' else _CLASSE.get(tipo, '.')
        if maximo is None:
            partes.append(f'{base}{{{minimo},}}')
        elif minimo == maximo:
            partes.append(f'{base}{{{minimo}}}')
        else:
            partes.append(f'{base}{{{minimo},{maximo}}}')
    return re.compile('^' + ''.join(partes) + '$')


def serve_no_padrao(texto, pedacos):
    """O texto cabe no desenho? Vazio não é problema daqui — quem cuida de
    obrigatório é o "Obrigatório" do campo."""
    if not pedacos:
        return True
    s = '' if texto is None else str(texto)
    if not s:
        return True
    return bool(regex_do_padrao(pedacos).match(s))


def tamanho_do_padrao(pedacos):
    """Quantos caracteres o desenho permite no máximo (None = sem teto)."""
    if not pedacos:
        return None
    total = 0
    for p in pedacos:
        if not isinstance(p, dict):
            continue
        _, maximo = _limites(p)
        if maximo is None:
            return None
        total += maximo * (len(str(p.get('texto') or '')) if p.get('tipo') == 'fixo' else 1)
    return total
