from rest_framework import serializers
from .models import Destination, Trip, Enrollment, Supplier, ListAdditional, CrewRole, Roteiro, PassengerList, ListEnrollment, Room, ListTask
from itineraries.models import Itinerary
from config_api.models import Airport


class DestinationSerializer(serializers.ModelSerializer):
    class Meta:
        model  = Destination
        fields = ['id', 'name', 'country', 'description', 'image']

    def validate_image(self, value):
        # Pipeline central de imagem (core.images): valida o conteúdo real,
        # remove metadados e devolve a imagem convertida em WebP.
        if value:
            from passengers.validators import validate_document_file
            from django.core.exceptions import ValidationError as DjangoValidationError
            try:
                return validate_document_file(value, allow_images=True)
            except DjangoValidationError as e:
                raise serializers.ValidationError(e.messages)
        return value


class TripListSerializer(serializers.ModelSerializer):
    destination_name    = serializers.CharField(source='destination.name', read_only=True)
    destination_country = serializers.CharField(source='destination.country', read_only=True)
    enrolled_count      = serializers.IntegerField(read_only=True)

    class Meta:
        model  = Trip
        fields = ['id', 'title', 'destination_name', 'destination_country',
                  'departure_date', 'return_date', 'max_passengers',
                  'price_per_person', 'status', 'enrolled_count']


class TripSerializer(serializers.ModelSerializer):
    destination    = DestinationSerializer(read_only=True)
    destination_id = serializers.PrimaryKeyRelatedField(
        queryset=Destination.objects.all(), source='destination', write_only=True)
    enrolled_count = serializers.IntegerField(read_only=True)

    class Meta:
        model  = Trip
        fields = ['id', 'title', 'destination', 'destination_id', 'description',
                  'departure_date', 'return_date', 'max_passengers', 'price_per_person',
                  'status', 'itinerary', 'includes', 'excludes', 'enrolled_count',
                  'created_at', 'updated_at']
        read_only_fields = ['created_at', 'updated_at']


class EnrollmentSerializer(serializers.ModelSerializer):
    passenger_name = serializers.CharField(source='passenger.full_name', read_only=True)
    trip_title     = serializers.CharField(source='trip.title', read_only=True)

    class Meta:
        model  = Enrollment
        fields = ['id', 'trip', 'passenger', 'status', 'enrolled_at', 'notes',
                  'passenger_name', 'trip_title']
        read_only_fields = ['enrolled_at']


# ── Lista de Passageiros ─────────────────────────────────────────────────────

class SupplierSerializer(serializers.ModelSerializer):
    class Meta:
        model  = Supplier
        fields = ['id', 'name']


class ListAdditionalSerializer(serializers.ModelSerializer):
    class Meta:
        model  = ListAdditional
        fields = ['id', 'name']


class CrewRoleSerializer(serializers.ModelSerializer):
    class Meta:
        model  = CrewRole
        fields = ['id', 'name']


class RoteiroSerializer(serializers.ModelSerializer):
    """Roteiro (itineraries.Itinerary) resumido — usado no seletor da lista.
    Carrega os campos que auto-preenchem a lista ao selecionar o roteiro."""
    category_name = serializers.CharField(source='category.name', read_only=True, default=None)
    airports_data = serializers.SerializerMethodField()
    cabin_groups  = serializers.SerializerMethodField()
    cover         = serializers.SerializerMethodField()

    class Meta:
        model  = Itinerary
        fields = ['id', 'name', 'start_date', 'end_date', 'trip_type', 'category_name', 'airports_data',
                  'has_barco', 'has_voo', 'has_terrestre', 'cabin_groups', 'cover']

    def get_cover(self, obj):
        # Capa do roteiro: imagem kind='cover'; senão a 1ª da galeria (day nulo).
        imgs = list(obj.images.all())
        cover = next((i for i in imgs if i.kind == 'cover'), None) \
            or next((i for i in imgs if i.day_id is None), None)
        if not cover or not cover.image:
            return None
        request = self.context.get('request')
        return request.build_absolute_uri(cover.image.url) if request else cover.image.url

    def get_cabin_groups(self, obj):
        # Grupos de cabine (categoria + capacidade) que TÊM preço definido no
        # roteiro (linhas de acomodação de navio) — para a lista só oferecer esses.
        out, seen = [], set()
        cache = getattr(obj, '_prefetched_objects_cache', None) or {}
        lines = cache.get('accommodation_lines')
        if lines is None:
            lines = obj.accommodation_lines.select_related('ship_cabin').all()
        for l in lines:
            if not (l.ship_cabin_id or l.accommodation_label):
                continue   # é hotel, não cabine
            cat = (l.ship_cabin.category if l.ship_cabin_id else
                   ((l.accommodation_label or '').split(' — ')[0]))
            key = ((cat or '').strip(), l.capacity)
            if key in seen:
                continue
            seen.add(key)
            out.append({'category': key[0], 'capacity': l.capacity})
        return out

    def get_airports_data(self, obj):
        # Aeroportos base do roteiro = os aeroportos de saída dos blocos de partida
        # (ItineraryDeparture), na ordem, sem repetir. É de onde o grupo sai.
        from itineraries.models import ItineraryDeparture
        seen, out = set(), []
        cache = getattr(obj, '_prefetched_objects_cache', None) or {}
        if 'departures' in cache:
            deps = sorted((d for d in cache['departures'] if d.airport_id),
                          key=lambda d: (d.order, d.id))
        else:
            deps = (ItineraryDeparture.objects
                    .filter(itinerary=obj, airport__isnull=False)
                    .select_related('airport').order_by('order', 'id'))
        for d in deps:
            a = d.airport
            if a.id in seen:
                continue
            seen.add(a.id)
            out.append({'id': a.id, 'name': a.name, 'iata_code': a.iata_code, 'city': a.city, 'country': a.country})
        return out


