import re
from decimal import Decimal
from django.db import transaction
from rest_framework import serializers

from core.serializers import DatasVaziasSaoNulas   # data vazia = sem data (regra única)

from config_api.models import (ConfigCity, ConfigCountry, Airport, Airline, ConfigInclusion, ConfigSpecialDate,
                               ConfigContinent, ConfigHotel, ConfigBoat, ConfigTerrestreCompany,
                               ConfigShipCabin, ConfigAccommodation)
from .models import (Itinerary, ItineraryAccommodationLine, ItineraryDay, ItineraryImage, ItineraryMapPoint,
                     ItineraryFieldTemplate, ItineraryDeparture, ItineraryFlight, ItineraryHotel, ItineraryBoat,
                     ItineraryTerrestreDeparture, ItineraryTerrestreLeg, ItineraryDocument, ItineraryDocumentFolder,
                     ItineraryPricingConfig, ItineraryCostItem, ItineraryCurrencyRate,
                     ItineraryInventoryBlock, ItineraryCostPayment, ItineraryPromotion, VideoExport)
from . import onlyoffice

TEMP_DAY_BASE = 100000  # base de day_number temporário no upsert (evita colisão da UniqueConstraint)


class ItineraryFieldTemplateSerializer(serializers.ModelSerializer):
    class Meta:
        model = ItineraryFieldTemplate
        fields = ['id', 'field', 'name', 'content', 'order']


class _ReferenciaQuePodeTerSumido(serializers.PrimaryKeyRelatedField):
    """Referência de conveniência: sumiu, vira NULO — não derruba o salvamento.

    As linhas de acomodação são derivadas dos preços e guardam o que importa
    (rótulo, capacidade, valor) em campos próprios; a cabine e o tipo são ponteiros
    para mostrar foto e nome do cadastro. Só que cabine some no meio do caminho: o
    repuxe do navio FUNDE duas cabines numa (é o ponto de correlacionar), e quem
    estava com o roteiro aberto continua com a antiga na tela.

    Antes, salvar o roteiro nessa situação respondia
    `{"ship_cabin": ["Pk inválido \"294\" - objeto não existe."]}` e o roteiro
    INTEIRO não salvava — um erro de banco na cara de quem só queria guardar o
    trabalho, e sem saída: recarregar a página perdia o que estava editado.

    O banco já trata o mesmo caso assim (`on_delete=SET_NULL`): a linha continua
    valendo sem a referência. Aqui é a mesma regra, um passo antes.
    """

    def to_internal_value(self, data):
        try:
            return super().to_internal_value(data)
        except serializers.ValidationError:
            pass
        # Perdoar o que SUMIU não é perdoar qualquer coisa: um id que nunca
        # poderia existir ('abacaxi', um objeto) é engano de quem chamou, e
        # engano calado vira dado errado gravado.
        try:
            int(data)
        except (TypeError, ValueError):
            self.fail('incorrect_type', data_type=type(data).__name__)
        return None


class ItineraryAccommodationLineSerializer(serializers.ModelSerializer):
    """A linha da tabela de valores por acomodação — DERIVADA dos preços.

    `ship_cabin` e `accommodation_type` são referências de conveniência: o que a
    linha precisa para existir (rótulo, capacidade, valor) já está denormalizado
    nela. Por isso uma referência que sumiu não pode derrubar o salvamento do
    roteiro inteiro — ver `_ReferenciaQuePodeTerSumido`.
    """
    accommodation_type_name = serializers.CharField(source='accommodation_type.name', read_only=True, default=None)
    ship_cabin_image = serializers.SerializerMethodField()
    # Cabine e tipo apagados enquanto a tela estava aberta viram NULO em vez de erro.
    ship_cabin = _ReferenciaQuePodeTerSumido(queryset=ConfigShipCabin.objects.all(), required=False, allow_null=True)
    accommodation_type = _ReferenciaQuePodeTerSumido(queryset=ConfigAccommodation.objects.all(), required=False, allow_null=True)

    class Meta:
        model  = ItineraryAccommodationLine
        fields = ['id', 'accommodation_type', 'accommodation_type_name',
                  'ship_cabin', 'ship_cabin_image', 'accommodation_label', 'capacity',
                  'value_per_person', 'taxes', 'order',
                  'flight_departure', 'terrestre_departure']

    def get_ship_cabin_image(self, obj):
        """A FOTO da cabine desta linha de preço, para o site mostrar ao lado do
        nome na tabela de valores (pedido do cliente em 08/09).

        A foto não é da cabine: é do SETOR do navio (`ConfigBoatSector.image`) —
        as três categorias do "Balcão Juliet Superior" mostram todas a mesma. O
        caminho é `ship_cabin` (a cópia do roteiro) → `source_sector` (de qual
        cabine do navio ela veio) → `image`.

        Nulo é o caso comum e esperado: linha de hotel (sem cabine), cabine sem
        vínculo com o setor, ou setor que ainda não recebeu foto.
        """
        cabine = obj.ship_cabin
        setor = getattr(cabine, 'source_sector', None) if cabine else None
        arquivo = getattr(setor, 'image', None)
        if not arquivo:
            return None
        try:
            return arquivo.url
        except (ValueError, AttributeError):
            return None

    # ── Validação de valores monetários (não podem ser negativos) ──
    def validate_value_per_person(self, v):
        if v is not None and v < 0:
            raise serializers.ValidationError('O valor por pessoa não pode ser negativo.')
        return v

    def validate_taxes(self, v):
        if v is not None and v < 0:
            raise serializers.ValidationError('As taxas não podem ser negativas.')
        return v


class ItineraryDocumentSerializer(serializers.ModelSerializer):
    file_url = serializers.SerializerMethodField()
    kind     = serializers.SerializerMethodField()   # word|excel|powerpoint|pdf|other|link
    editable = serializers.SerializerMethodField()   # dá pra editar no OnlyOffice?
    is_link  = serializers.SerializerMethodField()
    owner_name = serializers.SerializerMethodField()

    class Meta:
        model  = ItineraryDocument
        fields = ['id', 'itinerary', 'folder', 'name', 'file', 'file_url', 'url', 'kind', 'editable', 'is_link', 'owner', 'owner_name', 'created_at']
        extra_kwargs = {'file': {'write_only': True, 'required': False}, 'name': {'required': False},
                        'owner': {'read_only': True}}

    def get_owner_name(self, obj):
        u = obj.owner
        if not u:
            return None
        return (f'{u.first_name} {u.last_name}'.strip() or u.username)

    def get_file_url(self, obj):
        if not obj.file:
            return None
        request = self.context.get('request')
        return request.build_absolute_uri(obj.file.url) if request else obj.file.url

    def get_is_link(self, obj):
        return bool(obj.url and not obj.file)

    def get_kind(self, obj):
        if obj.url and not obj.file:
            return 'link'
        return onlyoffice.doc_kind(obj.name or (obj.file.name if obj.file else ''))

    def get_editable(self, obj):
        return bool(obj.file) and onlyoffice.is_editable(obj.name or obj.file.name) and onlyoffice.is_configured()

    def validate(self, attrs):
        # Precisa ser OU arquivo OU link.
        has_file = attrs.get('file') is not None
        has_url  = bool(attrs.get('url'))
        if not has_file and not has_url and not self.instance:
            raise serializers.ValidationError('Envie um arquivo ou informe um link.')
        # SEGURANÇA: aceita qualquer arquivo (fotos, e-mails, Office, PDF, ZIP…),
        # bloqueando só tipos perigosos (executáveis/scripts/HTML/SVG) e o tamanho.
        if has_file:
            from passengers.validators import validate_any_upload_file
            from django.core.exceptions import ValidationError as DjangoValidationError
            try:
                validate_any_upload_file(attrs['file'])
            except DjangoValidationError as e:
                raise serializers.ValidationError({'file': e.messages})
        # SEGURANÇA: link só pode ser http(s) — bloqueia javascript:, data:, file:, etc.
        if has_url:
            u = (attrs.get('url') or '').strip().lower()
            if not (u.startswith('http://') or u.startswith('https://')):
                raise serializers.ValidationError({'url': 'O link precisa começar com http:// ou https://.'})
        # A pasta (se informada) tem que ser do MESMO roteiro.
        folder = attrs.get('folder')
        itin = attrs.get('itinerary') or getattr(self.instance, 'itinerary', None)
        if folder and itin and folder.itinerary_id != itin.id:
            raise serializers.ValidationError({'folder': 'A pasta é de outro roteiro.'})
        return attrs

    def create(self, validated_data):
        f = validated_data.get('file')
        if f is not None and not validated_data.get('name'):
            validated_data['name'] = f.name        # nome amigável = nome original enviado
        elif not validated_data.get('name') and validated_data.get('url'):
            validated_data['name'] = validated_data['url']
        return super().create(validated_data)


