"""Regras de negócio compartilhadas das listas de passageiros.

A LISTA ESPELHA O ROTEIRO PUBLICADO, NÃO O RASCUNHO. Nome, datas, categoria,
tipo, aeroportos de embarque e mapa de ônibus vêm do roteiro — e "o roteiro",
para quem está de fora dele, é a última versão publicada. Acrescentar uma saída
de voo para ver como fica punha o aeroporto na lista de passageiros no mesmo
segundo, com os passageiros já podendo embarcar por ele. A regra e as duas
armadilhas (nunca publicou ≠ publicou vazio; e "a foto não guarda isso") estão
em `itineraries/publicado.py`.
"""
from itineraries.publicado import NAO_PUBLICADO


def situacao_da_viagem(inicio, fim, hoje):
    """A viagem já foi, está acontecendo, ou ainda vai ser?

    Não existe campo de situação: ela é sempre relativa a HOJE, e por isso é
    conta, não dado guardado — uma viagem "futura" vira "em andamento" sozinha
    na virada do dia. A regra estava escrita dentro da tela dos guias e voltou
    a ser necessária nas viagens do passageiro; em dois lugares, um dia os dois
    discordariam.

    Sem data de início não há o que comparar: a lista existe mas ainda não tem
    quando ('undated'). É comum — a lista nasce junto do roteiro, às vezes
    antes de as datas fecharem.
    """
    if not inicio:
        return 'undated'
    if inicio > hoje:
        return 'scheduled'
    if fim and fim < hoje:
        return 'done'
    # Começou e não terminou (ou terminou sem data de fim registrada).
    return 'ongoing'


def _publicado(itinerary):
    """Atalho para a foto publicada do roteiro (ver itineraries/publicado.py)."""
    from itineraries.publicado import foto
    return foto(itinerary)


def _campo_publicado(itinerary, campo, vivo):
    """Um campo simples do roteiro, na versão que vale."""
    from itineraries.publicado import valor
    return valor(itinerary, campo, vivo=vivo)


def _data_publicada(itinerary, campo):
    """Data do roteiro (início/fim) na versão que vale.

    Na foto ela é texto ISO — o JSON não tem datas —, e comparar texto com
    `date` diria "mudou" em toda sincronização, reescrevendo a lista sem
    necessidade e enchendo o log de alterações que ninguém fez.
    """
    from datetime import date
    bruta = _campo_publicado(itinerary, campo, getattr(itinerary, campo, None))
    if bruta is NAO_PUBLICADO or bruta is None or isinstance(bruta, date):
        return bruta
    try:
        return date.fromisoformat(str(bruta)[:10])
    except ValueError:
        return NAO_PUBLICADO   # texto que não é data: não é motivo para apagar a da lista


def _categoria_publicada(itinerary):
    """Categoria do roteiro na versão que vale, já como NOME (é o que a lista guarda).

    Sem categoria, 'Internacional' — é o padrão histórico da lista, e mudá-lo
    aqui mudaria o rótulo de listas antigas sem que ninguém tivesse pedido.
    """
    vivo = itinerary.category.name if getattr(itinerary, 'category_id', None) else 'Internacional'
    nome = _campo_publicado(itinerary, 'category_name', vivo)
    if nome is NAO_PUBLICADO:
        return NAO_PUBLICADO
    return nome or 'Internacional'


def derive_list_type(itinerary):
    """Tipo (transporte) da LISTA de passageiros a partir do roteiro.

    A lista só tem duas modalidades: 'aereo' ou 'terrestre' (rodoviário). O
    aspecto marítimo é uma CATEGORIA do roteiro (com a aba Barco), não um tipo
    de transporte da lista — então numa viagem marítima o que define se a lista
    é Aérea ou Rodoviária são os toggles de transporte do roteiro (Voo ×
    Rodoviário), que são mutuamente exclusivos. Sem toggles, cai no trip_type
    (terrestre → terrestre; qualquer outro, inclusive marítimo → aéreo).

    Lê os toggles PUBLICADOS: trocar o transporte do roteiro e não publicar não
    pode virar a lista do avesso (a coluna EMB. some, a do ônibus aparece)."""
    fonte = _publicado(itinerary) or itinerary
    pegar = fonte.get if isinstance(fonte, dict) else (lambda k, d=None: getattr(fonte, k, d))
    if pegar('has_voo', False):
        return 'aereo'
    if pegar('has_terrestre', False):
        return 'terrestre'
    return 'terrestre' if pegar('trip_type', None) == 'terrestre' else 'aereo'


