from decimal import Decimal, ROUND_HALF_UP, ROUND_CEILING, ROUND_FLOOR

from django.db import transaction
from django.utils import timezone
from rest_framework import serializers

from agencies.models import Agency
from config_api.models import ConfigAccommodation, ConfigExchangeRate, ContractClause
from itineraries.publicado import campo
from passengers.models import Passenger
from trips.models import PassengerList

from users_api.permissions import has_any_perm

from .models import (Contract, ContractAccommodationLine, ContractGuest,
                     ContractInstallment, ContractAdjustment, ContractOptional)


def _default_exchange_rate(from_currency='USD', to_currency='BRL', payment_type='parcelado'):
    """Taxa padrão das Configurações: à vista usa `rate`, parcelado usa
    `rate_installment` (cada moeda tem os dois valores)."""
    row = ConfigExchangeRate.objects.filter(from_currency=from_currency, to_currency=to_currency).first()
    if not row:
        return None
    return row.rate if payment_type == 'a_vista' else (row.rate_installment or row.rate)


def avista_discount_source(itinerary=None):
    """Fonte efetiva do desconto à vista: o OVERRIDE do roteiro (se configurado —
    a_vista_discount_value não nulo) tem prioridade; senão o padrão do sistema
    (Configurações → Opções de pagamento à vista, em SystemSettings). Retorna (mode, value).

    O override do roteiro é o PUBLICADO: desconto é dinheiro, e mexer no número
    sem publicar mudaria o valor de um contrato em fechamento."""
    valor_do_roteiro = campo(itinerary, 'a_vista_discount_value') if itinerary is not None else None
    if valor_do_roteiro is not None:
        return (campo(itinerary, 'a_vista_discount_mode') or 'percent', Decimal(valor_do_roteiro or 0))
    from config_api.models import SystemSettings
    ss = SystemSettings.get()
    return (ss.a_vista_discount_mode or 'percent', Decimal(ss.a_vista_discount_value or 0))


def avista_discount_usd(payment_type, base_total_usd, exchange_rate, itinerary=None):
    """Desconto à vista em USD, da fonte efetiva (override do roteiro senão sistema).
    Só quando payment_type='a_vista'. percent → % do total; valor → R$ pelo câmbio;
    limitado ao total."""
    if (payment_type or '') != 'a_vista':
        return Decimal('0')
    mode, dv = avista_discount_source(itinerary)
    if dv <= 0:
        return Decimal('0')
    if mode == 'valor':
        disc = (dv / exchange_rate) if exchange_rate else Decimal('0')
    else:
        disc = Decimal(base_total_usd) * dv / Decimal('100')
    return max(Decimal('0'), min(Decimal(base_total_usd), disc))


def passenger_phone(p):
    """Telefone de CONTATO do passageiro (contrato/assinatura): o "Telefone"
    principal (phone1, campo obrigatório do cadastro) tem prioridade; cai no
    celular/2º telefone se vazio. Antes lia-se só `mobile` (Celular, opcional),
    que costuma estar vazio — daí "Sem telefone" mesmo com o Telefone preenchido."""
    return ((p.phone1 or '').strip() or (p.mobile or '').strip() or (p.phone2 or '').strip())


def _passenger_brief(p):
    return {
        'id': p.id, 'full_name': p.full_name, 'gender': p.gender,
        'birth_date': p.birth_date, 'passport': p.passport, 'cpf': p.cpf,
        'mobile': passenger_phone(p), 'email': p.email,
    }


def _agency_brief(a):
    name = a.company_name if a.person_type == 'fisica' and a.company_name else (a.name or a.company_name)
    return {
        'id': a.id, 'name': name or str(a), 'cnpj': a.cnpj, 'phone': a.phone,
        'mobile': a.mobile, 'email': a.email, 'responsible': a.responsible,
        'address': ', '.join(filter(None, [a.street, a.number, a.neighborhood, a.city, a.state])),
        'commission_rate': a.commission_rate,
        # PIX que vai no contrato: o da UneWorld (padrão) ou o da agência
        # (use_agency_pix=True, só se a agência tiver PIX).
        'pix_key_type': a.pix_key_type, 'pix_key': a.pix_key, 'use_agency_pix': a.use_agency_pix,
    }


def _seller_brief(u):
    """Dados do vendedor que aparecem no contrato (nome, e-mail, telefone).
    Telefone vem do perfil (UserPermissions.phone)."""
    if not u:
        return None
    name = (f'{u.first_name} {u.last_name}'.strip()) or u.username or u.email
    phone = ''
    perms = getattr(u, 'permissions', None)
    if perms is not None:
        phone = perms.phone or ''
    return {'id': u.id, 'name': name, 'email': u.email or '', 'phone': phone}


def _valid_agency_seller(user_obj, agency):
    """True se `user_obj` pode ser o Vendedor da agência de um contrato daquela
    `agency`: basta ser membro da agência (qualquer usuário dela)."""
    if not user_obj or not agency:
        return False
    from agencies.models import AgencyMember
    return AgencyMember.objects.filter(agency=agency, user=user_obj).exists()


def _accom_display_name(obj):
    """Nome exibido da acomodação: tipo de hotel → rótulo denormalizado (cabine)
    → nome do grupo da cabine → '—'. Nunca estoura com FK null."""
    if getattr(obj, 'accommodation_type_id', None):
        return obj.accommodation_type.name
    if getattr(obj, 'accommodation_label', ''):
        return obj.accommodation_label
    if getattr(obj, 'ship_cabin_id', None):
        c = obj.ship_cabin
        return f'{c.category} — {c.name}' if c.category else c.name
    return None


