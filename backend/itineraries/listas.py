"""Mesclar a lista de um TEMPLATE com a lista de um roteiro.

Espelha `Uni_Front/src/utils/listaInclusos.js`: a lista é HTML (`<li>`), cada
item pode dizer onde entra (`data-pos="rodape"`), quem veio do template fica
marcado (`data-tpl="1"`) e o opcional pode carregar as cláusulas de contrato
dele (`data-cls`). Aplicar o template não substitui a lista do roteiro —
os itens dele entram em cima e no rodapé, e o que o roteiro escreveu fica no
meio. Reaplicar troca só os marcados.

Existe em Python porque o vínculo vivo é reaplicado no servidor
(`ItineraryFieldTemplate.apply_to_linked`), e as duas pontas precisam produzir
exatamente o mesmo HTML.
"""
import re

RE_ITEM = re.compile(r'<li\b([^>]*)>(.*?)</li>', re.I | re.S)
RE_ID = re.compile(r'data-id\s*=\s*["\']([^"\']+)["\']', re.I)
RE_QTD = re.compile(r'data-qtd\s*=\s*["\']?(\d+)["\']?', re.I)
RE_POS = re.compile(r'data-pos\s*=\s*["\']([^"\']+)["\']', re.I)
RE_TPL = re.compile(r'data-tpl\s*=\s*["\']?1["\']?', re.I)
# Cláusulas de contrato presas ao item (só nos Opcionais) — ver
# `Uni_Front/src/utils/clausulasDoOpcional.js`. Elas viajam com o item, então a
# mescla precisa devolvê-las: reaplicar o template não pode desanexar o que a
# pessoa ligou ao adicional.
RE_CLS = re.compile(r'data-cls\s*=\s*["\']([^"\']*)["\']', re.I)
RE_TAGS = re.compile(r'<[^>]*>')
# Os itens do template que ESTE roteiro tirou. Vive na <ul> porque é memória do
# que não está mais na lista — ver `aplicarEdicaoDaLista` no front.
RE_TPL_OFF = re.compile(r'<ul\b[^>]*\bdata-tpl-off\s*=\s*["\']([^"\']*)["\']', re.I)


class _Vazio:
    """Casamento que não achou nada — evita repetir a busca três vezes."""
    def group(self, _n):
        return ''


_VAZIO = _Vazio()

# Campos do roteiro que são lista (os mesmos do front).
CAMPOS_DE_LISTA = {'included', 'not_included', 'optionals'}


def ler_lista(html):
    itens = []
    for attrs, corpo in RE_ITEM.findall(html or ''):
        itens.append({
            'id': (RE_ID.search(attrs).group(1) if RE_ID.search(attrs) else ''),
            'qtd': int(RE_QTD.search(attrs).group(1)) if RE_QTD.search(attrs) else 1,
            'pos': 'rodape' if (RE_POS.search(attrs) or _VAZIO).group(1) == 'rodape' else 'topo',
            'do_template': bool(RE_TPL.search(attrs)),
            'clausulas': [c.strip() for c in (RE_CLS.search(attrs) or _VAZIO).group(1).split(',') if c.strip()],
            'html': corpo.strip(),
        })
    return itens


def ler_dispensados(html):
    """Ids dos itens do template que este roteiro tirou."""
    m = RE_TPL_OFF.search(html or '')
    return [s.strip() for s in m.group(1).split(',') if s.strip()] if m else []


def escrever_lista(itens, dispensados=None):
    vivos = [i for i in itens if RE_TAGS.sub('', i['html']).strip()]
    if not vivos:
        return ''
    # Ordem alfabética: o front escreve a mesma lista, e ordem diferente seria
    # HTML diferente — o roteiro acenderia "pendente" sem ninguém ter mexido.
    fora = sorted({s for s in (str(x).strip() for x in (dispensados or [])) if s})
    linhas = []
    for i in vivos:
        attrs = [f'data-id="{i["id"]}"']
        if i.get('qtd', 1) > 1:
            attrs.append(f'data-qtd="{i["qtd"]}"')
        if i.get('pos') == 'rodape':
            attrs.append('data-pos="rodape"')
        if i.get('clausulas'):
            attrs.append(f'data-cls="{",".join(str(c) for c in i["clausulas"])}"')
        if i.get('do_template'):
            attrs.append('data-tpl="1"')
        linhas.append(f'<li {" ".join(attrs)}>{i["html"]}</li>')
    abre = f'<ul data-tpl-off="{",".join(fora)}">' if fora else '<ul>'
    return abre + ''.join(linhas) + '</ul>'


def mesclar_com_template(atual_html, template_html):
    """Itens do template em cima e no rodapé; o do roteiro, no meio.

    Não volta o que o roteiro já resolveu: o item do template que ele REESCREVEU
    (virou dele, com o mesmo id) nem o que ele TIROU. Sem isso, a primeira
    mudança no template desfazia as duas coisas — a reescrita virava item
    repetido e o tirado reaparecia.
    """
    proprios = [i for i in ler_lista(atual_html) if not i['do_template']]
    meus = {i['id'] for i in proprios if i['id']}
    fora = set(ler_dispensados(atual_html))
    do_tpl = [{**i, 'do_template': True} for i in ler_lista(template_html)
              if not (i['id'] and (i['id'] in meus or i['id'] in fora))]
    return escrever_lista(
        [i for i in do_tpl if i['pos'] != 'rodape'] + proprios
        + [i for i in do_tpl if i['pos'] == 'rodape'], fora)