def bus_maps_of_itinerary(itinerary):
    """Mapas de ônibus que o roteiro reservou (Valores › Disponibilidade).

    São os bloqueios ATIVOS do tipo 'rodoviario' que têm mapa escolhido, na
    ordem em que aparecem lá — um roteiro pode fretar mais de um ônibus, e o
    primeiro da lista é o principal. Vazio quando o roteiro não bloqueou
    assento nenhum (viagem sem ônibus, ou disponibilidade ainda não montada).

    Do roteiro PUBLICADO: bloquear mais um ônibus na Disponibilidade e não
    publicar não troca o mapa de assentos de uma lista que já está rodando.
    Devolve `NAO_PUBLICADO` quando a foto não guarda os bloqueios — aí não há o
    que espelhar, e quem chama mantém o que a lista já tem.
    """
    if itinerary is None:
        return []
    from itineraries.publicado import NAO_PUBLICADO, colecao_de_valores
    blocos = colecao_de_valores(itinerary, 'inventory_blocks')
    if blocos is NAO_PUBLICADO:
        return NAO_PUBLICADO
    if blocos is not None:
        # A ordem é a mesma de lá ('order', depois id): o primeiro ônibus da
        # Disponibilidade é o principal, e é ele que a lista adota.
        em_ordem = sorted(blocos, key=lambda b: (b.get('order') or 0, b.get('id') or 0))
        return [b.get('bus_map') for b in em_ordem
                if b.get('kind') == 'rodoviario' and b.get('is_active', True) and b.get('bus_map')]
    return [b.bus_map_id for b in itinerary.inventory_blocks
            .filter(kind='rodoviario', is_active=True, bus_map__isnull=False)
            .order_by('order', 'id')]


def base_airport_ids(itinerary):
    """Aeroportos de SAÍDA do roteiro, na ordem em que ele os declara.

    São, primeiro, as saídas da aba Voo (`departures`) — é lá que se define de
    onde o grupo parte, e um roteiro aéreo costuma ter várias (CWB, POA, GIG…).
    Depois entram os aeroportos do campo `airports` do roteiro que ainda não
    tenham aparecido. Só a M2M era copiada para a lista, então roteiro que
    declarou as saídas pela aba Voo deixava a lista sem aeroporto base nenhum —
    e o pop-up de embarque do passageiro ficava sem os botões de escolha rápida,
    obrigando a procurar no catálogo inteiro um aeroporto que o roteiro já sabia.

    DO ROTEIRO PUBLICADO. Acrescentar uma saída na aba Voo para ver como fica —
    sem salvar, sem publicar — punha o aeroporto novo na lista de passageiros no
    mesmo segundo, com os passageiros já podendo embarcar por ele. Enquanto a
    publicação não acontece, a lista continua vendo as saídas da última foto.
    Devolve `NAO_PUBLICADO` quando a foto não guarda as saídas (publicação
    antiga): sem saber, não se apaga o que a lista já tem.
    """
    if itinerary is None:
        return []
    from itineraries.publicado import NAO_PUBLICADO, colecao_de_valores, valor
    saidas = colecao_de_valores(itinerary, 'departures')
    if saidas is NAO_PUBLICADO:
        return NAO_PUBLICADO
    ids = []
    if saidas is not None:
        # Mesma ordem da aba Voo ('order', depois id) — ela é a ordem em que os
        # botões de embarque aparecem para quem cadastra o passageiro.
        for saida in sorted(saidas, key=lambda s: (s.get('order') or 0, s.get('id') or 0)):
            aeroporto = saida.get('airport')
            if aeroporto and aeroporto not in ids:
                ids.append(aeroporto)
        for airport_id in (valor(itinerary, 'airports', vivo=[]) or []):
            # `airports` na foto é a lista de ids da M2M legada do roteiro.
            if isinstance(airport_id, dict):
                airport_id = airport_id.get('id')
            if airport_id and airport_id not in ids:
                ids.append(airport_id)
        return ids
    for dep_airport_id in (itinerary.departures.order_by('order', 'id')
                           .values_list('airport_id', flat=True)):
        if dep_airport_id and dep_airport_id not in ids:
            ids.append(dep_airport_id)
    for airport_id in itinerary.airports.values_list('id', flat=True):
        if airport_id not in ids:
            ids.append(airport_id)
    return ids


def _preferred_airport(current_id, airport_ids):
    """Aeroporto que um passageiro novo herda ao entrar na lista.

    Continua valendo o que já estava escolhido, se ainda for do roteiro. Se não,
    só há padrão quando o roteiro sai de UM lugar só: com várias saídas não
    existe "o" aeroporto da lista — carimbar a primeira em todo mundo poria meia
    lista embarcando na cidade errada, e é justamente por isso que o embarque se
    escolhe passageiro a passageiro.
    """
    if current_id and current_id in airport_ids:
        return current_id
    return airport_ids[0] if len(airport_ids) == 1 else None