class ContractAccommodationLineSerializer(serializers.ModelSerializer):
    accommodation_type_name = serializers.SerializerMethodField()
    total_usd = serializers.SerializerMethodField()

    class Meta:
        model  = ContractAccommodationLine
        fields = ['id', 'accommodation_type', 'accommodation_type_name',
                  'ship_cabin', 'accommodation_label', 'capacity', 'currency',
                  'value_per_person_usd', 'taxes_usd', 'quantity', 'order', 'total_usd',
                  # A referência do roteiro, congelada quando a linha foi puxada
                  # (ver o comentário no model): é com ela que a conferência
                  # compara, e não com a projeção do roteiro, que envelhece.
                  'itinerary_value_per_person_usd', 'itinerary_taxes_usd']

    def get_accommodation_type_name(self, obj):
        return _accom_display_name(obj)

    def get_total_usd(self, obj):
        return (obj.value_per_person_usd + obj.taxes_usd) * obj.quantity


class ContractGuestSerializer(serializers.ModelSerializer):
    passenger_data = serializers.SerializerMethodField()
    accommodation_type_name = serializers.SerializerMethodField()

    class Meta:
        model  = ContractGuest
        fields = ['id', 'passenger', 'passenger_data', 'accommodation_type', 'accommodation_type_name',
                  'ship_cabin', 'accommodation_label', 'capacity', 'room_group', 'order']

    def get_passenger_data(self, obj):
        return _passenger_brief(obj.passenger)

    def get_accommodation_type_name(self, obj):
        return _accom_display_name(obj)


class ContractInstallmentSerializer(serializers.ModelSerializer):
    """`by_card_invoice` diz que esta parcela é paga no cartão — e que, portanto,
    a data dela NÃO é uma data escolhida: é o dia em que a adquirente repassa.
    Quem mostra a parcela para o CLIENTE (o PDF do contrato, a tela do contrato)
    escreve "na fatura do cartão" em vez de uma data que não é dele.

    Quem responde é o TIPO da forma cadastrada (Configurações › Formas de
    Pagamento), nunca o nome — cada operadora escreve o dela como quer."""
    by_card_invoice = serializers.SerializerMethodField()

    def get_by_card_invoice(self, obj):
        from .repasseDoCartao import formas_de_cartao
        return (obj.payment_method or '').strip().lower() in formas_de_cartao()

    class Meta:
        model  = ContractInstallment
        fields = ['id', 'kind', 'installment_number', 'detail', 'due_date', 'value_brl', 'payment_method', 'order',
                  'by_card_invoice']


class ContractAdjustmentSerializer(serializers.ModelSerializer):
    class Meta:
        model  = ContractAdjustment
        fields = ['id', 'description', 'kind', 'mode', 'value_usd', 'value_brl', 'percent', 'order']


class ContractOptionalSerializer(serializers.ModelSerializer):
    """Opcional vendido no contrato + quem leva. `passengers` são ids de
    Passenger (não de hóspede: hóspede é recriado a cada gravação)."""
    passengers_data = serializers.SerializerMethodField()
    total_usd       = serializers.SerializerMethodField()

    class Meta:
        model  = ContractOptional
        fields = ['id', 'kind', 'optional_id', 'name', 'unit_value_usd',
                  'passengers', 'passengers_data', 'total_usd', 'order']

    def get_passengers_data(self, obj):
        return [_passenger_brief(p) for p in obj.passengers.all()]

    def get_total_usd(self, obj):
        # Conta em cima do prefetch (sem COUNT por linha). A retirada do aéreo é
        # desconto: sai negativa.
        total = (obj.unit_value_usd or 0) * len(obj.passengers.all())
        return -total if obj.kind == 'sem_aereo' else total

    def validate_unit_value_usd(self, v):
        # Opcional não desconta: valor negativo aqui viraria abatimento sem dono.
        if v is not None and v < 0:
            raise serializers.ValidationError('O valor do opcional não pode ser negativo.')
        return v

    # Valores de ajuste não podem ser negativos (o sinal vem do kind: acréscimo x
    # desconto). Sem isto, um "desconto" negativo viraria acréscimo disfarçado e um
    # valor absurdo zeraria/negativaria o total do contrato (fraude financeira).
    def validate_value_usd(self, v):
        if v is not None and v < 0:
            raise serializers.ValidationError('O valor não pode ser negativo.')
        return v

    def validate_value_brl(self, v):
        if v is not None and v < 0:
            raise serializers.ValidationError('O valor não pode ser negativo.')
        return v

    def validate_percent(self, v):
        if v is not None and (v < 0 or v > 100):
            raise serializers.ValidationError('O percentual deve estar entre 0 e 100.')
        return v


class ContractListSerializer(serializers.ModelSerializer):
    agency_name      = serializers.SerializerMethodField()
    contratante_name = serializers.SerializerMethodField()
    guest_names      = serializers.SerializerMethodField()
    signed_file      = serializers.SerializerMethodField()
    signed_verification = serializers.JSONField(read_only=True)
    last_due_date    = serializers.SerializerMethodField()   # última parcela (p/ Em pagamento/Pagos)

    class Meta:
        model  = Contract
        fields = ['id', 'reservation_number', 'contract_date', 'agency', 'agency_name',
                  'contratante', 'contratante_name', 'guest_names', 'package_name', 'departure_date',
                  'total_brl', 'total_usd', 'status', 'signature_type', 'stage', 'signed_file', 'signed_verification',
                  'autentique_document_id', 'parent_contract', 'parent_reservation',
                  'created_at', 'updated_at', 'sent_at', 'signed_at', 'reviewed_at', 'review_note',
                  'invoice_number', 'invoice_date', 'invoiced_at', 'last_due_date',
                  'is_deleted', 'deleted_at']

    parent_reservation = serializers.SerializerMethodField()

    def get_parent_reservation(self, obj):
        return (obj.parent_contract.reservation_number or f'#{obj.parent_contract_id}') if obj.parent_contract_id else None

    def get_last_due_date(self, obj):
        dates = [i.due_date for i in obj.installments.all() if i.due_date]
        return max(dates).isoformat() if dates else None

    def get_agency_name(self, obj):
        return _agency_brief(obj.agency)['name'] if obj.agency_id else ''

    def get_contratante_name(self, obj):
        return obj.contratante.full_name if obj.contratante_id else obj.payer_name

    def get_guest_names(self, obj):
        return [g.passenger.full_name for g in obj.guests.all() if g.passenger_id and g.passenger.full_name]

    def get_signed_file(self, obj):
        return f'/api/contracts/{obj.id}/signed-file/' if obj.signed_file else None