class ItineraryDocumentFolderSerializer(serializers.ModelSerializer):
    class Meta:
        model  = ItineraryDocumentFolder
        fields = ['id', 'itinerary', 'parent', 'name', 'owner', 'order', 'created_at']
        extra_kwargs = {'owner': {'read_only': True}, 'name': {'required': True}}

    def validate_name(self, v):
        v = (v or '').strip()
        if not v:
            raise serializers.ValidationError('Informe o nome da pasta.')
        return v

    def validate(self, attrs):
        parent = attrs.get('parent')
        itin = attrs.get('itinerary') or getattr(self.instance, 'itinerary', None)
        if parent and itin and parent.itinerary_id != itin.id:
            raise serializers.ValidationError({'parent': 'A pasta pai é de outro roteiro.'})
        # Impede ciclos: a pasta não pode virar filha dela mesma nem de uma descendente.
        if self.instance and parent:
            p = parent
            while p is not None:
                if p.id == self.instance.id:
                    raise serializers.ValidationError({'parent': 'Não dá para mover uma pasta para dentro dela mesma.'})
                p = p.parent
        return attrs


class CityMiniSerializer(serializers.ModelSerializer):
    """Leitura resumida de cidade (reusa ConfigCity: Cidade→Estado→País)."""
    state_name     = serializers.CharField(source='state.name', read_only=True, default=None)
    country_name   = serializers.CharField(source='state.country.name', read_only=True, default=None)
    continent_name = serializers.CharField(source='state.country.continent.name', read_only=True, default=None)

    class Meta:
        model  = ConfigCity
        # A coordenada vai junto: é ela que põe a cidade no mapa do roteiro sem
        # depender do serviço de busca de lugares (ver DestinosTab).
        fields = ['id', 'name', 'state_name', 'country_name', 'continent_name',
                  'latitude', 'longitude']


class CountryMiniSerializer(serializers.ModelSerializer):
    class Meta:
        model  = ConfigCountry
        fields = ['id', 'name', 'code']


class AirportMiniSerializer(serializers.ModelSerializer):
    class Meta:
        model  = Airport
        fields = ['id', 'name', 'iata_code', 'city', 'country']


class AirlineMiniSerializer(serializers.ModelSerializer):
    logo = serializers.SerializerMethodField()

    class Meta:
        model  = Airline
        fields = ['id', 'name', 'iata_code', 'logo']

    def get_logo(self, obj):
        return obj.logo.url if obj.logo else None


class ItineraryDepartureSerializer(serializers.ModelSerializer):
    airport_data = AirportMiniSerializer(source='airport', read_only=True)
    # Quantos voos a saída já tem. A tela precisa saber ANTES de deixar tirar o
    # aeroporto: tirar uma saída leva os voos dela junto, e isso merece uma
    # pergunta — mas só quando há o que perder. Vem anotado na listagem (uma
    # consulta só); fora dela, conta na hora.
    flights_count = serializers.SerializerMethodField()

    class Meta:
        model  = ItineraryDeparture
        fields = ['id', 'itinerary', 'airport', 'airport_data', 'expected_pax', 'order',
                  'flights_count']

    def get_flights_count(self, obj):
        n = getattr(obj, 'n_voos', None)
        return n if n is not None else obj.flights.count()


class TerrestreCompanyMiniSerializer(serializers.ModelSerializer):
    class Meta:
        model  = ConfigTerrestreCompany
        fields = ['id', 'name', 'is_favorite']


class BusMapRowMiniSerializer(serializers.ModelSerializer):
    class Meta:
        from config_api.models import BusMapRow
        model  = BusMapRow
        fields = ['id', 'deck', 'order', 'left_seats', 'right_seats', 'left_labels', 'right_labels']


class BusMapMiniSerializer(serializers.ModelSerializer):
    """A ficha do ônibus, do jeito que o roteiro precisa mostrar: classe, site,
    descrição, o que tem a bordo, o mapa de assentos e as fotos."""
    media = serializers.SerializerMethodField()
    rows  = BusMapRowMiniSerializer(many=True, read_only=True)

    class Meta:
        from config_api.models import BusMap
        model  = BusMap
        # `rows` vem junto porque a aba desenha o mapa de assentos ali mesmo.
        fields = ['id', 'label', 'bus_class', 'website', 'description', 'attractions',
                  'deck_count', 'is_global', 'rows', 'media']

    def get_media(self, obj):
        out = []
        for m in obj.media.filter(is_deleted=False):
            try:
                out.append({'id': m.id, 'url': m.file.url, 'kind': m.kind})
            except ValueError:
                continue
        return out


class ItineraryBusSerializer(serializers.ModelSerializer):
    bus_map_data   = BusMapMiniSerializer(source='bus_map', read_only=True)
    departure_city_data = CityMiniSerializer(source='departure_city', read_only=True)
    return_city_data    = CityMiniSerializer(source='return_city', read_only=True)

    class Meta:
        from .models import ItineraryBus
        model  = ItineraryBus
        fields = ['id', 'itinerary', 'bus_map', 'bus_map_data', 'name',
                  'departure_city', 'departure_city_data',
                  'return_city', 'return_city_data', 'notes', 'order']

    def validate_notes(self, v):
        from core.sanitize import sanitize_html   # HTML rico → anti-XSS (A-12)
        return sanitize_html(v)


class ItineraryTerrestreDepartureSerializer(serializers.ModelSerializer):
    city_data = CityMiniSerializer(source='city', read_only=True)

    class Meta:
        model  = ItineraryTerrestreDeparture
        fields = ['id', 'itinerary', 'city', 'city_data', 'expected_pax', 'order']


class ItineraryTerrestreLegSerializer(DatasVaziasSaoNulas, serializers.ModelSerializer):
    company_data     = TerrestreCompanyMiniSerializer(source='company', read_only=True)
    origin_data      = CityMiniSerializer(source='origin', read_only=True)
    destination_data = CityMiniSerializer(source='destination', read_only=True)

    class Meta:
        model  = ItineraryTerrestreLeg
        fields = ['id', 'departure', 'company', 'company_data', 'service_number',
                  'origin', 'origin_data', 'destination', 'destination_data',
                  'departs_at', 'arrives_at', 'order']


class ConfigHotelMiniSerializer(serializers.ModelSerializer):
    """Dados do hotel do catálogo exibidos junto do hotel reservado."""
    categories = serializers.SerializerMethodField()
    # Os NOMES são para mostrar; os IDS, para editar — a categoria do hotel é
    # alterada pelo pop-up do roteiro e ele precisa saber qual está escolhida no
    # cadastro, sem ter de adivinhar pelo nome.
    category_ids = serializers.SerializerMethodField()
    media      = serializers.SerializerMethodField()

    class Meta:
        model  = ConfigHotel
        fields = ['id', 'website', 'description', 'categories', 'category_ids', 'media']

    def get_categories(self, obj):
        return [c.name for c in obj.categories.all()]

    def get_category_ids(self, obj):
        return [c.id for c in obj.categories.all()]

    def get_media(self, obj):
        out = []
        for m in obj.media.filter(is_deleted=False):
            try:
                url = m.file.url
            except ValueError:
                url = None
            if url:
                out.append({'id': m.id, 'url': url, 'kind': m.kind})
        return out


class ItineraryHotelSerializer(DatasVaziasSaoNulas, serializers.ModelSerializer):
    config_hotel_data = ConfigHotelMiniSerializer(source='config_hotel', read_only=True)

    class Meta:
        model  = ItineraryHotel
        fields = ['id', 'itinerary', 'config_hotel', 'config_hotel_data', 'config_hotel_linked', 'stars',
                  'name', 'city', 'check_in', 'check_out', 'address', 'phone', 'website', 'notes', 'order']

    def validate_notes(self, v):
        from core.sanitize import sanitize_html   # HTML rico → anti-XSS (A-12)
        return sanitize_html(v)


class ConfigBoatMiniSerializer(serializers.ModelSerializer):
    """Dados do barco do catálogo exibidos junto do barco reservado.

    A FICHA vai junto (atrações, ano, capacidade, decks): o pop-up de editar o
    navio dentro do roteiro mostra e grava esses campos. Sem eles aqui, a tela
    abria com a ficha vazia e salvava por cima do que estava no cadastro."""
    media = serializers.SerializerMethodField()

    class Meta:
        model  = ConfigBoat
        fields = ['id', 'name', 'website', 'description', 'media',
                  'attractions', 'built_year', 'refurbished_year', 'capacity', 'decks']

    def get_media(self, obj):
        out = []
        for m in obj.media.filter(is_deleted=False):
            try:
                url = m.file.url
            except ValueError:
                url = None
            if url:
                out.append({'id': m.id, 'url': url, 'kind': m.kind})
        return out


class ItineraryBoatSerializer(DatasVaziasSaoNulas, serializers.ModelSerializer):
    config_boat_data = ConfigBoatMiniSerializer(source='config_boat', read_only=True)

    class Meta:
        model  = ItineraryBoat
        fields = ['id', 'kind', 'itinerary', 'config_boat', 'config_boat_data', 'config_boat_linked',
                  'name', 'website', 'check_in', 'check_out', 'order']


