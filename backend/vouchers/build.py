"""Monta os dados de um voucher de lista: blocos resolvidos, dados do roteiro
(dia a dia + o que inclui) e a lista de vouchers por passageiro/casal.

Regra do casal: 1 voucher por QUARTO de casal. O quarto é de casal quando o tipo
de acomodação (catálogo ConfigAccommodation, casado por prefixo do nome) tem
is_couple=True. Passageiros no mesmo quarto de casal → 1 voucher (1 ou 2 pessoas).
Os demais → 1 voucher por passageiro.
"""


def _find_accom_type(types, room_name):
    """Casa o nome do quarto com o tipo de acomodação por PREFIXO (nome mais longo
    primeiro), igual ao findAccomType do front."""
    if not room_name:
        return None
    for t in sorted(types, key=lambda a: -len(a.name or '')):
        n = t.name or ''
        if n and (room_name == n or room_name.startswith(n + ' ')):
            return t
    return None


def default_template_blocks():
    """Blocos do template PADRÃO (favorito) da biblioteca, senão o padrão de fábrica."""
    from .models import VoucherTemplate, DEFAULT_VOUCHER_BLOCKS
    t = VoucherTemplate.objects.filter(is_default=True).first()
    if t and isinstance(t.blocks, list) and t.blocks:
        return t.blocks
    return DEFAULT_VOUCHER_BLOCKS


def resolve_blocks(voucher, settings_obj=None):
    """Blocos efetivos: os PRÓPRIOS da lista, senão o template padrão da biblioteca."""
    if isinstance(voucher.blocks, list) and voucher.blocks:
        return voucher.blocks, True
    return default_template_blocks(), False


# Campos de "Informações" do roteiro que podem virar bloco (chave → rótulo).
INFO_FIELDS = [
    ('info_general', 'A experiência'), ('info_included', 'Incluso no Pacote'),
    ('info_not_included', 'Não Incluso no Pacote'), ('info_optionals', 'Opcionais'),
    ('info_documents', 'Documentos Necessários'),
    ('info_insurance', 'Seguros'),
    ('info_extras', 'Extras'),
    ('info_lamina', 'Texto informativo da lâmina'),
    ('flight_notes', 'Observações dos Voos'), ('hotel_notes', 'Observações dos Hotéis'),
    ('accommodation_notes', 'Observações dos Valores'),
    ('terrestre_notes', 'Observações do Terrestre'), ('boat_notes', 'Observações do Barco'),
]


def _dt(v):
    try: return v.strftime('%d/%m/%Y %H:%M') if v else ''
    except Exception: return ''


def _d(v):
    try: return v.strftime('%d/%m/%Y') if v else ''
    except Exception: return ''


def _airport(a):
    if not a: return ''
    code = getattr(a, 'iata_code', '') or ''
    return f'{code} · {a.name}'.strip(' ·') if getattr(a, 'name', '') else code


def _map_url(raw):
    """Extrai o src do embed do Google My Maps (ou devolve o próprio link)."""
    if not raw: return ''
    import re
    m = re.search(r'src="([^"]+)"', raw)
    return m.group(1) if m else raw.strip()


def _points_map_url(itin):
    """Link do mapa a partir dos PONTOS NATIVOS do roteiro (ItineraryMapPoint) —
    o mapa agora é montado dentro do sistema, não no Google My Maps. Gera uma rota
    do Google Maps na ordem dos pontos (ou um pino, se houver só um), para o
    viajante abrir no celular a partir do voucher."""
    pts = [p for p in itin.map_points.all()
           if p.latitude is not None and p.longitude is not None]
    if not pts:
        return ''
    coords = [f'{p.latitude},{p.longitude}' for p in pts[:25]]   # limite prático da URL
    if len(coords) == 1:
        return f'https://www.google.com/maps?q={coords[0]}'
    return 'https://www.google.com/maps/dir/' + '/'.join(coords)


def _texto_da_data(v, com_hora=False):
    """Data vinda do ORM (`date`/`datetime`) ou da foto (texto ISO) → dd/mm/aaaa."""
    if not v:
        return ''
    if hasattr(v, 'strftime'):
        return _dt(v) if com_hora else _d(v)
    from datetime import datetime
    try:
        d = datetime.fromisoformat(str(v).replace('Z', '+00:00'))
    except ValueError:
        return ''
    return d.strftime('%d/%m/%Y %H:%M') if com_hora else d.strftime('%d/%m/%Y')


