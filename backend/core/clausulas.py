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


def resolver_clausulas(clausulas, custom_clauses):
    """Lista única de cláusulas: as cadastradas (já com o texto trocado aqui,
    quando houver) seguidas das escritas à mão.

    `clausulas` é o iterável de ContractClause marcados; `custom_clauses` é a
    lista JSON. Edição de cláusula NÃO marcada é ignorada — ela só vale se a
    cláusula entrar no contrato.
    """
    edicoes, proprias = {}, []
    for cc in (custom_clauses or []):
        if not isinstance(cc, dict):
            continue
        alvo = _chave(cc.get('override_of'))
        if alvo:
            edicoes.setdefault(alvo, cc)          # uma por cláusula: a 1ª vale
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