class ItineraryFlightSerializer(DatasVaziasSaoNulas, serializers.ModelSerializer):
    airline_data     = AirlineMiniSerializer(source='airline', read_only=True)
    origin_data      = AirportMiniSerializer(source='origin', read_only=True)
    destination_data = AirportMiniSerializer(source='destination', read_only=True)

    class Meta:
        model  = ItineraryFlight
        fields = ['id', 'departure', 'airline', 'airline_data', 'flight_number',
                  'origin', 'origin_data', 'destination', 'destination_data',
                  'departs_at', 'arrives_at', 'leg', 'order']


class InclusionMiniSerializer(serializers.ModelSerializer):
    class Meta:
        model  = ConfigInclusion
        fields = ['id', 'name']


class SpecialDateMiniSerializer(serializers.ModelSerializer):
    class Meta:
        model  = ConfigSpecialDate
        fields = ['id', 'name']


class ContinentMiniSerializer(serializers.ModelSerializer):
    class Meta:
        model  = ConfigContinent
        fields = ['id', 'name']


class ItineraryImageSerializer(DatasVaziasSaoNulas, serializers.ModelSerializer):
    """Imagem/vídeo da galeria do roteiro OU de um dia. O arquivo (image) é
    OBRIGATÓRIO. Usada na leitura aninhada e na action de upload (multipart).
    Geo: `city`/`country` graváveis; `*_data` e continente são leitura derivada."""
    is_video        = serializers.SerializerMethodField()
    city_data       = CityMiniSerializer(source='city', read_only=True)
    country_data    = CountryMiniSerializer(source='country', read_only=True)
    continent_name  = serializers.SerializerMethodField()
    itinerary_name  = serializers.CharField(source='itinerary.name', read_only=True, default=None)
    # Vídeo: URL da versão NORMALIZADA (o player usa esta, nunca o original quebrado),
    # URL da thumbnail (poster do card/modal) e o status/erro do processamento.
    video_url       = serializers.SerializerMethodField()   # MP4 (compat) = playback principal
    webm_url        = serializers.SerializerMethodField()    # WebM/VP9 (fallback Linux sem H.264)
    thumb_url       = serializers.SerializerMethodField()
    download_url    = serializers.SerializerMethodField()    # MP4 (compat)
    download_urls   = serializers.SerializerMethodField()    # {mp4, webm} (compat)
    downloads       = serializers.SerializerMethodField()    # {mp4,webm}{url,filename,available}
    playback_sources = serializers.SerializerMethodField()   # [{url, type, codec}]
    mime_type       = serializers.SerializerMethodField()
    error           = serializers.SerializerMethodField()
    # Progresso real do processamento (barra + ETA na interface).
    processing_elapsed_seconds = serializers.SerializerMethodField()

    class Meta:
        model  = ItineraryImage
        fields = ['id', 'image', 'caption', 'kind', 'order', 'is_video', 'subject_type',
                  # Anexos: fica no ar sempre? (a agenda — `itineraries/laminaDoRoteiro.py`)
                  'is_fixed', 'live_from', 'live_until',
                  'city', 'country', 'continent', 'city_data', 'country_data', 'continent_name',
                  'logo_slot',
                  'dominant_color', 'color_bucket', 'created_at', 'itinerary', 'itinerary_name',
                  'status', 'video_url', 'webm_url', 'thumb_url', 'download_url', 'download_urls',
                  'downloads', 'playback_sources', 'mime_type', 'duration', 'width', 'height', 'error',
                  'processing_stage', 'processing_progress', 'estimated_remaining_seconds',
                  'processing_elapsed_seconds', 'processing_heartbeat_at']

    def validate_logo_slot(self, value):
        """O retângulo onde a logo da agência entra, em frações da arte.

        O que chega do front não é confiável, e um retângulo torto não pode ser
        motivo para a lâmina não salvar: o que não faz sentido vira `{}` — "esta
        lâmina não tem lugar de logo" —, que é o estado de quase todas elas."""
        if not isinstance(value, dict) or not value:
            return {}
        try:
            r = {k: float(value[k]) for k in ('x', 'y', 'w', 'h')}
        except (KeyError, TypeError, ValueError):
            return {}
        if not all(0 <= v <= 1 for v in r.values()):
            return {}
        # Retângulo sem área, ou que começa fora da arte, não marca lugar nenhum.
        if r['w'] <= 0 or r['h'] <= 0 or r['x'] >= 1 or r['y'] >= 1:
            return {}
        # O que passar da borda é aparado, em vez de recusado: arrastar até
        # encostar na beirada é gesto comum, e perder a marcação por causa de um
        # centésimo seria castigo por mira boa.
        r['w'] = min(r['w'], 1 - r['x'])
        r['h'] = min(r['h'], 1 - r['y'])
        return {k: round(v, 6) for k, v in r.items()}

    def get_processing_elapsed_seconds(self, obj):
        return obj.processing_elapsed_seconds()

    def _abs(self, url):
        request = self.context.get('request')
        return request.build_absolute_uri(url) if (request and url) else url

    def get_continent_name(self, obj):
        # Continente explícito tem prioridade; senão deriva do país / da cidade.
        cont = getattr(obj, 'continent', None)
        if cont is None:
            c = obj.country or (obj.city.state.country if (obj.city_id and obj.city and obj.city.state_id) else None)
            cont = getattr(c, 'continent', None)
        return getattr(cont, 'name', None)

    def get_is_video(self, obj):
        name = (getattr(obj.image, 'name', '') or '').lower()
        return name.endswith(ItineraryImage.VIDEO_EXTS)

    def get_video_url(self, obj):
        # Só devolve URL de reprodução quando o vídeo está PRONTO (normalizado). Antes
        # disso é None — o front mostra 'processando' e não abre um player quebrado.
        if self.get_is_video(obj) and obj.status == 'ready' and obj.video_normalized:
            return self._abs(obj.video_normalized.url)
        return None

    def get_webm_url(self, obj):
        # Só quando pronto E existe o WebM (VP9). Fallback p/ navegadores/players sem H.264.
        if self.get_is_video(obj) and obj.status == 'ready' and obj.video_normalized_webm:
            return self._abs(obj.video_normalized_webm.url)
        return None

    def get_thumb_url(self, obj):
        if self.get_is_video(obj) and obj.thumbnail:
            return self._abs(obj.thumbnail.url)
        return None

    def get_playback_sources(self, obj):
        """Fontes de reprodução em ORDEM DE PREFERÊNCIA (MP4 primeiro; o player
        reordena por canPlayType). Só inclui a versão que EXISTE e está pronta."""
        if not (self.get_is_video(obj) and obj.status == 'ready'):
            return []
        out = []
        mp4 = self.get_video_url(obj)
        if mp4:                                  # avc1.42e01e = H.264 Constrained Baseline
            out.append({'url': mp4, 'type': 'video/mp4; codecs="avc1.42e01e"', 'codec': 'avc1'})
        webm = self.get_webm_url(obj)
        if webm:                                 # VP8/Vorbis (compat Linux/GStreamer padrão)
            out.append({'url': webm, 'type': 'video/webm; codecs="vp8, vorbis"', 'codec': 'vp8'})
        return out

    def get_download_url(self, obj):
        # Endpoint autenticado de download (attachment, MP4). O front usa via axios
        # (cookie/CSRF, proxy same-origin/CORS) — nunca monta path de storage à mão.
        if obj.pk is None:
            return None
        return self._abs(f'/api/itineraries/gallery/{obj.pk}/download/')

    def get_download_urls(self, obj):
        if obj.pk is None or not self.get_is_video(obj):
            return {}
        d = {'mp4': self._abs(f'/api/itineraries/gallery/{obj.pk}/download/?fmt=mp4')}
        if obj.video_normalized_webm:
            d['webm'] = self._abs(f'/api/itineraries/gallery/{obj.pk}/download/?fmt=webm')
        return d

    def get_downloads(self, obj):
        """Contrato de download por formato: url + filename BONITO (dos metadados) +
        available. O filename real vem do Content-Disposition; aqui é para exibir."""
        if obj.pk is None or not self.get_is_video(obj):
            return {}
        from .gallery_naming import download_filename
        ready = obj.status == 'ready'
        has_mp4 = ready and bool(obj.video_normalized and obj.video_normalized.name)
        has_webm = ready and bool(obj.video_normalized_webm and obj.video_normalized_webm.name)
        # 'recommended': 'auto' → o FRONT decide pelo dispositivo (Linux → webm, senão
        # mp4) e cai na versão válida se a recomendada não existir.
        return {
            'recommended': 'auto',
            'mp4': {'url': self._abs(f'/api/itineraries/gallery/{obj.pk}/download/?fmt=mp4'),
                    'filename': download_filename(obj, '.mp4'), 'available': has_mp4},
            'webm': {'url': self._abs(f'/api/itineraries/gallery/{obj.pk}/download/?fmt=webm'),
                     'filename': download_filename(obj, '.webm'), 'available': has_webm},
        }

    def get_mime_type(self, obj):
        if self.get_is_video(obj):
            return 'video/mp4' if obj.status == 'ready' else None
        return None

    def get_error(self, obj):
        # Mensagem pública só quando falhou (sem stack trace/caminhos internos).
        return obj.error_message if obj.status == 'failed' else ''