def _aeroporto_da_foto(dados, ident=None):
    """Mesmo rótulo do `_airport`: QUEM é o aeroporto vem da foto (o id), COMO
    ele se chama vem do catálogo de hoje.

    Nome de lugar não é conteúdo publicado — é a mesma cidade escrita como se
    escreve agora. A foto do roteiro da China guardava "GRU · Souto Soares",
    de quando o catálogo ainda estava errado; imprimir isso no voucher do
    passageiro seria congelar um erro que a casa já corrigiu. É a mesma regra
    que `atualizar_fotos_publicadas` aplica aos nomes de cidade e país.
    """
    atual = None
    if ident:
        from config_api.models import Airport
        atual = Airport.objects.filter(pk=ident).values('iata_code', 'name').first()
    fonte = atual or (dados if isinstance(dados, dict) else {})
    code = fonte.get('iata_code') or ''
    nome = fonte.get('name') or ''
    return f'{code} · {nome}'.strip(' ·') if nome else code


def _imagem_do_ponto(itin, ponto, request):
    """Foto do ponto do mapa: a PUBLICADA, servida pelo arquivo de hoje.

    O endereço guardado na foto tem o host do dia em que se publicou; o arquivo
    é o mesmo objeto no banco. Da foto vem o id, do banco vem o endereço."""
    alvo = next((p for p in itin.map_points.all() if p.id == ponto.get('id')), None)
    if alvo is not None and getattr(alvo, 'image', None):
        try:
            return request.build_absolute_uri(alvo.image.url) if request else alvo.image.url
        except Exception:
            pass
    return ponto.get('image')


def _roteiro_data_da_foto(itin, foto, request):
    """O voucher montado da FOTO PUBLICADA do roteiro.

    O voucher é o papel que o passageiro leva na viagem. Ele lia o roteiro ao
    vivo: um hotel trocado "para ver como fica", um dia reescrito pela metade ou
    um voo ainda em negociação saíam impressos no mesmo instante, sem ninguém
    ter publicado nada. Cada bloco aqui tem o mesmo formato do caminho vivo — é
    o mesmo voucher, lido da versão que vale.
    """
    valores = foto.get('pricing_snapshot') if isinstance(foto.get('pricing_snapshot'), dict) else {}

    def lista(fonte, chave):
        v = (fonte or {}).get(chave)
        return v if isinstance(v, list) else []

    days = [{'day_number': d.get('day_number'), 'title': d.get('title'), 'description': d.get('description')}
            for d in lista(foto, 'days')]
    incl = [i.get('name') for i in lista(foto, 'inclusions_data') if i.get('name')]

    flights = [{'airline': (f.get('airline_data') or {}).get('name') or '',
                'number': f.get('flight_number') or '',
                'origin': _aeroporto_da_foto(f.get('origin_data'), f.get('origin')),
                'destination': _aeroporto_da_foto(f.get('destination_data'), f.get('destination')),
                'departs': _texto_da_data(f.get('departs_at'), True),
                'arrives': _texto_da_data(f.get('arrives_at'), True)}
               for f in lista(valores, 'flights')]

    terrestre = [{'company': (l.get('company_data') or {}).get('name') or l.get('company_name') or '',
                  'number': l.get('service_number') or '',
                  'origin': (l.get('origin_data') or {}).get('name') or '',
                  'destination': (l.get('destination_data') or {}).get('name') or '',
                  'departs': _texto_da_data(l.get('departs_at'), True),
                  'arrives': _texto_da_data(l.get('arrives_at'), True)}
                 for l in lista(valores, 'terrestre_legs')]

    hotels = [{'name': h.get('name') or (h.get('config_hotel_data') or {}).get('name') or h.get('config_hotel_name') or '',
               'city': h.get('city') or '',
               'check_in': _texto_da_data(h.get('check_in')), 'check_out': _texto_da_data(h.get('check_out')),
               'notes': h.get('notes') or ''}
              for h in lista(valores, 'hotels')]
    boats = [{'name': b.get('name') or (b.get('config_boat_data') or {}).get('name') or b.get('config_boat_name') or '',
              'check_in': _texto_da_data(b.get('check_in')), 'check_out': _texto_da_data(b.get('check_out'))}
             for b in lista(valores, 'boats')]

    cities = [{'name': c.get('name') or '', 'state': c.get('state_name') or '',
               'country': c.get('country_name') or '', 'continent': c.get('continent_name') or ''}
              for c in lista(foto, 'cities_data')]

    pontos = [p for p in lista(foto, 'map_points')
              if p.get('latitude') is not None and p.get('longitude') is not None]
    coords = [f"{p['latitude']},{p['longitude']}" for p in pontos[:25]]
    map_url = ('' if not coords else
               f'https://www.google.com/maps?q={coords[0]}' if len(coords) == 1 else
               'https://www.google.com/maps/dir/' + '/'.join(coords))

    # As imagens são escolhidas pela foto e servidas pelo arquivo de HOJE (o
    # endereço guardado tem o host do dia da publicação — ver `_itinerary_cover_url`).
    por_id = {im.id: im for im in itin.images.all()}
    images = []
    for meta in sorted(lista(foto, 'images'), key=lambda m: (m.get('order') or 0, m.get('id') or 0)):
        if meta.get('day') or meta.get('is_video'):
            continue
        im = por_id.get(meta.get('id'))
        if im and im.image:
            try:
                url = request.build_absolute_uri(im.image.url) if request else im.image.url
            except Exception:
                url = None
            if url:
                images.append({'url': url, 'caption': meta.get('caption') or ''})

    return {
        'name': foto.get('name') or '',
        'days': days,
        'inclusions': incl,
        'info_included': foto.get('info_included') or '',
        'info_not_included': foto.get('info_not_included') or '',
        'flights': flights,
        'terrestre': terrestre,
        'hotels': hotels,
        'boats': boats,
        'cities': cities,
        'info': {k: (foto.get(k) or '') for k, _ in INFO_FIELDS},
        'map_url': map_url or _map_url(foto.get('map_embed_url') or ''),
        'map_points': [{'title': p.get('title') or '', 'description': p.get('description') or '',
                        'lat': p.get('latitude'), 'lng': p.get('longitude'),
                        'image': _imagem_do_ponto(itin, p, request)}
                       for p in pontos],
        'images': images,
    }


