"""O ESQUELETO DE VALORES ENTRANDO NO ROTEIRO NOVO.

Precificar começava sempre da folha em branco: alguém tinha de lembrar quais
custos existem, em que moeda se cota, qual a quantidade-base e quanto é o
markup — e redigitar as mesmas taxas, com os mesmos valores. Quem esquecia um
custo, vendia sem ele.

O esqueleto é a folha preenchida pela metade (Configurações › Esqueletos de
valores). Aqui mora a conversão de um no outro, fora da view, pelos dois
motivos de sempre: o teste precisa fazer a mesma conta que o sistema faz, e a
próxima tela que quiser aplicar um esqueleto tem de usar esta receita — não uma
segunda parecida.

COMO O ESQUELETO É ESCOLHIDO quando ninguém escolhe: o que serve ao roteiro
(categoria, modalidade e origem) e, entre os que servem, o MAIS ESPECÍFICO —
um feito para "Internacional · próprio · UneWorld" descreve melhor aquele
roteiro do que um genérico que atende a tudo. Empatando, o primeiro da ordem.

O QUE ELE NÃO TRAZ é tudo o que só existe dentro do roteiro: saída, acomodação,
cabine, trecho aéreo, prazos de pagamento. Um roteiro recém-criado não tem nada
disso, e chutar aqui faria o custo nascer preso a um escopo que ninguém
escolheu.
"""
from core.classificacaoDoRoteiro import serve_ao_roteiro, quao_especifico


def esqueletos_do_roteiro(categoria, modalidade, origem, tipo=None):
    """Os esqueletos ATIVOS que servem a este roteiro, do mais específico ao menos."""
    from config_api.models import ConfigPricingSkeleton
    servem = [e for e in ConfigPricingSkeleton.objects.filter(is_active=True).order_by('order', 'name')
              if serve_ao_roteiro(e, modalidade, origem, categoria, tipo)]
    # `sorted` é estável: empatando a especificidade, vale a ordem do cadastro.
    return sorted(servem, key=lambda e: -quao_especifico(e))


def esqueleto_para(itinerary):
    """O esqueleto que o sistema usaria sozinho neste roteiro, ou `None`."""
    categoria = getattr(getattr(itinerary, 'category', None), 'name', '') or ''
    achados = esqueletos_do_roteiro(categoria, itinerary.product_kind, itinerary.product_origin,
                                    itinerary.trip_type)
    return achados[0] if achados else None


def custo_da_linha(linha, itinerary, ordem=0):
    """Os campos do item de custo que esta linha do esqueleto vira no roteiro."""
    return dict(
        itinerary=itinerary,
        # Linha sem descrição é permitida no esqueleto (nada ali é obrigatório),
        # mas um custo sem nome nenhum no roteiro é uma linha em branco na tela:
        # a categoria — que a sub-aba do pop-up sempre preenche — serve de nome.
        description=((linha.description or '').strip()
                     or (linha.category or '').strip() or 'Custo'),
        category=(linha.category or '').strip() or 'Outros',
        supplier=(linha.supplier or '').strip(),
        cost_type=linha.cost_type,
        # 'Por pessoa' não se divide; só o custo DO GRUPO tem rateio.
        rateio_rule=(linha.rateio_rule if linha.cost_type == 'group' else 'none'),
        currency=(linha.currency or '').strip(),
        unit_value=linha.unit_value,
        quantity=linha.quantity,
        basis=linha.basis,
        occupancy=linha.occupancy,
        nights=linha.nights,
        is_fee=bool(linha.is_fee),
        # O escopo que vem de CATÁLOGO acompanha (acomodação, cabine, classe):
        # ele existe antes do roteiro, e é o que faz o custo do esqueleto cair
        # na aba certa já com a acomodação certa.
        accommodation_type_id=linha.accommodation_type,
        accommodation_capacity=linha.accommodation_capacity,
        ship_cabin_id=linha.ship_cabin,
        flight_class_id=linha.flight_class,
        optional_label=(linha.optional_label or ''),
        # O custo do roteiro não aceita nulo nestes dois (o padrão dele é
        # 'percent' e 0); no esqueleto eles são nulos porque "não opino".
        tax_kind=(linha.tax_kind or 'percent'),
        tax_value=(linha.tax_value if linha.tax_value is not None else 0),
        tax_name=(linha.tax_name or ''),
        fee_capacities=list(linha.fee_capacities or []),
        included_in_price=bool(linha.included_in_price),
        notes=(linha.notes or ''),
        is_active=True,
        order=ordem,
    )


def aplicar_esqueleto(itinerary, esqueleto=None):
    """Monta a aba Valores do roteiro a partir de um esqueleto.

    `esqueleto=None` deixa o sistema escolher (ver `esqueleto_para`). Devolve o
    esqueleto usado, ou `None` quando nenhum serve.

    NÃO FAZ NADA SE O ROTEIRO JÁ TEM CUSTOS — é o caso da DUPLICAÇÃO, em que os
    custos vieram do roteiro de origem; acrescentar o esqueleto por cima os
    deixaria em dobro.
    """
    from itineraries.models import ItineraryCostItem, ItineraryPricingConfig

    if itinerary.cost_items.exists():
        return None
    if esqueleto is None:
        esqueleto = esqueleto_para(itinerary)
    if esqueleto is None:
        return None

    # 1) A configuração do cálculo. `garantir` cria a linha se ela ainda não
    #    existe — e existe uma só por roteiro.
    cfg, _ = ItineraryPricingConfig.garantir(itinerary)
    for campo, valor in esqueleto.valores_do_calculo().items():
        setattr(cfg, campo, valor)
    cfg.save()

    # 2) A moeda base, que é do ROTEIRO e não da configuração. Esqueleto sem
    #    moeda não opina: o roteiro fica com a que já tinha.
    moeda = (esqueleto.base_currency or '').strip()
    if moeda and moeda != itinerary.base_currency:
        itinerary.base_currency = moeda
        itinerary.save(update_fields=['base_currency'])

    # 3) Os custos já descritos.
    linhas = list(esqueleto.items.filter(is_active=True).order_by('order', 'id'))
    if linhas:
        ItineraryCostItem.objects.bulk_create(
            [ItineraryCostItem(**custo_da_linha(l, itinerary, ordem=i)) for i, l in enumerate(linhas)])
    return esqueleto
