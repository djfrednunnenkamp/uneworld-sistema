"""
Motor de precificação do roteiro (aba "Valores") — FONTE DA VERDADE.

Tudo em Decimal. Converte moedas para a moeda base, aplica taxas/IOF, rateia
custos de grupo, soma custos por pessoa, monta o custo por saída e por
acomodação, aplica margem/markup e arredondamento, e gera a memória de cálculo,
o resumo por categoria, o simulador por quantidade e o ponto de equilíbrio.

Nenhum valor consolidado vem do frontend — ele manda os dados-base e aqui a
gente recalcula.
"""
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation

Q2 = Decimal('0.01')
ZERO = Decimal('0')


def D(v):
    """Decimal seguro (nunca float, nunca NaN/Infinity)."""
    if v is None or v == '':
        return ZERO
    try:
        d = v if isinstance(v, Decimal) else Decimal(str(v))
    except (InvalidOperation, ValueError, TypeError):
        return ZERO
    if not d.is_finite():
        return ZERO
    return d


def q2(v):
    """Arredonda para 2 casas (exibição)."""
    return D(v).quantize(Q2, rounding=ROUND_HALF_UP)


_CAP_NAMES = {1: 'Single', 2: 'Duplo', 3: 'Triplo', 4: 'Quádruplo', 5: 'Quíntuplo'}


def _cap_name(n):
    return _CAP_NAMES.get(n, f'{n} pessoas') if n else '—'


def _cabin_group_label(cabin):
    """Rótulo unificado da cabine no eixo de preços: cabines da mesma categoria
    e capacidade (ex.: Duplo Casal e Duplo Twin) aparecem como uma linha só —
    "Categoria — Duplo". Sem categoria, cai no nome da cabine."""
    if not cabin:
        return None
    cat = (cabin.category or '').strip()
    return f'{cat} — {_cap_name(cabin.capacity)}' if cat else cabin.name


# O arredondamento NÃO é do preço.
#
# `ItineraryPricingConfig.rounding_mode` arredondava o preço final aqui — e era a
# regra errada: o preço do roteiro (e o total do contrato que sai dele) é o que é,
# e mexer nele muda o que a agência vê e o que o cliente assina. O arredondamento
# comercial existe SÓ na montagem do parcelamento do contrato, onde a diferença
# tem para onde ir: a entrada absorve (ver contracts/parcelamento.py).
#
# O passo daquele arredondamento vem do MODELO DE PAGAMENTO
# (config_api.ConfigPaymentPlan.installment_rounding), não daqui.


def split_pax(cfg, base_pax):
    """(pagantes, gratuitos, viajantes) — a regra comercial das gratuidades.

    15 pagantes + 1 gratuito = 16 viajantes, e são os 15 que pagam a viagem dos
    16. Então o custo COBRADO POR VIAJANTE é multiplicado pelo total de
    viajantes e dividido pelos pagantes:

        custo por pagante = custo unitário × viajantes ÷ pagantes

    O custo do GRUPO (ônibus, guia — um valor único para todos) continua sendo
    dividido só pelos pagantes: ele não aumenta porque foi mais uma pessoa.

    `free_mode`:
      • 'absorbed' (padrão) — os pagantes financiam os gratuitos (regra acima);
      • 'excluded' — a gratuidade é cortesia do fornecedor: não gera custo, então
        não entra em conta nenhuma.
    """
    pagantes = int(base_pax or 1) or 1
    if pagantes < 1:
        pagantes = 1
    gratuitos = int(getattr(cfg, 'free_pax', 0) or 0)
    if getattr(cfg, 'free_mode', 'absorbed') != 'absorbed':
        gratuitos = 0
    return pagantes, gratuitos, pagantes + gratuitos


def fator_gratuidade(pagantes, viajantes):
    """viajantes ÷ pagantes (1 quando não há gratuidade)."""
    if pagantes <= 0 or viajantes <= pagantes:
        return Decimal('1')
    return Decimal(viajantes) / Decimal(pagantes)