class RoomSerializer(serializers.ModelSerializer):
    occupant_count = serializers.SerializerMethodField()

    class Meta:
        model  = Room
        fields = ['id', 'name', 'occupant_count', 'same_sex_ack']

    def get_occupant_count(self, obj):
        return ListEnrollment.objects.filter(passenger_list=obj.passenger_list, accommodation=obj.name).count()


class ListTaskSerializer(serializers.ModelSerializer):
    created_by_name = serializers.SerializerMethodField(read_only=True)

    class Meta:
        model  = ListTask
        fields = ['id', 'title', 'due_date', 'done', 'created_by_name', 'created_at']
        read_only_fields = ['created_at']

    def get_created_by_name(self, obj):
        if obj.created_by:
            return obj.created_by.get_full_name() or obj.created_by.username
        return None


class AirportBriefSerializer(serializers.Serializer):
    id        = serializers.IntegerField()
    name      = serializers.CharField()
    iata_code = serializers.CharField()
    city      = serializers.CharField()
    country   = serializers.CharField()


class PassengerListSerializer(serializers.ModelSerializer):
    # Usuários desta lista com nome/e-mail/foto — a tela mostra a pílula com a
    # foto e não precisa cruzar com o cadastro de usuários.
    notification_users_data = serializers.SerializerMethodField()

    def get_notification_users_data(self, obj):
        saida = []
        for u in obj.notification_users.all():
            perms = getattr(u, 'permissions', None)
            saida.append({'id': u.id, 'name': (u.get_full_name() or u.username), 'email': u.email,
                          'avatar_url': (perms.avatar.url if perms and perms.avatar else None)})
        return saida

    suppliers_data      = SupplierSerializer(source='suppliers',         many=True, read_only=True)
    additionals_data    = ListAdditionalSerializer(source='additionals', many=True, read_only=True)
    roteiros_data       = RoteiroSerializer(source='roteiros',           many=True, read_only=True)
    suppliers           = serializers.PrimaryKeyRelatedField(queryset=Supplier.objects.all(),       many=True, required=False)
    additionals         = serializers.PrimaryKeyRelatedField(queryset=ListAdditional.objects.all(), many=True, required=False)
    # O vínculo com o roteiro é 1:1 e criado automaticamente (na criação do
    # roteiro) — não se escolhe/edita o roteiro pela lista. Por isso, read-only.
    roteiros            = serializers.PrimaryKeyRelatedField(many=True, read_only=True)
    roteiro_linked      = serializers.SerializerMethodField()
    guides              = serializers.SerializerMethodField()
    default_airports    = serializers.PrimaryKeyRelatedField(queryset=Airport.objects.all(),       many=True, required=False)
    default_airports_data  = serializers.SerializerMethodField()
    # Annotation da listagem quando existe (1 COUNT no SQL para a página toda);
    # fora dela, o property do modelo (mesma regra).
    enrolled_count      = serializers.SerializerMethodField()
    start_date_br       = serializers.SerializerMethodField()
    end_date_br         = serializers.SerializerMethodField()
    default_airport_data   = serializers.SerializerMethodField()
    departure_country_data = serializers.SerializerMethodField()
    departure_state_data   = serializers.SerializerMethodField()
    departure_city_data    = serializers.SerializerMethodField()
    bus_map_data            = serializers.SerializerMethodField()
    class Meta:
        model  = PassengerList
        fields = [
            'id', 'name', 'list_type', 'category', 'block_capacity',
            'requires_visa', 'visa_country',
            'total_accommodations', 'start_date', 'end_date',
            'start_date_br', 'end_date_br',
            'suppliers', 'suppliers_data',
            'additionals', 'additionals_data',
            'roteiros', 'roteiros_data', 'roteiro_linked', 'guides',
            'required_documents',
            'default_airport', 'default_airport_data',
            'default_airports', 'default_airports_data',
            'departure_country', 'departure_country_data',
            'departure_state',   'departure_state_data',
            'departure_city',    'departure_city_data',
            'bus_map', 'bus_map_data',
            'status', 'notes',
            'enrolled_count', 'notification_emails', 'notification_users', 'notification_excluded_users',
            'notification_users_data', 'revision', 'created_at', 'updated_at',
            'is_deleted', 'deleted_at',
        ]

    def get_enrolled_count(self, obj):
        n = getattr(obj, '_enrolled_count', None)
        return n if n is not None else obj.enrolled_count

    def get_roteiro_linked(self, obj):
        """True quando a lista é a lista 1:1 de um roteiro ATIVO. Se o roteiro
        foi excluído (está na lixeira), o vínculo deixa de valer — a lista fica
        avulsa (datas liberadas e pode ser excluída)."""
        # Itera sobre o prefetch de `roteiros` (não usa .filter(), que dispararia
        # uma query nova por lista, furando o prefetch → N+1 na listagem).
        return any(not r.is_deleted for r in obj.roteiros.all())

    def get_guides(self, obj):
        """Nomes dos guias da lista (passageiros marcados como guia, não
        cancelados). Usa o prefetch `guide_enrollments` quando disponível."""
        ge = getattr(obj, 'guide_enrollments', None)
        if ge is None:
            ge = (obj.list_enrollments
                  .filter(passenger__is_guide=True)
                  .exclude(enrollment_status='cancelado')
                  .select_related('passenger'))
        seen, out = set(), []
        for e in ge:
            p = e.passenger
            if p and p.full_name not in seen:
                seen.add(p.full_name)
                out.append(p.full_name)
        return out

    def to_representation(self, instance):
        data = super().to_representation(instance)
        # Capacidade do bloqueio e total de acomodações vêm da Disponibilidade do
        # roteiro (Valores › Disponibilidade) quando há bloqueios definidos. Só cai
        # nos campos manuais quando o roteiro ainda não tem disponibilidade.
        totals = instance.inventory_totals
        if totals is not None:
            data['block_capacity'] = totals['block_capacity']
            data['total_accommodations'] = totals['total_accommodations']
        return data

    def update(self, instance, validated_data):
        # Lista vinculada a um roteiro ATIVO tem os campos herdados do roteiro
        # travados (nome, tipo, categoria, datas e o CONJUNTO de aeroportos base).
        # Se o roteiro está na lixeira, a lista fica avulsa e volta a editar tudo.
        if instance.roteiros.filter(is_deleted=False).exists():
            for f in ('name', 'list_type', 'category', 'start_date', 'end_date',
                      'default_airports'):
                validated_data.pop(f, None)
            # O PADRÃO, PORÉM, É ESCOLHA DE QUEM ORGANIZA A LISTA. O roteiro diz
            # DE ONDE o grupo pode sair; qual dessas saídas é a que o próximo
            # passageiro herda é decisão de quem está montando o grupo — a mesma
            # regra do mapa de ônibus (o roteiro define o conjunto, a lista
            # escolhe dentro dele). Fora do conjunto não vale: seria embarcar o
            # grupo por um aeroporto que o roteiro não vende.
            escolhido = validated_data.get('default_airport', ...)
            if escolhido is not ...:
                base = set(instance.default_airports.values_list('id', flat=True))
                if escolhido is not None and getattr(escolhido, 'id', escolhido) not in base:
                    raise serializers.ValidationError({
                        'default_airport': 'Escolha um dos aeroportos de saída do roteiro.'})
        # Capacidade/acomodações são derivadas da disponibilidade do roteiro quando
        # ela existe — ignora qualquer valor manual enviado nesses casos.
        if instance.inventory_totals is not None:
            validated_data.pop('block_capacity', None)
            validated_data.pop('total_accommodations', None)
        return super().update(instance, validated_data)

    def get_default_airport_data(self, obj):
        if obj.default_airport_id:
            a = obj.default_airport
            return {'id': a.id, 'name': a.name, 'iata_code': a.iata_code, 'city': a.city, 'country': a.country}
        return None

    def get_default_airports_data(self, obj):
        return [{'id': a.id, 'name': a.name, 'iata_code': a.iata_code, 'city': a.city, 'country': a.country}
                for a in obj.default_airports.all()]

    def get_departure_country_data(self, obj):
        if obj.departure_country_id:
            c = obj.departure_country
            return {'id': c.id, 'name': c.name}
        return None

    def get_departure_state_data(self, obj):
        if obj.departure_state_id:
            s = obj.departure_state
            return {'id': s.id, 'name': s.name}
        return None

    def get_departure_city_data(self, obj):
        if obj.departure_city_id:
            c = obj.departure_city
            # Estado e país junto: a cidade de saída é escolhida numa busca, e
            # "Palmas" sozinha é duas cidades diferentes (TO e PR).
            return {'id': c.id, 'name': c.name,
                    'state_name':   c.state.name if c.state_id else None,
                    'country_name': c.state.country.name if c.state_id else None}
        return None

    def validate(self, attrs):
        """A cidade de saída manda em estado e país.

        Quem edita a lista escolhe a cidade numa barra de busca só — estado e
        país existem para agrupar (aba "Origens", relatórios) e não são
        digitados. Derivar aqui evita o par errado quando o cliente manda só a
        cidade, ou manda a cidade nova com o estado da escolha anterior.
        """
        attrs = super().validate(attrs)
        if 'departure_city' in attrs:
            cidade = attrs['departure_city']
            if cidade is not None:
                attrs['departure_state']   = cidade.state
                attrs['departure_country'] = cidade.state.country
        return attrs

    def get_bus_map_data(self, obj):
        if obj.bus_map_id:
            return {'id': obj.bus_map_id, 'label': obj.bus_map.label}
        return None

    def get_start_date_br(self, obj):
        if not obj.start_date: return ''
        return obj.start_date.strftime('%d/%m/%Y')

    def get_end_date_br(self, obj):
        if not obj.end_date: return ''
        return obj.end_date.strftime('%d/%m/%Y')