class VideoExportSerializer(DatasVaziasSaoNulas, serializers.ModelSerializer):
    """Estado de UMA exportação avançada (progresso + link quando pronto)."""
    summary        = serializers.SerializerMethodField()
    download_url   = serializers.SerializerMethodField()
    filename       = serializers.SerializerMethodField()
    elapsed_seconds = serializers.SerializerMethodField()
    error_message  = serializers.SerializerMethodField()

    class Meta:
        model  = VideoExport
        fields = ['id', 'video', 'container', 'video_codec', 'audio_codec', 'resolution', 'quality',
                  'status', 'progress', 'stage', 'estimated_remaining_seconds', 'elapsed_seconds',
                  'file_size', 'summary', 'download_url', 'filename', 'error_message',
                  'created_at', 'finished_at', 'expires_at']

    def get_summary(self, obj):
        from .gallery_export_presets import config_summary
        return config_summary(obj.config())

    def get_download_url(self, obj):
        if obj.status != 'ready':
            return None
        request = self.context.get('request')
        url = f'/api/itineraries/gallery/{obj.video_id}/exports/{obj.pk}/download/'
        return request.build_absolute_uri(url) if request else url

    def get_filename(self, obj):
        from .gallery_export_presets import container_ext, config_summary
        from .gallery_naming import download_basename
        base = download_basename(obj.video)
        suffix = config_summary(obj.config()).replace(' · ', ' ').replace('.', '')
        name = f'{base} - {suffix}'[:200]
        return f'{name}{container_ext(obj.config())}'

    def get_elapsed_seconds(self, obj):
        return obj.elapsed_seconds()

    def get_error_message(self, obj):
        return obj.error if obj.status == 'failed' else ''


class ItineraryDaySerializer(serializers.ModelSerializer):
    """Dia-a-dia (child table gravável). day_number é OBRIGATÓRIO e >= 1.
    `id` trafega (IntegerField) para o upsert preservar o dia e suas imagens."""
    id         = serializers.IntegerField(required=False)
    city_name  = serializers.CharField(source='city.name', read_only=True, default=None)
    # Lista de textos do próprio dia (sem cadastro). Limpa aqui: sem espaços
    # sobrando, sem repetido e sem vazio — é o que a vitrine vai desenhar.
    highlights = serializers.ListField(
        child=serializers.CharField(max_length=60, allow_blank=False),
        required=False, allow_empty=True)
    anchor     = serializers.SerializerMethodField()

    def validate_highlights(self, valor):
        vistos, saida = set(), []
        for item in valor or []:
            texto = ' '.join(str(item).split())[:60]
            chave = texto.lower()
            if texto and chave not in vistos:
                vistos.add(chave)
                saida.append(texto)
        return saida[:20]
    images     = ItineraryImageSerializer(many=True, read_only=True)   # imagens do dia; upload via action

    def get_anchor(self, obj):
        return f'dia-{obj.day_number}'

    class Meta:
        model  = ItineraryDay
        # `anchor`: o endereço do dia dentro da página do roteiro. Sai pronto do
        # servidor para o site não ter que inventar a regra (e para ela não
        # divergir entre a página, o PDF e o compartilhamento).
        fields = ['id', 'day_number', 'title', 'highlights', 'description',
                  'city', 'city_name', 'order', 'anchor', 'images']

    def validate_day_number(self, v):
        if v is None or v < 1:
            raise serializers.ValidationError('O número do dia é obrigatório e deve ser >= 1.')
        return v

    def validate_title(self, v):
        from core.sanitize import sanitize_html   # título é HTML rico → anti-XSS (A-12)
        return sanitize_html(v)

    def validate_description(self, v):
        from core.sanitize import sanitize_html   # descrição é HTML rico → anti-XSS (A-12)
        return sanitize_html(v)


class ItineraryMapPointSerializer(serializers.ModelSerializer):
    """Ponto do mapa nativo do roteiro (marcador com foto + descrição). Leitura
    aninhada no roteiro (e no published_data); a escrita é por ações imediatas.

    FOTO: hoje é uma `ItineraryImage` ligada ao ponto (`map_point`) — assim ela
    passa pelo MESMO fluxo das outras imagens do sistema (seletor da galeria,
    pop-up de catalogar, lightbox, exclusão). `photo` traz a imagem inteira e
    `image` continua sendo só a URL pra exibir (o `image` antigo, FileField do
    próprio ponto, ainda é aceito como fallback dos pontos criados antes)."""
    image = serializers.SerializerMethodField()
    photo = serializers.SerializerMethodField()

    def _photo(self, obj):
        # `photos` costuma vir do prefetch — ordena em Python pra não gerar query.
        photos = sorted(obj.photos.all(), key=lambda p: (p.order, p.id))
        return photos[0] if photos else None

    def get_photo(self, obj):
        p = self._photo(obj)
        return ItineraryImageSerializer(p, context=self.context).data if p else None

    def get_image(self, obj):
        p = self._photo(obj)
        f = p.image if p else obj.image
        if not f:
            return None
        try:
            return f.url
        except Exception:
            return None

    class Meta:
        model  = ItineraryMapPoint
        fields = ['id', 'title', 'description', 'latitude', 'longitude', 'image', 'photo',
                  'color', 'icon', 'leg_style', 'leg_color', 'leg_icon', 'leg_label',
                  'leg_return_to', 'return_leg_style', 'return_leg_color', 'return_leg_icon',
                  'return_leg_label', 'order']


class ItineraryPromotionSerializer(DatasVaziasSaoNulas, serializers.ModelSerializer):
    """Promoção da agenda dos anexos. Só leitura aqui: grava-se tudo de uma vez
    por `PUT itineraries/{id}/promotions/agenda/`."""
    image_ids       = serializers.SerializerMethodField()
    hides_image_ids = serializers.SerializerMethodField()

    class Meta:
        model  = ItineraryPromotion
        fields = ['id', 'name', 'starts_on', 'ends_on', 'hides_laminas', 'hides_videos', 'image_ids', 'hides_image_ids', 'order']

    def get_image_ids(self, obj):
        return sorted(im.pk for im in obj.images.all())

    def get_hides_image_ids(self, obj):
        return sorted(im.pk for im in obj.hides_images.all())