def _rate_map(itinerary):
    return {cr.currency: D(cr.rate) for cr in itinerary.currency_rates.all()}


def _rate_of(currency, base_cur, rates):
    """(taxa, tem_cotacao). Base ou vazio → 1. Moeda sem cotação → 1 + flag False."""
    if not currency or currency == base_cur:
        return Decimal('1'), True
    r = rates.get(currency)
    if r is None or r <= 0:
        return Decimal('1'), False
    return r, True


def _item_calc(item, base_cur, rates):
    """Calcula, para um item de custo:
      - supplier_amount (moeda do item): valor bruto conforme a base do preço
      - final_item / final_base: com taxas + IOF, na moeda do item e na base
      - per_person_base: custo POR PESSOA na moeda base (pra 'per_person') ou o
        total do grupo na base (pra 'group', dividido depois no rateio)
      - memory: linhas explicando o cálculo
    """
    cur = item.currency or base_cur
    unit = D(item.unit_value)
    qty = D(item.quantity) or Decimal('1')
    nights = Decimal(item.nights or 1)

    # Valor bruto do fornecedor conforme a base do preço.
    if item.basis in ('per_person_night', 'per_room_night'):
        supplier = unit * nights * qty
    else:  # per_person, per_room, block_total
        supplier = unit * qty

    # Taxa única: percentual (sobre o valor do item) ou valor fixo (na moeda do item).
    tax_val = D(item.tax_value)
    if item.tax_kind == 'fixed':
        tax = tax_val
    else:
        tax = supplier * tax_val / Decimal('100')
    final_item = supplier + tax

    # Câmbio manual do item tem prioridade sobre a cotação travada do roteiro.
    if cur != base_cur and item.exchange_rate and D(item.exchange_rate) > 0:
        rate, has_rate = D(item.exchange_rate), True
    else:
        rate, has_rate = _rate_of(cur, base_cur, rates)
    final_base = final_item * rate

    # Total do item na base vira "por pessoa" conforme a base do preço.
    occ = Decimal(item.occupancy or 1) or Decimal('1')
    if item.cost_type == 'group':
        # grupo: final_base é o total do grupo; o rateio acontece fora.
        per_person = None
        group_total = final_base
    else:
        group_total = None
        if item.basis in ('per_room', 'per_room_night'):
            per_person = final_base / occ
        else:  # per_person, per_person_night, block_total (block dividido na consolidação)
            per_person = final_base

    memory = []
    sign = f'{cur} ' if cur != base_cur else ''
    memory.append(f'Valor bruto: {sign}{q2(supplier)}')
    if tax:
        # O nome da taxa entra na memória de cálculo: "Taxa IOF (4%)" diz o que
        # "Taxa (4%)" não dizia.
        nome = (getattr(item, 'tax_name', '') or '').strip()
        titulo = f'Taxa {nome}' if nome else 'Taxa'
        label = (f'{titulo} fixa: {sign}{q2(tax)}' if item.tax_kind == 'fixed'
                 else f'{titulo} ({q2(tax_val)}%): {sign}{q2(tax)}')
        memory.append(label)
    memory.append(f'Custo final: {sign}{q2(final_item)}')
    if cur != base_cur:
        memory.append(f'Convertido ({cur}→{base_cur} × {q2(rate)}): {base_cur} {q2(final_base)}')
    if item.cost_type == 'group':
        memory.append('Tipo: custo do grupo (rateado na consolidação)')
    else:
        if item.basis in ('per_room', 'per_room_night'):
            memory.append(f'Ocupação {occ} → custo por pessoa: {base_cur} {q2(per_person)}')
        else:
            memory.append(f'Custo por pessoa: {base_cur} {q2(per_person)}')

    return {
        'supplier': supplier, 'final_item': final_item, 'final_base': final_base,
        'per_person': per_person, 'group_total': group_total,
        'has_rate': has_rate, 'currency': cur, 'memory': memory,
    }


