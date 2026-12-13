"""Sanitização de HTML rico salvo pelo editor (cláusulas de contrato, textos de
roteiro e termos) — anti-XSS (A-12).

O frontend usa um editor rico e precisa manter formatação básica (negrito,
listas, títulos, links), então texto puro não basta. Em vez disso, aplicamos uma
ALLOWLIST restrita com bleach ANTES de salvar: o que chega ao banco (e depois ao
PDF/preview) já está limpo. Bloqueia <script>, handlers on*, <iframe>/<object>/
<embed>/<style> e URLs javascript:. O atributo `style` passa, mas SÓ com cor de
texto e cor de fundo (ver `EstiloSeguro`) — é o que a barra de seleção e o
marca-texto gravam, e sem isso a cor escolhida sumia ao salvar."""
import re

import bleach

# Só tags de formatação — nada que carregue/execute recurso.
ALLOWED_TAGS = [
    'p', 'br', 'div', 'span', 'strong', 'b', 'em', 'i', 'u', 's', 'strike',
    'ul', 'ol', 'li', 'blockquote', 'a', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6',
    'table', 'thead', 'tbody', 'tr', 'th', 'td', 'hr', 'sub', 'sup', 'pre', 'code',
    'mark',
]

# Atributos de DADO da nossa marcação. Eles não executam nada — quem lê é o
# JavaScript do sistema —, mas são a IDENTIDADE do que está escrito:
#
#   data-id   item de lista (Incluso/Não incluso/Opcionais)
#   data-qtd  quantidade do item ("2× Almoço")
#   data-pos  onde o item do template entra (topo/rodapé)
#   data-tpl  veio do template — é o que permite reaplicar sem apagar o do roteiro
#   data-cls  cláusulas de contrato presas ao opcional
#   data-inc  trecho do Roteiro Dia a Dia anexado a um item da lista
#   data-tpl-off  (na <ul>) os itens do template que ESTE roteiro tirou — sem
#             ele, o item tirado voltaria na próxima mudança do template
#
# Sem eles na lista, salvar o roteiro APAGAVA em silêncio tudo isso: o item
# perdia o id (e os trechos do Dia a Dia viravam texto azul que não desvincula),
# a quantidade voltava a 1, o item do template deixava de ser reconhecido como
# tal e as cláusulas do opcional sumiam. O bleach remove todo atributo fora da
# lista, então era preciso dizer o nome de cada um.
DATA_ATTRS = ['data-id', 'data-qtd', 'data-pos', 'data-tpl', 'data-tpl-off', 'data-cls', 'data-inc']

# Atributos mínimos. Sem 'on*' (handlers). O 'style' entra filtrado pelo
# EstiloSeguro — cor e fundo, nada mais.
ALLOWED_ATTRS = {
    '*': ['class', 'style', *DATA_ATTRS],
    'a': ['href', 'title'],
}


class EstiloSeguro:
    """Filtro de CSS embutido: passa só cor, fundo, tamanho e família da fonte.

    O editor grava a cor do texto e o marca-texto como `style` no <span>; sem
    isto o bleach descartava o atributo inteiro e a cor sumia na hora de salvar
    — o usuário pintava, gravava e o texto voltava ao normal.

    Nada de `url(...)`, `expression(...)`, `image-set(...)` ou qualquer valor
    fora do formato de cor: o valor tem de ser hexadecimal, rgb/rgba, hsl/hsla
    ou um nome de cor. É allowlist dos dois lados (propriedade E valor), então
    propriedade nova só entra aqui de propósito.

    A interface (`sanitize_css`) é a que o bleach espera de um `css_sanitizer`.
    """

    COR = re.compile(
        r'^(#[0-9a-fA-F]{3,8}'
        r'|rgba?\([\d\s.,%]+\)'
        r'|hsla?\([\d\s.,%deg]+\)'
        r'|[a-zA-Z]{3,20})$'
    )
    # Tamanho: número + unidade de comprimento (14px, 1.2em, 120%). Sem `calc()`,
    # sem `var()` — nada que dependa de contexto ou que possa carregar recurso.
    TAMANHO = re.compile(r'^\d{1,4}(\.\d{1,3})?(px|pt|em|rem|%)$')
    # Família: nomes de fonte, aspas e vírgulas. Um `url(` não passa por aqui.
    FAMILIA = re.compile(r'^[\w\s,\'"\-]{1,120}$')
    # Alinhamento e recuo: o que os botões da barra gravam, e só isso.
    ALINHAMENTO = re.compile(r'^(left|right|center|justify|start|end)$')
    # Margem: o recuo do navegador sai como atalho ("0 0 0 40px"). Até quatro
    # valores, cada um zero ou um comprimento — nada de `auto`, `calc()`, `var()`.
    _MEDIDA = r'(0|\d{1,4}(\.\d{1,3})?(px|pt|em|rem|%))'
    MARGEM = re.compile(rf'^{_MEDIDA}( {_MEDIDA}){{0,3}}$')

    PROPRIEDADES = {
        'color': COR,
        'background-color': COR,
        'font-size': TAMANHO,
        'font-family': FAMILIA,
        'text-align': ALINHAMENTO,
        # O recuo do texto é margem à esquerda (é o que o navegador grava ao
        # aumentar/diminuir recuo). Sem ela, centralizar e recuar funcionavam na
        # tela e voltavam ao normal ao salvar.
        'margin': MARGEM,
        'margin-left': TAMANHO,
        'padding-left': TAMANHO,
    }

    # `!important` no fim do valor sai antes da comparação. Tem de ser por
    # TOKEN: `rstrip('!important')` tira letra por letra e comia o fim de
    # qualquer valor terminado nelas — `text-align: center` virava "cente" e
    # `font-size: 14pt` virava "14p", os dois descartados por não casarem.
    IMPORTANTE = re.compile(r'\s*!\s*important\s*$', re.I)

    def sanitize_css(self, style):
        limpo = []
        for parte in (style or '').split(';'):
            prop, sep, valor = parte.partition(':')
            if not sep:
                continue
            prop = prop.strip().lower()
            valor = self.IMPORTANTE.sub('', valor.strip()).strip()
            regra = self.PROPRIEDADES.get(prop)
            if regra and regra.match(valor):
                limpo.append(f'{prop}: {valor}')
        return '; '.join(limpo)

# Só protocolos seguros em href — remove javascript:, data:, etc.
ALLOWED_PROTOCOLS = ['http', 'https', 'mailto', 'tel']


def sanitize_html(html):
    """Devolve o HTML limpo (mesma string se vazia/None). Tags fora da allowlist
    são removidas mantendo o texto interno (strip=True)."""
    if not html:
        return html
    return bleach.clean(
        html,
        tags=ALLOWED_TAGS,
        attributes=ALLOWED_ATTRS,
        protocols=ALLOWED_PROTOCOLS,
        strip=True,
        strip_comments=True,
        css_sanitizer=EstiloSeguro(),
    )


def sanitize_custom_clauses(clauses):
    """Sanitiza o campo `content` de cada cláusula personalizada (lista de dicts
    {name, content}) preservando o resto da estrutura. Usado em contratos e
    roteiros, onde o HTML é digitado inline junto do registro."""
    if not isinstance(clauses, list):
        return clauses
    out = []
    for c in clauses:
        if isinstance(c, dict):
            c = {**c}
            if 'content' in c:
                c['content'] = sanitize_html(c.get('content') or '')
            out.append(c)
        else:
            out.append(c)
    return out