class ItinerarySerializer(DatasVaziasSaoNulas, serializers.ModelSerializer):
    category_name  = serializers.CharField(source='category.name', read_only=True, default=None)
    continent_name = serializers.CharField(source='continent.name', read_only=True, default=None)
    accommodation_lines = ItineraryAccommodationLineSerializer(many=True, required=False)
    clauses_data        = serializers.SerializerMethodField()
    # Os ids que REALMENTE valem no contrato deste roteiro: as marcadas + as
    # PADRÃO que ele não tirou (`itineraries/clausulasPadrao.py`). O contrato lê
    # daqui — assim a regra mora num lugar só, no servidor.
    clauses_effective   = serializers.SerializerMethodField()
    shared_agencies_data = serializers.SerializerMethodField()
    optionals_pricing   = serializers.SerializerMethodField()
    # QUANTAS PESSOAS CABEM — derivado, nunca digitado. É a soma dos bloqueios de
    # ASSENTO (aéreo + rodoviário) de `itineraries/capacity.py`, a MESMA conta que
    # limita reserva e contrato. `None` quando não há bloqueio de assento: num
    # cruzeiro só de cabines não existe número de assentos, e inventar um (cabine
    # × ocupação) seria um terceiro número para a mesma pergunta.
    capacity_seats      = serializers.SerializerMethodField()

    # ── Novos campos (WordPress) — todos ADITIVOS e opcionais ──
    maritime_company_name = serializers.CharField(source='maritime_company.name', read_only=True, default=None)
    # cities/countries/airports: escrita por IDs (M2M); *_data: leitura resumida.
    cities        = serializers.PrimaryKeyRelatedField(queryset=ConfigCity.objects.all(), many=True, required=False)
    cities_data   = CityMiniSerializer(source='cities', many=True, read_only=True)
    countries     = serializers.PrimaryKeyRelatedField(queryset=ConfigCountry.objects.all(), many=True, required=False)
    countries_data = CountryMiniSerializer(source='countries', many=True, read_only=True)
    continents      = serializers.PrimaryKeyRelatedField(queryset=ConfigContinent.objects.all(), many=True, required=False)
    continents_data = ContinentMiniSerializer(source='continents', many=True, read_only=True)
    airports      = serializers.PrimaryKeyRelatedField(queryset=Airport.objects.all(), many=True, required=False)
    airports_data = AirportMiniSerializer(source='airports', many=True, read_only=True)
    inclusions      = serializers.PrimaryKeyRelatedField(queryset=ConfigInclusion.objects.all(), many=True, required=False)
    inclusions_data = InclusionMiniSerializer(source='inclusions', many=True, read_only=True)
    special_dates        = serializers.PrimaryKeyRelatedField(queryset=ConfigSpecialDate.objects.all(), many=True, required=False)
    special_dates_data   = SpecialDateMiniSerializer(source='special_dates', many=True, read_only=True)
    transport_clauses_data = serializers.SerializerMethodField()   # os textos por trás das escolhas
    days          = ItineraryDaySerializer(many=True, required=False)      # gravável (upsert)
    images        = serializers.SerializerMethodField()                    # só galeria (dia nulo)
    promotions    = serializers.SerializerMethodField()                    # agenda dos anexos; escrita por action
    map_points    = ItineraryMapPointSerializer(many=True, read_only=True)  # mapa nativo; escrita por actions

    def get_promotions(self, obj):
        # Entra na FOTO publicada: é o que decide o que a agência vê.
        return ItineraryPromotionSerializer(obj.promotions.all(), many=True).data

    def get_images(self, obj):
        # Só as imagens da GALERIA do roteiro (day nulo). As de cada dia vão aninhadas
        # em days[].images e as dos PONTOS DO MAPA em map_points[].photo — nenhuma
        # das duas entra aqui. Filtra em Python sobre o prefetch (sem query extra).
        gallery = [im for im in obj.images.all() if im.day_id is None and im.map_point_id is None]
        return ItineraryImageSerializer(gallery, many=True, context=self.context).data

    def validate_custom_clauses(self, value):
        # Sanitiza o HTML das cláusulas personalizadas antes de salvar (A-12).
        from core.sanitize import sanitize_custom_clauses
        return sanitize_custom_clauses(value)

    def validate_days(self, value):
        # Impede day_number duplicado dentro do mesmo payload (viraria IntegrityError
        # pela UniqueConstraint uniq_itinerary_day_number). Erro amigável 400.
        nums = [d.get('day_number') for d in value]
        if len(nums) != len(set(nums)):
            raise serializers.ValidationError('Há dias com o mesmo número — o número do dia deve ser único no roteiro.')
        return value

    def validate_map_embed_url(self, v):
        # O usuário cola o <iframe> do Google My Maps; o front/PDF extraem o `src` e
        # o embutem num iframe. Exige que o src seja do Google Maps — senão um editor
        # poderia apontar para uma página arbitrária (phishing/conteúdo hostil) vista
        # por um revisor de maior privilégio e servida na futura vitrine pública.
        if not v or not v.strip():
            return v
        import re as _re
        from urllib.parse import urlparse
        m = _re.search(r'src=["\']([^"\']+)["\']', v)
        url = (m.group(1) if m else v).strip()
        host = (urlparse(url).hostname or '').lower()
        if urlparse(url).scheme not in ('http', 'https') or not (host == 'google.com' or host.endswith('.google.com')):
            raise serializers.ValidationError('Cole o código de incorporação de um mapa do Google.')
        return v

    def validate(self, attrs):
        # ── Datas consistentes: término não pode ser anterior ao início ──
        start = attrs.get('start_date', getattr(self.instance, 'start_date', None))
        end   = attrs.get('end_date',   getattr(self.instance, 'end_date', None))
        if start and end and end < start:
            raise serializers.ValidationError(
                {'end_date': 'A data de término não pode ser anterior à data de início.'})
        # ── Aéreo e Terrestre são mutuamente exclusivos (Barco pode coexistir) ──
        has_voo = attrs.get('has_voo', getattr(self.instance, 'has_voo', False))
        has_ter = attrs.get('has_terrestre', getattr(self.instance, 'has_terrestre', False))
        if has_voo and has_ter:
            raise serializers.ValidationError(
                {'has_terrestre': 'Um roteiro não pode ter transporte Aéreo e Terrestre ao mesmo tempo.'})
        # ── Sanitiza os campos de HTML rico antes de salvar (A-12, anti-XSS) ──
        # Os textos das abas Informações do Roteiro são digitados em editor rico e
        # depois renderizados via dangerouslySetInnerHTML — precisam ser limpos.
        from core.sanitize import sanitize_html
        for f in ('notes', 'flight_notes', 'hotel_notes', 'accommodation_notes',
                  'terrestre_notes', 'boat_notes',
                  # Campos rich das "Informações do Roteiro" — renderizados CRUS via
                  # innerHTML no PDF do roteiro (generateItineraryHTML) e entram no
                  # published_data da vitrine. Sem sanitizar aqui = stored XSS (A-12).
                  'info_general', 'info_optionals', 'info_documents',
                  'info_insurance', 'info_extras', 'info_lamina', 'info_included', 'info_not_included',
                  'info_weather', 'info_what_to_bring'):
            if attrs.get(f):
                attrs[f] = sanitize_html(attrs[f])
        return attrs

    def to_representation(self, instance):
        """Os modelos de pagamento saem com o arredondamento EFETIVO do roteiro.

        O arredondamento deixou de ser de cada modelo e passou a ser do ROTEIRO
        (`down_payment_rounding`/`installment_rounding`), herdando o padrão
        global enquanto ninguém mexe. Quem consome o plano — o contrato, a
        lâmina, a simulação da tela — continua lendo o passo de dentro dele, sem
        precisar saber de nada disso; a projeção acontece aqui, na leitura, e não
        gravada em cópia: assim o roteiro que ainda não mexeu ACOMPANHA o padrão
        global, em vez de ficar preso ao valor do dia em que foi criado.
        """
        dados = super().to_representation(instance)
        from config_api.models import PaymentSettings
        padrao = None
        entrada = instance.down_payment_rounding
        parcelas = instance.installment_rounding
        if entrada is None or parcelas is None:
            padrao = PaymentSettings.get()
        entrada = entrada if entrada is not None else padrao.down_payment_rounding
        parcelas = parcelas if parcelas is not None else padrao.installment_rounding

        def carimbar(plano):
            if not isinstance(plano, dict):
                return plano
            return {**plano, 'down_payment_rounding': str(entrada), 'installment_rounding': str(parcelas)}

        if isinstance(dados.get('payment_plans'), list):
            dados['payment_plans'] = [carimbar(p) for p in dados['payment_plans']]
        if isinstance(dados.get('payment_plan'), dict):
            dados['payment_plan'] = carimbar(dados['payment_plan'])
        return dados

    def get_transport_clauses_data(self, obj):
        # Os textos por trás das escolhas de `transport_clauses` — o contrato e o
        # PDF leem daqui, sem precisar saber que a identidade pode ser um id do
        # cadastro ou o uid de uma cláusula escrita só para este roteiro.
        from core.clausulas import resolver_clausulas_de_transporte
        return resolver_clausulas_de_transporte(obj.transport_clauses, obj.clauses.all(), obj.custom_clauses)

    def validate_transport_clauses(self, value):
        # Só os quatro slots conhecidos, e identidade como TEXTO ou número.
        from core.clausulas import SLOTS_DE_TRANSPORTE
        if not isinstance(value, dict):
            raise serializers.ValidationError('Formato inválido.')
        return {k: v for k, v in value.items() if k in SLOTS_DE_TRANSPORTE and v not in (None, '')}

    def get_clauses_effective(self, obj):
        from .clausulasPadrao import clausulas_do_roteiro
        return sorted(clausulas_do_roteiro(obj))

    def get_clauses_data(self, obj):
        # Cláusulas marcadas (M2M) + as escritas só para este roteiro, numa lista
        # só. A cadastrada cujo texto foi trocado AQUI sai com o texto daqui —
        # uma vez só, e não também como personalizada (ver core/clausulas.py).
        from core.clausulas import resolver_clausulas
        # As escritas para um slot de transporte ficam de fora: valem para parte
        # dos contratos, e esta lista vale para todos.
        condicionais = [v for v in (obj.transport_clauses or {}).values() if isinstance(v, str)]
        return resolver_clausulas(obj.clauses.all(), obj.custom_clauses, condicionais)

    def get_capacity_seats(self, obj):
        from .capacity import seats_for_itinerary
        return seats_for_itinerary(obj)

    def get_optionals_pricing(self, obj):
        # Valor por pessoa de cada opcional (optional_id), para a vitrine casar
        # com o `<li data-id>` de `info_optionals` e mostrar o preço — sem isso
        # o payload publicado só tinha o texto (ver itineraries/pricing.py::optional_values).
        from .pricing import optional_values
        valores, labels = optional_values(obj)
        return [
            {'optional_id': oid, 'optional_label': labels.get(oid, ''),
             'value_per_person': str(valor.quantize(Decimal('0.01'))), 'currency': obj.base_currency or 'USD'}
            for oid, valor in valores.items()
        ]

    class Meta:
        model  = Itinerary
        fields = ['id', 'name', 'subtitle', 'slug', 'start_date', 'end_date', 'nights_override', 'capacity_seats', 'trip_type', 'product_kind', 'product_origin', 'badge_text', 'badge_color',
                  'has_voo', 'has_barco', 'has_terrestre', 'has_trem',
                  'clauses', 'custom_clauses', 'clauses_data', 'clauses_removed', 'clauses_effective',
                  'transport_clauses', 'transport_clauses_data',
                  'category', 'category_name', 'continent', 'continent_name', 'continents', 'continents_data',
                  'base_currency',
                  # O desconto de quem não quer a passagem — do ROTEIRO, não de
                  # cada saída (ver o model).
                  'without_air_value', 'without_air_currency', 'without_air_note',
                  'accommodation_lines',
                  'payment_plan', 'payment_plans', 'down_payment_rounding', 'installment_rounding',
                  'a_vista_discount_mode', 'a_vista_discount_value', 'a_vista_payment_method',
                  # Aba "Informações do Roteiro" (textos ricos):
                  'info_general', 'info_included', 'info_not_included', 'info_optionals',
                  'info_documents', 'info_insurance',
                  'info_extras', 'info_lamina',
                  'info_weather', 'info_what_to_bring',
                  'notes', 'map_embed_url',
                  # Aparência do mapa nativo (estilo + cores do modo ilustrado).
                  'map_style', 'map_land_color', 'map_water_color', 'map_highlight_color',
                  'map_land_color_dark', 'map_water_color_dark', 'map_highlight_color_dark',
                  'map_highlight_opacity', 'map_extra_countries', 'map_state_countries',
                  'map_show_borders', 'map_show_country_names', 'map_show_states', 'map_show_state_names',
                  'map_close_route',
                  'map_show_tile_labels',
                  # Vínculo vivo com templates (por campo): FK + toggle.
                  'info_general_template', 'info_general_template_linked',
                  'info_included_template', 'info_included_template_linked',
                  'info_not_included_template', 'info_not_included_template_linked',
                  'info_optionals_template', 'info_optionals_template_linked', 'optionals_pricing',
                  'info_documents_template', 'info_documents_template_linked',
                  'info_insurance_template', 'info_insurance_template_linked',
                  'info_extras_template', 'info_extras_template_linked',
                  'info_lamina_template', 'info_lamina_template_linked',
                  'info_weather_template', 'info_weather_template_linked',
                  'info_what_to_bring_template', 'info_what_to_bring_template_linked',
                  'flight_notes', 'flight_notes_template', 'flight_notes_template_linked', 'baggage',
                  'hotel_notes', 'hotel_notes_template', 'hotel_notes_template_linked',
                  'accommodation_notes', 'accommodation_notes_template', 'accommodation_notes_template_linked',
                  'terrestre_notes', 'terrestre_notes_template', 'terrestre_notes_template_linked',
                  'boat_notes', 'boat_notes_template', 'boat_notes_template_linked',
                  # novos:
                  'maritime_company', 'maritime_company_name',
                  'cities', 'cities_data', 'countries', 'countries_data',
                  'airports', 'airports_data',
                  'inclusions', 'inclusions_data', 'inclusion_counts',
                  'special_dates', 'special_dates_data',
                  'days', 'images', 'map_points', 'promotions',
                  'status', 'is_published', 'has_unpublished_changes', 'published_at',
                  'visibility', 'shared_agencies', 'shared_agencies_data',
                  'created_at', 'updated_at', 'is_deleted', 'deleted_at']
        # slug agora é GRAVÁVEL (o ItineraryDetail já tinha o input): ModelSerializer
        # aplica o UniqueValidator automático (unique=True no model), que exclui o
        # próprio registro no update — reenviar o slug atual não gera erro. Se enviado
        # em branco, o Itinerary.save() gera o slug automaticamente (comportamento antigo).
        #
        # is_deleted/deleted_at seguem read_only: só as ações destroy/restore/purge do
        # SoftDeleteViewSetMixin podem alterá-los. Se ficassem graváveis, um usuário com
        # apenas 'roteiros_edit' mandaria um roteiro pra lixeira via PATCH, furando a
        # permissão de exclusão (superusuário).
        #
        # NOTA (relacionamentos obrigatórios): category/continent NÃO são
        # tornados obrigatórios de propósito — o fluxo de criação (ItineraryCreateModal
        # envia só name+datas) e roteiros já existentes com esses campos nulos quebrariam.
        # A obrigatoriedade é aplicada onde é seguro: nas child tables novas (day_number
        # em ItineraryDay, arquivo em ItineraryImage), que nenhum client antigo envia.
        read_only_fields = ['created_at', 'updated_at', 'is_deleted', 'deleted_at',
                            'has_unpublished_changes', 'published_at']

    # ── Persistência das child tables (padrão rebuild, igual accommodation_lines) ──
    def _guardar_clausulas_padrao(self, instance, validated_data):
        """A cláusula PADRÃO (estrelinha) vale em todo roteiro; tirá-la exige
        permissão própria. A trava fica aqui, e não só na tela: a tela é
        conveniência, o servidor é quem garante.

        Duas portas levam ao mesmo lugar e as duas passam por aqui: mandar a
        cláusula fora de `clauses` e mandar o id em `clauses_removed`."""
        from .clausulasPadrao import ids_padrao, sanear_remocoes, pode_tirar_padrao
        user = getattr(self.context.get('request'), 'user', None)
        mexeu_removidas = 'clauses_removed' in validated_data
        mexeu_marcadas = 'clauses' in validated_data
        if not (mexeu_removidas or mexeu_marcadas):
            return
        padrao = ids_padrao()
        atuais = {int(i) for i in (instance.clauses_removed or []) if str(i).isdigit()}
        if mexeu_removidas:
            validated_data['clauses_removed'] = sanear_remocoes(validated_data['clauses_removed'], atuais, user)
        # Desmarcar pela lista de marcadas: sem permissão, a padrão volta para ela.
        if mexeu_marcadas and not pode_tirar_padrao(user):
            enviadas = {c.id if hasattr(c, 'id') else int(c) for c in validated_data['clauses']}
            antes = set(instance.clauses.values_list('id', flat=True))
            tiradas_agora = (antes & padrao) - enviadas
            if tiradas_agora:
                from config_api.models import ContractClause
                validated_data['clauses'] = list(validated_data['clauses']) + list(
                    ContractClause.objects.filter(id__in=tiradas_agora))

    def _save_accommodation_lines(self, itinerary, lines):
        itinerary.accommodation_lines.all().delete()
        # Uma categoria por partida: colapsa duplicatas de (tipo, partida) mantendo
        # a última ocorrência (linhas sem tipo definido passam livres).
        seen = {}       # (type_id, fd_id, td_id) -> posição em cleaned
        cleaned = []
        for line in lines:
            # Descarta partida que não seja deste roteiro (a linha vira "geral").
            fd = line.get('flight_departure')
            td = line.get('terrestre_departure')
            if fd is not None and fd.itinerary_id != itinerary.id:
                line = {**line, 'flight_departure': None}; fd = None
            if td is not None and td.itinerary_id != itinerary.id:
                line = {**line, 'terrestre_departure': None}; td = None
            at = line.get('accommodation_type')
            sc = line.get('ship_cabin')
            # Identidade: hotel por tipo; cabine por (capacidade, rótulo) do grupo.
            if at is not None:
                ident = ('acc', at.id)
            elif sc is not None or line.get('accommodation_label'):
                ident = ('cab', line.get('capacity'), line.get('accommodation_label') or '')
            else:
                ident = None
            key = (ident, getattr(fd, 'id', None), getattr(td, 'id', None)) if ident is not None else None
            if key is not None and key in seen:
                cleaned[seen[key]] = line          # mesma categoria/partida → sobrescreve
            else:
                if key is not None:
                    seen[key] = len(cleaned)
                cleaned.append(line)
        for i, line in enumerate(cleaned):
            ItineraryAccommodationLine.objects.create(itinerary=itinerary, order=i, **line)

    def _save_days(self, itinerary, days):
        # UPSERT por id (não rebuild) para preservar cada ItineraryDay e as imagens
        # que apontam para ele (ItineraryImage.day, CASCADE). Duas passadas de
        # day_number (temp → final) evitam colisão da UniqueConstraint ao reordenar.
        with transaction.atomic():
            existing = {d.id: d for d in itinerary.days.all()}
            incoming_ids = {d.get('id') for d in days if d.get('id')}
            for did, obj in existing.items():
                if did not in incoming_ids:
                    obj.delete()   # imagens do dia caem por CASCADE (esperado)
            saved = []
            for i, d in enumerate(days):
                obj = existing.get(d.get('id')) or ItineraryDay(itinerary=itinerary)
                obj.title       = d.get('title', '')
                # Quem não mandou os destaques não pediu para apagá-los: o dia que
                # já existe mantém os dele (um cliente sem o campo zerava a lista).
                if 'highlights' in d or obj.pk is None:
                    obj.highlights = d.get('highlights', []) or []
                obj.description = d.get('description', '')
                obj.city        = d.get('city', None)
                obj.order       = d.get('order', i)
                obj.day_number  = TEMP_DAY_BASE + i          # temporário e único
                obj.save()
                saved.append((obj, d['day_number']))
            for obj, real in saved:                          # aplica os números reais
                obj.day_number = real
                obj.save(update_fields=['day_number'])

    def get_shared_agencies_data(self, obj):
        try:
            return [{'id': a.id, 'name': a.name or a.company_name or f'Agência #{a.id}'}
                    for a in obj.shared_agencies.all()]
        except Exception:
            return []

    def _sync_publish_from_visibility(self, instance, validated_data):
        """visibility é a fonte da verdade do acesso; mantém is_published em sincronia
        (public ⇔ is_published) p/ os leitores existentes continuarem funcionando."""
        if 'visibility' not in validated_data:
            return
        want = instance.visibility == 'public'
        if instance.is_published != want:
            instance.is_published = want
            instance.save(update_fields=['is_published'])

    def create(self, validated_data):
        accommodation_lines = validated_data.pop('accommodation_lines', [])
        days                = validated_data.pop('days', None)
        # Atômico: o roteiro, suas linhas de acomodação, o dia-a-dia e a lista de
        # passageiros 1:1 (que o resto do sistema assume existir) formam uma unidade.
        # Uma falha no meio deixaria um roteiro pela metade, sem lista/acomodações.
        with transaction.atomic():
            itinerary = super().create(validated_data)   # trata cities (M2M) e maritime_company
            self._sync_publish_from_visibility(itinerary, validated_data)
            self._save_accommodation_lines(itinerary, accommodation_lines)
            if days is not None:
                self._save_days(itinerary, days)
            # Roteiro não público nasce já com a sua lista de passageiros 1:1.
            from trips.services import sync_passenger_list_for_itinerary
            sync_passenger_list_for_itinerary(itinerary, allow_create=True)
        return itinerary

    # M2M do roteiro que precisam entrar no log (o diff escalar não os pega).
    _M2M_AUDIT = {
        'countries': 'Países', 'cities': 'Cidades', 'continents': 'Continentes',
        'airports': 'Aeroportos', 'inclusions': 'Inclusos',
        'special_dates': 'Datas especiais',
        'shared_agencies': 'Agências com acesso',
    }

    def _audit_snapshot(self, instance):
        """Estado do roteiro pro diff do log: escalares + M2M + filhos (valores,
        dia-a-dia). Sem isso, mudar país/cidade/valores não apareceria no log."""
        from audit.tracking import obj_to_dict
        snap = dict(obj_to_dict(instance))
        for field, label in self._M2M_AUDIT.items():
            try:
                snap[label] = sorted(str(o) for o in getattr(instance, field).all())
            except Exception:
                pass
        try:
            snap['Valores das acomodações'] = [
                [str(l.accommodation_type_id), str(l.value_per_person), str(l.taxes)]
                for l in instance.accommodation_lines.all()
            ]
            snap['Roteiro dia-a-dia'] = [
                [d.day_number, d.title, list(d.highlights or []), str(d.city_id or '')]
            for d in instance.days.all().order_by('order', 'id')
            ]
        except Exception:
            pass
        return snap

    def _log_update(self, instance, old, new):
        changes = {k: {'antes': old.get(k), 'depois': v} for k, v in new.items() if old.get(k) != v}
        if not changes:
            return
        from audit.models import AuditLog
        from audit.tracking import user_display
        from audit.middleware import get_current_user, get_current_ip
        user = get_current_user()
        AuditLog.objects.create(
            user=user, user_display=user_display(user), action='update',
            model_name='Itinerary', model_label='Roteiro',
            object_id=str(instance.pk), object_repr=str(instance)[:500],
            changes=changes, ip_address=get_current_ip(),
        )

    def update(self, instance, validated_data):
        accommodation_lines = validated_data.pop('accommodation_lines', None)
        days                = validated_data.pop('days', None)
        self._guardar_clausulas_padrao(instance, validated_data)
        old_snap = self._audit_snapshot(instance)      # antes de mexer
        instance._skip_audit_signal = True             # eu logo o diff completo abaixo
        instance = super().update(instance, validated_data)
        self._sync_publish_from_visibility(instance, validated_data)
        if accommodation_lines is not None:
            self._save_accommodation_lines(instance, accommodation_lines)
        if days is not None:
            self._save_days(instance, days)
        # Salvar a cópia de trabalho de um roteiro publicado = "alterações não
        # publicadas" (o site segue na foto até publicar de novo pela action).
        if instance.is_published and not instance.has_unpublished_changes:
            instance.has_unpublished_changes = True
            instance.save(update_fields=['has_unpublished_changes'])
        self._log_update(instance, old_snap, self._audit_snapshot(instance))
        # Datas da lista de passageiros vinculada acompanham as do roteiro.
        from trips.services import sync_passenger_list_for_itinerary
        sync_passenger_list_for_itinerary(instance)
        return instance