def ocupacao_do_custo(item):
    """Quantas pessoas dormem no quarto do custo — o divisor do "Por quarto".
    A ocupação escolhida (Duplo = 2); sem ela, a capacidade da própria cabine.
    Mesma regra do front (utils/itineraryPricing.js › ocupacaoDoCusto)."""
    if item.accommodation_capacity:
        return Decimal(item.accommodation_capacity)
    cabine = getattr(item, 'ship_cabin', None) if item.ship_cabin_id else None
    if cabine is not None and getattr(cabine, 'capacity', None):
        return Decimal(cabine.capacity)
    return Decimal('1')


def _group_divisor(item, cfg, base_pax, dep_pax):
    """Divisor do rateio de um custo de grupo."""
    if item.rateio_rule == 'custom':
        return D(item.rateio_qty) or Decimal('1')
    if item.rateio_rule == 'departure':
        d = item.flight_departure_id or item.terrestre_departure_id
        return D(dep_pax.get(d)) or D(base_pax) or Decimal('1')
    if item.rateio_rule == 'none':
        return Decimal('1')
    if item.rateio_rule == 'room':
        return ocupacao_do_custo(item)
    # 'base' e 'accommodation' caem na quantidade-base (accommodation fino fica p/ evolução)
    return D(base_pax) or Decimal('1')


def _valor_opcional_item(item, base_pax, base_cur, rates):
    """Valor POR PESSOA de um custo preso a um opcional (`optional_id`).

    Porta `computeItemBase` (frontend/src/utils/itineraryPricing.js) para o
    servidor, SEM fator de gratuidade de propósito: opcional é vendido à
    parte, quem compra o pacote não paga por ele — quem leva paga o seu (ver
    opcionaisDoRoteiro.js). É por isso que este item nunca entra em `compute()`
    (ver `_entra` acima) e por isso a conta aqui é mais simples que a de lá.

    `rates` é a cotação travada do roteiro (`_rate_map`), a mesma de
    `_item_calc`: sem câmbio manual no item, um passeio lançado em EUR num
    roteiro em USD era somado 1:1 — € 100 viravam US$ 100 no site."""
    unit = D(item.unit_value)
    qty = D(item.quantity) or Decimal('1')
    mult = D(item.nights or 1) if item.basis in ('per_person_night', 'per_room_night') else Decimal('1')
    supplier = unit * qty * mult
    tax_val = D(item.tax_value)
    tax = tax_val if item.tax_kind == 'fixed' else supplier * tax_val / Decimal('100')
    total = supplier + tax
    cur = item.currency or base_cur
    if cur != base_cur:
        # Mesma prioridade de `_item_calc`: câmbio manual do item, senão a
        # cotação travada do roteiro, senão 1 (e `compute()` já avisa da moeda
        # sem cotação nos `warnings` da aba Valores).
        if item.exchange_rate and D(item.exchange_rate) > 0:
            total *= D(item.exchange_rate)
        else:
            total *= _rate_of(cur, base_cur, rates)[0]
    bp = D(base_pax)
    if item.cost_type == 'group':
        if item.rateio_rule == 'none':
            # 'Sem divisão': o valor lançado já é por pessoa.
            return total
        # Rateio personalizado sem quantidade cai na quantidade-base, como o
        # front (`Number(it.rateio_qty) || pagantes`). Antes o divisor vazio
        # zerava o opcional — e o site mostrava o passeio de graça.
        div = (D(item.rateio_qty) or bp) if item.rateio_rule == 'custom' else bp
        return total / div if div > 0 else ZERO
    if item.basis == 'block_total':
        return total / bp if bp > 0 else total
    return total