class ContractSerializer(serializers.ModelSerializer):
    accommodation_lines = ContractAccommodationLineSerializer(many=True, required=False)
    guests              = ContractGuestSerializer(many=True, required=False)
    installments        = ContractInstallmentSerializer(many=True, required=False)
    adjustments         = ContractAdjustmentSerializer(many=True, required=False)
    optionals           = ContractOptionalSerializer(many=True, required=False)
    clauses             = serializers.PrimaryKeyRelatedField(many=True, queryset=ContractClause.objects.all(), required=False)

    agency_data      = serializers.SerializerMethodField()
    contratante_data = serializers.SerializerMethodField()
    passenger_list_data = serializers.SerializerMethodField()
    itinerary_data      = serializers.SerializerMethodField()
    itinerary_departure_data = serializers.SerializerMethodField()
    clauses_data        = serializers.SerializerMethodField()
    seller_data         = serializers.SerializerMethodField()
    agency_seller_data  = serializers.SerializerMethodField()

    # Etapa e arquivo assinado mudam só pelas ações (send-for-signature/upload-signed).
    stage         = serializers.CharField(read_only=True)
    # URL autenticada (não a pública de /media) — null quando não há arquivo.
    signed_file   = serializers.SerializerMethodField()
    # Comprovante de pagamento (anexado junto do assinado) + quem pagou a UneWorld,
    # derivado da config da agência (PIX da agência → agência paga a Une; senão o
    # cliente paga direto na conta da Une).
    payment_receipt = serializers.SerializerMethodField()
    receipt_payer   = serializers.SerializerMethodField()
    # Conferência automática do assinado (só leitura; gravada no upload-signed).
    signed_verification = serializers.JSONField(read_only=True)
    # Calculados pelo backend — nunca digitados (ver _recalc_totals).
    total_usd     = serializers.DecimalField(max_digits=12, decimal_places=2, read_only=True)
    total_brl     = serializers.DecimalField(max_digits=12, decimal_places=2, read_only=True)
    # Comissão BRUTA da agência (o mesmo % embutido nos valores) — % + valor em US$/BRL.
    commission_pct = serializers.SerializerMethodField()
    commission_usd = serializers.SerializerMethodField()
    commission_brl = serializers.SerializerMethodField()
    # Imutáveis após a criação (ver create()).
    reservation_number = serializers.CharField(read_only=True)
    contract_date       = serializers.DateField(read_only=True)

    class Meta:
        model  = Contract
        fields = ['id', 'reservation_number', 'contract_date', 'agency', 'agency_data',
                  'passenger_list', 'passenger_list_data', 'itinerary', 'itinerary_data',
                  'itinerary_flight_departure', 'itinerary_terrestre_departure', 'itinerary_departure_data',
                  'contratante', 'contratante_data',
                  'payer_type', 'payer_name', 'payer_document', 'payer_birth_date', 'payer_gender',
                  'payer_email', 'payer_phone', 'payer_address',
                  'seller', 'seller_data', 'agency_seller', 'agency_seller_data',
                  'package_name', 'departure_date', 'return_date', 'departure_airport', 'observations',
                  'base_currency', 'payment_type', 'payment_gateway', 'payment_url', 'total_usd', 'total_brl', 'exchange_rate',
                  'a_vista_discount_usd', 'a_vista_discount_mode', 'a_vista_discount_value',
                  'commission_pct', 'commission_usd', 'commission_brl',
                  'round_step', 'round_mode', 'round_currency', 'signature_type',
                  'received_down_payment_brl', 'received_installments_brl',
                  'payment_plan_applied',
                  'stage', 'signed_file', 'payment_receipt', 'receipt_payer', 'signed_verification',
                  'reviewed_at', 'review_note', 'invoice_number', 'invoice_date', 'invoiced_at',
                  'autentique_document_id', 'autentique_data',
                  'accommodation_lines', 'guests', 'installments', 'adjustments', 'optionals',
                  'clauses', 'clauses_data', 'custom_clauses',
                  'parent_contract', 'parent_reservation',
                  'status', 'created_at', 'updated_at', 'is_deleted', 'deleted_at']
        read_only_fields = ['autentique_document_id', 'autentique_data', 'reviewed_at', 'review_note',
                            'invoice_number', 'invoice_date', 'invoiced_at', 'parent_contract', 'parent_reservation',
                            'a_vista_discount_usd', 'a_vista_discount_mode', 'a_vista_discount_value']

    parent_reservation = serializers.SerializerMethodField()

    def get_parent_reservation(self, obj):
        return (obj.parent_contract.reservation_number or f'#{obj.parent_contract_id}') if obj.parent_contract_id else None

    def validate_custom_clauses(self, value):
        # Sanitiza o HTML das cláusulas personalizadas antes de salvar (A-12).
        from core.sanitize import sanitize_custom_clauses
        return sanitize_custom_clauses(value)

    def validate_exchange_rate(self, v):
        # Câmbio é gravável pelo cliente e multiplica o total. Um valor <= 0 (negativo
        # é *truthy*, não cai no fallback) geraria total_brl negativo/zerado — fraude.
        if v is not None and v <= 0:
            raise serializers.ValidationError('O câmbio deve ser maior que zero.')
        return v

    def validate(self, attrs):
        # Segurança: usuário de agência não pode vincular um roteiro que ele não
        # enxerga (público ou exclusivo compartilhado com a agência dele).
        itinerary = attrs.get('itinerary', getattr(self.instance, 'itinerary', None))
        if itinerary is not None:
            from users_api.permissions import agency_scope_ids
            req = self.context.get('request')
            scope = agency_scope_ids(req.user) if req else None
            if scope is not None:
                ok = itinerary.visibility == 'public' or (
                    itinerary.visibility == 'agencies'
                    and itinerary.shared_agencies.filter(id__in=scope).exists())
                if not ok:
                    raise serializers.ValidationError(
                        {'itinerary': 'Este roteiro não está disponível para a sua agência.'})
            # Segurança: acomodações marcadas como OCUPADAS/ocultas no roteiro só podem
            # ser reservadas por quem tem a permissão contracts_book_occupied (a UI já
            # bloqueia; aqui é a rede de segurança contra chamada direta à API).
            lines = attrs.get('accommodation_lines')
            if lines:
                from users_api.permissions import has_any_perm
                cfg = getattr(itinerary, 'pricing', None)
                sel = (getattr(cfg, 'contract_accommodations', None) or []) if cfg else []
                hidden_ids = {int(e['type']) for e in sel
                              if isinstance(e, dict) and e.get('hidden') and e.get('type') is not None}
                if hidden_ids and not (req and has_any_perm(req.user, 'contracts_book_occupied')):
                    for line in lines:
                        at = line.get('accommodation_type')
                        at_id = getattr(at, 'id', at)
                        if at_id is not None and int(at_id) in hidden_ids:
                            raise serializers.ValidationError({'accommodation_lines':
                                'Uma das acomodações selecionadas está marcada como ocupada e '
                                'você não tem permissão para reservá-la.'})
        # Só exige obrigatórios quando o contrato é EXPLICITAMENTE finalizado
        # (status='ativo' vindo no payload). Autosave/rascunho/prévia — que não
        # mandam status='ativo' — podem ser salvos incompletos.
        if attrs.get('status') != 'ativo':
            return attrs
        # Finalizado: exige agência e contratante (ou dados manuais do pagante).
        agency = attrs.get('agency', getattr(self.instance, 'agency', None))
        if not agency:
            raise serializers.ValidationError({'agency': 'Selecione a agência.'})
        contratante = attrs.get('contratante', getattr(self.instance, 'contratante', None))
        payer_name  = attrs.get('payer_name', getattr(self.instance, 'payer_name', ''))
        if not contratante and not payer_name:
            raise serializers.ValidationError(
                {'contratante': 'Selecione um contratante cadastrado ou preencha os dados manualmente.'})
        return attrs

    def get_agency_data(self, obj):
        return _agency_brief(obj.agency) if obj.agency_id else None

    def _commission_usd(self, obj):
        """Comissão BRUTA da agência: % cadastrado na agência sobre o subtotal por
        pessoa (sem taxas) — o mesmo valor embutido no total (ver _recalc_totals)."""
        rate = obj.agency.commission_rate if obj.agency_id else None
        if not rate:
            return None
        value_subtotal = sum(
            (line.value_per_person_usd or Decimal('0')) * line.quantity
            for line in obj.accommodation_lines.all()
        )
        comm = Decimal(value_subtotal) * (rate / Decimal('100'))
        return comm.quantize(Decimal('0.01')) if comm else None

    def get_commission_pct(self, obj):
        rate = obj.agency.commission_rate if obj.agency_id else None
        return rate or None

    def get_commission_usd(self, obj):
        return self._commission_usd(obj)

    def get_commission_brl(self, obj):
        comm = self._commission_usd(obj)
        if not comm or not obj.exchange_rate:
            return None
        return (comm * obj.exchange_rate).quantize(Decimal('0.01'))

    def get_seller_data(self, obj):
        # Vendedor da operadora que aparece no contrato: o escolhido ou o criador.
        return _seller_brief(obj.seller or obj.created_by)

    def get_agency_seller_data(self, obj):
        # Vendedor da agência (pode não existir).
        return _seller_brief(obj.agency_seller)

    def get_clauses_data(self, obj):
        # Cláusulas cadastradas (M2M) + as personalizadas deste contrato. O PDF e a
        # revisão consomem essa lista única, então as personalizadas aparecem sem
        # nenhuma mudança extra de renderização. Mesma resolução do roteiro: se
        # uma personalizada trouxer a marca `override_of` de uma cadastrada que
        # também está marcada, ela é o texto DAQUELA cláusula — não uma segunda.
        from core.clausulas import resolver_clausulas
        return resolver_clausulas(obj.clauses.all(), obj.custom_clauses)

    def get_contratante_data(self, obj):
        if obj.contratante_id:
            return _passenger_brief(obj.contratante)
        if obj.payer_name:
            return {
                'id': None, 'full_name': obj.payer_name, 'gender': obj.payer_gender,
                'birth_date': obj.payer_birth_date, 'passport': '', 'cpf': obj.payer_document,
                'mobile': obj.payer_phone, 'email': obj.payer_email, 'address': obj.payer_address,
                'payer_type': obj.payer_type,
            }
        return None

    def get_itinerary_data(self, obj):
        """O roteiro COMO ELE FOI PUBLICADO — é o que o contrato vende.

        O contrato já tirava os preços e as cláusulas da foto; nome, datas e
        moeda vinham do roteiro vivo, então a mesma linha da tela misturava as
        duas versões e um roteiro renomeado (ou com as datas ainda em estudo)
        aparecia num contrato que fora assinado com as datas antigas.
        """
        if not obj.itinerary_id:
            return None
        it = obj.itinerary
        return {'id': it.id, 'name': campo(it, 'name'),
                'start_date': campo(it, 'start_date'), 'end_date': campo(it, 'end_date'),
                'base_currency': campo(it, 'base_currency')}

    def get_itinerary_departure_data(self, obj):
        """Rótulo da partida escolhida (aeroporto ou cidade) para exibir no contrato."""
        if obj.itinerary_flight_departure_id:
            ap = obj.itinerary_flight_departure.airport
            label = ' · '.join(filter(None, [getattr(ap, 'iata_code', None), getattr(ap, 'name', None)])) if ap else 'Aeroporto'
            return {'mode': 'aereo', 'id': obj.itinerary_flight_departure_id, 'label': label}
        if obj.itinerary_terrestre_departure_id:
            c = obj.itinerary_terrestre_departure.city
            label = ', '.join(filter(None, [getattr(c, 'name', None), getattr(getattr(c, 'state', None), 'name', None)])) if c else 'Cidade'
            return {'mode': 'terrestre', 'id': obj.itinerary_terrestre_departure_id, 'label': label}
        return None

    def get_signed_file(self, obj):
        return f'/api/contracts/{obj.id}/signed-file/' if obj.signed_file else None

    def get_payment_receipt(self, obj):
        return f'/api/contracts/{obj.id}/receipt/' if obj.payment_receipt else None

    def get_receipt_payer(self, obj):
        # Quem paga a UneWorld, pela config da agência: PIX da agência no contrato
        # → a agência recebe do cliente e repassa (agência → Une); senão o cliente
        # paga direto na conta da UneWorld (cliente → Une). Sem agência: cliente.
        if obj.agency_id and getattr(obj.agency, 'use_agency_pix', False):
            return 'agencia'
        return 'cliente'

    def get_passenger_list_data(self, obj):
        if not obj.passenger_list_id:
            return None
        pl = obj.passenger_list
        return {'id': pl.id, 'name': pl.name, 'start_date': pl.start_date, 'end_date': pl.end_date,
                'airport_name': pl.default_airport.name if pl.default_airport_id else ''}

    def _save_children(self, contract, accommodation_lines, guests, installments, clauses,
                       adjustments=None, optionals=None):
        """Apaga e recria os filhos do contrato.

        Quem manda na ORDEM é a POSIÇÃO na lista, não o `order` que o cliente
        mandou: a lista chega na ordem em que a tela a mostra, e é essa que vale.
        O `order` do payload é descartado — mandá-lo junto do índice explodia com
        "got multiple values for keyword argument 'order'", um 500 no meio da
        gravação do contrato (o campo é gravável no serializer, então qualquer
        cliente podia derrubar a rota sem estar errado).
        """
        def sem_ordem(row):
            row = dict(row)
            row.pop('order', None)
            return row

        if optionals is not None:
            # Um a um (e não bulk_create): o "quem leva" é M2M e só existe
            # depois de a linha ter id.
            contract.optionals.all().delete()
            for i, row in enumerate(optionals):
                row = sem_ordem(row)
                pax = row.pop('passengers', [])
                opt = ContractOptional.objects.create(contract=contract, order=i, **row)
                if pax:
                    opt.passengers.set(pax)
        if adjustments is not None:
            contract.adjustments.all().delete()
            ContractAdjustment.objects.bulk_create([
                ContractAdjustment(contract=contract, order=i, **sem_ordem(row))
                for i, row in enumerate(adjustments)
            ])
        if accommodation_lines is not None:
            contract.accommodation_lines.all().delete()
            ContractAccommodationLine.objects.bulk_create([
                ContractAccommodationLine(contract=contract, order=i, **sem_ordem(row))
                for i, row in enumerate(accommodation_lines)
            ])
        if guests is not None:
            contract.guests.all().delete()
            ContractGuest.objects.bulk_create([
                ContractGuest(contract=contract, order=i, **sem_ordem(row))
                for i, row in enumerate(guests)
            ])
        if installments is not None:
            # As parcelas NÃO podem ser apagadas e recriadas como os outros
            # filhos: elas carregam os RECEBIMENTOS (baixa do Financeiro), e um
            # delete levaria o dinheiro já baixado junto, em silêncio. Então
            # atualizamos as existentes na mesma ordem, criamos o que falta e só
            # apagamos a sobra — recusando apagar uma parcela que já recebeu.
            atuais = list(contract.installments.order_by('order', 'id'))
            for i, row in enumerate(installments):
                row = sem_ordem(row)
                if i < len(atuais):
                    inst = atuais[i]
                    for campo, valor in row.items():
                        setattr(inst, campo, valor)
                    inst.order = i
                    inst.save()
                else:
                    ContractInstallment.objects.create(contract=contract, order=i, **row)
            sobra = atuais[len(installments):]
            com_recebimento = [x for x in sobra if x.payments.exists()]
            if com_recebimento:
                rotulos = ', '.join(
                    'Entrada' if x.kind == 'entrada' else f'Parcela {x.installment_number or ""}'.strip()
                    for x in com_recebimento)
                raise serializers.ValidationError({'installments': (
                    f'Não dá para remover {rotulos}: já há recebimento registrado nessa(s) parcela(s). '
                    'Desfaça a baixa no Financeiro antes de reduzir o parcelamento.')})
            for x in sobra:
                x.delete()

        # Cláusulas do contrato: exatamente o que foi enviado. As "padrão"
        # (is_default) já vêm PRÉ-MARCADAS no formulário/roteiro, mas podem ser
        # DESMARCADAS por contrato/roteiro — então respeitamos a escolha e NÃO
        # forçamos as padrão de volta (senão desmarcar não teria efeito).
        if clauses is not None:
            contract.clauses.set([c.id for c in clauses])

    # ── Auditoria: os filhos do contrato são salvos com bulk_create (não disparam
    # signal), então mudanças em hóspedes/parcelas/ajustes/acomodações (inclusive
    # checkboxes) ficariam invisíveis. Tiramos um snapshot antes/depois e logamos
    # o diff completo — igual ao ItinerarySerializer. ──
    def _child_dict(self, obj):
        from audit.tracking import obj_to_dict
        d = obj_to_dict(obj)
        d.pop('id', None)
        return d

    def _audit_snapshot(self, contract):
        from audit.tracking import obj_to_dict
        snap = dict(obj_to_dict(contract))
        for rel, label in (('accommodation_lines', 'Acomodações'), ('guests', 'Hóspedes'),
                           ('installments', 'Parcelas'), ('adjustments', 'Ajustes'),
                           ('optionals', 'Opcionais')):
            try:
                snap[label] = [self._child_dict(o) for o in getattr(contract, rel).all().order_by('order', 'id')]
            except Exception:
                pass
        try:
            snap['Cláusulas'] = sorted(str(c) for c in contract.clauses.all())
        except Exception:
            pass
        return snap

    def _log_update(self, contract, old, new, action='update'):
        changes = {k: {'antes': old.get(k), 'depois': v} for k, v in new.items() if old.get(k) != v}
        if not changes:
            return
        from audit.models import AuditLog
        from audit.tracking import user_display
        from audit.middleware import get_current_user, get_current_ip
        user = get_current_user()
        AuditLog.objects.create(
            user=user, user_display=user_display(user), action=action,
            model_name='Contract', model_label='Contrato',
            object_id=str(contract.pk), object_repr=str(contract)[:500],
            changes=changes, ip_address=get_current_ip(),
        )

    def _recalc_totals(self, contract):
        """Soma total (USD) vem das linhas de acomodação; câmbio vem da
        configuração de Câmbio quando o contrato não tem um valor próprio;
        total em BRL é derivado dos dois — nada disso é digitado manualmente."""
        accom_total = sum(
            (line.value_per_person_usd + line.taxes_usd) * line.quantity
            for line in contract.accommodation_lines.all()
        )
        exchange_rate = contract.exchange_rate or _default_exchange_rate(
            from_currency=contract.base_currency or 'USD', payment_type=contract.payment_type or 'parcelado')
        adjustments = list(contract.adjustments.all())
        # Acréscimo soma; desconto subtrai. Percentual incide sobre o subtotal das
        # acomodações; ajustes em BRL convertem pelo câmbio. A comissão tem
        # tratamento próprio abaixo (não entra aqui).
        adj_total = Decimal('0')
        for a in adjustments:
            if a.kind == 'comissao':
                continue
            amount = a.amount_usd(accom_total, exchange_rate)
            adj_total += amount if a.kind == 'acrescimo' else -amount
        # Comissão da agência: % cadastrado na agência sobre o valor/pessoa (sem
        # taxas). NÃO é somada ao total — ela JÁ está embutida no nosso markup (sai
        # da NOSSA margem, não é cobrada por cima do cliente). É calculada aqui só
        # como referência (informativa) e como TETO do "abater comissão" abaixo.
        commission = Decimal('0')
        if contract.agency_id and contract.agency.commission_rate:
            value_subtotal = sum(
                line.value_per_person_usd * line.quantity
                for line in contract.accommodation_lines.all()
            )
            commission = Decimal(value_subtotal) * (contract.agency.commission_rate / Decimal('100'))
        # "Abater comissão": desconto no total do cliente, limitado ao valor da
        # comissão (100% = valor cheio da comissão; R$/US$ limitados a ela).
        comm_disc = Decimal('0')
        ca = next((a for a in adjustments if a.kind == 'comissao'), None)
        if ca and commission:
            if ca.mode == 'percentual':
                d = commission * ca.percent / 100
            elif ca.mode == 'valor_brl':
                d = (ca.value_brl / exchange_rate) if exchange_rate else Decimal('0')
            else:
                d = ca.value_usd
            comm_disc = max(Decimal('0'), min(Decimal(d), commission))
        # OPCIONAIS: adicional vendido à parte, por pessoa. Não está no preço do
        # pacote (o roteiro o exclui do cálculo de propósito), então ele entra
        # aqui — valor por pessoa × quantos levam.
        opt_total = Decimal('0')
        for o in contract.optionals.prefetch_related('passengers'):
            parcial = (o.unit_value_usd or Decimal('0')) * len(o.passengers.all())
            # Retirar o aéreo é o único item que DESCONTA: quem chega por conta
            # própria não paga a passagem que o pacote traz.
            opt_total += -parcial if o.kind == 'sem_aereo' else parcial
        # Total do cliente = acomodações (venda + taxas) + opcionais + ajustes −
        # abatimento. SEM somar a comissão da agência (embutida no markup).
        total_usd = accom_total + opt_total + adj_total - comm_disc
        # Desconto à vista (global) abate do total quando o pagamento é à vista.
        # Guarda um snapshot (valor + modo + %) para exibir a linha no PDF e na tela.
        avista_disc = avista_discount_usd(contract.payment_type, total_usd, exchange_rate, contract.itinerary)
        total_usd = total_usd - avista_disc
        # Rede de segurança: o total nunca fica negativo (um desconto grande não vira
        # "a operadora deve ao cliente"). Piso em zero.
        if total_usd < 0:
            total_usd = Decimal('0')
        contract.a_vista_discount_usd = avista_disc
        if avista_disc > 0:
            mode, value = avista_discount_source(contract.itinerary)
            contract.a_vista_discount_mode  = mode or ''
            contract.a_vista_discount_value = value or Decimal('0')
        else:
            contract.a_vista_discount_mode  = ''
            contract.a_vista_discount_value = Decimal('0')
        total_brl = total_usd * exchange_rate if exchange_rate else None

        # Arredondamento opcional: arredonda a moeda escolhida pro múltiplo de
        # round_step e deriva a outra pelo câmbio (mantém total_usd*câmbio = total_brl).
        step = contract.round_step or 0
        if step > 0:
            def _round(v):
                q = Decimal(v) / step
                if contract.round_mode == 'up':     q = q.to_integral_value(rounding=ROUND_CEILING)
                elif contract.round_mode == 'down': q = q.to_integral_value(rounding=ROUND_FLOOR)
                else:                               q = q.to_integral_value(rounding=ROUND_HALF_UP)
                return q * step
            if contract.round_currency == 'usd':
                total_usd = _round(total_usd)
                total_brl = total_usd * exchange_rate if exchange_rate else None
            elif total_brl is not None:
                total_brl = _round(total_brl)
                if exchange_rate:
                    total_usd = (total_brl / exchange_rate).quantize(Decimal('0.01'))

        contract.total_usd     = total_usd
        contract.exchange_rate = exchange_rate
        contract.total_brl     = total_brl
        contract.save(update_fields=['total_usd', 'exchange_rate', 'total_brl',
                                     'a_vista_discount_usd', 'a_vista_discount_mode', 'a_vista_discount_value'])

    # Etapas em que o contrato já saiu da mesa: assinado, em conferência/pagamento
    # ou faturado. Valores acordados não são recalculados nem recusados aqui — o
    # histórico manda (ver `_conferir_soma_do_parcelamento`).
    ETAPAS_PROTEGIDAS = ('assinado', 'conf_pagamento', 'em_pagamento', 'faturado', 'aprovado')

    def _conferir_soma_do_parcelamento(self, contract):
        """entrada + parcelas TEM de fechar com o total do contrato.

        O total é calculado aqui no servidor (`_recalc_totals`), então a conferência
        acontece depois dele. Existe porque o parcelamento é o que o cliente
        assina: uma soma que não fecha vira cobrança a mais ou a menos, e o erro
        só apareceria no financeiro, meses depois.

        Contrato JÁ ASSINADO/faturado passa sem barreira: o valor dele é histórico
        e não pode ser bloqueado por uma regra criada depois. Pagamento à vista
        também fica fora — ali o valor pago pode ter desconto próprio.
        """
        from .parcelamento import para_centavos, soma_confere
        if contract.payment_type == 'a_vista':
            return
        if contract.stage in self.ETAPAS_PROTEGIDAS:
            return
        total = contract.total_brl
        if total is None:
            return
        linhas = list(contract.installments.all())
        if not linhas:
            return
        entrada_c = sum(para_centavos(l.value_brl) for l in linhas if l.kind == 'entrada')
        parcelas_c = [para_centavos(l.value_brl) for l in linhas if l.kind != 'entrada']
        if soma_confere(para_centavos(total), entrada_c, parcelas_c):
            return
        soma = para_centavos(total) - (entrada_c + sum(parcelas_c))
        raise serializers.ValidationError({'installments': (
            'A soma da entrada com as parcelas não fecha com o total do contrato '
            f'(faltam R$ {abs(soma) / 100:.2f} {"a mais" if soma < 0 else "a menos"}). '
            'Ajuste as parcelas ou a entrada — o contrato precisa somar exatamente o total.'
        )})

    def create(self, validated_data):
        accommodation_lines = validated_data.pop('accommodation_lines', [])
        guests              = validated_data.pop('guests', [])
        installments        = validated_data.pop('installments', [])
        adjustments         = validated_data.pop('adjustments', [])
        optionals           = validated_data.pop('optionals', [])
        clauses              = validated_data.pop('clauses', [])
        request = self.context.get('request')

        # Data da contratação é sempre hoje — não é um campo preenchido pelo usuário.
        validated_data['contract_date'] = timezone.now().date()
        # Sem forma de assinatura informada, herda o padrão global da Operadora.
        if not validated_data.get('signature_type'):
            from config_api.models import OperatingCompany
            validated_data['signature_type'] = OperatingCompany.get().default_signature_type
        # Totais (USD/BRL) são sempre calculados — nunca aceitos do payload.
        validated_data.pop('total_usd', None)
        validated_data.pop('total_brl', None)
        # Contratante e dados manuais (payer_*) são mutuamente exclusivos —
        # escolher um passageiro cadastrado limpa os dados digitados à mão.
        if validated_data.get('contratante'):
            for f in ('payer_type', 'payer_name', 'payer_document', 'payer_birth_date',
                      'payer_gender', 'payer_email', 'payer_phone', 'payer_address'):
                validated_data.pop(f, None)

        user = getattr(request, 'user', None) if request else None
        # Usuário de agência: o contrato é SEMPRE de uma agência dele. Se não
        # escolheu (ou escolheu uma fora do escopo), força para a agência dele.
        from users_api.permissions import agency_scope_ids
        scope = agency_scope_ids(user)
        if scope is not None:
            ag = validated_data.get('agency')
            if not (ag and ag.id in scope):
                from agencies.models import Agency
                validated_data['agency'] = Agency.objects.filter(id__in=scope).first()
        # Vendedor: por padrão é o próprio criador. Só pode ser outro usuário se
        # quem cria tiver a permissão contracts_change_seller — senão é forçado
        # ao criador, mesmo que o payload tente mandar outro.
        requested_seller = validated_data.pop('seller', None)
        if requested_seller and user and has_any_perm(user, 'contracts_change_seller'):
            validated_data['seller'] = requested_seller
        else:
            validated_data['seller'] = user
        # Vendedor da AGÊNCIA: usuário de agência = ele próprio; operadora escolhe
        # um membro da agência com a tag Vendedor (validado). Senão, fica vazio.
        requested_agency_seller = validated_data.pop('agency_seller', None)
        if scope is not None:
            validated_data['agency_seller'] = user
        elif _valid_agency_seller(requested_agency_seller, validated_data.get('agency')):
            validated_data['agency_seller'] = requested_agency_seller
        else:
            validated_data['agency_seller'] = None

        # Cláusulas personalizadas só são aceitas de quem tem a permissão.
        if not (user and has_any_perm(user, 'contracts_custom_clauses')):
            validated_data.pop('custom_clauses', None)

        # Atômico: contrato + filhos (hóspedes/parcelas/acomodações/ajustes) +
        # totais formam UM documento financeiro. Sem isso (ATOMIC_REQUESTS=False),
        # uma falha no meio deixaria um contrato sem filhos ou com totais errados.
        with transaction.atomic():
            contract = Contract(created_by=user, **validated_data)
            contract._skip_audit_signal = True   # eu logo o 'create' completo abaixo
            contract.save()
            # Reserva nº: sequencial e único — gerado a partir do próprio id, sem
            # precisar de um contador separado nem de digitação manual.
            if not contract.reservation_number:
                contract.reservation_number = f'{contract.id:06d}'
                contract.save(update_fields=['reservation_number'])

            self._save_children(contract, accommodation_lines, guests, installments, clauses, adjustments, optionals)
            self._recalc_totals(contract)
            self._conferir_soma_do_parcelamento(contract)
            # Loga o create COM os filhos + cláusulas (o signal escalar sozinho não pega).
            self._log_update(contract, {}, self._audit_snapshot(contract), action='create')
        # Contrato de reserva: os nomes que ele deu aos lugares guardados chegam
        # à lista de passageiros agora, sem esperar revisão nenhuma.
        from reservations.enrollment import sincronizar_contrato_seguro
        sincronizar_contrato_seguro(contract)
        return contract

    def update(self, instance, validated_data):
        accommodation_lines = validated_data.pop('accommodation_lines', None)
        guests              = validated_data.pop('guests', None)
        installments        = validated_data.pop('installments', None)
        adjustments         = validated_data.pop('adjustments', None)
        optionals           = validated_data.pop('optionals', None)
        clauses              = validated_data.pop('clauses', None)
        # Usuário de agência não pode mover o contrato para uma agência fora do
        # escopo dele — mantém a agência atual nesse caso.
        from users_api.permissions import agency_scope_ids
        _req = self.context.get('request')
        _scope = agency_scope_ids(getattr(_req, 'user', None) if _req else None)
        if _scope is not None and 'agency' in validated_data:
            ag = validated_data.get('agency')
            if not (ag and ag.id in _scope):
                validated_data.pop('agency', None)
        # O VALOR de um opcional só muda para quem tem `contracts_optionals_price`.
        # Sem a permissão, quem edita escolhe QUEM leva — o valor gravado é
        # mantido (o do roteiro, congelado na venda). Vale para o que já existe
        # no contrato: um opcional novo entra com o valor que a tela mandou, que
        # é o do roteiro (o campo nasce travado para quem não pode mexer).
        if optionals is not None:
            request = self.context.get('request')
            user = getattr(request, 'user', None) if request else None
            if not (user and has_any_perm(user, 'contracts_optionals_price')):
                gravados = {o.optional_id: o.unit_value_usd for o in instance.optionals.all() if o.optional_id}
                for row in optionals:
                    antigo = gravados.get(row.get('optional_id') or '')
                    if antigo is not None:
                        row['unit_value_usd'] = antigo
        # Cláusulas personalizadas só podem ser alteradas por quem tem a permissão.
        if 'custom_clauses' in validated_data:
            request = self.context.get('request')
            user = getattr(request, 'user', None) if request else None
            if not (user and has_any_perm(user, 'contracts_custom_clauses')):
                validated_data.pop('custom_clauses', None)
        # Data da contratação e reserva nº são imutáveis após a criação.
        validated_data.pop('contract_date', None)
        validated_data.pop('reservation_number', None)
        validated_data.pop('total_usd', None)
        validated_data.pop('total_brl', None)
        # Vendedor só pode ser alterado por quem tem contracts_change_seller —
        # caso contrário a mudança é ignorada (mantém o que já está no contrato).
        if 'seller' in validated_data:
            request = self.context.get('request')
            user = getattr(request, 'user', None) if request else None
            if not (user and has_any_perm(user, 'contracts_change_seller')):
                validated_data.pop('seller', None)
        # Vendedor da agência: usuário de agência não altera (mantém); operadora só
        # pode definir um membro válido da agência do contrato com a tag.
        if 'agency_seller' in validated_data:
            if _scope is not None:
                validated_data.pop('agency_seller', None)
            else:
                ag = validated_data.get('agency', instance.agency)
                if validated_data['agency_seller'] and not _valid_agency_seller(validated_data['agency_seller'], ag):
                    validated_data.pop('agency_seller', None)
        if validated_data.get('contratante'):
            for f in ('payer_type', 'payer_name', 'payer_document', 'payer_birth_date',
                      'payer_gender', 'payer_email', 'payer_phone', 'payer_address'):
                validated_data.pop(f, None)
            instance.payer_type = instance.payer_name = instance.payer_document = ''
            instance.payer_gender = instance.payer_email = instance.payer_phone = instance.payer_address = ''
            instance.payer_birth_date = None
        elif validated_data.get('payer_name'):
            validated_data['contratante'] = None
        old_snap = self._audit_snapshot(instance)      # antes de mexer (inclui filhos)
        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        # Toda edição sobe a versão de assinatura: invalida os PDFs baixados antes
        # (o QR deles carrega a versão antiga) — ver contracts/signing.py.
        instance.signing_version = (instance.signing_version or 1) + 1
        instance._skip_audit_signal = True             # eu logo o diff completo abaixo
        # Atômico: _save_children apaga e recria os filhos — uma falha no meio, sem
        # transação, perderia hóspedes/parcelas e deixaria signing_version inconsistente.
        with transaction.atomic():
            instance.save()
            self._save_children(instance, accommodation_lines, guests, installments, clauses, adjustments, optionals)
            self._recalc_totals(instance)
            self._conferir_soma_do_parcelamento(instance)
            self._log_update(instance, old_snap, self._audit_snapshot(instance))
        # Mexeu no contrato, mexeu na lista: quem trocou de quarto ou entrou no
        # lugar de alguém aparece lá do mesmo jeito (ver reservations/enrollment).
        from reservations.enrollment import sincronizar_contrato_seguro
        sincronizar_contrato_seguro(instance)
        return instance