def guias_da_lista(passenger_list):
    """OS GUIAS QUE ACOMPANHAM O GRUPO, com o telefone do cadastro deles.

    A capa do voucher traz "Guia acompanhante · NOME · telefone" (Fred,
    25/09/2026): é para quem está lá fora ligar. O telefone sai da ficha do
    guia — celular primeiro, que é por onde ele atende.

    GUIA SE É DE DUAS FORMAS, e as duas contam aqui (a mesma régua da página
    Guias): a pessoa é guia no CADASTRO (`is_guide`) ou recebeu a função
    "Guia" NESTA viagem (Equipe Técnica da inscrição). A segunda existe
    justamente para quem guia uma viagem sem ser guia de profissão — e era a
    que faltava: a viagem tinha guia na tela e o voucher saía sem a linha.
    """
    from core.search import strip_accents
    from trips.models import CrewRole

    guia_ids = {r.id for r in CrewRole.objects.all()
                if strip_accents(r.name or '').lower() == 'guia'}
    ge = (passenger_list.list_enrollments
          .exclude(enrollment_status='cancelado')
          .filter(passenger__isnull=False)
          .select_related('passenger')
          .prefetch_related('crew_roles'))
    vistos, saida = set(), []
    for e in ge:
        p = e.passenger
        ehGuia = p.is_guide or any(r.id in guia_ids for r in e.crew_roles.all())
        if not ehGuia or p.full_name in vistos:
            continue
        vistos.add(p.full_name)
        saida.append({'name': p.full_name,
                      'phone': (p.mobile or p.phone1 or '').strip()})
    return saida


def transportes_do_roteiro(passenger_list):
    """QUAIS ÍCONES A CAPA MOSTRA — só os transportes que o roteiro tem.

    Fred (25/09/2026): *"o iconezinho do trem sai fora; só vão aparecer os
    ícones que o roteiro tem — se tem aéreo e marítimo, aparece aéreo e
    marítimo"*. A ordem é a da viagem: primeiro como se chega (avião/ônibus),
    depois o que acontece nela (navio, trem).
    """
    itin = passenger_list.roteiros.first()
    if not itin:
        return []
    saida = []
    if itin.departures.filter(flights__isnull=False).exists():
        saida.append('aereo')
    if itin.terrestre_departures.filter(legs__isnull=False).exists():
        saida.append('terrestre')
    kinds = set(itin.boats.values_list('kind', flat=True))
    if 'navio' in kinds:
        saida.append('navio')
    if 'trem' in kinds:
        saida.append('trem')
    return saida