def optional_values(itinerary):
    """{optional_id: valor por pessoa} e {optional_id: rótulo}, somando os
    custos de cada opcional (aba Valores › Opcionais). Um opcional pode ter
    mais de um custo lançado (o passeio e o traslado até ele) — o valor por
    pessoa é a soma deles. Fonte para o payload do roteiro publicado (a
    vitrine casa pelo mesmo id com o `<li data-id>` de `info_optionals`)."""
    cfg = getattr(itinerary, 'pricing', None)
    base_pax = getattr(cfg, 'base_pax', None) or 15
    base_cur = itinerary.base_currency or 'USD'
    rates = _rate_map(itinerary)
    valores, labels = {}, {}
    for item in itinerary.cost_items.all():
        oid = (item.optional_id or '').strip()
        if not oid:
            continue
        # Custo DESATIVADO fica guardado mas fora da conta — é o que o botão
        # "Ativo" da aba Valores promete, e é o que `compute()` faz com o resto.
        # `included_in_price` NÃO filtra aqui: todo opcional nasce com ele
        # desligado (ValoresTab.jsx), justamente porque não é do preço do
        # pacote — filtrar por ele esvaziaria a lista.
        if not item.is_active:
            continue
        valores[oid] = valores.get(oid, ZERO) + _valor_opcional_item(item, base_pax, base_cur, rates)
        if not labels.get(oid) and (item.optional_label or '').strip():
            labels[oid] = item.optional_label.strip()
    return valores, labels


