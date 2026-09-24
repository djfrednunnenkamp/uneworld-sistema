"""CADA ITEM DE LISTA DO ROTEIRO TEM UM id — venha ele de onde vier.

As listas do roteiro ("Incluso", "Não incluso", "Opcionais") são um campo de
HTML (`<ul><li>…</li></ul>`), e cada item carrega um `data-id`. O id não é
enfeite: é por ele que

  · um CUSTO da aba Valores › Opcionais aponta para o opcional que ele precifica;
  · um trecho anexado do Dia a Dia encontra o item a que pertence;
  · o contrato sabe qual adicional o passageiro comprou.

Quem escreve pela TELA sempre teve id (o editor gera ao gravar). Quem escreve
DE FORA, não: a importação com IA devolve `<ul><li>` cru, o template antigo
também, e a duplicação copia o que encontrar. O resultado era mudo e difícil de
ligar à causa (Fred, 24/09/2026): o roteiro mostrava dois opcionais na tela e a
aba **Opcionais** dos Valores simplesmente não existia — porque não havia
opcional que um custo pudesse apontar. Bastava criar um item à mão para tudo
aparecer, já que essa gravação dava id a todos, inclusive aos de antes.

Por isso o id é garantido NA GRAVAÇÃO do roteiro, e não em cada porta de
entrada: portas novas vão continuar aparecendo (uma importação de planilha, um
robô, um script de migração), e a promessa "todo item tem id" não pode depender
de cada uma delas lembrar disso.

O RECORTE É FEITO SEM PARSER DE HTML, de propósito: aqui não se interpreta o
documento, só se acrescenta um atributo à etiqueta `<li>` que não o tem. Um
parser reescreveria o HTML inteiro — e o conteúdo do item é texto rico da
pessoa (negrito, cor, link), que não pode voltar diferente de como foi escrito.
"""
from __future__ import annotations

import re
import secrets
import string

#: Os campos de LISTA do roteiro. Os outros (a experiência, seguros, extras) são
#: texto corrido: não têm item, então não têm o que identificar.
CAMPOS_DE_LISTA = ('info_included', 'info_not_included', 'info_optionals')

_ABRE_LI = re.compile(r'<li\b([^>]*)>', re.IGNORECASE)
_TEM_ID = re.compile(r'\bdata-id\s*=\s*["\'][^"\']+["\']', re.IGNORECASE)
_ALFABETO = string.ascii_lowercase + string.digits


def novo_id() -> str:
    """Um id curto, do mesmo feitio do que o front gera (`utils/listaInclusos.js`).

    Curto porque vive dentro do HTML do roteiro; aleatório porque o texto do
    item muda ("Almoço" vira "Almoço em Fenghuang") e a posição também — só o id
    sobrevive aos dois.
    """
    return 'i' + ''.join(secrets.choice(_ALFABETO) for _ in range(7))


def garantir_ids(html: str) -> str:
    """O mesmo HTML, com `data-id` em todo `<li>` que não tinha.

    Não toca em mais nada: item que já tem id mantém o dele (senão o custo
    ligado a ele perderia o alvo a cada gravação), e o conteúdo volta idêntico.
    """
    if not html or '<li' not in html.lower():
        return html or ''

    def acrescentar(m):
        attrs = m.group(1)
        if _TEM_ID.search(attrs):
            return m.group(0)
        return f'<li data-id="{novo_id()}"{attrs}>'

    return _ABRE_LI.sub(acrescentar, html)