def roteiro_data(passenger_list, request=None):
    """Dados do PRIMEIRO roteiro da lista para alimentar os blocos do voucher:
    dia a dia, voos, terrestre, hotéis, barco, destinos, campos de informações,
    mapa e imagens.

    Do roteiro PUBLICADO: o voucher é o papel que o passageiro leva na viagem, e
    o rascunho do roteiro não vale fora do roteiro. Sem publicação (roteiro
    exclusivo, ou ainda em criação) vale o vivo — não há versão a respeitar."""
    itin = passenger_list.roteiros.first()
    if not itin:
        return None

    from itineraries.publicado import foto as foto_publicada
    foto = foto_publicada(itin)
    if foto:
        return _roteiro_data_da_foto(itin, foto, request)

    def abs_url(f):
        try:
            return (request.build_absolute_uri(f.url) if request else f.url) if f else None
        except Exception:
            return None

    days = [{'day_number': d.day_number, 'title': d.title, 'description': d.description}
            for d in itin.days.all()]
    incl = [i.name for i in itin.inclusions.all()]

    flights = []
    for dep in itin.departures.all():
        for f in dep.flights.select_related('airline', 'origin', 'destination').all():
            flights.append({'airline': getattr(f.airline, 'name', '') or '', 'number': f.flight_number or '',
                            'origin': _airport(f.origin), 'destination': _airport(f.destination),
                            'departs': _dt(f.departs_at), 'arrives': _dt(f.arrives_at)})

    terrestre = []
    for dep in itin.terrestre_departures.all():
        for l in dep.legs.select_related('company', 'origin', 'destination').all():
            terrestre.append({'company': getattr(l.company, 'name', '') or '', 'number': l.service_number or '',
                              'origin': getattr(l.origin, 'name', '') or '', 'destination': getattr(l.destination, 'name', '') or '',
                              'departs': _dt(l.departs_at), 'arrives': _dt(l.arrives_at)})

    hotels = [{'name': h.name or getattr(h.config_hotel, 'name', '') or '', 'city': h.city or '',
               'check_in': _d(h.check_in), 'check_out': _d(h.check_out), 'notes': h.notes or ''}
              for h in itin.hotels.select_related('config_hotel').all()]
    boats = [{'name': b.name or getattr(b.config_boat, 'name', '') or '',
              'check_in': _d(b.check_in), 'check_out': _d(b.check_out)}
             for b in itin.boats.select_related('config_boat').all()]

    cities = []
    for c in itin.cities.select_related('state__country__continent').all():
        st = getattr(c, 'state', None); co = getattr(st, 'country', None); cont = getattr(co, 'continent', None)
        cities.append({'name': c.name, 'state': getattr(st, 'name', '') or '',
                       'country': getattr(co, 'name', '') or '', 'continent': getattr(cont, 'name', '') or ''})

    images = [{'url': abs_url(im.image), 'caption': im.caption or ''}
              for im in itin.images.filter(day__isnull=True).order_by('order', 'id') if im.image]

    return {
        'name': itin.name,
        'days': days,
        'inclusions': incl,
        'info_included': getattr(itin, 'info_included', '') or '',
        'info_not_included': getattr(itin, 'info_not_included', '') or '',
        'flights': flights,
        'terrestre': terrestre,
        'hotels': hotels,
        'boats': boats,
        'cities': cities,
        'info': {k: (getattr(itin, k, '') or '') for k, _ in INFO_FIELDS},
        # Mapa: os pontos nativos mandam; o embed antigo do Google só entra em
        # roteiros legados que ainda não foram remontados aqui dentro.
        'map_url': _points_map_url(itin) or _map_url(getattr(itin, 'map_embed_url', '') or ''),
        'map_points': [{'title': p.title or '', 'description': p.description or '',
                        'lat': p.latitude, 'lng': p.longitude, 'image': abs_url(p.image)}
                       for p in itin.map_points.all()
                       if p.latitude is not None and p.longitude is not None],
        'images': images,
    }