def compute(itinerary, pax=None):
    """Cálculo consolidado. `pax` sobrescreve a quantidade-base (simulação)."""
    from .models import ItineraryPricingConfig
    cfg = getattr(itinerary, 'pricing', None)
    if cfg is None:
        cfg, _ = ItineraryPricingConfig.garantir(itinerary)

    base_cur = itinerary.base_currency or 'USD'
    rates = _rate_map(itinerary)
    base_pax = int(pax) if pax else int(cfg.base_pax or 1)
    if base_pax < 1:
        base_pax = 1

    departures = list(itinerary.departures.all()) + list(itinerary.terrestre_departures.all())
    dep_pax = {}
    for d in departures:
        dep_pax[d.id] = d.expected_pax
    # também os accommodation_lines (hospedagem por acomodação) já existentes
    accom_lines = list(itinerary.accommodation_lines.select_related('accommodation_type').all())

    # Transporte desativado: os custos dele ficam guardados no banco, mas FORA
    # dos cálculos — como se não existissem. Reativar traz de volta. Vale para
    # navio (has_barco) e trem (has_trem), cada um olhando a cabine que o custo
    # usa: cabine é do veículo, e o veículo desligado não entra no preço.
    ship_on  = bool(getattr(itinerary, 'has_barco', False))
    train_on = bool(getattr(itinerary, 'has_trem', False))
    def _entra(i):
        # Opcional é vendido À PARTE: quem compra o pacote não paga por ele.
        if i.optional_id:
            return False
        if i.ship_cabin_id:
            return train_on if getattr(i.ship_cabin, 'kind', 'navio') == 'trem' else ship_on
        # Sem cabine, quem diz de qual transporte é o custo é a CATEGORIA — o
        # serviço de bordo do navio e o do trem existem sem cabine nenhuma.
        cat = (i.category or '').strip()
        if cat == 'Transporte marítimo':
            return ship_on
        if cat == 'Transporte ferroviário':
            return train_on
        return True
    items = [i for i in itinerary.cost_items.select_related('accommodation_type', 'ship_cabin').all()
             if i.is_active and i.included_in_price and not i.is_fee   # taxas (is_fee) não entram no net
             and _entra(i)]

    # Gratuidades: quem paga é a quantidade-base; os gratuitos viajam por conta
    # dos pagantes (ver split_pax).
    pagantes, gratuitos, viajantes = split_pax(cfg, base_pax)
    fator = fator_gratuidade(pagantes, viajantes)

    warnings = []
    items_out = []
    common_pp = ZERO           # custo comum por pessoa (itens sem saída/acomodação/cabine)
    dep_extra = {}             # id da saída -> custo por pessoa extra
    accom_extra = {}           # id do tipo de acomodação (hotel) -> custo por pessoa extra
    capacity_extra = {}        # capacidade (nº pessoas) -> custo por pessoa extra (todas as acomodações dessa capacidade)
    cabin_extra = {}           # id do tipo de cabine (navio) -> custo por pessoa extra
    accom_name = {}            # id do tipo de acomodação -> nome
    cabin_name = {}            # id do tipo de cabine -> nome
    accom_capacity = {}        # id do tipo de acomodação -> capacidade (nº pessoas)
    cat_totals = {}            # categoria -> total base (por pessoa × base_pax aprox p/ resumo)

    for it in items:
        calc = _item_calc(it, base_cur, rates)
        if not calc['has_rate']:
            warnings.append(f'Item "{it.description}" está em {calc["currency"]} sem cotação no roteiro.')
        # custo por pessoa deste item
        if it.cost_type == 'group':
            divisor = _group_divisor(it, cfg, base_pax, dep_pax)
            if divisor <= 0:
                warnings.append(f'Custo de grupo "{it.description}" com divisor inválido.')
                pp = ZERO
            elif it.rateio_rule == 'none':
                # 'Sem divisão': o valor lançado JÁ é por pessoa — logo é custo por
                # VIAJANTE, e os gratuitos entram na conta como em qualquer outro.
                pp = calc['group_total'] * fator
            elif it.rateio_rule == 'room':
                # 'Por quarto': o valor é do quarto inteiro; cada pessoa paga
                # ÷ ocupação — e daí em diante é custo por viajante.
                por_pessoa = calc['group_total'] / divisor
                calc['memory'].append(
                    f'Por quarto: {base_cur} {q2(calc["group_total"])} ÷ {int(divisor)} pessoas '
                    f'= {base_cur} {q2(por_pessoa)} por pessoa')
                pp = por_pessoa * fator
            else:
                # Custo do grupo de verdade: um valor só para todos, dividido
                # entre quem paga. Não multiplica por viajante.
                pp = calc['group_total'] / divisor
        else:
            pp = calc['per_person'] if calc['per_person'] is not None else ZERO
            if it.basis == 'block_total':
                # O bloqueio já é um total fechado (não cresce por viajante):
                # divide entre os pagantes.
                pp = calc['final_base'] / D(pagantes)
            else:
                # Custo por viajante: paga-se por todos e divide-se entre os pagantes.
                pp = pp * fator
        if fator != 1 and it.cost_type != 'group' and it.basis != 'block_total':
            calc['memory'].append(
                f'Gratuidades: × {viajantes} viajantes ÷ {pagantes} pagantes '
                f'→ {base_cur} {q2(pp)} por pagante')

        scope_dep = it.flight_departure_id or it.terrestre_departure_id
        scope_accom = it.accommodation_type_id
        scope_capacity = it.accommodation_capacity
        scope_cabin = it.ship_cabin_id
        if scope_cabin:
            cabin_extra[scope_cabin] = cabin_extra.get(scope_cabin, ZERO) + pp
            cabin_name[scope_cabin] = _cabin_group_label(it.ship_cabin) if it.ship_cabin else None
        elif scope_dep:
            dep_extra[scope_dep] = dep_extra.get(scope_dep, ZERO) + pp
        elif scope_accom:
            accom_extra[scope_accom] = accom_extra.get(scope_accom, ZERO) + pp
            accom_name[scope_accom] = it.accommodation_type.name if it.accommodation_type else None
            if it.accommodation_type:
                accom_capacity[scope_accom] = it.accommodation_type.capacity
        elif scope_capacity:
            capacity_extra[scope_capacity] = capacity_extra.get(scope_capacity, ZERO) + pp
        else:
            common_pp += pp

        cat_totals[it.category] = cat_totals.get(it.category, ZERO) + pp
        items_out.append({
            'id': it.id, 'description': it.description, 'category': it.category,
            'cost_type': it.cost_type, 'per_person': q2(pp), 'memory': calc['memory'],
        })

    # Hospedagem legada (accommodation_lines): valor por pessoa + taxas, na base.
    accom_pp_by_type = {}   # (type_id, dep_id) -> valor por pessoa
    for l in accom_lines:
        v = D(l.value_per_person) + D(l.taxes)
        key = l.accommodation_type_id
        depk = l.flight_departure_id or l.terrestre_departure_id
        accom_pp_by_type.setdefault(key, {})[depk] = v

    # ── Monta o preço por (saída × acomodação) ──
    cfg_mode = cfg.margin_mode
    m = D(cfg.margin_percent)
    # Markup por DIVISÃO: venda = net / fator. Percentual → valor/100 (80 → 0,80);
    # decimal → o próprio valor (0,80).
    factor = m if cfg_mode == 'decimal' else (m / Decimal('100'))

    def sale_from_cost(cost):
        # Sem arredondamento: venda = net ÷ fator, e ponto. Ver o comentário no
        # topo do arquivo.
        cost = D(cost)
        return (cost / factor) if factor > 0 else cost

    # Eixo de acomodação da tabela: quartos de hotel (aéreo/terrestre) e/ou cabines
    # de navio (marítimo). Cada entrada guarda o tipo (accom/cabin) e o nome.
    accom_types = {}
    for l in accom_lines:
        if l.accommodation_type_id:
            accom_types[l.accommodation_type_id] = l.accommodation_type.name if l.accommodation_type else f'#{l.accommodation_type_id}'
            if l.accommodation_type:
                accom_capacity.setdefault(l.accommodation_type_id, l.accommodation_type.capacity)
    for aid in accom_extra:
        if aid not in accom_types:
            accom_types[aid] = accom_name.get(aid)

    axis = [{'id': aid, 'kind': 'accom', 'name': aname} for aid, aname in accom_types.items()]
    axis += [{'id': cid, 'kind': 'cabin', 'name': cabin_name.get(cid)} for cid in cabin_extra]
    if not axis:
        axis = [{'id': None, 'kind': None, 'name': None}]

    dep_list = [{'id': d.id, 'kind': 'aereo' if hasattr(d, 'airport') else 'terrestre',
                 'label': _dep_label(d), 'expected_pax': d.expected_pax} for d in departures]
    if not dep_list:
        dep_list = [{'id': None, 'kind': 'geral', 'label': 'Geral', 'expected_pax': None}]

    table = []
    for dep in dep_list:
        depid = dep['id']
        dep_cost = common_pp + dep_extra.get(depid, ZERO)
        for a in axis:
            aid, akind, aname = a['id'], a['kind'], a['name']
            if akind == 'cabin':
                accom_cost = cabin_extra.get(aid, ZERO)
            elif akind == 'accom':
                accom_cost = accom_extra.get(aid, ZERO)
                # custos lançados por CAPACIDADE (ex.: todos os duplos) aplicam a esta acomodação
                accom_cost += capacity_extra.get(accom_capacity.get(aid), ZERO)
                # hospedagem legada por acomodação (preferindo a linha da própria saída)
                byd = accom_pp_by_type.get(aid)
                if byd:
                    accom_cost += byd.get(depid, byd.get(None, next(iter(byd.values()))))
            else:
                accom_cost = ZERO
            cost = dep_cost + accom_cost
            price = sale_from_cost(cost)
            profit = D(price) - cost
            margin_real = (profit / D(price) * Decimal('100')) if D(price) > 0 else ZERO
            row = {
                'departure_id': depid, 'departure': dep['label'],
                'accommodation_id': aid, 'accommodation_kind': akind,
                'accommodation': aname or ('—' if aid is None else f'#{aid}'),
                'cost_per_person': q2(cost), 'sale_price': q2(price),
                'profit': q2(profit), 'margin_real': q2(margin_real),
            }
            if cfg.min_margin_percent is not None and margin_real < D(cfg.min_margin_percent):
                row['below_min_margin'] = True
            if D(price) < cost:
                row['below_cost'] = True
            table.append(row)

    # ── Resumo por categoria ──
    total_pp = sum((D(r['cost_per_person']) for r in table), ZERO) / (len(table) or 1)
    cat_summary = []
    grand = sum(cat_totals.values(), ZERO) or Decimal('1')
    for cat, val in sorted(cat_totals.items(), key=lambda kv: -kv[1]):
        cat_summary.append({
            'category': cat, 'label': cat or 'Outros',   # category já é o nome
            'per_person': q2(val), 'share': q2(val / grand * Decimal('100')),
        })

    prices = [D(r['sale_price']) for r in table] or [ZERO]
    costs = [D(r['cost_per_person']) for r in table] or [ZERO]
    summary = {
        'base_currency': base_cur, 'base_pax': base_pax,
        # Quem paga × quem viaja: a receita estimada é sobre os PAGANTES.
        'paying_pax': pagantes, 'free_pax': gratuitos, 'traveling_pax': viajantes,
        'cost_per_person_avg': q2(sum(costs, ZERO) / (len(costs) or 1)),
        'min_sale_price': q2(min(prices)), 'max_sale_price': q2(max(prices)),
        'common_per_person': q2(common_pp),
        'estimated_revenue': q2(sum(prices, ZERO) / (len(prices) or 1) * D(pagantes)),
        'margin_mode': cfg_mode, 'margin_percent': q2(m),
    }

    return {
        'base_currency': base_cur, 'base_pax': base_pax,
        'paying_pax': pagantes, 'free_pax': gratuitos, 'traveling_pax': viajantes,
        'departures': dep_list, 'items': items_out,
        'table': table, 'category_summary': cat_summary, 'summary': summary,
        'warnings': warnings,
    }


