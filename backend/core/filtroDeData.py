"""A data que chega pela query string de uma listagem (`?de=` / `?ate=`).

Ela ia direto para o ORM (`created_at__date__gte=p['de']`), e o ORM só confere
a data na hora de montar a consulta: `?de=ontem` ou `?de=2026-02-30` estourava
um `ValidationError` do Django — que o DRF não conhece — e a tela recebia 500.
Um filtro digitado errado não é defeito do servidor; é pedido mal formado, e
quem pediu merece saber qual campo e em que formato.
"""
from django.utils.dateparse import parse_date
from rest_framework.exceptions import ValidationError


def data_do_filtro(params, campo):
    """A data do parâmetro `campo`, já como `date`; `None` quando não veio.

    Formato aceito: AAAA-MM-DD, o do `<input type="date">`. Qualquer outra
    coisa — inclusive uma data que não existe — vira 400 com o nome do campo.
    """
    bruto = (params.get(campo) or '').strip()
    if not bruto:
        return None
    try:
        dia = parse_date(bruto)
    except ValueError:
        # Bem formada, mas impossível (30 de fevereiro): `parse_date` levanta.
        dia = None
    if dia is None:
        raise ValidationError({campo: 'Data inválida. Use o formato AAAA-MM-DD.'})
    return dia