class ItineraryPickerSerializer(serializers.ModelSerializer):
    """O roteiro para ESCOLHER numa lista: id, nome e slug, nada mais.

    Mesma ideia do `AgencyPickerSerializer`. A linha da listagem carrega capa,
    países, continentes, agências compartilhadas e a foto publicada — dezenas
    de KB por roteiro, tudo para desenhar um nome num seletor. O slug vem junto
    porque é o identificador que aparece na URL do site (e é por ele que se
    procura tanto quanto pelo nome quando dois roteiros se chamam parecido).
    """
    class Meta:
        model  = Itinerary
        fields = ['id', 'name', 'slug']


class ItineraryListSerializer(DatasVaziasSaoNulas, serializers.ModelSerializer):
    category_name         = serializers.CharField(source='category.name', read_only=True, default=None)
    continent_name        = serializers.CharField(source='continent.name', read_only=True, default=None)
    # Continentes/países do roteiro para os filtros da lista. Reúne o FK legado
    # `continent`, o M2M `continents`, e os continentes derivados dos países
    # (countries) e das cidades visitadas (cities→state→country). O país carrega
    # o continente pra o filtro de país seguir o de continente selecionado.
    continent_names       = serializers.SerializerMethodField()
    countries_data        = serializers.SerializerMethodField()
    # Aditivos (o frontend ignora campos extras) — úteis para novas colunas na listagem.
    maritime_company_name = serializers.CharField(source='maritime_company.name', read_only=True, default=None)
    cover                 = serializers.SerializerMethodField()   # miniatura da capa
    custo_real_done       = serializers.SerializerMethodField()   # financeiro (custo real) concluído
    # Nome/datas da FOTO publicada — pro seletor de roteiros do contrato mostrar o
    # que a agência realmente vê (alterações não publicadas não aparecem).
    pub_name       = serializers.SerializerMethodField()
    pub_start_date = serializers.SerializerMethodField()
    pub_end_date   = serializers.SerializerMethodField()

    class Meta:
        model  = Itinerary
        fields = ['id', 'name', 'subtitle', 'slug', 'start_date', 'end_date', 'trip_type', 'base_currency',
                  'badge_text', 'badge_color',
                  'category_name', 'continent_name', 'continent_names', 'countries_data',
                  'maritime_company_name', 'cover', 'custo_real_done',
                  'status', 'is_published', 'has_unpublished_changes', 'order', 'product_kind', 'product_origin', 'pinned_position',
                  'visibility', 'shared_agencies_count', 'shared_agencies_data',
                  'pub_name', 'pub_start_date', 'pub_end_date',
                  'created_at', 'updated_at',
                  'is_deleted', 'deleted_at']

    shared_agencies_count = serializers.SerializerMethodField()
    shared_agencies_data  = serializers.SerializerMethodField()

    def _country_continent_pairs(self, obj):
        """(país, continente) de todos os países do roteiro — via M2M `countries` e
        via cidades visitadas (cities→state→country). Usa os prefetches (sem N+1)."""
        seen = {}
        def add(co):
            if co and co.name and co.name not in seen:
                seen[co.name] = co.continent.name if getattr(co, 'continent', None) else None
        for co in obj.countries.all():
            add(co)
        for city in obj.cities.all():
            st = getattr(city, 'state', None)
            add(getattr(st, 'country', None) if st else None)
        return seen

    def get_continent_names(self, obj):
        names = set()
        for c in obj.continents.all():
            if c and c.name:
                names.add(c.name)
        if obj.continent and obj.continent.name:
            names.add(obj.continent.name)
        for cont in self._country_continent_pairs(obj).values():
            if cont:
                names.add(cont)
        return sorted(names)

    def get_countries_data(self, obj):
        return [{'name': n, 'continent': c} for n, c in sorted(self._country_continent_pairs(obj).items())]

    def get_shared_agencies_count(self, obj):
        return len(obj.shared_agencies.all())   # usa o prefetch (sem query extra)

    def get_shared_agencies_data(self, obj):
        return [{'id': a.id, 'name': a.name or a.company_name or f'Agência #{a.id}'}
                for a in obj.shared_agencies.all()]

    def _pub(self, obj, key):
        if not obj.is_published:
            return None
        # Listagem: as 3 chaves vêm anotadas pelo SQL (KeyTextTransform) — o JSON
        # completo de published_data (dezenas de KB por roteiro) nem é carregado.
        ann = f'_pub_{key}'
        if hasattr(obj, ann):
            return getattr(obj, ann)
        d = obj.published_data or None
        return d.get(key) if isinstance(d, dict) else None
    def get_pub_name(self, obj):       return self._pub(obj, 'name') or obj.name
    def get_pub_start_date(self, obj): return self._pub(obj, 'start_date') or obj.start_date
    def get_pub_end_date(self, obj):   return self._pub(obj, 'end_date') or obj.end_date

    def get_custo_real_done(self, obj):
        cfg = getattr(obj, 'pricing', None)
        return bool(cfg.custo_real_done) if cfg else False

    def get_cover(self, obj):
        # Capa: imagem kind='cover'; senão a 1ª imagem da galeria (day nulo). NUNCA um
        # vídeo — a URL de vídeo num <img> vira ícone de imagem quebrada; sem imagem
        # real, retorna None e o front mostra o placeholder padrão.
        imgs = list(obj.images.all())
        cover = next((i for i in imgs if i.kind == 'cover' and not i.is_video), None) \
            or next((i for i in imgs if i.day_id is None and not i.is_video), None)
        if not cover or not cover.image:
            return None
        request = self.context.get('request')
        return request.build_absolute_uri(cover.image.url) if request else cover.image.url