def _agency_of(enrollment, request):
    """(nome, logo_url) da agência do voucher: a agência sob a qual o passageiro está
    INSCRITO nesta lista (ListEnrollment.agency) e, se não houver, a 1ª agência do
    passageiro. A logo entra no topo do voucher."""
    ag = getattr(enrollment, 'agency', None) or enrollment.passenger.agencies.first()
    if not ag:
        return (None, None)
    name = ag.display_name
    url = None
    if ag.logo:
        url = request.build_absolute_uri(ag.logo.url) if request else ag.logo.url
    return (name, url)


def anexos_de(entry, passenger_id, campo='flight_confirmations'):
    """Os anexos daquele VOUCHER que são DAQUELA PESSOA.

    O voucher do casal é um só e leva os anexos dos dois; a linha da lista de
    passageiros, não — ali cada um responde pelo seu bilhete e pelo seu seguro.
    Sem este recorte, anexar o aéreo de um fazia a coluna do outro ficar verde
    (relato do Fred, 24/09/2026).

    O anexo SEM dono (`passenger_id=None`) é de antes desta regra: ele vale para
    o voucher inteiro, então aparece para todo mundo do voucher — tirá-lo da
    vista seria esconder o que já estava anexado.
    """
    return [a for a in (entry.get(campo) or [])
            if a.get('passenger_id') in (None, passenger_id)]