def sync_passenger_list_for_itinerary(itinerary, *, allow_create=False, ignore_published=False):
    """Mantém a lista de passageiros 1:1 do roteiro em dia.

    Cada roteiro NÃO PÚBLICO tem exatamente uma lista de passageiros, criada
    automaticamente e vinculada a ele. As datas da lista são espelho das datas
    do roteiro (o roteiro é a fonte da verdade — a lista não edita as datas).

    - allow_create=True (na criação do roteiro): cria a lista se ainda não
      existir e o roteiro não for público.
    - Sempre: sincroniza as datas da lista já vinculada com as do roteiro.

    Retorna a lista vinculada (ou None quando nada foi feito).
    """
    from .models import PassengerList

    if itinerary is None or getattr(itinerary, 'is_deleted', False):
        return None

    pl = itinerary.passenger_lists.filter(is_deleted=False).order_by('id').first()

    if pl is None:
        # Só cria automaticamente na criação de um roteiro não público —
        # salvo quando ignore_published (ex.: ao aprovar um contrato, o roteiro
        # precisa ter uma lista para receber os passageiros).
        if not allow_create or (itinerary.is_published and not ignore_published):
            return None
        # A lista nasce com o que o roteiro PUBLICOU; quando ele nunca foi
        # publicado — o caso comum, a lista nasce junto com ele — vale o vivo.
        categoria = _categoria_publicada(itinerary)
        nome = _campo_publicado(itinerary, 'name', itinerary.name)
        inicio, fim = _data_publicada(itinerary, 'start_date'), _data_publicada(itinerary, 'end_date')
        pl = PassengerList.objects.create(
            name=(nome if nome and nome is not NAO_PUBLICADO else None) or 'Lista de passageiros',
            list_type=derive_list_type(itinerary),
            category=('Internacional' if categoria is NAO_PUBLICADO else categoria),
            start_date=(None if inicio is NAO_PUBLICADO else inicio),
            end_date=(None if fim is NAO_PUBLICADO else fim),
        )
        pl.roteiros.add(itinerary)
        # Aeroportos base do roteiro (quando houver), p/ a lista já nascer útil.
        airport_ids = base_airport_ids(itinerary)
        if airport_ids and airport_ids is not NAO_PUBLICADO:
            pl.default_airports.set(airport_ids)
            pl.default_airport_id = _preferred_airport(None, airport_ids)
            pl.save(update_fields=['default_airport'])
        # Mesma ideia para o ônibus: o mapa de assentos já foi escolhido na
        # Disponibilidade do roteiro — a lista nasce com ele em vez de pedir
        # que se escolha o mesmo mapa outra vez.
        bus_ids = bus_maps_of_itinerary(itinerary)
        if bus_ids and bus_ids is not NAO_PUBLICADO:
            pl.bus_map_id = bus_ids[0]
            pl.save(update_fields=['bus_map'])
        return pl

    # Já existe → mantém nome, tipo, categoria, datas e aeroportos base em dia
    # com o roteiro PUBLICADO (é ele a fonte da verdade — a lista não edita
    # esses campos, e o rascunho do roteiro não vale fora do roteiro).
    changed = []
    novo_nome = _campo_publicado(itinerary, 'name', itinerary.name)
    if novo_nome and novo_nome is not NAO_PUBLICADO and pl.name != novo_nome:
        pl.name = novo_nome
        changed.append('name')
    new_type = derive_list_type(itinerary)
    if pl.list_type != new_type:
        pl.list_type = new_type
        changed.append('list_type')
    new_cat = _categoria_publicada(itinerary)
    if new_cat is not NAO_PUBLICADO and pl.category != new_cat:
        pl.category = new_cat
        changed.append('category')
    for campo in ('start_date', 'end_date'):
        nova = _data_publicada(itinerary, campo)
        if nova is not NAO_PUBLICADO and getattr(pl, campo) != nova:
            setattr(pl, campo, nova)
            changed.append(campo)
    # Aeroportos base = saídas do roteiro (aba Voo) + o campo `airports` dele.
    airport_ids = base_airport_ids(itinerary)
    if airport_ids is not NAO_PUBLICADO:
        if set(airport_ids) != set(pl.default_airports.values_list('id', flat=True)):
            pl.default_airports.set(airport_ids)
        new_pref = _preferred_airport(pl.default_airport_id, airport_ids)
        if new_pref != pl.default_airport_id:
            pl.default_airport_id = new_pref
            changed.append('default_airport')
    # Mapa de ônibus: mesma regra do aeroporto preferido. O roteiro define o
    # CONJUNTO (os ônibus que ele fretou); dentro dele a lista pode ficar com o
    # que escolheu — trocar para outro ônibus do mesmo roteiro é escolha legítima
    # de quem organiza, e não seria justo desfazê-la a cada save do roteiro. Fora
    # do conjunto, volta para o primeiro. Roteiro sem bloqueio de ônibus não mexe
    # em nada: pode ser uma lista antiga, de antes da Disponibilidade existir.
    bus_ids = bus_maps_of_itinerary(itinerary)
    if bus_ids is not NAO_PUBLICADO and bus_ids and pl.bus_map_id not in bus_ids:
        pl.bus_map_id = bus_ids[0]
        changed.append('bus_map')
    if changed:
        pl.save(update_fields=changed)
    return pl