# ═══════ Precificação (aba Valores) ═══════
class ItineraryPricingConfigSerializer(serializers.ModelSerializer):
    # Padrão global (config_api.ReservationSettings) para o pop-up pré-preencher os
    # percentuais de reserva quando o roteiro ainda não tem override (campo null).
    reservation_defaults = serializers.SerializerMethodField()

    class Meta:
        model = ItineraryPricingConfig
        fields = ['base_pax', 'min_pax', 'max_pax', 'free_pax', 'free_mode',
                  'rounding_mode', 'rounding_value', 'margin_mode', 'margin_percent',
                  'final_fee_percent', 'min_margin_percent', 'notes', 'price_overrides',
                  'contract_accommodations',
                  'reserva_online_percent', 'pagamento_imediato_percent', 'reserva_operadora_percent',
                  'reservation_deadline_hours', 'reservation_defaults']

    def get_reservation_defaults(self, obj):
        from config_api.models import ReservationSettings
        s = ReservationSettings.get()
        return {
            'reserva_online_percent':     s.reserva_online_percent,
            'pagamento_imediato_percent': s.pagamento_imediato_percent,
            'reserva_operadora_percent':  s.reserva_operadora_percent,
            'reservation_deadline_hours': s.deadline_hours,
        }


class ItineraryCurrencyRateSerializer(DatasVaziasSaoNulas, serializers.ModelSerializer):
    class Meta:
        model = ItineraryCurrencyRate
        fields = ['id', 'itinerary', 'currency', 'rate', 'rate_date', 'source', 'locked', 'notes']


