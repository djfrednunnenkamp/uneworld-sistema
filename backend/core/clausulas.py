"""CLÁUSULA DO CADASTRO, TEXTO DAQUI.

O roteiro marca cláusulas do cadastro (Configurações › Cláusulas de contrato) e
pode, na aba Regras, trocar o texto de uma delas **só para si** — sem tocar no
cadastro, que vale para todos os outros roteiros e contratos.

O texto trocado mora no mesmo `custom_clauses` das cláusulas escritas à mão, com
uma marca a mais: ``override_of`` = o id da cadastrada que ela substitui aqui. A
regra continua sendo a MESMA (o id segue marcado em `clauses`, desmarcá-lo
continua tirando ela do contrato) — só o texto é daqui.

Quem lê cláusula precisa resolver isso num lugar só, senão a mesma regra sai
duas vezes: uma pelo id marcado e outra como personalizada. É o que esta função
faz para o `clauses_data` que o PDF e a revisão consomem. O par dela no front é
`Uni_Front/src/utils/clausulasDoRoteiro.js`.
"""


def _chave(v):
    """A chave é sempre TEXTO: convivem o id numérico do cadastro e o uid da
    cláusula escrita só para o roteiro ("c_ab12")."""
    return str(v if v is not None else '').strip()


def resolver_clausulas(clausulas, custom_clauses, uids_condicionais=()):
    """Lista única de cláusulas: as cadastradas (já com o texto trocado aqui,
    quando houver) seguidas das escritas à mão.

    `clausulas` é o iterável de ContractClause marcados; `custom_clauses` é a
    lista JSON. Edição de cláusula NÃO marcada é ignorada — ela só vale se a
    cláusula entrar no contrato.

    `uids_condicionais` são as cláusulas escritas para um caso específico (hoje,
    os slots de transporte: "com o aéreo" / "sem o aéreo"). Elas ficam FORA desta
    lista: valem para parte dos contratos, e esta lista vale para todos — entrar
    aqui seria cobrar do cliente uma regra que não é a dele.
    """
    reservados = {_chave(u) for u in (uids_condicionais or []) if _chave(u)}
    edicoes, proprias = {}, []
    for cc in (custom_clauses or []):
        if not isinstance(cc, dict):
            continue
        alvo = _chave(cc.get('override_of'))
        if alvo:
            edicoes.setdefault(alvo, cc)          # uma por cláusula: a 1ª vale
        elif _chave(cc.get('uid')) in reservados:
            continue                              # é de um caso só; entra por lá
        elif cc.get('name') or cc.get('content'):
            proprias.append(cc)

    data = []
    for c in clausulas:
        ed = edicoes.get(_chave(c.id))
        if ed is None:
            data.append({'id': c.id, 'name': c.name, 'content': c.content})
        else:
            data.append({'id': c.id,
                         'name': (ed.get('name') or '').strip() or c.name,
                         'content': ed.get('content') or '',
                         'edited_here': True})
    for cc in proprias:
        data.append({'id': None, 'name': cc.get('name') or '',
                     'content': cc.get('content') or '', 'custom': True})
    return data


# ── Cláusula que depende do transporte ──────────────────────────────────────
# Os quatro casos possíveis. Dois por transporte, porque o mesmo roteiro é
# vendido com e sem ele: quem compra o aéreo junto e quem chega por conta
# própria assinam regras diferentes.
SLOTS_DE_TRANSPORTE = ('aereo_com', 'aereo_sem', 'rodoviario_com', 'rodoviario_sem')

ROTULOS_DE_TRANSPORTE = {
    'aereo_com':      'Com o aéreo incluído',
    'aereo_sem':      'Sem o aéreo (passageiro chega por conta)',
    'rodoviario_com': 'Com o rodoviário incluído',
    'rodoviario_sem': 'Sem o rodoviário (passageiro chega por conta)',
}


def resolver_clausulas_de_transporte(escolhas, clausulas_do_cadastro, custom_clauses):
    """Resolve {slot: identidade} nos textos de verdade.

    `escolhas` é o `transport_clauses` do roteiro; a identidade segue a mesma
    convenção do vínculo de cláusula do opcional — número = cláusula do cadastro,
    'c_xxxx' = cláusula escrita só para este roteiro. Identidade que não existe
    mais (cláusula apagada) some da resposta: vínculo para o nada não vira linha
    sem nome no contrato.
    """
    if not isinstance(escolhas, dict):
        return {}
    por_id = {_chave(c.id): c for c in (clausulas_do_cadastro or [])}
    por_uid = {}
    for cc in (custom_clauses or []):
        if isinstance(cc, dict) and cc.get('uid'):
            por_uid[_chave(cc['uid'])] = cc
    out = {}
    for slot in SLOTS_DE_TRANSPORTE:
        k = _chave(escolhas.get(slot))
        if not k:
            continue
        if k in por_id:
            c = por_id[k]
            out[slot] = {'id': c.id, 'uid': '', 'name': c.name, 'content': c.content}
        elif k in por_uid:
            cc = por_uid[k]
            out[slot] = {'id': None, 'uid': cc.get('uid', ''),
                         'name': cc.get('name') or '', 'content': cc.get('content') or ''}
    return out
