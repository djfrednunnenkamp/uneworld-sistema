"""A TAXA PADRÃO VIRANDO CUSTO DO ROTEIRO.

Taxa de serviço, taxa de emissão, seguro: custos que todo roteiro tem e que
eram redigitados na aba Valores de cada um — quem esquecia, vendia sem eles.
Cadastrados uma vez em Configurações › Taxas padrão do roteiro
(`ConfigItineraryFee`), eles entram sozinhos no roteiro NOVO.

Aqui mora a conversão de um no outro, fora da view, por dois motivos: o teste
precisa fazer a mesma conta que o sistema faz, e a próxima tela que quiser
aplicar as taxas (duplicar roteiro, um botão "trazer as taxas padrão") tem de
usar esta — não uma segunda receita parecida.

O que a taxa NÃO traz é tudo o que só existe dentro do roteiro: saída,
acomodação, cabine, prazos de pagamento. Um roteiro recém-criado ainda não tem
nada disso, e chutar aqui faria o custo nascer preso a um escopo que ninguém
escolheu.
"""
from core.classificacaoDoRoteiro import serve_ao_roteiro


def taxas_do_roteiro(modalidade, origem):
    """As taxas ATIVAS que servem a um roteiro desta modalidade e origem."""
    from config_api.models import ConfigItineraryFee
    return [t for t in ConfigItineraryFee.objects.filter(is_active=True).order_by('order', 'name')
            if serve_ao_roteiro(t, modalidade, origem)]


def custo_da_taxa(taxa, itinerary, ordem=0):
    """Os campos do item de custo que esta taxa vira no roteiro.

    `included_in_price=True`: a taxa padrão é custo que ENTRA no preço de venda
    (a "Taxa" por fora do preço é outra coisa na aba Valores — `is_fee` —, e não
    é o que este cadastro faz).
    """
    return dict(
        itinerary=itinerary,
        description=(taxa.name or '').strip(),
        category=(taxa.category or '').strip() or 'Outros',
        supplier=(taxa.supplier or '').strip(),
        cost_type=taxa.cost_type,
        # 'Por pessoa' não se divide; só o custo DO GRUPO tem rateio.
        rateio_rule=(taxa.rateio_rule if taxa.cost_type == 'group' else 'none'),
        currency=(taxa.currency or '').strip(),
        unit_value=taxa.unit_value,
        notes=(taxa.notes or ''),
        included_in_price=True,
        is_active=True,
        order=ordem,
    )


def aplicar_taxas_padrao(itinerary):
    """Cria no roteiro os custos das taxas padrão que servem a ele.

    Devolve os itens criados. Não faz nada se o roteiro já tiver custos — é o
    caso da DUPLICAÇÃO, em que os custos vieram do roteiro de origem e
    acrescentar as taxas de novo as deixaria em dobro.
    """
    from itineraries.models import ItineraryCostItem
    if itinerary.cost_items.exists():
        return []
    taxas = taxas_do_roteiro(itinerary.product_kind, itinerary.product_origin)
    if not taxas:
        return []
    return ItineraryCostItem.objects.bulk_create(
        [ItineraryCostItem(**custo_da_taxa(t, itinerary, ordem=i)) for i, t in enumerate(taxas)])