class ItineraryCostItemSerializer(DatasVaziasSaoNulas, serializers.ModelSerializer):
    # ATENÇÃO: item de custo NÃO tem bus_map — quem aponta para o mapa de ônibus
    # é o BLOQUEIO (ItineraryInventoryBlock, mais abaixo). Declarar o campo aqui
    # derruba TODO endpoint de custo com ImproperlyConfigured.
    accommodation_type_name = serializers.CharField(source='accommodation_type.name', read_only=True, default=None)
    ship_cabin_name = serializers.CharField(source='ship_cabin.name', read_only=True, default=None)
    ship_cabin_category = serializers.CharField(source='ship_cabin.category', read_only=True, default=None)
    ship_cabin_capacity = serializers.IntegerField(source='ship_cabin.capacity', read_only=True, default=None)
    # De qual VEÍCULO é a cabine: navio ou trem. É o que separa o custo de navio
    # do de trem na tela e no cálculo — os dois usam o mesmo campo `ship_cabin`
    # (ver "TREM é o NAVIO com outro vocabulário" no guia).
    ship_cabin_kind = serializers.CharField(source='ship_cabin.kind', read_only=True, default=None)
    flight_segment_name = serializers.CharField(source='flight_segment.name', read_only=True, default=None)
    flight_class_name = serializers.CharField(source='flight_class.name', read_only=True, default=None)

    class Meta:
        model = ItineraryCostItem
        fields = ['id', 'itinerary', 'description', 'category', 'supplier', 'cost_type',
                  'currency', 'unit_value', 'exchange_rate', 'quantity', 'basis', 'occupancy', 'nights',
                  'rateio_rule', 'rateio_qty', 'flight_departure', 'terrestre_departure',
                  'accommodation_type', 'accommodation_type_name', 'accommodation_capacity',
                  'is_fee', 'fee_capacities', 'optional_id', 'optional_label',
                  'ship_cabin', 'ship_cabin_name', 'ship_cabin_category', 'ship_cabin_capacity', 'ship_cabin_kind',
                  'flight_segment', 'flight_segment_name', 'flight_class', 'flight_class_name',
                  'tax_kind', 'tax_value', 'tax_name',
                  'payment_method', 'due_date', 'payment_schedule',
                  'included_in_price', 'is_active', 'order', 'notes']

    def validate_payment_schedule(self, value):
        """Cronograma = lista de {due_date (YYYY-MM-DD | vazio), percent (0..100), note}.
        Ignora qualquer outra chave; falha em valor fora do intervalo/mal-formado."""
        if value in (None, ''):
            return []
        if not isinstance(value, list):
            raise serializers.ValidationError('Cronograma inválido.')
        out = []
        for row in value:
            if not isinstance(row, dict):
                raise serializers.ValidationError('Item do cronograma inválido.')
            try:
                pct = float(row.get('percent') or 0)
            except (TypeError, ValueError):
                raise serializers.ValidationError('Percentual inválido no cronograma.')
            if pct < 0 or pct > 100:
                raise serializers.ValidationError('Percentual do cronograma deve estar entre 0 e 100.')
            due = row.get('due_date') or ''
            if due and not re.match(r'^\d{4}-\d{2}-\d{2}$', str(due)):
                raise serializers.ValidationError('Data do cronograma deve ser YYYY-MM-DD.')
            out.append({'due_date': str(due), 'percent': round(pct, 2), 'note': str(row.get('note') or '')[:200]})
        return out


class ItineraryInventoryBlockSerializer(serializers.ModelSerializer):
    """Bloqueio / disponibilidade (aba Valores › Disponibilidade)."""
    accommodations_data = serializers.SerializerMethodField()
    bus_map_name = serializers.CharField(source='bus_map.label', read_only=True, default=None)
    ship_cabin_name = serializers.CharField(source='ship_cabin.name', read_only=True, default=None)
    ship_cabin_category = serializers.CharField(source='ship_cabin.category', read_only=True, default=None)
    ship_cabin_capacity = serializers.IntegerField(source='ship_cabin.capacity', read_only=True, default=None)
    # De qual VEÍCULO é a cabine: navio ou trem. É o que separa o custo de navio
    # do de trem na tela e no cálculo — os dois usam o mesmo campo `ship_cabin`
    # (ver "TREM é o NAVIO com outro vocabulário" no guia).
    ship_cabin_kind = serializers.CharField(source='ship_cabin.kind', read_only=True, default=None)
    airline_name = serializers.CharField(source='airline.name', read_only=True, default=None)
    flight_class_name = serializers.CharField(source='flight_class.name', read_only=True, default=None)
    terrestre_company_name = serializers.CharField(source='terrestre_company.name', read_only=True, default=None)

    class Meta:
        model = ItineraryInventoryBlock
        fields = ['id', 'itinerary', 'kind', 'quantity',
                  'terrestre_company', 'terrestre_company_name',
                  'accommodations', 'accommodations_data',
                  'bus_map', 'bus_map_name',
                  'ship_cabin', 'ship_cabin_name', 'ship_cabin_category', 'ship_cabin_capacity', 'ship_cabin_kind',
                  'airline', 'airline_name', 'flight_class', 'flight_class_name',
                  'notes', 'order', 'is_active']

    def get_accommodations_data(self, obj):
        return [{'id': a.id, 'name': a.name, 'capacity': a.capacity} for a in obj.accommodations.all()]


class ItineraryCostPaymentSerializer(DatasVaziasSaoNulas, serializers.ModelSerializer):
    """Pagamento real de um item de custo (aba Valores › Custo real)."""
    class Meta:
        model = ItineraryCostPayment
        fields = ['id', 'cost_item', 'installment_index', 'paid_on', 'amount', 'currency', 'exchange_rate',
                  'tax_kind', 'tax_value', 'note', 'order']