class ListEnrollmentSerializer(serializers.ModelSerializer):
    # Campos do passageiro — retornam None quando is_block=True (passenger=null)
    passenger_name       = serializers.SerializerMethodField()
    passenger_cpf        = serializers.SerializerMethodField()
    passenger_email      = serializers.SerializerMethodField()
    passenger_phone      = serializers.SerializerMethodField()
    passenger_birth_date = serializers.SerializerMethodField()
    passenger_nationality= serializers.SerializerMethodField()
    passenger_gender     = serializers.SerializerMethodField()
    passenger_passport   = serializers.SerializerMethodField()
    passenger_passports  = serializers.SerializerMethodField()
    passenger_rg          = serializers.SerializerMethodField()
    passenger_status      = serializers.SerializerMethodField()
    passenger_is_verified = serializers.SerializerMethodField()
    contract              = serializers.SerializerMethodField()
    # Voucher: chave da entry + confirmações de voo (mapa montado na view). O
    # popup usa a lista completa (flight_confirmations) — igual ao dos vouchers;
    # flight_confirmation (singular) fica por compatibilidade (URL da primeira).
    voucher_entry_key      = serializers.SerializerMethodField()
    flight_confirmation    = serializers.SerializerMethodField()
    flight_confirmations   = serializers.SerializerMethodField()
    # O SEGURO anda pelo mesmo caminho do voo (mesma tabela, `kind='seguro'`) —
    # e a lista de passageiros mostra os dois em colunas irmãs.
    insurance_attachments  = serializers.SerializerMethodField()
    voucher_passengers     = serializers.SerializerMethodField()
    voucher_passenger_ids  = serializers.SerializerMethodField()

    def get_voucher_entry_key(self, obj):
        m = self.context.get('voucher_by_passenger') or {}
        return m.get(obj.passenger_id, {}).get('entry_key') if obj.passenger_id else None

    def get_flight_confirmation(self, obj):
        m = self.context.get('voucher_by_passenger') or {}
        return m.get(obj.passenger_id, {}).get('flight_confirmation') if obj.passenger_id else None

    def get_flight_confirmations(self, obj):
        m = self.context.get('voucher_by_passenger') or {}
        return m.get(obj.passenger_id, {}).get('flight_confirmations', []) if obj.passenger_id else []

    def get_insurance_attachments(self, obj):
        m = self.context.get('voucher_by_passenger') or {}
        return m.get(obj.passenger_id, {}).get('insurance_attachments', []) if obj.passenger_id else []

    def get_voucher_passengers(self, obj):
        m = self.context.get('voucher_by_passenger') or {}
        return m.get(obj.passenger_id, {}).get('passengers', []) if obj.passenger_id else []

    def get_voucher_passenger_ids(self, obj):
        """Os ids, na mesma ordem dos nomes — a lista precisa deles para
        perguntar DE QUEM é o anexo (no voucher do casal são dois donos
        possíveis, mais a opção "dos dois")."""
        m = self.context.get('voucher_by_passenger') or {}
        return m.get(obj.passenger_id, {}).get('passenger_ids', []) if obj.passenger_id else []

    def _p(self, obj): return obj.passenger  # helper

    def get_contract(self, obj):
        """Contrato desta pessoa relacionado a esta lista (mesmo roteiro ou
        vinculado à lista). O mapa passageiro→contrato é montado na view
        (context['contracts_by_passenger']) para evitar N+1."""
        if not obj.passenger_id:
            return None
        m = self.context.get('contracts_by_passenger')
        if m is None:
            return None
        return m.get(obj.passenger_id)

    passenger_special_needs = serializers.SerializerMethodField()
    def get_passenger_special_needs(self, obj):
        return [n.name for n in obj.passenger.special_needs.all()] if obj.passenger else []

    # A alergia viaja com a inscrição pelo mesmo motivo da necessidade especial:
    # é o guia, na estrada, quem precisa dela — e ele tem a lista, não a ficha.
    passenger_allergies = serializers.SerializerMethodField()
    def get_passenger_allergies(self, obj):
        return [a.name for a in obj.passenger.allergies.all()] if obj.passenger else []

    def get_passenger_name(self, obj):       return obj.passenger.full_name   if obj.passenger else ''
    def get_passenger_cpf(self, obj):        return obj.passenger.cpf         if obj.passenger else ''
    def get_passenger_email(self, obj):      return obj.passenger.email       if obj.passenger else ''
    def get_passenger_phone(self, obj):      return obj.passenger.phone1      if obj.passenger else ''
    def get_passenger_birth_date(self, obj): return obj.passenger.birth_date  if obj.passenger else None
    def get_passenger_nationality(self, obj):return obj.passenger.nationality if obj.passenger else ''
    def get_passenger_gender(self, obj):     return obj.passenger.gender      if obj.passenger else ''
    def get_passenger_passport(self, obj):   return obj.passenger.passport    if obj.passenger else ''

    def get_passenger_passports(self, obj):
        """Lista de até 2 passaportes lidos dos documentos enviados, com fallback nos campos escalares."""
        p = obj.passenger
        if not p:
            return []
        # Usa o prefetch (passport_docs) quando disponível; caso contrário
        # (ex.: resposta de criação/edição de uma única inscrição), busca direto.
        docs = getattr(p, 'passport_docs', None)
        if docs is None:
            docs = list(
                p.documents
                 .filter(doc_type='passport')
                 .exclude(doc_number='')
                 .order_by('-expiry_date', 'id')[:2]
            )
        else:
            docs = docs[:2]
        if docs:
            codes = self.context.get('country_codes')
            if codes is None:
                from config_api.models import ConfigCountry
                names = {d.issued_by for d in docs if d.issued_by}
                codes = {c.name: c.code for c in ConfigCountry.objects.filter(name__in=names)}
            return [
                {
                    'number': d.doc_number,
                    'country': codes.get(d.issued_by, d.issued_by[:3].upper() if d.issued_by else ''),
                }
                for d in docs
            ]
        # Fallback: campos escalares preenchidos na aba Informações
        pairs = [(p.passport, p.passport_country), (p.passport2, p.passport2_country)]
        return [{'number': num, 'country': country} for num, country in pairs if num]

    def get_passenger_rg(self, obj):          return obj.passenger.rg             if obj.passenger else ''
    def get_passenger_status(self, obj):      return obj.passenger.status         if obj.passenger else ''
    def get_passenger_is_verified(self, obj): return obj.passenger.is_verified    if obj.passenger else False

    passenger_phone2          = serializers.SerializerMethodField()
    passenger_mobile          = serializers.SerializerMethodField()
    passenger_seat_preference = serializers.SerializerMethodField()
    passenger_diet_type       = serializers.SerializerMethodField()
    passenger_diet_notes      = serializers.SerializerMethodField()
    passenger_passport_issue  = serializers.SerializerMethodField()
    passenger_passport_expiry = serializers.SerializerMethodField()
    passenger_is_guide        = serializers.SerializerMethodField()
    passenger_address         = serializers.SerializerMethodField()
    date_conflict             = serializers.SerializerMethodField()

    def get_passenger_phone2(self, obj):          return obj.passenger.phone2          if obj.passenger else ''
    def get_passenger_mobile(self, obj):           return obj.passenger.mobile          if obj.passenger else ''
    def get_passenger_seat_preference(self, obj):  return obj.passenger.seat_preference if obj.passenger else ''
    def get_passenger_diet_type(self, obj):        return obj.passenger.diet_type       if obj.passenger else ''
    # A observação escrita à mão conta tanto quanto o tipo: "não come cebola"
    # só existe ali, e é a linha da lista que o guia lê na estrada.
    def get_passenger_diet_notes(self, obj):       return obj.passenger.diet_notes      if obj.passenger else ''
    def get_passenger_is_guide(self, obj):         return obj.passenger.is_guide        if obj.passenger else False
    def get_passenger_passport_issue(self, obj):
        p = obj.passenger
        if not p: return None
        sd = obj.selected_passport_id and obj.selected_passport
        if sd and sd.issued_date: return str(sd.issued_date)
        return str(p.passport_issue) if p.passport_issue else None
    def get_passenger_passport_expiry(self, obj):
        p = obj.passenger
        if not p: return None
        sd = obj.selected_passport_id and obj.selected_passport
        if sd and sd.expiry_date: return str(sd.expiry_date)
        return str(p.passport_expiry) if p.passport_expiry else None
    def get_date_conflict(self, obj):
        """Outras listas de passageiros (não excluídas) em que o MESMO passageiro
        está e cujas DATAS se sobrepõem às desta lista — ele não pode estar em duas
        viagens ao mesmo tempo. Devolve [] (sem conflito) ou a lista dos conflitos."""
        p_id = obj.passenger_id
        # Listagem: o mapa vem pronto do view (1 consulta para a lista toda).
        batch = self.context.get('date_conflicts')
        if batch is not None:
            return batch.get(p_id, [])
        pl = obj.passenger_list
        if not p_id or not pl or not pl.start_date or not pl.end_date:
            return []
        others = (ListEnrollment.objects
                  .filter(passenger_id=p_id,
                          passenger_list__is_deleted=False,
                          passenger_list__start_date__lte=pl.end_date,
                          passenger_list__end_date__gte=pl.start_date)
                  .exclude(passenger_list_id=pl.id)
                  .select_related('passenger_list'))
        out = []
        for e in others:
            opl = e.passenger_list
            out.append({'list_id': opl.id, 'list_name': opl.name,
                        'start_date': str(opl.start_date), 'end_date': str(opl.end_date)})
        return out

    def get_passenger_address(self, obj):
        p = obj.passenger
        if not p: return ''
        parts = [p.street]
        if p.number: parts.append(p.number)
        if p.complement: parts.append(p.complement)
        addr = ', '.join(filter(None, parts))
        city_line = ', '.join(filter(None, [p.neighborhood, p.city, p.state, p.cep]))
        return '\n'.join(filter(None, [addr, city_line]))

    additionals_data         = ListAdditionalSerializer(source='additionals', many=True, read_only=True)
    additionals              = serializers.PrimaryKeyRelatedField(queryset=ListAdditional.objects.all(), many=True, required=False)
    crew_roles_data          = CrewRoleSerializer(source='crew_roles', many=True, read_only=True)
    crew_roles               = serializers.PrimaryKeyRelatedField(queryset=CrewRole.objects.all(), many=True, required=False)

    agency_name              = serializers.SerializerMethodField()
    agency_edit_id           = serializers.SerializerMethodField()
    passenger_agency_ids     = serializers.SerializerMethodField()
    passenger_agency_names   = serializers.SerializerMethodField()
    responsible_user_name    = serializers.SerializerMethodField()
    departure_airport_data   = serializers.SerializerMethodField()
    selected_passport_data   = serializers.SerializerMethodField()
    selected_visa_data       = serializers.SerializerMethodField()
    documentos_em_andamento  = serializers.SerializerMethodField()
    origin_country_data      = serializers.SerializerMethodField()
    origin_state_data        = serializers.SerializerMethodField()
    origin_city_data         = serializers.SerializerMethodField()
    origin_airport_data      = serializers.SerializerMethodField()

    def get_agency_name(self, obj):
        def _name(a):
            if a.person_type == 'fisica':
                return a.company_name or f'{a.name} {a.last_name}'.strip() or str(a)
            return a.name or a.company_name or str(a)
        if obj.agency:
            return _name(obj.agency)
        # `block_agency` SÓ É AGÊNCIA QUANDO NÃO É NOME DE GENTE. No bloqueio
        # provisório ele guarda o nome digitado à mão (não há outro campo para
        # ele), e devolvê-lo aqui fazia a coluna AGÊNCIA dizer que a pessoa era
        # de uma agência chamada "bb" — que é o nome dela.
        if obj.block_agency and not obj.is_provisional:
            return obj.block_agency
        # Sem agência específica nesta inscrição — usa as agências vinculadas
        # ao cadastro do passageiro (Passenger.agencies). Se tiver mais de
        # uma, junta com vírgula.
        if obj.passenger_id:
            names = [_name(a) for a in obj.passenger.agencies.all()]
            return ', '.join(filter(None, names))
        return ''

    def get_passenger_agency_ids(self, obj):
        """As agências do CADASTRO do passageiro — as que a tela pode oferecer
        ao vincular uma agência a esta linha, e contra as quais ela confere se
        a agência escrita aqui é mesmo dele. Usa o prefetch de
        `passenger__agencies` que a view já faz (não é uma consulta por linha)."""
        if not obj.passenger_id:
            return []
        return [a.id for a in obj.passenger.agencies.all()]

    def get_passenger_agency_names(self, obj):
        """As mesmas agências, escritas — é o que o balão mostra quando a
        agência da linha não é nenhuma delas."""
        if not obj.passenger_id:
            return ''
        nomes = [(a.company_name if a.person_type == 'fisica' else a.name) or a.name or a.company_name or str(a)
                 for a in obj.passenger.agencies.all()]
        return ', '.join(filter(None, nomes))

    def get_agency_edit_id(self, obj):
        # Agência editável a partir desta inscrição (para abrir o cadastro numa
        # aba nova): a da própria inscrição ou — se não houver — a ÚNICA agência
        # do passageiro. Bloqueio com nome livre ou passageiro com várias
        # agências → None (não há um cadastro único para abrir).
        if obj.agency_id:
            return obj.agency_id
        if obj.passenger_id:
            # Itera o prefetch de passenger__agencies (já feito na view). Usar
            # .values_list() dispararia uma query nova por inscrição → N+1.
            ids = [a.id for a in obj.passenger.agencies.all()]
            if len(ids) == 1:
                return ids[0]
        return None

    def get_responsible_user_name(self, obj):
        if obj.responsible_user:
            name = f'{obj.responsible_user.first_name} {obj.responsible_user.last_name}'.strip()
            return name or obj.responsible_user.email
        return ''

    def get_departure_airport_data(self, obj):
        if obj.departure_airport_id:
            a = obj.departure_airport
            return {'id': a.id, 'name': a.name, 'iata_code': a.iata_code, 'city': a.city, 'country': a.country}
        return None

    def get_origin_country_data(self, obj):
        if obj.origin_country_id:
            c = obj.origin_country
            return {'id': c.id, 'name': c.name}
        return None

    def get_origin_state_data(self, obj):
        if obj.origin_state_id:
            s = obj.origin_state
            return {'id': s.id, 'name': s.name}
        return None

    def get_origin_city_data(self, obj):
        if obj.origin_city_id:
            c = obj.origin_city
            # Estado e país junto: o campo de origem é uma busca de cidade, e
            # "Palmas" sozinha é duas cidades diferentes (TO e PR).
            return {'id': c.id, 'name': c.name,
                    'state_name':   c.state.name if c.state_id else None,
                    'country_name': c.state.country.name if c.state_id else None}
        return None

    def get_origin_airport_data(self, obj):
        if obj.origin_airport_id:
            a = obj.origin_airport
            return {'id': a.id, 'name': a.name, 'iata_code': a.iata_code, 'city': a.city, 'country': a.country}
        return None

    def _doc_to_dict(self, d, auto=False):
        codes = self.context.get('country_codes')
        if codes is None:
            from config_api.models import ConfigCountry
            codes = {c.name: c.code for c in ConfigCountry.objects.filter(name=d.issued_by)} if d.issued_by else {}
        return {
            'id': d.id,
            'doc_type': d.doc_type,
            'doc_number': d.doc_number,
            'issued_date': str(d.issued_date) if d.issued_date else None,
            'expiry_date': str(d.expiry_date) if d.expiry_date else None,
            'issued_by': d.issued_by,
            'country': codes.get(d.issued_by, d.issued_by[:3].upper() if d.issued_by else ''),
            # A coluna mostra a miniatura do documento ao passar o mouse: sem
            # estes dois, a tela teria de pedir os documentos do passageiro um a
            # um, linha por linha, só para desenhar uma imagem de 40px.
            'preview_url': d.preview_url,
            'mime_type': d.mime_type or '',
            'auto': auto,
        }

    def get_documentos_em_andamento(self, obj):
        """O QUE ESTA PESSOA ESTÁ PROVIDENCIANDO — e até quando prometeu.

        É o que permite às colunas do documento e do visto mostrarem três
        estados em vez de dois: falta, está sendo feito, prometeu e furou. A
        marca é da PESSOA (ver `passengers.DocumentInProgress`), por isso vale
        em todas as listas em que ela está, e por isso viaja aqui dentro da
        inscrição — a tela já tem a linha na mão e não precisa perguntar de
        novo, de quarenta em quarenta.

        `atrasado` vem decidido pelo servidor: a conta é com a data de hoje, e o
        relógio do navegador de quem olha a lista não pode decidir a cor de uma
        coluna que um e-mail também usa.
        """
        if obj.passenger_id is None:
            return []
        from django.utils import timezone
        hoje = timezone.localdate()
        # `em_andamento_abertos` vem do prefetch (trips/views.py). Sem ele, cada
        # linha da lista faria uma consulta só para perguntar isto.
        marcas = getattr(obj.passenger, 'em_andamento_abertos', None)
        if marcas is None:
            marcas = obj.passenger.documentos_em_andamento.filter(resolved_at__isnull=True)
        return [{
            'id': m.id,
            'doc_type': m.doc_type,
            'country': m.country,
            'deadline': str(m.deadline) if m.deadline else None,
            'notes': m.notes,
            'atrasado': m.atrasado(hoje),
            'dias_de_atraso': m.dias_de_atraso(hoje),
            'created_by_name': (m.created_by.get_full_name() or m.created_by.username) if m.created_by else '',
        } for m in marcas]

    def get_selected_visa_data(self, obj):
        """O VISTO desta pessoa nesta viagem — o mesmo desenho do documento.

        A escolha também acontece sozinha, desde que a viagem diga DE QUE PAÍS
        é o visto: aí a pergunta é a mesma do passaporte ("a pessoa tem visto
        deste país?"). O que não se faz é escolher sem o país — entre três
        vistos de países diferentes, qualquer palpite é um palpite, e o errado
        embarcaria alguém com o visto de outra viagem. A regra mora em
        `trips/documentos.py::escolher_visto`, e o que chega aqui já foi
        gravado (no `save` da inscrição, ou quando a lista ganhou o país).
        """
        if obj.selected_visa_id:
            return self._doc_to_dict(obj.selected_visa)
        return None

    def get_selected_passport_data(self, obj):
        """O documento desta viagem — o escolhido, ou o que o sistema sugere.

        A sugestão aqui era uma SEGUNDA REGRA, mais velha que a de verdade:
        "se a pessoa só tem um documento (passaporte ou RG), sugere esse". Ela
        não sabia a CATEGORIA da viagem, então oferecia um RG numa viagem
        internacional — que é justamente o documento com que ninguém embarca —,
        e a tela ainda pintava o selo de verde. Também ignorava o que ainda não
        foi conferido, o que vence antes da viagem, e não enxergava CNH nem
        carteira de classe (que valem numa viagem nacional): quem só tinha CNH
        ficava sem sugestão nenhuma.

        Agora passa pela MESMA função que escolhe sozinho quando o passageiro
        entra na lista (`trips/documentos.py`). Continua sem gravar: vai marcada
        como `auto`, e a tela oferece "Confirmar este documento".
        """
        if obj.selected_passport_id:
            return self._doc_to_dict(obj.selected_passport)
        if obj.passenger_id:
            docs = getattr(obj.passenger, 'id_docs', None)   # prefetch da listagem
            if docs is None:
                docs = list(obj.passenger.documents.all())
            sugerido = obj.documento_sugerido(docs)
            if sugerido is not None:
                return self._doc_to_dict(sugerido, auto=True)
        return None

    reserva_de_agencia = serializers.SerializerMethodField()

    def get_reserva_de_agencia(self, obj):
        """A reserva que trouxe esta linha foi feita por uma AGÊNCIA?

        É o que decide mostrar a etiqueta "Reserva" na lista: quando a própria
        operadora reservou, ela já sabe de onde a linha veio; quando foi uma
        agência, a etiqueta avisa que aquele lugar está segurado por alguém de
        fora — e é isso que se confirma depois. Sem reserva viva (virou contrato
        ou já caiu), não há o que avisar."""
        res = obj.reservation
        if res is None or res.created_by_id is None:
            return False
        # Listagem: conjunto pré-calculado no view (2 consultas para a lista toda).
        ids = self.context.get('agency_reserved_user_ids')
        if ids is not None:
            return res.created_by_id in ids
        from users_api.permissions import agency_scope_ids
        return agency_scope_ids(res.created_by) is not None

    class Meta:
        model  = ListEnrollment
        fields = [
            'id', 'passenger', 'agency', 'agency_name', 'agency_edit_id',
            'passenger_agency_ids', 'passenger_agency_names',
            'responsible_user', 'responsible_user_name',
            'is_block', 'block_agency', 'is_provisional', 'a_compartilhar', 'origin', 'reserva_de_agencia',
            'requires_visa', 'selected_visa', 'selected_visa_data', 'documentos_em_andamento',
            'passenger_name', 'passenger_cpf', 'passenger_email', 'passenger_phone',
            'passenger_birth_date', 'passenger_nationality', 'passenger_gender',
            'passenger_passport', 'passenger_passports', 'passenger_rg', 'passenger_status',
            'passenger_is_verified',
            'passenger_phone2', 'passenger_mobile',
            'passenger_seat_preference', 'passenger_diet_type', 'passenger_diet_notes',
            'passenger_passport_issue', 'passenger_passport_expiry',
            'passenger_is_guide', 'passenger_address', 'date_conflict',
            'contract',
            'additionals', 'additionals_data',
            'crew_roles', 'crew_roles_data',
            'accommodation', 'seat', 'enrollment_status', 'pending_until', 'pending_reason',
            'departure_airport', 'departure_airport_data',
            'origin_mode',
            'origin_country', 'origin_country_data',
            'origin_state',   'origin_state_data',
            'origin_city',    'origin_city_data',
            'origin_airport', 'origin_airport_data',
            'ticket_status', 'connection_ticket_status',
            'selected_passport', 'selected_passport_data',
            'voucher_entry_key', 'flight_confirmation', 'flight_confirmations',
            'insurance_attachments', 'voucher_passengers', 'voucher_passenger_ids',
            'passenger_special_needs', 'passenger_allergies',
            'order_in_list', 'enrolled_at', 'notes',
        ]
        # `origin` é história de como a linha chegou aqui — quem edita não a reescreve.
        read_only_fields = ['enrolled_at', 'origin']