def simulate(itinerary, pax_list):
    """Simulação por quantidade de passageiros. Recalcula os custos de grupo
    (que caem por passageiro conforme aumenta a quantidade); os custos por
    pessoa não mudam."""
    out = []
    for pax in pax_list:
        try:
            n = int(pax)
        except (TypeError, ValueError):
            continue
        if n < 1:
            continue
        res = compute(itinerary, pax=n)
        costs = [D(r['cost_per_person']) for r in res['table']] or [ZERO]
        prices = [D(r['sale_price']) for r in res['table']] or [ZERO]
        cost_avg = sum(costs, ZERO) / (len(costs) or 1)
        price_avg = sum(prices, ZERO) / (len(prices) or 1)
        revenue = price_avg * n
        total_cost = cost_avg * n
        out.append({
            'pax': n,
            'cost_per_person': q2(cost_avg), 'sale_per_person': q2(price_avg),
            'revenue': q2(revenue), 'total_cost': q2(total_cost),
            'profit': q2(revenue - total_cost),
            'margin': q2((revenue - total_cost) / revenue * Decimal('100')) if revenue > 0 else q2(ZERO),
        })
    return out


def break_even(itinerary, max_pax=100):
    """Menor quantidade de passageiros pagantes que cobre os custos (lucro >= 0)
    e que atinge a margem mínima, se configurada."""
    cfg = getattr(itinerary, 'pricing', None)
    lo = int(getattr(cfg, 'min_pax', None) or 1) or 1
    cover = None
    reach_margin = None
    min_margin = D(getattr(cfg, 'min_margin_percent', None)) if getattr(cfg, 'min_margin_percent', None) is not None else None
    for n in range(max(1, lo), max_pax + 1):
        s = simulate(itinerary, [n])
        if not s:
            continue
        row = s[0]
        if cover is None and D(row['profit']) >= 0:
            cover = n
        if reach_margin is None and min_margin is not None and D(row['margin']) >= min_margin:
            reach_margin = n
        if cover is not None and (min_margin is None or reach_margin is not None):
            break
    return {'cover_costs': cover, 'reach_min_margin': reach_margin, 'checked_up_to': max_pax}


# ── helpers ──
def _dep_label(d):
    try:
        if hasattr(d, 'airport') and d.airport:
            code = getattr(d.airport, 'iata_code', '') or getattr(d.airport, 'code', '')
            return f'{code} · {getattr(d.airport, "name", "")}'.strip(' ·')
        if hasattr(d, 'city') and d.city:
            return getattr(d.city, 'name', '') or f'Saída #{d.id}'
    except Exception:
        pass
    return f'Saída #{d.id}'