def build_entries(passenger_list, request=None, voucher=None, agency_ids=None):
    """Lista de vouchers (por passageiro/casal) da lista. Cada voucher leva a logo
    da agência do passageiro (do casal, a do 1º) e, se houver, a URL da captura de
    tela da confirmação do voo (que no PDF vira uma página própria ao final).

    `agency_ids` (usuário de agência): restringe aos passageiros registrados sob
    uma dessas agências NESTA lista — a agência só vê os passageiros dela."""
    from config_api.models import ConfigAccommodation
    from trips.models import ListEnrollment

    # entry_key -> [ {id, url, title, kind, is_pdf}, ... ] dos ANEXOS do voucher,
    # ordenados e SEPARADOS POR TIPO: voo e seguro são duas filas, e no PDF as
    # páginas saem primeiro as de voo e depois as de seguro.
    # Vários anexos por voucher; cada um vira uma página própria.
    fc_map = {}
    seg_map = {}
    dl_map = {}   # entry_key -> downloaded_at (ISO) — quando a agência baixou
    if voucher is not None:
        for fc in voucher.flight_confirmations.select_related('passenger').order_by('order', 'id'):
            if not fc.image:
                continue
            try:
                url = request.build_absolute_uri(fc.image.url) if request else fc.image.url
            except Exception:
                url = None
            alvo = seg_map if fc.kind == 'seguro' else fc_map
            alvo.setdefault(fc.entry_key, []).append({
                'id': fc.id, 'url': url, 'title': fc.title or '',
                'kind': fc.kind,
                # O PDF do voucher precisa saber ANTES de baixar: página de PDF
                # se desenha com o pdf.js, imagem vai direto no `addImage`.
                'is_pdf': fc.e_pdf,
                # DE QUEM É. No voucher do casal cada um tem o seu bilhete e o
                # seu seguro; sem isto os dois dividiam o mesmo anexo. `None` é
                # o anexo antigo (anterior a 24/09/2026), que vale para o
                # voucher inteiro — como sempre valeu.
                'passenger_id': fc.passenger_id,
                'passenger_name': (fc.passenger.full_name if fc.passenger_id else ''),
            })
        def _user_card(u):
            if not u:
                return {'name': 'Usuário', 'email': '', 'avatar': None}
            avatar = None
            perms = getattr(u, 'permissions', None)
            if perms and getattr(perms, 'avatar', None):
                try:
                    avatar = request.build_absolute_uri(perms.avatar.url) if request else perms.avatar.url
                except Exception:
                    avatar = None
            return {'name': (u.get_full_name() or u.get_username()), 'email': u.email or '', 'avatar': avatar}

        for d in voucher.downloads.select_related('user', 'user__permissions').all():
            dl_map.setdefault(d.entry_key, []).append({
                **_user_card(d.user),
                'at': d.downloaded_at.isoformat() if d.downloaded_at else None,
                'count': d.count,
            })
        # Mais recente primeiro (a query já ordena por -downloaded_at).

    # Tipos de acomodação RESOLVIDOS do roteiro da lista: os exclusivos do roteiro
    # se existirem, senão os globais (mesma regra "substituir" dos seletores) —
    # assim o casal/single é detectado com os tipos que o roteiro realmente usa.
    _rot_ids = list(passenger_list.roteiros.values_list('id', flat=True))
    _scoped = ConfigAccommodation.objects.filter(itinerary_id__in=_rot_ids) if _rot_ids else ConfigAccommodation.objects.none()
    types = list(_scoped) if _scoped.exists() else list(ConfigAccommodation.objects.filter(itinerary__isnull=True))
    ens = (ListEnrollment.objects
           .filter(passenger_list=passenger_list, passenger__isnull=False)
           .select_related('passenger', 'agency')
           .prefetch_related('passenger__agencies')
           .order_by('order_in_list', 'id'))
    if agency_ids is not None:
        ens = ens.filter(agency_id__in=agency_ids)

    def is_couple(accom):
        t = _find_accom_type(types, accom)
        return bool(t and t.is_couple)

    def tipo_do_apto(accom):
        """O TIPO da acomodação ("Duplo Matrimonial"), e não a etiqueta do
        quarto ("Duplo Casal 2"): a capa do voucher diz ao passageiro em que
        tipo de apartamento ele está, e o número do quarto é assunto interno da
        lista."""
        t = _find_accom_type(types, accom)
        return (t.name if t else (accom or '')).strip()

    couple_rooms = {}   # accom_name -> [enrollment,...]
    singles = []
    accom_members = {}  # accom_name -> [(passenger_id, full_name),...] p/ "A compartilhar com"
    for en in ens:
        accom = (en.accommodation or '').strip()
        if accom:
            accom_members.setdefault(accom, []).append((en.passenger_id, en.passenger.full_name))
        if accom and is_couple(accom):
            couple_rooms.setdefault(accom, []).append(en)
        else:
            singles.append(en)

    # Outros passageiros do MESMO quarto (mesma acomodação), fora os do próprio voucher.
    def roommates_of(accom, own_ids):
        return [name for pid, name in accom_members.get((accom or '').strip(), []) if pid not in own_ids]

    entries = []
    for accom, group in couple_rooms.items():
        ag_name, ag_logo = _agency_of(group[0], request)
        key = f'room:{accom}'
        entries.append({
            'key': key,
            'is_couple': True,
            'accommodation': accom,
            'accommodation_type': tipo_do_apto(accom),
            'passengers': [e.passenger.full_name for e in group],
            'passenger_ids': [e.passenger_id for e in group],
            'passenger_genders': [getattr(e.passenger, 'gender', '') or '' for e in group],
            'roommates': roommates_of(accom, {e.passenger_id for e in group}),
            'agency_name': ag_name,
            'agency_logo': ag_logo,
            'flight_confirmations': fc_map.get(key, []),
            'insurance_attachments': seg_map.get(key, []),
            # Compat: 1ª imagem (badge "tem voo" / visualização simples em outras telas).
            'flight_confirmation': (fc_map.get(key) or [{}])[0].get('url'),
            'downloaded': bool(dl_map.get(key)),
            'downloads': dl_map.get(key, []),
            'download_count': sum(d['count'] for d in dl_map.get(key, [])),
            'downloaded_at': (dl_map.get(key) or [{}])[0].get('at'),
            'downloaded_by': (dl_map.get(key) or [{}])[0].get('name'),
        })
    for en in singles:
        ag_name, ag_logo = _agency_of(en, request)
        key = f'pax:{en.id}'
        entries.append({
            'key': key,
            'is_couple': False,
            'accommodation': en.accommodation or '',
            'accommodation_type': tipo_do_apto(en.accommodation),
            'passengers': [en.passenger.full_name],
            'passenger_ids': [en.passenger_id],
            'passenger_genders': [getattr(en.passenger, 'gender', '') or ''],
            'roommates': roommates_of(en.accommodation, {en.passenger_id}),
            'agency_name': ag_name,
            'agency_logo': ag_logo,
            'flight_confirmations': fc_map.get(key, []),
            'insurance_attachments': seg_map.get(key, []),
            # Compat: 1ª imagem (badge "tem voo" / visualização simples em outras telas).
            'flight_confirmation': (fc_map.get(key) or [{}])[0].get('url'),
            'downloaded': bool(dl_map.get(key)),
            'downloads': dl_map.get(key, []),
            'download_count': sum(d['count'] for d in dl_map.get(key, [])),
            'downloaded_at': (dl_map.get(key) or [{}])[0].get('at'),
            'downloaded_by': (dl_map.get(key) or [{}])[0].get('name'),
        })
    return entries
