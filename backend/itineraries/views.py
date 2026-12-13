import json

from django.conf import settings
from django.core.files.base import ContentFile
from django.core.serializers.json import DjangoJSONEncoder
from django.db import transaction
from django.http import FileResponse, Http404
from django.utils import timezone
from django.utils.crypto import get_random_string
from django.views.decorators.csrf import csrf_exempt
from rest_framework import viewsets, filters, status
from rest_framework.decorators import action, api_view, permission_classes, authentication_classes
from rest_framework.parsers import MultiPartParser, FormParser, JSONParser
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from core.pagination import StandardResultsPagination
from core.soft_delete import SoftDeleteViewSetMixin
from users_api.permissions import RequirePermission, is_operadora_user, has_any_perm

from . import onlyoffice
from .models import (Itinerary, ItineraryImage, ItineraryFieldTemplate, ItineraryDeparture,
                     ItineraryFlight, ItineraryHotel, ItineraryBoat,
                     ItineraryTerrestreDeparture, ItineraryTerrestreLeg, ItineraryDocument, ItineraryDocumentFolder,
                     ItineraryPricingConfig, ItineraryCostItem, ItineraryCurrencyRate,
                     ItineraryInventoryBlock, ItineraryCostPayment, ItineraryMapPoint)
from .serializers import (ItinerarySerializer, ItineraryListSerializer, ItineraryPickerSerializer,
                          ItineraryImageSerializer, ItineraryPromotionSerializer, ItineraryMapPointSerializer, ItineraryFieldTemplateSerializer,
                          ItineraryDepartureSerializer, ItineraryFlightSerializer,
                          ItineraryHotelSerializer, ItineraryBoatSerializer, ItineraryBusSerializer,
                          ItineraryTerrestreDepartureSerializer, ItineraryTerrestreLegSerializer,
                          ItineraryDocumentSerializer, ItineraryDocumentFolderSerializer,
                          ItineraryPricingConfigSerializer, ItineraryCostItemSerializer,
                          ItineraryCurrencyRateSerializer, ItineraryInventoryBlockSerializer,
                          ItineraryCostPaymentSerializer)
from core.search import SeletorSearchFilter


def _itinerary_cover_url(it, request):
    """URL absoluta da capa do roteiro (imagem kind='cover' ou 1ª da galeria). NUNCA
    um vídeo — sem imagem real retorna None (o front mostra o placeholder).

    QUAL imagem é a capa vem do PUBLICADO (trocar a capa sem publicar não troca
    a capa na lâmina nem na vitrine); o ENDEREÇO dela vem do arquivo de hoje. A
    foto guarda a URL absoluta de quando se publicou, com o host daquele dia —
    servir aquilo quebraria a imagem no dia em que o domínio mudasse. É o mesmo
    princípio dos nomes de lugar: da foto vem o id, do banco vem o resto.
    """
    from .publicado import valor as _pub_valor
    imgs = list(it.images.all())
    publicadas = _pub_valor(it, 'images', vivo=None)
    if isinstance(publicadas, list):
        por_id = {i.id: i for i in imgs}
        fotos = [m for m in publicadas if isinstance(m, dict) and not m.get('is_video')]
        em_ordem = sorted(fotos, key=lambda m: (m.get('order') or 0, m.get('id') or 0))
        alvo = next((m for m in em_ordem if m.get('kind') == 'cover'), None) \
            or next((m for m in em_ordem if not m.get('day')), None)
        escolhida = por_id.get(alvo.get('id')) if alvo else None
        # Publicada e depois apagada da galeria: não há arquivo para servir, e a
        # capa de hoje é melhor que um espaço vazio.
        if escolhida and escolhida.image:
            return request.build_absolute_uri(escolhida.image.url) if request else escolhida.image.url
    cover = next((i for i in imgs if i.kind == 'cover' and not i.is_video), None) \
        or next((i for i in imgs if i.day_id is None and not i.is_video), None)
    if not cover or not cover.image:
        return None
    return request.build_absolute_uri(cover.image.url) if request else cover.image.url


def _roteiro_edit_permissions(self):
    """Ler: quem vê roteiros; criar/editar/excluir: quem edita roteiros."""
    if self.action in ('list', 'retrieve'):
        return [RequirePermission('roteiros_view', 'roteiros_edit', 'roteiros_delete')()]
    return [RequirePermission('roteiros_edit')()]


def _roteiro_read_or_contract_permissions(self):
    """Igual ao de cima, MAS a leitura também é liberada p/ quem faz contratos — o
    seletor de roteiro do contrato precisa ler as saídas do roteiro. O que cada um
    ENXERGA continua limitado pelo get_queryset (agência só vê público/compartilhado)."""
    if self.action in ('list', 'retrieve'):
        return [RequirePermission('roteiros_view', 'roteiros_edit', 'roteiros_delete',
                                  'contracts_view', 'contracts_edit')()]
    return [RequirePermission('roteiros_edit')()]


def _scope_child_to_visible(qs, request):
    """Restringe child tables (saídas) do roteiro ao que o usuário de agência pode
    ver: roteiro público OU exclusivo compartilhado com a agência dele. Interno = tudo."""
    from users_api.permissions import agency_scope_ids
    from django.db.models import Q
    scope = agency_scope_ids(request.user)
    if scope is None:
        return qs
    return qs.exclude(itinerary__status='rascunho').filter(
        Q(itinerary__visibility='public') | Q(itinerary__visibility='agencies', itinerary__shared_agencies__in=scope)
    ).distinct()


def _audit(request, action, obj, model_name='Itinerary', model_label='Roteiro', changes=None):
    """Registra um evento de auditoria de roteiro (publicar, upload, reordenar…).
    Eventos que os signals automáticos não capturam (ações e bulk updates)."""
    import logging
    from django.db import transaction
    from audit.models import AuditLog
    from audit.tracking import user_display
    from audit.middleware import get_current_ip
    user = getattr(request, 'user', None)
    authed = getattr(user, 'is_authenticated', False)
    # Savepoint isolado: uma falha de auditoria nunca derruba a operação real.
    try:
        with transaction.atomic():
            AuditLog.objects.create(
                user=user if authed else None,
                user_display=user_display(user) if authed else 'Sistema',
                action=action, model_name=model_name, model_label=model_label,
                object_id=str(getattr(obj, 'pk', '') or ''), object_repr=str(obj)[:500],
                changes=changes or {}, ip_address=get_current_ip(),
            )
    except Exception:
        logging.getLogger('audit').exception('Falha ao gravar _audit (%s %s)', action, model_name)


def _touch_unpublished(itinerary):
    """Marca o roteiro como tendo ALTERAÇÕES NÃO PUBLICADAS.

    Os recursos da aba Valores (custos e config de cálculo) são salvos por API
    imediata — fora do rascunho do roteiro. Sem isto, mexer num custo/markup não
    acendia o selo "Público · pendente" nem entrava em "Alterações pendentes".
    Só age em roteiro publicado (nos demais, "pendente" não faz sentido)."""
    if itinerary and itinerary.is_published and not itinerary.has_unpublished_changes:
        itinerary.has_unpublished_changes = True
        itinerary.save(update_fields=['has_unpublished_changes'])


def _combo_label(key, dep_labels):
    """Rótulo amigável da combinação de preço final (chave do price_overrides).
    Ex.: 'cap2__dep5' -> 'Duplo · GRU · São Paulo'. Espelha o buildCostCombos do
    front: 'cap'+capacidade, 'cab'+categoria|capacidade, 'dep'+id da saída."""
    from .pricing import _cap_name
    out = []
    for p in str(key).split('__'):
        if p.startswith('dep'):
            try:
                out.append(dep_labels.get(int(p[3:]), 'Saída'))
            except (ValueError, TypeError):
                out.append('Saída')
        elif p.startswith('cap'):
            try:
                out.append(_cap_name(int(p[3:])))
            except (ValueError, TypeError):
                out.append(p)
        elif p.startswith('cab'):
            rest = p[3:]
            if '|' in rest:
                cat, _, cap = rest.rpartition('|')
                try:
                    capn = _cap_name(int(cap))
                except (ValueError, TypeError):
                    capn = cap
                out.append(f'{cat} — {capn}' if cat else capn)
            else:
                out.append(rest or 'Cabine')
        else:
            out.append(p)
    return ' · '.join(out)


def _pricing_snapshot(itinerary):
    """Foto dos VALORES (config de cálculo + itens de custo) do roteiro.

    Guardada no published_data ao publicar e servida ao vivo em pricing-snapshot,
    para o pop-up "Alterações pendentes" comparar campo a campo o que mudou nos
    valores desde a última publicação. Fonte: os próprios serializers (mesma
    forma nos dois lados → diff estável). `override_labels` traduz as chaves de
    price_overrides (preços finais ajustados) em rótulos legíveis."""
    from .serializers import (ItineraryPricingConfigSerializer, ItineraryCostItemSerializer,
                              ItineraryInventoryBlockSerializer, ItineraryHotelSerializer,
                              ItineraryBoatSerializer, ItineraryDepartureSerializer,
                              ItineraryFlightSerializer, ItineraryBusSerializer,
                              ItineraryTerrestreDepartureSerializer, ItineraryTerrestreLegSerializer)
    from .models import ItineraryFlight, ItineraryTerrestreLeg
    from .pricing import _dep_label
    cfg = getattr(itinerary, 'pricing', None)
    config = ItineraryPricingConfigSerializer(cfg).data if cfg is not None else {}
    items = ItineraryCostItemSerializer(
        itinerary.cost_items.select_related('accommodation_type', 'ship_cabin').order_by('id'), many=True).data
    blocks = ItineraryInventoryBlockSerializer(
        itinerary.inventory_blocks.select_related('ship_cabin', 'airline', 'flight_class')
        .prefetch_related('accommodations').order_by('id'), many=True).data
    try:
        hotels = ItineraryHotelSerializer(
            itinerary.hotels.select_related('config_hotel').order_by('id'), many=True).data
    except Exception:
        hotels = []   # ex.: migration pendente — degrada sem quebrar
    try:
        boats = ItineraryBoatSerializer(
            itinerary.boats.select_related('config_boat').order_by('id'), many=True).data
    except Exception:
        boats = []
    try:
        departures = ItineraryDepartureSerializer(
            itinerary.departures.select_related('airport').order_by('id'), many=True).data
        flights = ItineraryFlightSerializer(
            ItineraryFlight.objects.filter(departure__itinerary=itinerary)
            .select_related('airline', 'origin', 'destination').order_by('departure_id', 'order', 'id'), many=True).data
    except Exception:
        departures, flights = [], []
    # RODOVIÁRIO (aba Terrestre): o ônibus, as cidades de partida e os trechos.
    # Ficou de fora quando a foto foi criada, e o efeito não era "não aparece na
    # lista de alterações": o FRONT é quem decide o selo comparando as duas fotos,
    # então trocar o ônibus acendia "pendente" no servidor e o diff — que não via
    # rodoviário nenhum — APAGAVA o selo logo em seguida. A viagem inteira de
    # ônibus podia mudar e o roteiro continuava dizendo "publicado".
    try:
        bus = getattr(itinerary, 'bus', None)
        buses = [ItineraryBusSerializer(bus).data] if bus is not None else []
    except Exception:
        buses = []
    try:
        terrestre_departures = ItineraryTerrestreDepartureSerializer(
            itinerary.terrestre_departures.select_related('city').order_by('id'), many=True).data
        terrestre_legs = ItineraryTerrestreLegSerializer(
            ItineraryTerrestreLeg.objects.filter(departure__itinerary=itinerary)
            .select_related('company', 'origin', 'destination').order_by('departure_id', 'order', 'id'), many=True).data
    except Exception:
        terrestre_departures, terrestre_legs = [], []
    # Tipos personalizados por roteiro (aba/pop-up Acomodações): acomodações, cabines
    # e classes de voo com FK itinerary = este roteiro.
    try:
        from config_api.models import ConfigAccommodation, ConfigShipCabin, ConfigFlightClass
        from config_api.views import AccommodationSerializer, ShipCabinSerializer, FlightClassSerializer
        accommodations = AccommodationSerializer(ConfigAccommodation.objects.filter(itinerary=itinerary).order_by('id'), many=True).data
        ship_cabins = ShipCabinSerializer(ConfigShipCabin.objects.filter(itinerary=itinerary).order_by('id'), many=True).data
        flight_classes = FlightClassSerializer(ConfigFlightClass.objects.filter(itinerary=itinerary).order_by('id'), many=True).data
        # Globais também — servem de BASE quando o roteiro não tem tipos próprios
        # (sem próprios = usa os globais). Assim o auto-seed (cópia dos globais) não
        # vira "N tipos adicionados": os semeados se anulam com os globais.
        accommodations_global = AccommodationSerializer(ConfigAccommodation.objects.filter(itinerary__isnull=True).order_by('id'), many=True).data
        ship_cabins_global = ShipCabinSerializer(ConfigShipCabin.objects.filter(itinerary__isnull=True).order_by('id'), many=True).data
        flight_classes_global = FlightClassSerializer(ConfigFlightClass.objects.filter(itinerary__isnull=True).order_by('id'), many=True).data
    except Exception:
        accommodations, ship_cabins, flight_classes = [], [], []
        accommodations_global, ship_cabins_global, flight_classes_global = [], [], []
    # Câmbio TRAVADO do roteiro: é ele que converte cada custo em moeda estrangeira
    # (pricing.py::_rates). Mudar uma cotação muda todo preço calculado — logo, é
    # mudança a publicar como qualquer outra.
    try:
        from .serializers import ItineraryCurrencyRateSerializer
        currency_rates = ItineraryCurrencyRateSerializer(
            itinerary.currency_rates.order_by('id'), many=True).data
    except Exception:
        currency_rates = []
    dep_labels = {d.id: _dep_label(d) for d in itinerary.departures.all()}
    overrides = (config.get('price_overrides') or {}) if isinstance(config, dict) else {}
    override_labels = {k: _combo_label(k, dep_labels) for k in overrides}
    return {'config': config, 'cost_items': list(items), 'inventory_blocks': list(blocks),
            'hotels': list(hotels), 'boats': list(boats),
            'buses': list(buses), 'currency_rates': list(currency_rates),
            'terrestre_departures': list(terrestre_departures), 'terrestre_legs': list(terrestre_legs),
            'departures': list(departures), 'flights': list(flights),
            'accommodations': list(accommodations), 'ship_cabins': list(ship_cabins),
            'flight_classes': list(flight_classes),
            'accommodations_global': list(accommodations_global),
            'ship_cabins_global': list(ship_cabins_global),
            'flight_classes_global': list(flight_classes_global),
            'override_labels': override_labels}


class ItineraryDepartureViewSet(viewsets.ModelViewSet):
    """Aeroportos de saída de um roteiro (aba Voo). Filtra por ?itinerary=<id>."""
    serializer_class = ItineraryDepartureSerializer
    pagination_class = None
    get_permissions  = _roteiro_read_or_contract_permissions

    def get_queryset(self):
        from django.db.models import Count
        qs = ItineraryDeparture.objects.select_related('airport').annotate(n_voos=Count('flights'))
        if self.action == 'list':   # o filtro só vale na listagem; detalhe (get/put/delete) usa tudo
            itinerary = self.request.query_params.get('itinerary')
            qs = qs.filter(itinerary_id=itinerary) if itinerary else qs.none()
        return _scope_child_to_visible(qs, self.request)

    # Mexer nas saídas acende "Público · pendente" (roteiro publicado) e refaz os
    # aeroportos base da lista de passageiros: são estas saídas que o pop-up de
    # embarque oferece como escolha rápida para cada passageiro.
    @staticmethod
    def _refletir_na_lista(itinerary):
        from trips.services import sync_passenger_list_for_itinerary
        sync_passenger_list_for_itinerary(itinerary)

    def perform_create(self, serializer):
        obj = serializer.save()
        _touch_unpublished(obj.itinerary)
        self._refletir_na_lista(obj.itinerary)

    def perform_update(self, serializer):
        obj = serializer.save()
        _touch_unpublished(obj.itinerary)
        self._refletir_na_lista(obj.itinerary)

    def perform_destroy(self, instance):
        it = instance.itinerary
        instance.delete()
        _touch_unpublished(it)
        self._refletir_na_lista(it)

    @action(detail=False, methods=['post'], url_path='reorder')
    def reorder(self, request):
        """Reordena os aeroportos de saída: body {"order": [id1, id2, ...]}."""
        ids = request.data.get('order') or []
        valid = set(ItineraryDeparture.objects.filter(pk__in=ids).values_list('id', flat=True))
        with transaction.atomic():
            for pos, did in enumerate(ids):
                if did in valid:
                    ItineraryDeparture.objects.filter(pk=did).update(order=pos)
        first = ItineraryDeparture.objects.filter(pk__in=ids).select_related('itinerary').first()
        if first and first.itinerary_id:
            _touch_unpublished(first.itinerary)
            _audit(request, 'update', first.itinerary, changes={'Aeroportos de saída': {'antes': '—', 'depois': 'reordenados'}})
            self._refletir_na_lista(first.itinerary)
        return Response(status=status.HTTP_204_NO_CONTENT)


class ItineraryFlightViewSet(viewsets.ModelViewSet):
    """Voos de um aeroporto de saída (aba Voo). Filtra por ?departure=<id>."""
    serializer_class = ItineraryFlightSerializer
    pagination_class = None
    get_permissions  = _roteiro_edit_permissions

    def get_queryset(self):
        qs = ItineraryFlight.objects.select_related('airline', 'origin', 'destination')
        if self.action == 'list':   # filtro só na listagem; detalhe (get/put/delete) usa tudo
            departure = self.request.query_params.get('departure')
            return qs.filter(departure_id=departure) if departure else qs.none()
        return qs

    # Mexer nos voos acende "Público · pendente" (o roteiro é via departure).
    def _flight_itin(self, obj):
        dep = getattr(obj, 'departure', None)
        return getattr(dep, 'itinerary', None) if dep else None

    def perform_create(self, serializer):
        obj = serializer.save()
        _touch_unpublished(self._flight_itin(obj))

    def perform_update(self, serializer):
        obj = serializer.save()
        _touch_unpublished(self._flight_itin(obj))

    def perform_destroy(self, instance):
        it = self._flight_itin(instance)
        instance.delete()
        _touch_unpublished(it)

    @action(detail=False, methods=['post'], url_path='reorder')
    def reorder(self, request):
        """Reordena os voos na sequência informada: body {"order": [id1, id2, ...]}."""
        ids = request.data.get('order') or []
        valid = set(ItineraryFlight.objects.filter(pk__in=ids).values_list('id', flat=True))
        with transaction.atomic():
            for pos, fid in enumerate(ids):
                if fid in valid:
                    ItineraryFlight.objects.filter(pk=fid).update(order=pos)
        first = ItineraryFlight.objects.filter(pk__in=ids).select_related('departure__itinerary').first()
        if first and first.departure and first.departure.itinerary_id:
            _touch_unpublished(first.departure.itinerary)
            _audit(request, 'update', first.departure.itinerary, changes={'Voos': {'antes': '—', 'depois': 'reordenados'}})
        return Response(status=status.HTTP_204_NO_CONTENT)


class ItineraryBusViewSet(viewsets.ModelViewSet):
    """Ônibus do roteiro rodoviário (aba Rodoviário). Filtra por ?itinerary=<id>."""
    serializer_class = ItineraryBusSerializer
    pagination_class = None
    get_permissions  = _roteiro_edit_permissions

    def get_queryset(self):
        from .models import ItineraryBus
        qs = ItineraryBus.objects.select_related('bus_map', 'departure_city', 'return_city')
        if self.action == 'list':
            itinerary = self.request.query_params.get('itinerary')
            if not itinerary:
                return qs.none()
            return qs.filter(itinerary_id=itinerary)
        return qs

    def _garantir_saida(self, bus):
        """A cidade de saída do ônibus É uma saída do roteiro.

        As saídas do roteiro rodoviário (`ItineraryTerrestreDeparture`) são o que
        o preço por saída (`pricing.py`) e os vouchers leem. Antes elas eram
        digitadas à parte, ao lado do ônibus — o mesmo dado em dois lugares, e
        quem preenchesse só um dos dois ficava com preço sem saída. Agora quem
        manda é o ônibus: escolhida a cidade dele, a saída correspondente passa a
        existir. Nada é apagado aqui — saída antiga pode ter preço lançado, e
        sumir com ela por conta própria seria pior do que deixá-la.
        """
        if not bus.departure_city_id:
            return
        from .models import ItineraryTerrestreDeparture
        ItineraryTerrestreDeparture.objects.get_or_create(
            itinerary=bus.itinerary, city_id=bus.departure_city_id)

    # Mexer no ônibus do roteiro acende "Público · pendente" (roteiro publicado).
    def perform_create(self, serializer):
        bus = serializer.save()
        self._garantir_saida(bus)
        _touch_unpublished(bus.itinerary)

    def perform_update(self, serializer):
        bus = serializer.save()
        self._garantir_saida(bus)
        _touch_unpublished(bus.itinerary)

    def perform_destroy(self, instance):
        it = instance.itinerary
        instance.delete()
        _touch_unpublished(it)


class ItineraryTerrestreDepartureViewSet(viewsets.ModelViewSet):
    """Cidades de partida de um roteiro (aba Terrestre). Filtra por ?itinerary=<id>."""
    serializer_class = ItineraryTerrestreDepartureSerializer
    pagination_class = None
    get_permissions  = _roteiro_read_or_contract_permissions

    def get_queryset(self):
        qs = ItineraryTerrestreDeparture.objects.select_related('city__state__country')
        if self.action == 'list':
            itinerary = self.request.query_params.get('itinerary')
            qs = qs.filter(itinerary_id=itinerary) if itinerary else qs.none()
        return _scope_child_to_visible(qs, self.request)


class ItineraryTerrestreLegViewSet(viewsets.ModelViewSet):
    """Trechos terrestres de uma cidade de partida. Filtra por ?departure=<id>."""
    serializer_class = ItineraryTerrestreLegSerializer
    pagination_class = None
    get_permissions  = _roteiro_edit_permissions

    def get_queryset(self):
        qs = ItineraryTerrestreLeg.objects.select_related('company', 'origin__state__country', 'destination__state__country')
        if self.action == 'list':
            departure = self.request.query_params.get('departure')
            return qs.filter(departure_id=departure) if departure else qs.none()
        return qs

    @action(detail=False, methods=['post'], url_path='reorder')
    def reorder(self, request):
        ids = request.data.get('order') or []
        valid = set(ItineraryTerrestreLeg.objects.filter(pk__in=ids).values_list('id', flat=True))
        with transaction.atomic():
            for pos, lid in enumerate(ids):
                if lid in valid:
                    ItineraryTerrestreLeg.objects.filter(pk=lid).update(order=pos)
        first = ItineraryTerrestreLeg.objects.filter(pk__in=ids).select_related('departure__itinerary').first()
        if first and first.departure and first.departure.itinerary_id:
            _audit(request, 'update', first.departure.itinerary, changes={'Trechos terrestres': {'antes': '—', 'depois': 'reordenados'}})
        return Response(status=status.HTTP_204_NO_CONTENT)


class ItineraryHotelViewSet(viewsets.ModelViewSet):
    """Hotéis reservados de um roteiro (aba Hotéis). Filtra por ?itinerary=<id>."""
    serializer_class = ItineraryHotelSerializer
    pagination_class = None
    get_permissions  = _roteiro_edit_permissions

    def get_queryset(self):
        qs = ItineraryHotel.objects.all()
        if self.action == 'list':
            itinerary = self.request.query_params.get('itinerary')
            return qs.filter(itinerary_id=itinerary) if itinerary else qs.none()
        return qs

    # Qualquer mexida num hotel acende "Público · pendente" (roteiro publicado).
    def perform_create(self, serializer):
        obj = serializer.save()
        _touch_unpublished(obj.itinerary)

    def perform_update(self, serializer):
        obj = serializer.save()
        _touch_unpublished(obj.itinerary)

    def perform_destroy(self, instance):
        it = instance.itinerary
        instance.delete()
        _touch_unpublished(it)


class ItineraryBoatViewSet(viewsets.ModelViewSet):
    """Navios e trens reservados de um roteiro (abas Navio e Trem). Filtra por
    ?itinerary=<id>, e ?kind=navio|trem separa as duas abas."""
    serializer_class = ItineraryBoatSerializer
    pagination_class = None
    get_permissions  = _roteiro_edit_permissions

    def get_queryset(self):
        qs = ItineraryBoat.objects.all()
        if self.action == 'list':
            itinerary = self.request.query_params.get('itinerary')
            if not itinerary:
                return qs.none()
            # Sem `kind` a lista é de NAVIOS: é o que todo chamador antigo espera.
            return qs.filter(itinerary_id=itinerary, kind=self.request.query_params.get('kind') or 'navio')
        return qs

    # Qualquer mexida num navio acende "Público · pendente" (roteiro publicado).
    def perform_create(self, serializer):
        obj = serializer.save()
        # `forcar` porque adicionar o navio é um ato deliberado: as cabines dele
        # têm de aparecer mesmo num roteiro que já tinha outras. A cópia só
        # ACRESCENTA o que falta — nunca reescreve o que foi ajustado ali.
        copiar_cabines_do_navio(obj, forcar=True)
        _touch_unpublished(obj.itinerary)

    def perform_update(self, serializer):
        obj = serializer.save()
        _touch_unpublished(obj.itinerary)

    def perform_destroy(self, instance):
        it = instance.itinerary
        instance.delete()
        _touch_unpublished(it)

    @action(detail=True, methods=['post'], url_path='atualizar-cabines')
    def atualizar_cabines(self, request, pk=None):
        """Repuxa as cabines do navio para o roteiro, por pedido explícito.

        As cabines do roteiro são uma CÓPIA congelada (roteiro vendido não muda
        sozinho quando alguém edita o navio). Este é o botão que aceita a
        mudança: acerta os nomes pela correlação, funde o que virou a mesma
        cabine e traz o que falta."""
        boat = self.get_object()
        renomeadas, fundidas = reconciliar_cabines_do_roteiro(boat.itinerary_id, boat.kind)
        criadas = copiar_cabines_do_navio(boat, forcar=True)
        _touch_unpublished(boat.itinerary)
        return Response({'criadas': criadas, 'renomeadas': renomeadas, 'fundidas': fundidas})


def copiar_cabines_do_navio(itinerary_boat, forcar=False):
    """Monta as cabines do ROTEIRO quando o navio entra nele.

    São duas metades, e cada uma vem de onde nasce: a CABINE vem do navio (os
    setores dele — é o que existe no casco, pelo nome do catálogo quando há
    correspondência) e a OCUPAÇÃO vem das acomodações
    (Single, Duplo Casal, Duplo Twin, Triplo — é o que se vende). Uma linha para
    cada cruzamento: "Balcão Juliet Inferior · Duplo Casal", que é exatamente
    como o preço agrupa (categoria + capacidade).

    As acomodações são as RESOLVIDAS do roteiro: as próprias, se ele tiver, senão
    as globais — a mesma regra do `?for=`.

    Só cria o que ainda não existe lá (mesma cabine + ocupação), então repetir a
    chamada não duplica nada e nunca reescreve uma linha que alguém ajustou no
    roteiro. Sem `forcar`, não faz nada se o roteiro já tiver cabine própria —
    guarda para quem chama de longe; quem adiciona o navio ou aperta o ↻ passa
    `forcar=True`, porque ali o pedido é explícito."""
    from config_api.models import ConfigAccommodation, ConfigBoatSector, ConfigShipCabin
    if not itinerary_boat.config_boat_id:
        return 0
    # Vale o nome do CATÁLOGO quando a cabine do navio tem correspondência: é o
    # que faz dois navios com nomes diferentes ("Balcão Juliet Inferior" e
    # "Varanda Inferior") caírem na mesma linha de preço do roteiro.
    setores = []      # [(setor, nome que vale, nomes pelos quais ele já pode estar no roteiro)]
    for s in ConfigBoatSector.objects.filter(boat_id=itinerary_boat.config_boat_id).select_related('equivalent'):
        nome = s.equivalent.name if s.equivalent_id else s.name
        # O OUTRO nome importa: a cabine copiada antes de existir a correspondência
        # está no roteiro pelo nome do próprio veículo. Sem olhar os dois, correlacionar
        # depois faria a MESMA cabine entrar de novo com o nome do catálogo — duas
        # linhas para a mesma coisa, e as duas no seletor de custo.
        if not any(nome == n for _, n, _ in setores):
            setores.append((s, nome, {nome, s.name}))
    ocupacoes = list(ConfigAccommodation.objects.filter(itinerary_id=itinerary_boat.itinerary_id))
    if not ocupacoes:
        ocupacoes = list(ConfigAccommodation.objects.filter(itinerary__isnull=True))
    if not setores or not ocupacoes:
        return 0
    jaTem = ConfigShipCabin.objects.filter(itinerary_id=itinerary_boat.itinerary_id, kind=itinerary_boat.kind)
    if jaTem.exists() and not forcar:
        return 0
    existentes = {((c.category or '').strip(), c.name) for c in jaTem}
    # A linha que JÁ VEIO deste setor conta como existente seja qual for o nome
    # que ela carregue: quem acerta o nome dela é a reconciliação, não uma cópia
    # nova (era assim que renomear a cabine gerava uma segunda linha).
    daquele_setor = {(c.source_sector_id, c.name) for c in jaTem if c.source_sector_id}
    novas = [
        ConfigShipCabin(itinerary_id=itinerary_boat.itinerary_id, kind=itinerary_boat.kind,
                        category=nome, name=a.name, capacity=a.capacity, is_couple=a.is_couple,
                        source_sector=setor)
        for setor, nome, apelidos in setores for a in ocupacoes
        if (setor.id, a.name) not in daquele_setor
        and not any((apelido, a.name) in existentes for apelido in apelidos)
    ]
    ConfigShipCabin.objects.bulk_create(novas)
    return len(novas)


def reconciliar_cabines_do_roteiro(itinerary_id, kind='navio'):
    """Acerta as cabines JÁ COPIADAS no roteiro pela correlação entre navios.

    Quem correlaciona depois de o navio já estar no roteiro tem lá as linhas com
    o nome do barco ("fff"). Esta função as renomeia para o nome do catálogo e,
    quando dois navios passam a apontar para a mesma cabine, FUNDE as duas
    listas numa só — que é justamente o ponto de correlacionar.

    Fundir não pode perder referência: antes de apagar a linha repetida, tudo o
    que apontava para ela (custo, contrato, reserva, bloqueio) passa a apontar
    para a que fica. Devolve (renomeadas, fundidas).
    """
    from config_api.models import ConfigBoatSector, ConfigShipCabin
    navios = ItineraryBoat.objects.filter(itinerary_id=itinerary_id, kind=kind).values_list('config_boat_id', flat=True)
    mapa = {}          # nome antigo no roteiro -> nome que vale (para linhas sem vínculo)
    porSetor = {}      # setor de origem -> nome que vale
    for s in ConfigBoatSector.objects.filter(boat_id__in=[n for n in navios if n]).select_related('equivalent'):
        vale = (s.equivalent.name if s.equivalent_id else s.name).strip()
        porSetor[s.id] = vale
        if vale != s.name.strip():
            mapa[s.name.strip()] = vale
    if not mapa and not porSetor:
        return 0, 0

    linhas = list(ConfigShipCabin.objects.filter(itinerary_id=itinerary_id, kind=kind))
    porChave = {((c.category or '').strip(), c.name.strip()): c for c in linhas}
    renomeadas = fundidas = 0
    for c in linhas:
        atual = (c.category or '').strip()
        # Com vínculo, o nome certo é o do SETOR de origem — é isto que faz
        # renomear a cabine renomear a linha que já tem custo, em vez de criar
        # outra. Sem vínculo (linha antiga), continua valendo o nome.
        novo = porSetor.get(c.source_sector_id) if c.source_sector_id else mapa.get(atual)
        if not novo or novo == atual:
            continue
        chave = (novo, c.name.strip())
        fica = porChave.get(chave)
        if fica is not None and fica.pk != c.pk:
            _repontar_cabine(c, fica)
            c.delete()
            fundidas += 1
            continue
        porChave.pop((atual, c.name.strip()), None)
        c.category = novo
        c.save(update_fields=['category'])
        porChave[chave] = c
        renomeadas += 1
    return renomeadas, fundidas


def _repontar_cabine(velha, nova):
    """Manda para `nova` tudo o que apontava para `velha` — custo, contrato,
    reserva, bloqueio. Percorre as relações do modelo em vez de listá-las à mão:
    uma FK nova para cabine passa a ser cuidada aqui sem ninguém lembrar.

    `include_hidden=True` é o que faz isto funcionar: TODA FK para cabine no
    sistema é declarada com `related_name='+'` (ninguém navega a partir da
    cabine), e o Django esconde essas relações de `related_objects`. Sem o
    include, a varredura não achava nenhuma — fundir apagava a cabine e o custo
    que apontava para ela ficava sem cabine nenhuma, calado."""
    from config_api.models import ConfigShipCabin
    for rel in ConfigShipCabin._meta.get_fields(include_hidden=True):
        if not (rel.is_relation and (rel.one_to_many or rel.one_to_one) and rel.auto_created and not rel.concrete):
            continue
        campo = rel.field.name
        rel.related_model.objects.filter(**{campo: velha}).update(**{campo: nova})


class ItineraryDocumentFolderViewSet(viewsets.ModelViewSet):
    """Pastas (aninháveis) para organizar os documentos do roteiro. Mesmas
    permissões dos documentos (roteiros_docs_*). Filtra por ?itinerary=<id>.
    Excluir uma pasta remove suas subpastas e documentos (CASCADE no modelo)."""
    serializer_class = ItineraryDocumentFolderSerializer
    pagination_class = None

    def get_permissions(self):
        if self.action in ('list', 'retrieve'):
            return [RequirePermission('roteiros_docs_view', 'roteiros_docs_view_own')()]
        if self.action == 'create':
            return [RequirePermission('roteiros_docs_create')()]
        if self.action == 'destroy':
            # Excluir pasta remove tudo dentro (subpastas + documentos, inclusive de
            # outros donos) → exige a permissão de excluir COMPLETA.
            return [RequirePermission('roteiros_docs_delete')()]
        return [RequirePermission('roteiros_docs_edit')()]

    def get_queryset(self):
        qs = ItineraryDocumentFolder.objects.all()
        if self.action == 'list':
            itinerary = self.request.query_params.get('itinerary')
            return qs.filter(itinerary_id=itinerary) if itinerary else qs.none()
        return qs

    def perform_create(self, serializer):
        itinerary = serializer.validated_data.get('itinerary')
        last = ItineraryDocumentFolder.objects.filter(itinerary=itinerary).order_by('-order').first()
        folder = serializer.save(order=(last.order + 1) if last else 0, owner=self.request.user)
        _audit(self.request, 'create', folder,
               model_name='ItineraryDocumentFolder', model_label='Pasta de documentos do roteiro')

    def perform_update(self, serializer):
        folder = serializer.save()
        _audit(self.request, 'update', folder,
               model_name='ItineraryDocumentFolder', model_label='Pasta de documentos do roteiro')

    def perform_destroy(self, instance):
        _audit(self.request, 'delete', instance,
               model_name='ItineraryDocumentFolder', model_label='Pasta de documentos do roteiro')
        instance.delete()


class ItineraryDocumentViewSet(viewsets.ModelViewSet):
    """Documentos anexados ao roteiro (painel da aba Observações). Filtra por
    ?itinerary=<id>. Aceita upload de arquivo (multipart) ou link (JSON)."""
    serializer_class = ItineraryDocumentSerializer
    pagination_class = None
    parser_classes   = [MultiPartParser, FormParser, JSONParser]

    def get_permissions(self):
        # Documentos têm permissões PRÓPRIAS — permissão de roteiro (edit/delete)
        # NÃO dá acesso aos documentos. Cada ação exige a permissão de documento.
        if self.action in ('list', 'retrieve', 'config', 'download'):
            return [RequirePermission('roteiros_docs_view', 'roteiros_docs_view_own')()]
        if self.action in ('create', 'create_blank'):
            return [RequirePermission('roteiros_docs_create')()]
        if self.action == 'destroy':
            # Excluir todos OU só os próprios (o dono é checado no destroy()).
            return [RequirePermission('roteiros_docs_delete', 'roteiros_docs_delete_own')()]
        # update/partial_update/reorder e demais escritas.
        return [RequirePermission('roteiros_docs_edit')()]

    def destroy(self, request, *args, **kwargs):
        doc = self.get_object()
        u = request.user
        can_all = getattr(u, 'is_superuser', False) or has_any_perm(u, 'roteiros_docs_delete')
        can_own = has_any_perm(u, 'roteiros_docs_delete_own') and doc.owner_id == getattr(u, 'id', None)
        if not (can_all or can_own):
            from rest_framework.exceptions import PermissionDenied
            raise PermissionDenied('Você só pode excluir os documentos que você mesmo enviou.')
        return super().destroy(request, *args, **kwargs)

    def _docs_scope(self):
        """'all' = vê todos; 'own' = só os próprios; 'none' = nenhum.
        'Ver só os próprios' restringe mesmo quando 'Ver documentos' está marcado."""
        u = self.request.user
        if getattr(u, 'is_superuser', False):
            return 'all'
        if has_any_perm(u, 'roteiros_docs_view_own'):
            return 'own'
        if has_any_perm(u, 'roteiros_docs_view'):
            return 'all'
        return 'none'

    def get_queryset(self):
        qs = ItineraryDocument.objects.all()
        # Quem só pode ver os PRÓPRIOS documentos fica restrito ao owner=ele.
        scope = self._docs_scope()
        if scope == 'own':
            qs = qs.filter(owner=self.request.user)
        elif scope == 'none':
            qs = qs.none()
        if self.action == 'list':
            itinerary = self.request.query_params.get('itinerary')
            return qs.filter(itinerary_id=itinerary) if itinerary else qs.none()
        return qs

    def perform_create(self, serializer):
        itinerary = serializer.validated_data.get('itinerary')
        last = ItineraryDocument.objects.filter(itinerary=itinerary).order_by('-order').first()
        doc = serializer.save(order=(last.order + 1) if last else 0, owner=self.request.user)
        _audit(self.request, 'upload' if doc.file else 'create', doc,
               model_name='ItineraryDocument', model_label='Documento do roteiro')

    def perform_update(self, serializer):
        doc = serializer.save()
        _audit(self.request, 'update', doc,
               model_name='ItineraryDocument', model_label='Documento do roteiro')

    def perform_destroy(self, instance):
        _audit(self.request, 'delete', instance,
               model_name='ItineraryDocument', model_label='Documento do roteiro')
        instance.delete()

    @action(detail=False, methods=['post'], url_path='create_blank')
    def create_blank(self, request):
        """Cria um documento Office EM BRANCO (Word/Excel/PowerPoint) já anexado ao
        roteiro, pronto para editar no OnlyOffice. body: {itinerary, kind, name?}.
        kind = word|cell|slide."""
        from django.core.files.base import ContentFile
        from . import blank_office
        itinerary_id = request.data.get('itinerary')
        kind = request.data.get('kind')
        ext = blank_office.KIND_EXT.get(kind)
        if not ext:
            return Response({'detail': 'Tipo inválido (use word, cell ou slide).'}, status=status.HTTP_400_BAD_REQUEST)
        itinerary = Itinerary.objects.filter(pk=itinerary_id).first()
        if itinerary is None:
            return Response({'detail': 'Roteiro inválido.'}, status=status.HTTP_400_BAD_REQUEST)
        default = {'word': 'Documento', 'cell': 'Planilha', 'slide': 'Apresentação'}[kind]
        name = (request.data.get('name') or '').strip() or default
        if not name.lower().endswith('.' + ext):
            name = f'{name}.{ext}'
        # Pasta opcional (tem que ser do mesmo roteiro).
        folder = None
        folder_id = request.data.get('folder')
        if folder_id not in (None, '', 'null'):
            folder = ItineraryDocumentFolder.objects.filter(pk=folder_id, itinerary=itinerary).first()
            if folder is None:
                return Response({'detail': 'Pasta inválida.'}, status=status.HTTP_400_BAD_REQUEST)
        last = ItineraryDocument.objects.filter(itinerary=itinerary).order_by('-order').first()
        doc = ItineraryDocument(itinerary=itinerary, folder=folder, name=name, order=(last.order + 1) if last else 0,
                                owner=request.user if request.user.is_authenticated else None)
        doc.file.save(f'novo.{ext}', ContentFile(blank_office.blank_file(kind)), save=False)
        doc.save()
        _audit(request, 'create', doc, model_name='ItineraryDocument', model_label='Documento do roteiro')
        return Response(ItineraryDocumentSerializer(doc, context={'request': request}).data,
                        status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['get'])
    def download(self, request, pk=None):
        doc = self.get_object()
        if not doc.file:
            return Response({'detail': 'Este item é um link, não um arquivo.'}, status=status.HTTP_400_BAD_REQUEST)
        from audit.files import meta_from_fieldfile
        from core.nomesDeDownload import nome_de_documento_do_roteiro
        # DE QUAL ROTEIRO É o documento entra no nome: três "Contrato.docx" de
        # três roteiros na mesma pasta de Downloads não se distinguiam.
        nome = nome_de_documento_do_roteiro(doc)
        _m = meta_from_fieldfile(doc.file, original_name=nome)
        _audit(request, 'download', doc, model_name='ItineraryDocument', model_label='Documento do roteiro',
               changes=({'_file': _m} if _m else None))
        return FileResponse(doc.file.open('rb'), as_attachment=True, filename=nome)

    @action(detail=True, methods=['get'], url_path='config')
    def config(self, request, pk=None):
        """Config assinada para o editor OnlyOffice no navegador."""
        doc = self.get_object()
        if not onlyoffice.is_configured():
            return Response({'detail': 'Editor OnlyOffice não configurado.'}, status=status.HTTP_409_CONFLICT)
        if not doc.file:
            return Response({'detail': 'Este item é um link, não um arquivo.'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            return Response(onlyoffice.editor_config(doc, request.user))
        except ValueError as e:
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)


@api_view(['GET'])
@authentication_classes([])          # o DS baixa sem sessão de usuário
@permission_classes([AllowAny])      # autorizado pelo token JWT curto (ds_file_url)
def document_oo_download(request):
    """Entrega o documento do roteiro AO OnlyOffice DS. /media/ não é servido em
    produção (A-11); o DS não tem sessão, então autorizamos pelo token JWT curto
    assinado em onlyoffice.ds_file_url (fail-closed). O id vem dentro do token."""
    claims = onlyoffice.verify_ds_token(request.query_params.get('token'))
    if not claims or claims.get('t') != 'doc':
        raise Http404
    doc = ItineraryDocument.objects.filter(pk=claims.get('id')).first()
    if not doc or not doc.file:
        raise Http404
    try:
        fh = doc.file.open('rb')
    except Exception:
        raise Http404
    return FileResponse(fh, content_type='application/octet-stream')


@csrf_exempt
@api_view(['POST'])
@authentication_classes([])          # o DS chama sem sessão de usuário
@permission_classes([AllowAny])      # protegido pela assinatura JWT, não por login
def document_callback(request, pk):
    """Callback do OnlyOffice: ao salvar, o DS envia o arquivo editado aqui."""
    doc = ItineraryDocument.objects.filter(pk=pk).first()
    if not doc:
        return Response(onlyoffice.recusar_callback('documento não encontrado', documento=pk))
    payload = request.data or {}

    # Fail-closed: este endpoint é AllowAny (o DS chama sem sessão), então sem o
    # OnlyOffice configurado E sem o segredo JWT definido um POST forjado por
    # qualquer anônimo controlaria `url` → SSRF/LFI e sobrescrita de documento.
    # Exigimos o JWT: sem ele, recusamos em vez de "pular a validação".
    secret = getattr(settings, 'ONLYOFFICE_JWT_SECRET', '')
    if not onlyoffice.is_configured() or not secret:
        return Response(onlyoffice.recusar_callback(
            'OnlyOffice sem configuração completa no servidor — rode '
            '"manage.py conferir_onlyoffice"', documento=pk))
    token = payload.get('token') or (request.headers.get('Authorization', '').replace('Bearer ', '') or '')
    try:
        decoded = onlyoffice.jwt_decode(token, secret)
        payload = decoded.get('payload', decoded)
    except Exception:
        return Response(onlyoffice.recusar_callback(
            'JWT do callback inválido — o segredo do Django e o do Document Server '
            'são diferentes?', documento=pk))

    # status 2 = pronto para salvar; 6 = force save (salvamento manual/intermediário).
    if payload.get('status') in (2, 6):
        file_url = payload.get('url')
        if file_url:
            try:
                content = onlyoffice.fetch_saved_file(file_url)
                doc.file.save(doc.file.name.split('/')[-1], ContentFile(content), save=False)
                doc.edit_key = get_random_string(12)
                doc.save(update_fields=['file', 'edit_key', 'updated_at'])
                _audit(request, 'update', doc, model_name='ItineraryDocument', model_label='Documento do roteiro',
                       changes={'Conteúdo': {'antes': '—', 'depois': 'editado no editor'}})
            except Exception as e:
                return Response(onlyoffice.recusar_callback(
                    f'falha ao baixar do Document Server o arquivo já editado: {e}',
                    documento=pk))
    return Response({'error': 0})


class ItineraryFieldTemplateViewSet(viewsets.ModelViewSet):
    """CRUD dos templates de campo (aba Informações do Roteiro). Ler é liberado a
    quem edita roteiros (para escolher no dropdown); criar/editar/excluir exige
    quem gerencia Configurações. Ao editar um template, o texto é reaplicado aos
    roteiros vinculados (vínculo vivo)."""
    serializer_class = ItineraryFieldTemplateSerializer
    pagination_class = None

    def get_permissions(self):
        if self.action in ('list', 'retrieve'):
            return [RequirePermission('manage_settings', 'roteiros_view', 'roteiros_edit', 'roteiros_delete')()]
        # create/update/destroy: a permissão é POR TEMPLATE (field) — validada nos
        # perform_*; aqui só exige estar autenticado.
        from rest_framework.permissions import IsAuthenticated
        return [IsAuthenticated()]

    def get_queryset(self):
        qs = ItineraryFieldTemplate.objects.all()
        field = self.request.query_params.get('field')
        return qs.filter(field=field) if field else qs

    def _require_template(self, field, action):
        """Permissão individual do template `field` (settings_tpl_<field>_<action>),
        com manage_settings como atalho geral."""
        if not has_any_perm(self.request.user, 'manage_settings', f'settings_tpl_{field}_{action}'):
            from rest_framework.exceptions import PermissionDenied
            raise PermissionDenied('Você não tem permissão para este template.')

    def perform_create(self, serializer):
        self._require_template(serializer.validated_data.get('field'), 'edit')
        serializer.save()

    def perform_update(self, serializer):
        self._require_template(serializer.instance.field, 'edit')
        template = serializer.save()
        template.apply_to_linked()   # propaga o novo conteúdo aos roteiros vinculados

    def perform_destroy(self, instance):
        self._require_template(instance.field, 'delete')
        instance.delete()


def _payment_plan_snapshot(p):
    """Copia um Modelo de pagamento global (ConfigPaymentPlan) para o formato de
    item usado em Itinerary.payment_plans (JSON). Decimais viram float p/ o JSON.

    O ARREDONDAMENTO não vem daqui: ele é do roteiro (Itinerary.down_payment_rounding/
    installment_rounding, padrão em Configurações › Modelos de pagamento) e o
    serializer do roteiro carimba o valor efetivo em cima de cada modelo."""
    def _f(v):
        return float(v) if v is not None else 0
    return {
        # _cfgId liga a cópia ao Modelo global de origem — assim o seletor
        # "Escolher forma de pagamento" do roteiro já mostra os favoritos
        # marcados (e desmarcar remove), igual às formas adicionadas à mão.
        '_cfgId': p.id,
        # `_vinculado`: esta cópia acompanha o modelo enquanto ninguém a editar
        # dentro do roteiro (ver core/modelosDePagamento.py).
        '_vinculado': True,
        'name': p.name,
        'a_vista': p.a_vista,
        'has_down_payment': p.has_down_payment,
        'down_payment_mode': p.down_payment_mode,
        'down_payment_value': _f(p.down_payment_value),
        'down_payment_method': p.down_payment_method or '',
        'down_payment_methods': list(p.down_payment_methods or []),
        'installments_count': p.installments_count,
        'payment_method': p.payment_method or '',
        'payment_methods': list(p.payment_methods or []),
        'interest_tiers': p.interest_tiers or [],
        'first_due_days': p.first_due_days,
        'interval_days': p.interval_days,
    }


def compute_site_order(pool=None):
    """Ordem da vitrine pública: SÓ roteiros publicados, COMPUTADA por regras
    (próprios primeiro, opcional → data de início asc/desc). `pinned_position` fixa
    a posição (1-based) e sobrepõe a regra. Novos roteiros entram sozinhos na
    posição certa (nada precisa ser reordenado à mão). Retorna a lista ordenada."""
    from config_api.models import SystemSettings
    ss = SystemSettings.get()
    own_first = ss.site_order_own_first
    desc = (ss.site_order_dir == 'desc')
    order_by = getattr(ss, 'site_order_by', 'start_date') or 'start_date'
    items = list(pool if pool is not None
                 else Itinerary.objects.filter(is_published=True, is_deleted=False))
    # ORDENA PELO QUE O CARD MOSTRA. O card da vitrine é feito do publicado
    # (`pub_name`/`pub_start_date`), mas a ORDEM saía dos campos vivos: um
    # roteiro com a data em estudo aparecia entre os de março exibindo "10 de
    # maio" no próprio card — a lista dizia uma coisa e cada cartão dizia outra.
    # Mesma conta para o corte do que já aconteceu.
    from datetime import date as _date
    from .publicado import campo as _pub

    def _data(r, nome):
        v = _pub(r, nome)
        if isinstance(v, _date) or v is None:
            return v
        try:
            return _date.fromisoformat(str(v)[:10])   # na foto a data é texto ISO
        except ValueError:
            return None

    # Só roteiros AINDA POR ACONTECER: os em andamento (já começaram) ou concluídos
    # saem da vitrine — não são mais vendáveis no site. Sem data = mantém.
    from django.utils import timezone
    today = timezone.localdate()
    inicio = {r.id: _data(r, 'start_date') for r in items}
    items = [r for r in items if inicio[r.id] is None or inicio[r.id] > today]
    n = len(items)

    # 1) ordena pelo CAMPO escolhido (data de início / nome / cadastro).
    if order_by == 'name':
        auto = sorted(items, key=lambda r: ((_pub(r, 'name') or '').lower(), r.id), reverse=desc)
    elif order_by == 'created_at':
        auto = sorted(items, key=lambda r: (r.created_at, r.id), reverse=desc)
    else:  # start_date — SEM data sempre por último, independente da direção
        dated   = sorted([r for r in items if inicio[r.id]], key=lambda r: (inicio[r.id], r.id), reverse=desc)
        undated = sorted([r for r in items if not inicio[r.id]], key=lambda r: r.id)
        auto = dated + undated
    # 2) próprios primeiro (sort ESTÁVEL preserva a ordem do campo dentro do grupo).
    if own_first:
        auto = sorted(auto, key=lambda r: 0 if r.product_origin == 'uneworld' else 1)

    pinned = {}
    for r in items:
        p = r.pinned_position
        if p and 1 <= p <= n and p not in pinned:
            pinned[p] = r
    pinned_ids = {r.id for r in pinned.values()}
    unpinned = [r for r in auto if r.id not in pinned_ids]

    result, ui = [], 0
    for pos in range(1, n + 1):
        if pos in pinned:
            result.append(pinned[pos])
        elif ui < len(unpinned):
            result.append(unpinned[ui]); ui += 1
    while ui < len(unpinned):
        result.append(unpinned[ui]); ui += 1
    return result


class ItineraryViewSet(SoftDeleteViewSetMixin, viewsets.ModelViewSet):
    #: A CADEIA DO LUGAR, inteira. Toda cidade que o roteiro mostra é escrita
    #: como "Cidade · Estado · País · Continente" (`CityMiniSerializer`), e toda
    #: imagem deriva o continente dela da cidade quando não tem um próprio. Sem
    #: a cadeia completa no prefetch, cada uma dessas leituras vira uma ida ao
    #: banco: ABRIR UM ROTEIRO custava 119 consultas, das quais 85 eram
    #: continente, país, estado e cidade repetidos (medido em 28/09/2026, no
    #: banco do Fred). Em SQLite isso é lento; em Postgres, onde cada consulta
    #: é uma ida à rede, é o que fazia a ficha demorar a abrir.
    _LUGAR = '__city__state__country__continent'
    #: A imagem também guarda o ROTEIRO a que pertence, e o serializer dela o
    #: lê — sem isto, cada foto de ponto do mapa recarregava o roteiro inteiro.
    _PREFETCH_DA_FICHA = (
        'accommodation_lines__accommodation_type',
        'cities__state__country__continent', 'countries__continent', 'airports', 'inclusions',
        'special_dates', 'continents',
        'days__city', 'days__images', 'images', 'shared_agencies', 'map_points__photos',
        'promotions__images', 'promotions__hides_images',
        'days' + _LUGAR,
        'images' + _LUGAR, 'images__country__continent', 'images__itinerary',
        'days__images' + _LUGAR, 'days__images__country__continent', 'days__images__itinerary',
        'map_points__photos' + _LUGAR, 'map_points__photos__country__continent',
        'map_points__photos__itinerary',
        'promotions__images' + _LUGAR, 'promotions__images__country__continent',
    )
    queryset         = Itinerary.objects.select_related(
        'category', 'continent', 'maritime_company', 'pricing',
    ).prefetch_related(*_PREFETCH_DA_FICHA)
    pagination_class = StandardResultsPagination
    # SeletorSearchFilter: o mesmo filtro de sempre, aceitando `?q=` além de
    # `?search=` — é assim que o seletor de roteiro busca no SERVIDOR.
    filter_backends  = [SeletorSearchFilter, filters.OrderingFilter]
    search_fields    = ['name', 'slug']
    ordering_fields  = ['created_at', 'start_date', 'name']

    def _para_seletor(self):
        """`?para=seletor`: quem só vai desenhar o nome do roteiro numa lista."""
        return (self.action == 'list'
                and self.request.query_params.get('para') == 'seletor')

    def handle_exception(self, exc):
        # Loga o detalhe de validação (qual campo falhou) ao salvar — diagnóstico do 400.
        from rest_framework.exceptions import ValidationError as DRFValidationError
        if isinstance(exc, DRFValidationError):
            import logging
            logging.getLogger('django.request').warning('Itinerary save 400 detail: %s', exc.detail)
        return super().handle_exception(exc)

    def update(self, request, *args, **kwargs):
        # Descarta linhas de acomodação que apontam para uma SAÍDA já excluída
        # (flight/terrestre_departure de outro id ou removida). Sem isso, a FK
        # inexistente derruba o Salvar inteiro do roteiro com 400.
        self._drop_orphan_accommodation_lines(request)
        return super().update(request, *args, **kwargs)

    def _drop_orphan_accommodation_lines(self, request):
        lines = request.data.get('accommodation_lines') if hasattr(request, 'data') else None
        if not isinstance(lines, list) or not lines:
            return
        itin_id = self.kwargs.get('pk')
        valid_f = set(ItineraryDeparture.objects.filter(itinerary_id=itin_id).values_list('id', flat=True))
        valid_t = set(ItineraryTerrestreDeparture.objects.filter(itinerary_id=itin_id).values_list('id', flat=True))

        def ok(l):
            fd, td = l.get('flight_departure'), l.get('terrestre_departure')
            if fd is not None:
                try:
                    if int(fd) not in valid_f:
                        return False
                except (TypeError, ValueError):
                    return False
            if td is not None:
                try:
                    if int(td) not in valid_t:
                        return False
                except (TypeError, ValueError):
                    return False
            return True

        cleaned = [l for l in lines if ok(l)]
        if len(cleaned) != len(lines):
            try:
                if hasattr(request.data, '_mutable'):
                    request.data._mutable = True
                request.data['accommodation_lines'] = cleaned
            except Exception:
                pass

    # Campos pesados que a LISTAGEM não usa (o ItineraryListSerializer só serializa
    # colunas leves + 3 chaves de published_data extraídas no SQL). Sem o defer,
    # cada linha da lista carregava published_data (dezenas de KB por roteiro
    # publicado) + todos os textos ricos.
    _LIST_DEFER = (
        'published_data', 'payment_plan', 'payment_plans', 'custom_clauses',
        'info_general', 'info_included', 'info_not_included', 'info_optionals',
        'info_documents', 'info_insurance',
        'info_extras', 'info_lamina', 'info_weather', 'info_what_to_bring',
        'flight_notes', 'hotel_notes', 'accommodation_notes', 'terrestre_notes',
        'boat_notes',
    )

    def _slim_list_queryset(self, qs):
        """Queryset da LISTAGEM: mantém só os prefetches que o ItineraryListSerializer
        consome (o queryset de classe, usado no retrieve/publish, prefetch-eia dias,
        imagens de dia e pontos de mapa — nada disso aparece na lista) e extrai as
        3 chaves usadas de published_data direto no SQL."""
        from django.db.models import Prefetch, Q
        from django.db.models.fields.json import KeyTextTransform
        return (qs
                .prefetch_related(None)
                .prefetch_related(
                    'countries__continent',
                    'cities__state__country__continent',
                    'continents',
                    'shared_agencies',
                    # Só as candidatas a capa (kind='cover' ou galeria com day nulo),
                    # sem as ~30 colunas de metadados de vídeo.
                    Prefetch('images', queryset=ItineraryImage.objects
                             .filter(Q(kind='cover') | Q(day__isnull=True))
                             .only('id', 'itinerary_id', 'kind', 'day_id', 'image', 'order')),
                )
                .defer(*self._LIST_DEFER)
                .annotate(
                    _pub_name=KeyTextTransform('name', 'published_data'),
                    _pub_start_date=KeyTextTransform('start_date', 'published_data'),
                    _pub_end_date=KeyTextTransform('end_date', 'published_data'),
                ))

    def get_queryset(self):
        from django.db.models import Q
        from users_api.permissions import agency_scope_ids
        qs = super().get_queryset()   # aplica o filtro is_deleted do mixin
        if self._para_seletor():
            # O seletor lê três colunas: sem os prefetches da listagem (capa,
            # países, continentes, agências compartilhadas) e sem os textos
            # ricos, que são dezenas de KB por roteiro.
            qs = qs.prefetch_related(None).defer(*self._LIST_DEFER)
        elif self.action == 'list':
            qs = self._slim_list_queryset(qs)
        u = self.request.user
        # Usuário de agência: só enxerga roteiros PÚBLICOS (visibility='public', que
        # toda agência pode contratar) OU EXCLUSIVOS compartilhados com a agência dele.
        # Nunca vê rascunho nem "não listado" (interno da operadora).
        scope = agency_scope_ids(u)
        if scope is not None:
            return qs.exclude(status='rascunho').filter(
                Q(visibility='public') | Q(visibility='agencies', shared_agencies__in=scope)
            ).distinct()
        # Rascunho é PRIVADO do criador — NEM o superusuário vê o de outra pessoa.
        # (Rascunhos legados sem dono ficam só p/ o superusuário, para limpeza.)
        own_draft = Q(created_by=u)
        if getattr(u, 'is_superuser', False):
            own_draft |= Q(created_by__isnull=True)
        if self.action == 'list':     # só a listagem separa rascunho de ativo
            if self.request.query_params.get('status') == 'rascunho':
                qs = qs.filter(status='rascunho').filter(own_draft)
            else:
                qs = qs.exclude(status='rascunho')
        else:
            # Abrir/editar: rascunho de outra pessoa não é acessível (nem p/ admin).
            qs = qs.filter(~Q(status='rascunho') | own_draft)
        return qs

    def perform_create(self, serializer):
        u = self.request.user
        it = serializer.save(created_by=u if getattr(u, 'is_authenticated', False) else None)
        # Roteiro NOVO já nasce com os modelos de pagamento marcados como FAVORITOS
        # nas Configurações (cada um vira uma cópia editável só deste roteiro — o
        # usuário pode desmarcar/editar sem afetar o modelo global). Só quando o
        # roteiro ainda não trouxe planos (criação em branco, não duplicação).
        if not it.payment_plans:
            from config_api.models import ConfigPaymentPlan
            from core.modelosDePagamento import plano_serve
            # E ele traz só os que SERVEM a este roteiro: a modalidade e a origem
            # escolhidas na criação. Um bloqueio de parceiro não se paga como um
            # produto próprio, e antes todo favorito caía em todo roteiro novo —
            # quem montava apagava na mão o que não servia. Modelo sem
            # classificação continua servindo a qualquer roteiro.
            favs = [p for p in ConfigPaymentPlan.objects.filter(is_favorite=True).order_by('name')
                    if plano_serve(p, it.product_kind, it.product_origin)]
            plans = [_payment_plan_snapshot(p) for p in favs]
            if plans:
                it.payment_plans = plans
                it.payment_plan = plans[0]   # compat.: contrato ainda lê um só
                it.save(update_fields=['payment_plans', 'payment_plan'])
        # E com o ESQUELETO DE VALORES: a aba Valores já montada — os custos
        # que esta casa sempre tem, descritos e esperando a cotação, mais a
        # configuração do cálculo e a moeda. Quem criou o roteiro pode ter
        # escolhido um no dropdown (`pricing_skeleton`); sem escolha, o sistema
        # usa o que serve a esta categoria/modalidade/origem. Tudo COPIADO:
        # mexer no esqueleto depois não reescreve roteiro nenhum.
        # Ver core/esqueletoDeValores.py.
        from core.esqueletoDeValores import aplicar_esqueleto
        SEM_PEDIDO = object()
        pedido = self.request.data.get('pricing_skeleton', SEM_PEDIDO)
        if pedido is SEM_PEDIDO:
            # Quem NÃO fala de esqueleto (uma integração, um roteiro criado fora
            # da tela) continua ganhando o que serve à categoria/modalidade/
            # origem — é o comportamento que sempre valeu.
            aplicar_esqueleto(it)
        elif pedido:
            from config_api.models import ConfigPricingSkeleton
            escolhido = ConfigPricingSkeleton.objects.filter(pk=pedido).first()
            # Pediu um que não existe mais (apagado entre abrir a tela e criar):
            # o roteiro nasce SEM esqueleto. Cair no automático montaria a aba
            # Valores com números de um esqueleto que ninguém escolheu.
            if escolhido is not None:
                aplicar_esqueleto(it, escolhido)
        # Pedido VAZIO é o × do dropdown: nenhum esqueleto, de propósito.
        # Roteiro NOVO já nasce com as cláusulas PADRÃO (is_default) das Configurações
        # marcadas — o usuário pode desmarcar por roteiro (e o contrato feito com ele
        # herda essas marcações). Só na criação em branco (não duplicação).
        if not it.clauses.exists():
            from config_api.models import ContractClause
            default_ids = list(ContractClause.objects.filter(is_default=True).values_list('id', flat=True))
            if default_ids:
                it.clauses.add(*default_ids)

    @action(detail=False, methods=['get'], url_path='with_documents')
    def with_documents(self, request):
        """Roteiros que têm documentos VISÍVEIS ao usuário — alimenta a aba
        'Roteiros' do Drive (cada roteiro vira uma pasta com a capa dele).
        Respeita o escopo de documentos: todos vs só os próprios."""
        from django.db.models import Count
        u = request.user
        if getattr(u, 'is_superuser', False) or has_any_perm(u, 'roteiros_docs_view'):
            docs = ItineraryDocument.objects.all()
        elif has_any_perm(u, 'roteiros_docs_view_own'):
            docs = ItineraryDocument.objects.filter(owner=u)
        else:
            return Response([])   # sem permissão de ver documentos do roteiro
        counts = dict(docs.values('itinerary_id').annotate(n=Count('id')).values_list('itinerary_id', 'n'))
        if not counts:
            return Response([])
        qs = self.get_queryset().filter(id__in=list(counts.keys())).prefetch_related('images')
        out = [{'id': it.id, 'name': it.name, 'cover': _itinerary_cover_url(it, request),
                'doc_count': counts.get(it.id, 0)} for it in qs]
        out.sort(key=lambda r: (r['name'] or '').lower())
        return Response(out)

    @action(detail=True, methods=['post'])
    def duplicate(self, request, pk=None):
        """Duplica o roteiro por completo (cópia editável, nasce como RASCUNHO).
        body: { name?, start_date?, end_date? }. Clona campos, M2M, dias, imagens
        (com os arquivos), voos/terrestre + preços, hotéis, barcos e documentos."""
        import os
        from django.db.models import Q
        from django.utils.dateparse import parse_date
        orig = self.get_object()
        u = request.user
        name = (request.data.get('name') or f'{orig.name} (cópia)').strip()[:300] or f'{orig.name} (cópia)'

        def as_date(v):
            if not v: return None
            return parse_date(v) if isinstance(v, str) else v
        start_date = as_date(request.data.get('start_date'))
        end_date   = as_date(request.data.get('end_date'))

        def grab(field):
            """(basename, bytes) do arquivo de um FileField, ou (None, None)."""
            if not field or not field.name:
                return None, None
            try:
                field.open('rb'); data = field.read(); field.close()
                return os.path.basename(field.name), data
            except Exception:
                return None, None

        with transaction.atomic():
            copy = Itinerary.objects.get(pk=orig.pk)
            copy.pk = None; copy.id = None; copy._state.adding = True
            copy.name = name
            copy.start_date = start_date
            copy.end_date = end_date
            copy.slug = ''                       # regenera slug único no save()
            # Nasce como RASCUNHO PRÓPRIO de quem duplicou: fica privado, some da
            # lista pública e só é finalizado quando a pessoa escolher no Salvar.
            copy.status = 'rascunho'
            copy.is_published = False
            copy.visibility = 'unlisted'   # cópia nasce não listada (sem herdar agências)
            copy.published_data = None
            copy.published_at = None
            copy.has_unpublished_changes = False
            copy.is_deleted = False
            copy.deleted_at = None
            copy.created_by = u if getattr(u, 'is_authenticated', False) else None
            last = Itinerary.objects.filter(is_deleted=False).order_by('-order').first()
            copy.order = (last.order + 1) if last else 0
            copy.save()

            # Many-to-many (apontam para itens de configuração — seguros de compartilhar)
            for f in ('continents', 'cities', 'countries', 'airports', 'inclusions',
                      'special_dates', 'clauses'):
                getattr(copy, f).set(getattr(orig, f).all())

            # Aéreo: partidas + voos
            dep_map = {}
            for dep in list(orig.departures.all()):
                flights = list(dep.flights.all())
                old = dep.pk
                dep.pk = None; dep.id = None; dep._state.adding = True; dep.itinerary = copy; dep.save()
                dep_map[old] = dep
                for fl in flights:
                    fl.pk = None; fl.id = None; fl._state.adding = True; fl.departure = dep; fl.save()

            # Terrestre: partidas + trechos
            ter_map = {}
            for t in list(orig.terrestre_departures.all()):
                legs = list(t.legs.all())
                old = t.pk
                t.pk = None; t.id = None; t._state.adding = True; t.itinerary = copy; t.save()
                ter_map[old] = t
                for lg in legs:
                    lg.pk = None; lg.id = None; lg._state.adding = True; lg.departure = t; lg.save()

            # Dias
            day_map = {}
            old_day_ids = list(orig.days.values_list('id', flat=True))
            for d in list(orig.days.all()):
                old = d.pk
                d.pk = None; d.id = None; d._state.adding = True; d.itinerary = copy; d.save()
                day_map[old] = d

            # Imagens (galeria/capa/lâminas + imagens de dia) — copiando os arquivos
            img_map = {}
            for img in list(ItineraryImage.objects.filter(Q(itinerary=orig) | Q(day_id__in=old_day_ids)).distinct()):
                fname, data = grab(img.image)
                new_day = day_map.get(img.day_id) if img.day_id else None
                old_img = img.pk
                img.pk = None; img.id = None; img._state.adding = True
                img.itinerary = copy; img.day = new_day
                if data is not None:
                    img.image.save(fname, ContentFile(data), save=False)
                img.save()
                img_map[old_img] = img.pk

            # Promoções da agenda dos anexos, apontando para as cópias das imagens.
            for promo in list(orig.promotions.prefetch_related('images', 'hides_images')):
                ids = [img_map[i.pk] for i in promo.images.all() if i.pk in img_map]
                esconde = [img_map[i.pk] for i in promo.hides_images.all() if i.pk in img_map]
                promo.pk = None; promo.id = None; promo._state.adding = True; promo.itinerary = copy
                promo.save()
                promo.images.set(ids)
                promo.hides_images.set(esconde)

            # Linhas de acomodação (preços) — remapear as partidas
            for al in list(orig.accommodation_lines.all()):
                al.pk = None; al.id = None; al._state.adding = True; al.itinerary = copy
                al.flight_departure = dep_map.get(al.flight_departure_id) if al.flight_departure_id else None
                al.terrestre_departure = ter_map.get(al.terrestre_departure_id) if al.terrestre_departure_id else None
                al.save()

            # Hotéis e barcos
            for h in list(orig.hotels.all()):
                h.pk = None; h.id = None; h._state.adding = True; h.itinerary = copy; h.save()
            for b in list(orig.boats.all()):
                b.pk = None; b.id = None; b._state.adding = True; b.itinerary = copy; b.save()

            # Os "tipos DESTE roteiro" (acomodações, cabines dos navios e classes
            # aéreas). São dados do roteiro, não do catálogo de Configurações — e
            # a cópia sem eles nascia sem cabine nenhuma. Aí o custo de navio,
            # que oferece as cabines do roteiro, não tinha o que oferecer: a
            # lista caía no catálogo e mostrava cabine de navio que a cópia nem
            # usa. O que o usuário ajustou no original vem junto com ele.
            from config_api.models import ConfigAccommodation, ConfigShipCabin, ConfigFlightClass
            for Modelo in (ConfigAccommodation, ConfigShipCabin, ConfigFlightClass):
                for linha in list(Modelo.objects.filter(itinerary=orig)):
                    linha.pk = None; linha.id = None; linha._state.adding = True
                    linha.itinerary = copy; linha.save()

            # Documentos (copiar arquivo; dono = quem duplicou; edit_key zerado)
            for doc in list(orig.documents.all()):
                fname, data = grab(doc.file)
                doc.pk = None; doc.id = None; doc._state.adding = True
                doc.itinerary = copy
                doc.owner = u if getattr(u, 'is_authenticated', False) else None
                doc.edit_key = ''
                if data is not None:
                    doc.file.save(fname, ContentFile(data), save=False)
                doc.save()

        # A cópia nasce como rascunho não público → cria a sua lista 1:1.
        from trips.services import sync_passenger_list_for_itinerary
        sync_passenger_list_for_itinerary(copy, allow_create=True)

        # A duplicação não traz os CUSTOS do original (nunca trouxe: eles são a
        # cotação daquela viagem). Então a cópia também nasce com as taxas
        # padrão que servem a ela — senão duplicar daria um roteiro com a aba
        # Valores vazia, o contrário do que criar um roteiro faz. Se um dia a
        # duplicação passar a copiar custos, a função não faz nada (ver
        # core/esqueletoDeValores.py).
        from core.esqueletoDeValores import aplicar_esqueleto
        aplicar_esqueleto(copy)

        return Response({'id': copy.id, 'name': copy.name, 'status': copy.status,
                         'is_published': copy.is_published}, status=status.HTTP_201_CREATED)

    def destroy(self, request, *args, **kwargs):
        obj = self.get_object()
        u = request.user
        can_delete = getattr(u, 'is_superuser', False) or has_any_perm(u, 'roteiros_delete')
        is_own_draft = obj.status == 'rascunho' and obj.created_by_id == getattr(u, 'id', None)
        # Sem 'excluir roteiros', só dá pra excluir o PRÓPRIO rascunho.
        if not (can_delete or is_own_draft):
            from rest_framework.exceptions import PermissionDenied
            raise PermissionDenied('Você não tem permissão para excluir roteiros. '
                                   'Você só pode excluir os seus próprios rascunhos.')
        # Vínculo 1:1: ao excluir o roteiro, a sua lista de passageiros vai junto
        # para a lixeira (só ela pode ser removida — a lista sozinha não).
        # delete_passengers=1 (padrão do pop-up) → também apaga os passageiros
        # (inscrições) da lista vinculada.
        delete_pax = request.query_params.get('delete_passengers') in ('1', 'true', 'True')
        linked_lists = list(obj.passenger_lists.filter(is_deleted=False))
        resp = super().destroy(request, *args, **kwargs)
        from django.utils import timezone
        now = timezone.now()
        for pl in linked_lists:
            if delete_pax:
                pl.list_enrollments.all().delete()
            pl.is_deleted = True
            pl.deleted_at = now
            pl.save(update_fields=['is_deleted', 'deleted_at'])
        return resp

    def get_serializer_class(self):
        if self._para_seletor():
            return ItineraryPickerSerializer
        return ItineraryListSerializer if self.action == 'list' else ItinerarySerializer

    def get_permissions(self):
        if self.action == 'site_preview_data':
            # Porta pública da prévia no site: quem vale é o token assinado
            # (ver `itineraries/previa_no_site.py`), não a sessão.
            return [AllowAny()]
        if self.action == 'site_preview':
            return [RequirePermission('roteiros_view', 'roteiros_open', 'roteiros_edit',
                                      'roteiros_create', 'roteiros_publish')()]
        if self.action == 'destroy':
            # Excluir exige 'roteiros_delete' — MAS o dono pode excluir o próprio
            # rascunho mesmo sem essa permissão (checado no destroy()). Por isso o
            # gate aqui também aceita quem edita/cria (donos de rascunho).
            return [RequirePermission('roteiros_delete', 'roteiros_edit', 'roteiros_create')()]
        if self.action in ('publish', 'unpublish'):
            return [RequirePermission('roteiros_publish')()]
        if self.action == 'adopt_image':
            # Pegar imagem da galeria (banco) pro roteiro exige permissão própria;
            # sem ela, a pessoa só consegue fazer upload das próprias imagens.
            return [RequirePermission('roteiros_images_from_gallery')()]
        if self.action in ('create', 'create_blank', 'duplicate'):
            return [RequirePermission('roteiros_create')()]
        if self.action == 'with_documents':
            # Exige ver roteiros; a permissão de ver DOCUMENTOS é checada na action
            # (sem ela, devolve lista vazia). Assim a aba só tem conteúdo com as duas.
            return [RequirePermission('roteiros_view', 'roteiros_open', 'roteiros_edit',
                                      'roteiros_create', 'roteiros_delete')()]
        # Ações de imagem: quem edita o roteiro OU tem uma permissão restrita (só
        # lâminas / só vídeos). O limite de kind é aplicado dentro de cada ação
        # (`_kinds_restritos`).
        if self.action in ('upload_image', 'delete_image', 'reorder_images',
                           'set_image_kind', 'update_image_meta', 'promotions_agenda'):
            return [RequirePermission('roteiros_edit', 'roteiros_laminas_edit', 'roteiros_videos_edit')()]
        if self.action in ('update', 'partial_update', 'restore', 'purge', 'reorder', 'draft',
                           'pricing_config', 'set_pending',
                           'add_map_point', 'map_point_detail', 'map_point_image', 'reorder_map_points',
                           'map_point_auto_photo'):
            return [RequirePermission('roteiros_edit')()]
        # Custo real / markup: também para quem cuida do Financeiro.
        if self.action == 'markup_summary':
            return [RequirePermission('roteiros_edit', 'financeiro_view', 'financeiro_payables')()]
        if self.action == 'custo_real_context':
            return [RequirePermission('roteiros_view', 'roteiros_edit', 'roteiros_delete',
                                      'financeiro_view', 'financeiro_payables')()]
        if self.action == 'custo_real_done':
            return [RequirePermission('roteiros_edit', 'financeiro_payables')()]
        if self.action == 'list':
            # Também quem faz contratos (seletor de roteiro) e quem cuida do Financeiro
            # (aba Custo real lista os roteiros). O get_queryset limita a agência a
            # público/compartilhado.
            return [RequirePermission('roteiros_view', 'roteiros_laminas_edit', 'roteiros_videos_edit',
                                      'contracts_view', 'contracts_edit',
                                      'financeiro_view', 'financeiro_payables')()]
        # retrieve/config/published/demais leituras de UM roteiro = abrir (só leitura),
        # ou quem faz contratos (precisa ler a foto pública p/ travar os valores).
        return [RequirePermission('roteiros_open', 'roteiros_edit', 'roteiros_create',
                                  'roteiros_delete', 'roteiros_laminas_edit', 'roteiros_videos_edit',
                                  'contracts_view', 'contracts_edit')()]

    def _kinds_restritos(self):
        """Em quais `kind` de imagem o usuário pode mexer — ou None, sem limite.

        Superusuário e quem tem roteiros_edit mexem em tudo (None). Os demais só no
        que as permissões restritas liberam: `roteiros_laminas_edit` → lâminas
        ('blocking'); `roteiros_videos_edit` → vídeos dos anexos ('video'). As duas
        juntas liberam o card Anexos inteiro; nenhuma, nada (conjunto vazio)."""
        u = self.request.user
        if getattr(u, 'is_superuser', False) or has_any_perm(u, 'roteiros_edit'):
            return None
        kinds = set()
        if has_any_perm(u, 'roteiros_laminas_edit'):
            kinds.add('blocking')
        if has_any_perm(u, 'roteiros_videos_edit'):
            kinds.add('video')
        return kinds

    def _fora_do_permitido(self, *kinds):
        """True quando algum dos kinds está fora do que o usuário restrito pode mexer."""
        permitidos = self._kinds_restritos()
        return permitidos is not None and any(k not in permitidos for k in kinds)

    _SEM_PERMISSAO_DE_KIND = 'Sem permissão: você só pode mexer nas lâminas e/ou vídeos liberados para você.'


    @action(detail=False, methods=['post'])
    def reorder(self, request):
        ids = request.data.get('order') or []
        # Ignora ids não-inteiros (payload malformado não deve derrubar em 500 no filter).
        ids = [pk for pk in ids if isinstance(pk, int) or (isinstance(pk, str) and pk.isdigit())]
        # Atômico (como os demais reorders de voo/trecho/imagem): uma falha no meio
        # não pode deixar a lista meio-reordenada (alimenta a ordem do site público).
        with transaction.atomic():
            for i, pk in enumerate(ids):
                Itinerary.objects.filter(pk=pk).update(order=i)
        # Evento único (a ordem da lista alimenta o site) — não é de um roteiro só.
        from audit.models import AuditLog
        from audit.tracking import user_display
        from audit.middleware import get_current_ip
        u = request.user
        AuditLog.objects.create(
            user=u if getattr(u, 'is_authenticated', False) else None,
            user_display=user_display(u) if getattr(u, 'is_authenticated', False) else 'Sistema',
            action='update', model_name='Itinerary', model_label='Roteiro',
            object_id='', object_repr='Ordem da lista de roteiros',
            changes={'Ordem dos roteiros': {'antes': '—', 'depois': f'{len(ids)} roteiro(s) reordenado(s)'}},
            ip_address=get_current_ip(),
        )
        return Response({'ok': True, 'count': len(ids)})

    # ── Ordem do SITE (vitrine): lista computada dos PUBLICADOS + config + pins. ──
    @action(detail=False, methods=['get', 'post'], url_path='site-order')
    def site_order(self, request):
        from config_api.models import SystemSettings
        from django.utils import timezone
        from django.db.models import Q
        ss = SystemSettings.get()
        today = timezone.localdate()
        # Só publicados AINDA POR ACONTECER (em andamento/concluídos não vão pro site).
        base = self.queryset.filter(is_published=True, is_deleted=False).filter(
            Q(start_date__isnull=True) | Q(start_date__gt=today))
        pub_ids = set(base.values_list('id', flat=True))
        if request.method == 'POST':
            cfg = request.data.get('config') or {}
            fields = []
            if 'own_first' in cfg:
                ss.site_order_own_first = bool(cfg['own_first']); fields.append('site_order_own_first')
            if cfg.get('by') in ('start_date', 'name', 'created_at'):
                ss.site_order_by = cfg['by']; fields.append('site_order_by')
            if cfg.get('dir') in ('asc', 'desc'):
                ss.site_order_dir = cfg['dir']; fields.append('site_order_dir')
            if fields:
                ss.save(update_fields=fields)
            # Pins: zera todos os do pool e aplica os enviados ({id, position}).
            Itinerary.objects.filter(id__in=pub_ids).update(pinned_position=None)
            n = len(pub_ids)
            for p in (request.data.get('pins') or []):
                pid, pos = p.get('id'), p.get('position')
                if pid in pub_ids and isinstance(pos, int) and 1 <= pos <= n:
                    Itinerary.objects.filter(id=pid).update(pinned_position=pos)
            from audit.tracking import log_event
            log_event('update', model_name='Itinerary', model_label='Roteiro',
                      object_repr='Ordem do site (vitrine)',
                      changes={'Ordem do site': {'antes': '—', 'depois': 'config/fixados atualizados'}}, user=request.user)
        ordered = compute_site_order(list(base))
        data = ItineraryListSerializer(ordered, many=True, context={'request': request}).data
        return Response({'config': {'own_first': ss.site_order_own_first, 'by': ss.site_order_by, 'dir': ss.site_order_dir}, 'items': data})

    # ── Publicação: tira a FOTO do estado atual (published_data) e liga is_published.
    # É o que o site público mostra; editar depois não muda a foto até republicar. ──
    # ── PRÉVIA NO SITE (29/09): o link que abre o roteiro como ele vai ficar no
    # site, com os dados de agora — ver `itineraries/previa_no_site.py`. ──
    @action(detail=True, methods=['post'], url_path='site-preview')
    def site_preview(self, request, pk=None):
        from .previa_no_site import gerar_link
        obj = self.get_object()   # quem não vê o roteiro não gera prévia dele
        return Response(gerar_link(obj.pk, request.user))

    @action(detail=False, methods=['get'], url_path='site-preview-data',
            permission_classes=[AllowAny], authentication_classes=[])
    def site_preview_data(self, request):
        from .previa_no_site import LinkInvalido, dados_da_previa
        try:
            return Response(dados_da_previa(request.query_params.get('t', ''), request))
        except LinkInvalido as e:
            return Response({'detail': str(e)}, status=status.HTTP_403_FORBIDDEN)

    @action(detail=True, methods=['post'])
    def publish(self, request, pk=None):
        obj = self.get_object()
        snapshot = ItinerarySerializer(obj, context=self.get_serializer_context()).data
        # Foto dos VALORES junto (custos + config + disponibilidade + hotéis) — pra
        # "Alterações pendentes" comparar os valores vivos com o que foi publicado.
        # É OPCIONAL: se falhar (ex.: migration pendente), NUNCA bloqueia a publicação
        # — o diff só cai no modo "sem baseline" até a próxima publicação.
        try:
            snapshot['pricing_snapshot'] = _pricing_snapshot(obj)
        except Exception:
            snapshot.pop('pricing_snapshot', None)
        obj.published_data = json.loads(json.dumps(snapshot, cls=DjangoJSONEncoder))
        obj.is_published = True
        obj.visibility = 'public'   # publicar = tornar público (todas as agências)
        obj.has_unpublished_changes = False
        obj.published_at = timezone.now()
        obj._skip_audit_signal = True   # eu logo 'publish'; evita 'update' duplicado
        obj.save(update_fields=['published_data', 'is_published', 'visibility', 'has_unpublished_changes', 'published_at'])
        # PUBLICAR É O QUE LEVA O ROTEIRO PARA FORA DELE. A lista de passageiros
        # espelha nome, datas, categoria, tipo, aeroportos de embarque e mapa de
        # ônibus — tudo da foto (trips/services.py). Antes ela era sincronizada a
        # cada save do roteiro e a cada saída de voo criada, então uma edição
        # "para ver como fica" aparecia na lista no mesmo segundo; agora a
        # sincronização só tem efeito aqui, que é quando a versão muda.
        from trips.services import sync_passenger_list_for_itinerary
        sync_passenger_list_for_itinerary(obj)
        _audit(request, 'publish', obj)
        # O SITE SE ATUALIZA SOZINHO (24/09): antes a foto nova ficava só no
        # banco até alguém clicar em "Publicar no site". Em segundo plano e
        # depois do commit — ver sitecontent/publicacao.py.
        from sitecontent.publicacao import disparar_em_segundo_plano
        disparar_em_segundo_plano(f'roteiro {obj.pk} publicado')
        return Response(ItinerarySerializer(obj, context=self.get_serializer_context()).data)

    @action(detail=True, methods=['post'])
    def unpublish(self, request, pk=None):
        obj = self.get_object()
        obj.is_published = False
        # Ao despublicar, cai para "exclusivo" se já tinha agências, senão "não listado".
        obj.visibility = 'agencies' if obj.shared_agencies.exists() else 'unlisted'
        obj._skip_audit_signal = True   # eu logo 'unpublish'; evita 'update' duplicado
        obj.save(update_fields=['is_published', 'visibility'])
        # Tirado do ar, não há versão publicada a respeitar: a lista volta a
        # espelhar o roteiro vivo (mesma regra de `itineraries/publicado.py`).
        from trips.services import sync_passenger_list_for_itinerary
        sync_passenger_list_for_itinerary(obj)
        _audit(request, 'unpublish', obj)
        # Sair do site também é publicação: sem o build, o roteiro seguiria no
        # ar até o próximo deploy (ver sitecontent/publicacao.py).
        from sitecontent.publicacao import disparar_em_segundo_plano
        disparar_em_segundo_plano(f'roteiro {obj.pk} despublicado')
        return Response(ItinerarySerializer(obj, context=self.get_serializer_context()).data)

    # ── Foto PUBLICADA (o que o público / contrato deve ver). Se o roteiro está
    # publicado, devolve o snapshot congelado (published_data) — alterações não
    # publicadas ficam invisíveis. Sem foto (nunca publicado), cai no estado vivo. ──
    @action(detail=True, methods=['get'])
    def public(self, request, pk=None):
        obj = self.get_object()
        if obj.is_published and obj.published_data:
            return Response(obj.published_data)
        return Response(ItinerarySerializer(obj, context=self.get_serializer_context()).data)

    # ── Precificação (aba Valores) ──
    @action(detail=True, methods=['get', 'patch'], url_path='pricing-config')
    def pricing_config(self, request, pk=None):
        """Config do cálculo (get-or-create). PATCH atualiza a quantidade-base, margem etc."""
        obj = self.get_object()
        cfg, _ = ItineraryPricingConfig.garantir(obj)
        if request.method == 'PATCH':
            # Snapshot ANTES para diff campo-a-campo (a config de preço não é um
            # model rastreado por signal; sem isto o log virava um marcador
            # genérico "config atualizada", sem dizer o que mudou).
            before = ItineraryPricingConfigSerializer(cfg).data
            ser = ItineraryPricingConfigSerializer(cfg, data=request.data, partial=True)
            ser.is_valid(raise_exception=True)
            ser.save()
            _touch_unpublished(obj)
            after = ItineraryPricingConfigSerializer(cfg).data
            _LBL = {
                'base_pax': 'Quantidade-base', 'min_pax': 'Mínimo de passageiros',
                'max_pax': 'Máximo de passageiros', 'free_pax': 'Gratuidades',
                'free_mode': 'Modo de gratuidade', 'rounding_mode': 'Modo de arredondamento',
                'rounding_value': 'Arredondar para', 'margin_mode': 'Tipo de margem',
                'margin_percent': 'Margem (%)', 'final_fee_percent': 'Taxa final (%)',
                'min_margin_percent': 'Margem mínima (%)', 'notes': 'Observações',
                'price_overrides': 'Preços manuais',
                'contract_accommodations': 'Acomodações do contrato',
            }
            changes = {
                _LBL.get(k, k): {'antes': before.get(k), 'depois': after.get(k)}
                for k in set(request.data) & set(after)
                if before.get(k) != after.get(k)
            }
            if changes:
                _audit(request, 'update', obj, changes=changes)
            return Response(ser.data)
        return Response(ItineraryPricingConfigSerializer(cfg).data)

    @action(detail=True, methods=['post'], url_path='set-pending')
    def set_pending(self, request, pk=None):
        """Liga/desliga o selo "Público · pendente" (has_unpublished_changes).

        Quem decide se HÁ pendência é o FRONT — ele compara, no pop-up "Alterações
        pendentes", a foto publicada com o estado vivo (formulário + valores), com
        toda a normalização (null-vs-'', delete+recreate, tipos efetivos). Quando
        esse diff zera (o usuário reverteu tudo de volta ao publicado), o selo tem
        que voltar sozinho para "publicado" — é isso que esta action grava.
        Só faz sentido em roteiro publicado; nos demais, "pendente" não existe."""
        obj = self.get_object()
        if not obj.is_published:
            return Response({'has_unpublished_changes': obj.has_unpublished_changes})
        pending = bool(request.data.get('pending'))
        if obj.has_unpublished_changes != pending:
            obj.has_unpublished_changes = pending
            obj.save(update_fields=['has_unpublished_changes'])
        return Response({'has_unpublished_changes': obj.has_unpublished_changes})

    @action(detail=True, methods=['get'], url_path='pricing-snapshot')
    def pricing_snapshot(self, request, pk=None):
        """Foto AO VIVO dos valores (config + custos + disponibilidade + hotéis), na
        mesma forma do que foi congelado no published_data. O front compara os dois
        em "Alterações pendentes". Resiliente: nunca 500 (o front cai no modo sem foto)."""
        try:
            return Response(_pricing_snapshot(self.get_object()))
        except Exception:
            return Response({})

    @action(detail=True, methods=['post'], url_path='images-zip')
    def images_zip(self, request, pk=None):
        """ZIP com os ARQUIVOS ORIGINAIS das imagens escolhidas do roteiro.

        Body: {"image_ids": [12, 7, 30]} — a ordem importa: é a mesma em que o
        prompt dos slides cita cada foto, e vira o número no nome do arquivo.

        Existe porque o navegador não deixa entregar várias imagens de outro
        jeito: a área de transferência aceita UMA imagem por vez, e um download
        por foto esbarra no bloqueio de "vários downloads" do Chrome — só o
        primeiro chegava. Um arquivo só resolve os dois.
        """
        import io, re, zipfile
        from urllib.parse import quote
        from django.http import HttpResponse

        obj = self.get_object()
        ids = [int(x) for x in (request.data.get('image_ids') or []) if str(x).isdigit()]
        if not ids:
            return Response({'error': 'Escolha ao menos uma imagem.'}, status=400)

        # Só imagens DESTE roteiro: id de outro roteiro no corpo não pode virar
        # download de material alheio.
        imagens = {im.id: im for im in ItineraryImage.objects
                   .filter(pk__in=ids, itinerary_id=obj.id)
                   .select_related('city', 'country')}
        if not imagens:
            return Response({'error': 'Nenhuma imagem encontrada neste roteiro.'}, status=404)

        def safe(s):
            return (re.sub(r'[\\/:*?"<>|]+', '-', (s or '').strip()).strip('. ')[:60]).strip()

        from .gallery_naming import download_basename

        buf = io.BytesIO()
        usados, incluidas = set(), 0
        with zipfile.ZipFile(buf, 'w', zipfile.ZIP_STORED) as zf:
            # ZIP_STORED (sem compressão): JPEG/PNG já vêm comprimidos — deflate
            # gastaria CPU para não ganhar quase nada.
            for pos, iid in enumerate(ids, start=1):
                im = imagens.get(iid)
                if im is None or not im.image:
                    continue
                # A POSIÇÃO NA FRENTE (o ZIP é lido na ordem do roteiro) e o
                # resto do nome descritivo, igual ao download de uma foto só.
                ext = (im.image.name.rsplit('.', 1)[-1] if '.' in im.image.name else 'jpg').lower()[:5]
                nome = f'{pos:02d} - {download_basename(im)}.{ext}'
                n = 2
                while nome in usados:
                    nome = f'{pos:02d} - {download_basename(im)} ({n}).{ext}'
                    n += 1
                usados.add(nome)
                try:
                    with im.image.open('rb') as fh:
                        zf.writestr(nome, fh.read())
                    incluidas += 1
                except Exception:
                    # Arquivo sumido do storage não pode derrubar o ZIP inteiro:
                    # as outras fotos ainda servem.
                    continue

        if not incluidas:
            return Response({'error': 'Não foi possível ler os arquivos das imagens.'}, status=404)

        nome_zip = (safe(obj.name) or f'roteiro-{obj.id}') + ' - fotos.zip'
        resp = HttpResponse(buf.getvalue(), content_type='application/zip')
        resp['Content-Disposition'] = f"attachment; filename*=UTF-8''{quote(nome_zip)}"
        resp['X-Images-Count'] = str(incluidas)
        return resp

    @action(detail=True, methods=['get'], url_path='pricing')
    def pricing(self, request, pk=None):
        """Cálculo consolidado (fonte da verdade). ?pax= sobrescreve a quantidade-base."""
        from . import pricing as pricing_engine
        obj = self.get_object()
        pax = request.query_params.get('pax')
        return Response(pricing_engine.compute(obj, pax=int(pax) if pax else None))

    @action(detail=True, methods=['get'], url_path='custo-real-context')
    def custo_real_context(self, request, pk=None):
        """Contexto para o painel Custo real (usado no Financeiro): moeda base,
        quantidade-base, custos e bloqueios do roteiro — num só request."""
        obj = self.get_object()
        cfg = getattr(obj, 'pricing', None)
        items = (ItineraryCostItem.objects.filter(itinerary_id=obj.id)
                 .select_related('accommodation_type'))
        blocks = (ItineraryInventoryBlock.objects.filter(itinerary_id=obj.id)
                  .select_related('ship_cabin', 'airline', 'flight_class')
                  .prefetch_related('accommodations'))
        return Response({
            'base_currency': obj.base_currency or 'USD',
            'base_pax': cfg.base_pax if cfg else 15,
            # Gratuidades: o painel precisa saber quem paga e quem viaja para o
            # total cotado de um custo por pessoa cobrir os viajantes.
            'free_pax': cfg.free_pax if cfg else 0,
            'free_mode': cfg.free_mode if cfg else 'absorbed',
            'custo_real_done': bool(cfg.custo_real_done) if cfg else False,
            'items':  ItineraryCostItemSerializer(items, many=True).data,
            'blocks': ItineraryInventoryBlockSerializer(blocks, many=True).data,
        })

    @action(detail=True, methods=['post'], url_path='custo-real-done')
    def custo_real_done(self, request, pk=None):
        """Marca/desmarca o Custo real (financeiro) do roteiro como concluído.
        Body: { done: true|false }. Visão da operadora/Financeiro."""
        from .models import ItineraryPricingConfig
        obj = self.get_object()
        cfg, _ = ItineraryPricingConfig.garantir(obj)
        cfg.custo_real_done = bool(request.data.get('done'))
        cfg.save(update_fields=['custo_real_done', 'updated_at'])
        return Response({'custo_real_done': cfg.custo_real_done})

    @action(detail=True, methods=['get'], url_path='markup-summary')
    def markup_summary(self, request, pk=None):
        """Lucro/perda do MARKUP a partir dos contratos ATIVOS do roteiro: a nossa
        comissão (venda − net) MENOS a comissão da agência. Visão da operadora (sem
        escopo de vendedor). Reusa contracts.commissions (fonte única)."""
        from decimal import Decimal
        from contracts.models import Contract
        from contracts.commissions import summarize
        qs = (Contract.objects.filter(itinerary_id=pk, is_deleted=False, status='ativo')
              .select_related('agency', 'itinerary', 'itinerary__pricing',
                              'seller', 'seller__permissions', 'created_by', 'created_by__permissions')
              .prefetch_related('accommodation_lines', 'guests'))
        s = summarize(qs)
        op_brl, ag_brl = Decimal(s['operator_commission_brl']), Decimal(s['agency_commission_brl'])
        op_usd, ag_usd = Decimal(s['operator_commission_usd']), Decimal(s['agency_commission_usd'])
        return Response({
            'contracts': s['contracts'],
            'operator_commission_brl': s['operator_commission_brl'],
            'agency_commission_brl': s['agency_commission_brl'],
            'operator_commission_usd': s['operator_commission_usd'],
            'agency_commission_usd': s['agency_commission_usd'],
            'markup_profit_brl': str(op_brl - ag_brl),
            'markup_profit_usd': str(op_usd - ag_usd),
        })

    @action(detail=True, methods=['get'], url_path='pricing-simulate')
    def pricing_simulate(self, request, pk=None):
        """Simulador por quantidade (?pax=10,15,20) + ponto de equilíbrio."""
        from . import pricing as pricing_engine
        obj = self.get_object()
        raw = request.query_params.get('pax', '')
        pax_list = [p for p in (raw.split(',') if raw else []) if p.strip()]
        if not pax_list:
            cfg, _ = ItineraryPricingConfig.garantir(obj)
            b = cfg.base_pax or 15
            pax_list = sorted({max(1, b - 5), b, b + 5, b + 10})
        return Response({
            'scenarios': pricing_engine.simulate(obj, pax_list),
            'break_even': pricing_engine.break_even(obj),
        })

    # ── Rascunho de autosave (por usuário): edições ficam aqui até clicar Salvar. ──
    @action(detail=True, methods=['get', 'put', 'delete'])
    def draft(self, request, pk=None):
        from .models import ItineraryDraft
        obj = self.get_object()
        if request.method == 'GET':
            d = ItineraryDraft.objects.filter(itinerary=obj, user=request.user).first()
            return Response({'data': d.data if d else None,
                             'updated_at': d.updated_at if d else None})
        if request.method == 'PUT':
            data = request.data.get('data')
            if not isinstance(data, dict):
                return Response({'detail': 'Campo "data" inválido.'}, status=status.HTTP_400_BAD_REQUEST)
            ItineraryDraft.objects.update_or_create(
                itinerary=obj, user=request.user, defaults={'data': data})
            return Response({'ok': True})
        ItineraryDraft.objects.filter(itinerary=obj, user=request.user).delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

    # ── Galeria de imagens (upload multipart — não cabe no PUT/JSON) ──
    @action(detail=True, methods=['post'], url_path='images')
    def upload_image(self, request, pk=None):
        """POST /api/itineraries/{id}/images/  (multipart: image, caption?, kind?, order?, day?).
        `kind`: gallery (padrão), cover, blocking. Se `day` (id de um ItineraryDay
        deste roteiro) vier, a imagem é do DIA (kind = gallery)."""
        itinerary = self.get_object()
        day = None
        day_id = request.data.get('day')
        if day_id:
            day = itinerary.days.filter(pk=day_id).first()
            if day is None:
                return Response({'detail': 'Dia inválido para este roteiro.'}, status=status.HTTP_400_BAD_REQUEST)
        # Foto de um PONTO DO MAPA: mesma rota de upload das demais imagens (o que
        # dá ao ponto o fluxo padrão — catalogar, lightbox, exclusão).
        map_point = None
        mp_id = request.data.get('map_point')
        if mp_id:
            map_point = itinerary.map_points.filter(pk=mp_id).first()
            if map_point is None:
                return Response({'detail': 'Ponto do mapa inválido para este roteiro.'}, status=status.HTTP_400_BAD_REQUEST)
        ser = ItineraryImageSerializer(data=request.data, context=self.get_serializer_context())
        ser.is_valid(raise_exception=True)
        upload = ser.validated_data['image']
        kind = ser.validated_data.get('kind') or 'gallery'
        if day is not None or map_point is not None:
            kind = 'gallery'
        # Permissão restrita (só lâminas / só vídeos): só envia para o kind liberado.
        if self._fora_do_permitido(kind):
            return Response({'detail': self._SEM_PERMISSAO_DE_KIND}, status=status.HTTP_403_FORBIDDEN)
        # Vídeo só é aceito na GALERIA (não em capa/lâminas). Imagem: jpg/png com
        # re-processamento; vídeo: validação de contêiner (mesma base dos passageiros).
        import os as _os
        from passengers.validators import validate_document_file, validate_video_file, GALLERY_VIDEO_EXTENSIONS
        from django.core.exceptions import ValidationError as DjangoValidationError
        is_video = _os.path.splitext(upload.name or '')[1].lower() in GALLERY_VIDEO_EXTENSIONS
        try:
            if is_video:
                # Vídeo vai para a GALERIA comum ou para os ANEXOS (kind='video').
                if kind not in ('gallery', 'video'):
                    return Response({'image': ['Vídeos só podem ir para a galeria ou para os anexos.']},
                                    status=status.HTTP_400_BAD_REQUEST)
                validate_video_file(upload, allowed_exts=GALLERY_VIDEO_EXTENSIONS)
            else:
                # A seção dedicada de vídeos não aceita imagem.
                if kind == 'video':
                    return Response({'image': ['A seção de vídeos aceita apenas vídeos.']},
                                    status=status.HTTP_400_BAD_REQUEST)
                # Pipeline central: devolve a imagem já convertida em WebP.
                upload = validate_document_file(upload, allow_images=True)
                ser.validated_data['image'] = upload
        except DjangoValidationError as e:
            return Response({'image': e.messages}, status=status.HTTP_400_BAD_REQUEST)
        # Foto de ponto do mapa é sempre imagem (nunca vídeo) — o pino mostra foto.
        if map_point is not None and is_video:
            return Response({'image': ['A foto do ponto do mapa precisa ser uma imagem.']},
                            status=status.HTTP_400_BAD_REQUEST)
        save_kwargs = {'itinerary': itinerary, 'day': day, 'map_point': map_point, 'kind': kind}
        # Sem posição explícita, a imagem entra NO FIM da seção (ver _next_image_order).
        if 'order' not in ser.validated_data:
            save_kwargs['order'] = _next_image_order(itinerary, kind, day, map_point)
        # Uma foto por ponto: a nova substitui a anterior (não acumula lixo).
        if map_point is not None:
            for old in list(map_point.photos.all()):
                old.delete()
        # Imagem de lâmina (bloqueio) já é classificada como "lâmina" — não precisa
        # do pop-up de classificação.
        if kind == 'blocking':
            save_kwargs['subject_type'] = 'lamina'
        img = ser.save(**save_kwargs)
        if is_video:
            _start_video_processing(img, upload, request)
        else:
            _apply_dominant_color(img, source=upload)
        if map_point is not None:
            _touch_unpublished(itinerary)   # a foto do ponto entra no mapa publicado
        out = ItineraryImageSerializer(img, context=self.get_serializer_context())
        return Response(out.data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['delete'], url_path=r'images/(?P<image_id>[0-9]+)')
    def delete_image(self, request, pk=None, image_id=None):
        """DELETE /api/itineraries/{id}/images/{image_id}/?scope=roteiro|system
        scope=roteiro → só desanexa do roteiro (a imagem fica no banco da galeria).
        scope=system (padrão) → exclui do sistema (registro + arquivo)."""
        itinerary = self.get_object()
        img = itinerary.images.filter(pk=image_id).first()
        if img is None:
            return Response({'detail': 'Imagem não encontrada.'}, status=status.HTTP_404_NOT_FOUND)
        if self._fora_do_permitido(img.kind):
            return Response({'detail': self._SEM_PERMISSAO_DE_KIND}, status=status.HTTP_403_FORBIDDEN)
        if (request.query_params.get('scope') or 'system') == 'roteiro':
            img.itinerary = None
            img.save(update_fields=['itinerary'])
        else:
            img.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=True, methods=['post'], url_path='images/adopt')
    def adopt_image(self, request, pk=None):
        """POST /api/itineraries/{id}/images/adopt/  body: {source_id, kind, map_point?}.
        Copia uma imagem/vídeo da galeria (banco ou outro roteiro) para ESTE roteiro
        — novo arquivo + novo registro, preservando descrição/tipo/cidade/país/cor.
        Com `map_point`, a cópia vira a FOTO daquele ponto do mapa (e substitui a
        anterior), em vez de entrar nas seções de imagem do roteiro."""
        import os as _os
        from django.core.files.base import ContentFile
        itinerary = self.get_object()
        src = ItineraryImage.objects.filter(pk=request.data.get('source_id')).first()
        if src is None:
            return Response({'detail': 'Imagem de origem não encontrada.'}, status=status.HTTP_404_NOT_FOUND)
        map_point = None
        mp_id = request.data.get('map_point')
        if mp_id:
            map_point = itinerary.map_points.filter(pk=mp_id).first()
            if map_point is None:
                return Response({'detail': 'Ponto do mapa inválido para este roteiro.'},
                                status=status.HTTP_400_BAD_REQUEST)
            if src.is_video:
                return Response({'detail': 'A foto do ponto do mapa precisa ser uma imagem.'},
                                status=status.HTTP_400_BAD_REQUEST)
        kind = request.data.get('kind') or 'gallery'
        if kind not in {c[0] for c in ItineraryImage.KIND_CHOICES}:
            kind = 'gallery'
        # A seção de vídeos só recebe vídeo; imagem escolhida cai na galeria comum.
        if kind == 'video' and not src.is_video:
            kind = 'gallery'
        elif src.is_video and kind not in ('gallery', 'video'):
            kind = 'gallery'
        # Quem só mexe em lâminas/vídeos só traz da galeria para o kind liberado
        # (foto de ponto do mapa entra como 'gallery'). Checado antes de ler o arquivo.
        if self._fora_do_permitido('gallery' if map_point is not None else kind):
            return Response({'detail': self._SEM_PERMISSAO_DE_KIND}, status=status.HTTP_403_FORBIDDEN)
        try:
            src.image.open('rb')
            data = src.image.read()
        except Exception:
            return Response({'detail': 'Não foi possível ler o arquivo de origem.'}, status=status.HTTP_400_BAD_REQUEST)
        finally:
            try:
                src.image.close()
            except Exception:
                pass
        ext = _os.path.splitext(src.image.name or '')[1] or '.jpg'
        if map_point is not None:
            kind = 'gallery'   # foto de ponto não entra em capa/galeria/lâmina (é filtrada)
            for old in list(map_point.photos.all()):
                old.delete()   # uma foto por ponto
        new = ItineraryImage(itinerary=itinerary, kind=kind, map_point=map_point, caption=src.caption,
                             source=src.source or src,
                             order=_next_image_order(itinerary, kind, None, map_point),
                             subject_type=src.subject_type, city_id=src.city_id, country_id=src.country_id,
                             dominant_color=src.dominant_color, color_bucket=src.color_bucket)
        new.image.save(f'copy{ext}', ContentFile(data), save=False)
        new.save()
        if map_point is not None:
            _touch_unpublished(itinerary)
        # Vídeo: a cópia precisa da própria versão normalizada + thumbnail — reprocessa
        # (idempotente). Herda os metadados do original enquanto processa.
        if new.is_video:
            new.orig_size = src.orig_size
            new.save(update_fields=['orig_size'])
            from .video_processing import schedule_processing
            new.status = 'pending'
            new.save(update_fields=['status'])
            schedule_processing(new)
        out = ItineraryImageSerializer(new, context=self.get_serializer_context())
        return Response(out.data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['post'], url_path=r'images/(?P<image_id>[0-9]+)/kind')
    def set_image_kind(self, request, pk=None, image_id=None):
        """POST /api/itineraries/{id}/images/{image_id}/kind/  body: {"kind": "..."}.
        Move a imagem entre capa/galeria/lâminas (arrastar de um campo para outro).
        Capa, galeria e lâminas aceitam várias imagens."""
        itinerary = self.get_object()
        img = itinerary.images.filter(pk=image_id, day__isnull=True).first()
        if img is None:
            return Response({'detail': 'Imagem não encontrada.'}, status=status.HTTP_404_NOT_FOUND)
        kind = request.data.get('kind')
        valid = {c[0] for c in ItineraryImage.KIND_CHOICES}
        if kind not in valid:
            return Response({'detail': 'Tipo inválido.'}, status=status.HTTP_400_BAD_REQUEST)
        # Regras de vídeo: um vídeo só pode ficar na galeria ou nos anexos (kind='video');
        # kind='video' não aceita imagem (imagem nos anexos é lâmina, kind='blocking').
        if img.is_video and kind not in ('gallery', 'video'):
            return Response({'detail': 'Vídeos só podem ficar na galeria ou nos anexos.'},
                            status=status.HTTP_400_BAD_REQUEST)
        if kind == 'video' and not img.is_video:
            return Response({'detail': 'A seção de vídeos aceita apenas vídeos.'},
                            status=status.HTTP_400_BAD_REQUEST)
        # Restrito: só mexe num kind liberado e ela continua num kind liberado.
        if self._fora_do_permitido(kind, img.kind):
            return Response({'detail': self._SEM_PERMISSAO_DE_KIND}, status=status.HTTP_403_FORBIDDEN)
        if kind != img.kind:
            # A posição que ela tinha na seção antiga não quer dizer nada na nova
            # (as duas contam do zero). Entra no fim; quem arrastou para um lugar
            # específico manda o reorder logo em seguida.
            img.order = _next_image_order(itinerary, kind, img.day, img.map_point)
        img.kind = kind
        img.save(update_fields=['kind', 'order'])
        out = ItineraryImageSerializer(img, context=self.get_serializer_context())
        return Response(out.data, status=status.HTTP_200_OK)

    @action(detail=True, methods=['patch'], url_path=r'images/(?P<image_id>[0-9]+)/meta')
    def update_image_meta(self, request, pk=None, image_id=None):
        """PATCH /api/itineraries/{id}/images/{image_id}/meta/  body: {subject_type?,
        caption?, city?, country?}. `subject_type`: landscape|object|lamina. Se
        `city` vier, o país é DERIVADO dela (cidade→estado→país); se vier só
        `country`, a cidade é desvinculada. Fora de 'landscape' a geo é limpa.
        Continente é sempre derivado."""
        itinerary = self.get_object()
        img = itinerary.images.filter(pk=image_id).first()
        if img is None:
            return Response({'detail': 'Imagem não encontrada.'}, status=status.HTTP_404_NOT_FOUND)
        if self._fora_do_permitido(img.kind):
            return Response({'detail': self._SEM_PERMISSAO_DE_KIND}, status=status.HTTP_403_FORBIDDEN)
        try:
            fields = _apply_image_meta(img, request.data)
        except ValueError as e:
            key = str(e)
            msg = {'city': 'Cidade inválida.', 'country': 'País inválido.',
                   'continent': 'Continente inválido.'}.get(key, 'Valor inválido.')
            return Response({key: [msg]}, status=status.HTTP_400_BAD_REQUEST)
        if fields:
            img.save(update_fields=list(fields))
        out = ItineraryImageSerializer(img, context=self.get_serializer_context())
        return Response(out.data, status=status.HTTP_200_OK)

    @action(detail=True, methods=['put'], url_path='promotions/agenda')
    def promotions_agenda(self, request, pk=None):
        """PUT /api/itineraries/{id}/promotions/agenda/
        body: {"promotions": [{id?, name, starts_on, ends_on, hides_laminas, hides_videos,
                               image_ids, hides_image_ids}],
               "anexos": {"<image_id>": {is_fixed, live_from, live_until}}}

        Grava a AGENDA do card Anexos inteira, de uma vez e tudo ou nada: a lista
        de promoções substitui a atual (sem `id` = nova; ausente = apagada) e
        `anexos` grava fixa + vigência dos anexos citados. Quem tem permissão
        restrita (só lâminas / só vídeos) só pode tocar no que é do seu tipo —
        inclusive promoção que esconde o outro tipo."""
        from datetime import date
        from .models import ItineraryPromotion
        itinerary = self.get_object()
        dados_promos = request.data.get('promotions')
        dados_anexos = request.data.get('anexos') or {}
        if not isinstance(dados_promos, list) or not isinstance(dados_anexos, dict):
            return Response({'detail': 'Formato inválido.'}, status=status.HTTP_400_BAD_REQUEST)
        anexos = {im.id: im for im in itinerary.images.filter(day__isnull=True, map_point__isnull=True,
                                                               kind__in=('blocking', 'video'))}
        atuais = {p.id: p for p in itinerary.promotions.prefetch_related('images', 'hides_images')}

        def erro(msg, **extra):
            return Response({'detail': msg, **extra}, status=status.HTTP_400_BAD_REQUEST)

        def data(v):
            if v in (None, '', 'null'):
                return None
            return date.fromisoformat(str(v)[:10])

        def lista_de_anexos(valores):
            ids = []
            for x in (valores or []):
                if x not in anexos:
                    raise KeyError(x)
                if x not in ids:
                    ids.append(x)
            return ids

        novas = []
        for i, d in enumerate(dados_promos):
            if not isinstance(d, dict):
                return erro('Promoção inválida.', index=i)
            pid = d.get('id')
            if pid is not None and pid not in atuais:
                return erro('Promoção não encontrada neste roteiro.', index=i)
            try:
                de, ate = data(d.get('starts_on')), data(d.get('ends_on'))
            except ValueError:
                return erro('Data inválida.', index=i)
            if de and ate and ate < de:
                return erro('O fim da promoção não pode ser antes do início.', index=i)
            try:
                ids, esconde_ids = lista_de_anexos(d.get('image_ids')), lista_de_anexos(d.get('hides_image_ids'))
            except KeyError:
                return erro('Anexo não encontrado neste roteiro.', index=i)
            novas.append({'id': pid, 'name': str(d.get('name') or '').strip()[:60], 'starts_on': de, 'ends_on': ate,
                          'hides_laminas': bool(d.get('hides_laminas', False)), 'hides_videos': bool(d.get('hides_videos', False)),
                          'image_ids': ids, 'hides_image_ids': esconde_ids, 'order': i})
        mudancas_anexos = {}
        for chave, valor in dados_anexos.items():
            try:
                iid = int(chave)
            except (TypeError, ValueError):
                return erro('Anexo inválido.')
            if iid not in anexos or not isinstance(valor, dict):
                return erro('Anexo não encontrado neste roteiro.')
            try:
                de, ate = data(valor.get('live_from')), data(valor.get('live_until'))
            except ValueError:
                return erro('Data inválida.', anexo=iid)
            if de and ate and ate < de:
                return erro('O fim da vigência não pode ser antes do início.', anexo=iid)
            mudancas_anexos[iid] = {'is_fixed': bool(valor.get('is_fixed', True)), 'live_from': de, 'live_until': ate}

        # Permissão restrita: o que cada mudança TOCA, em tipos de anexo.
        permitidos = self._kinds_restritos()
        if permitidos is not None:
            kinds = lambda ids: {anexos[x].kind for x in ids if x in anexos}   # noqa: E731
            def alcance(p):
                "Tipos que a promoção afeta: os anexos que mostra, os que esconde e os tipos inteiros que esconde."
                return (kinds(p['image_ids']) | kinds(p['hides_image_ids'])
                        | ({'blocking'} if p['hides_laminas'] else set()) | ({'video'} if p['hides_videos'] else set()))
            def como_dict(velha):
                return {'name': velha.name, 'starts_on': velha.starts_on, 'ends_on': velha.ends_on,
                        'hides_laminas': velha.hides_laminas, 'hides_videos': velha.hides_videos,
                        'image_ids': [im.pk for im in velha.images.all()], 'hides_image_ids': [im.pk for im in velha.hides_images.all()]}
            tocados, vistas = set(), set()
            for n in novas:
                if n['id'] is None:
                    tocados |= alcance(n)
                    continue
                vistas.add(n['id'])
                v = como_dict(atuais[n['id']])
                tocados |= kinds(set(v['image_ids']) ^ set(n['image_ids'])) | kinds(set(v['hides_image_ids']) ^ set(n['hides_image_ids']))
                if (v['name'], v['starts_on'], v['ends_on']) != (n['name'], n['starts_on'], n['ends_on']):
                    tocados |= alcance(v) | alcance(n)
                if v['hides_laminas'] != n['hides_laminas']:
                    tocados.add('blocking')
                if v['hides_videos'] != n['hides_videos']:
                    tocados.add('video')
            for pid, velha in atuais.items():
                if pid not in vistas:
                    tocados |= alcance(como_dict(velha))
            for iid, m in mudancas_anexos.items():
                a = anexos[iid]
                if (a.is_fixed, a.live_from, a.live_until) != (m['is_fixed'], m['live_from'], m['live_until']):
                    tocados.add(a.kind)
            if tocados - permitidos:
                return Response({'detail': self._SEM_PERMISSAO_DE_KIND}, status=status.HTTP_403_FORBIDDEN)

        with transaction.atomic():
            mantidas = {n['id'] for n in novas if n['id'] is not None}
            itinerary.promotions.exclude(id__in=mantidas).delete()
            for n in novas:
                promo = atuais[n['id']] if n['id'] is not None else ItineraryPromotion(itinerary=itinerary)
                for campo in ('name', 'starts_on', 'ends_on', 'hides_laminas', 'hides_videos', 'order'):
                    setattr(promo, campo, n[campo])
                promo.save()
                promo.images.set(n['image_ids'])
                promo.hides_images.set(n['hides_image_ids'])
            for iid, m in mudancas_anexos.items():
                a = anexos[iid]
                if (a.is_fixed, a.live_from, a.live_until) != (m['is_fixed'], m['live_from'], m['live_until']):
                    a.is_fixed, a.live_from, a.live_until = m['is_fixed'], m['live_from'], m['live_until']
                    a.save(update_fields=['is_fixed', 'live_from', 'live_until'])
        _audit(request, 'update', itinerary, changes={'Agenda dos anexos': {
            'antes': f'{len(atuais)} promoção(ões)', 'depois': f'{len(novas)} promoção(ões); {len(mudancas_anexos)} anexo(s) conferidos'}})
        # A AGENDA VAI PARA O SITE (24/09): o site aplica esta mesma regra
        # (`uneworld-lp/lib/anexos-no-ar.ts`) lendo a agenda do roteiro vivo —
        # sem republicar. Salvar aqui atualiza o site na hora; a virada das
        # datas depois fica com o build diário de madrugada. Roteiro fora do
        # site não tem o que atualizar.
        if itinerary.is_published:
            from sitecontent.publicacao import disparar_em_segundo_plano
            disparar_em_segundo_plano(f'agenda do roteiro {itinerary.pk}')
        promos = itinerary.promotions.prefetch_related('images', 'hides_images')
        return Response({
            'promotions': ItineraryPromotionSerializer(promos, many=True).data,
            'images': [{'id': im.id, 'is_fixed': im.is_fixed, 'live_from': im.live_from, 'live_until': im.live_until}
                       for im in itinerary.images.filter(id__in=list(anexos))],
        }, status=status.HTTP_200_OK)

    @action(detail=True, methods=['post'], url_path='images/reorder')
    def reorder_images(self, request, pk=None):
        """POST /api/itineraries/{id}/images/reorder/  body: {"order": [id1, id2, ...]}.
        Reordena as imagens da GALERIA (day nulo) na sequência informada."""
        itinerary = self.get_object()
        order = request.data.get('order') or []
        imgs = itinerary.images.filter(day__isnull=True)
        # Restrito: só reordena o que é dele (ignora os outros kinds). As posições
        # vêm da lista inteira, então a ordem relativa do card continua valendo.
        permitidos = self._kinds_restritos()
        if permitidos is not None:
            imgs = imgs.filter(kind__in=permitidos)
        valid = set(imgs.values_list('id', flat=True))
        with transaction.atomic():
            for pos, img_id in enumerate(order):
                if img_id in valid:
                    itinerary.images.filter(pk=img_id).update(order=pos)
        _audit(request, 'update', itinerary, changes={'Imagens': {'antes': '—', 'depois': 'reordenadas'}})
        return Response(status=status.HTTP_204_NO_CONTENT)

    # ── Mapa nativo do roteiro (pontos com foto/descrição) ────────────────────
    # Substitui o embed do Google My Maps. Gerenciado por ações imediatas (como as
    # imagens): o ponto já nasce com id e a foto sobe na hora, sem depender do PUT.
    # A leitura aninhada (map_points) e o published_data vêm do serializer.
    @staticmethod
    def _parse_latlng(data):
        """Valida latitude/longitude do corpo → (lat, lng) ou levanta ValueError.

        (0, 0) é a "Null Island", no golfo da Guiné: nenhum roteiro põe ponto
        ali, e é justamente o que chega quando o campo veio vazio e alguém o
        converteu para número pelo caminho (`Number(null)` é 0). Quando o corpo
        traz uma CIDADE junto, o zero é recusado aqui para o servidor descobrir
        onde a cidade fica — foi o que fez cidades sem coordenada no catálogo
        (Toronto, Ontário) nascerem no meio do Atlântico. Sem cidade no corpo, o
        zero passa: quem marcou o ponto à mão no mapa mandou o que quis.
        """
        lat = float(data.get('latitude'))
        lng = float(data.get('longitude'))
        if not (-90 <= lat <= 90 and -180 <= lng <= 180):
            raise ValueError('range')
        if lat == 0 and lng == 0 and data.get('city'):
            raise ValueError('null island')
        return lat, lng

    @action(detail=True, methods=['post'], url_path='map-points')
    def add_map_point(self, request, pk=None):
        """POST /api/itineraries/{id}/map-points/ body: {latitude, longitude, title?, description?, color?}.

        Aceita também `city` (id do catálogo) NO LUGAR das coordenadas: é o
        caminho de quem escolheu uma cidade nos destinos. Quem resolve onde a
        cidade fica é o servidor — ele guarda a resposta no catálogo e não está
        sujeito ao limite por navegador nem à CSP da máquina de quem clicou.
        """
        from django.db.models import Max
        itinerary = self.get_object()
        try:
            lat, lng = self._parse_latlng(request.data)
        except (TypeError, ValueError):
            cidade_id = request.data.get('city')
            if not cidade_id:
                return Response({'detail': 'Coordenadas inválidas.'}, status=status.HTTP_400_BAD_REQUEST)
            from config_api.models import ConfigCity
            from core.geocodificacao import coordenada_da_cidade
            cidade = (ConfigCity.objects.select_related('state__country')
                      .filter(pk=cidade_id).first())
            lat, lng = coordenada_da_cidade(cidade)
            if lat is None:
                return Response({'detail': 'Não foi possível localizar esta cidade no mapa.'},
                                status=status.HTTP_400_BAD_REQUEST)
        from core.sanitize import sanitize_html   # descrição é texto rico → anti-XSS
        nxt = (itinerary.map_points.aggregate(m=Max('order'))['m'] or 0) + 1
        pt = ItineraryMapPoint.objects.create(
            itinerary=itinerary,
            title=(request.data.get('title') or '').strip()[:200],
            description=sanitize_html(request.data.get('description') or ''),
            latitude=lat, longitude=lng,
            color=(request.data.get('color') or '').strip()[:20],
            icon=(request.data.get('icon') or '').strip()[:64],
            order=nxt,
        )
        _touch_unpublished(itinerary)
        _audit(request, 'create', itinerary,
               changes={'Ponto do mapa': {'antes': '—', 'depois': pt.title or f'{lat:.4f}, {lng:.4f}'}})
        return Response(ItineraryMapPointSerializer(pt, context=self.get_serializer_context()).data,
                        status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['patch', 'delete'], url_path=r'map-points/(?P<pt_id>[0-9]+)')
    def map_point_detail(self, request, pk=None, pt_id=None):
        """PATCH (título/descrição/cor/coords) ou DELETE de um ponto do mapa."""
        itinerary = self.get_object()
        pt = itinerary.map_points.filter(pk=pt_id).first()
        if pt is None:
            return Response({'detail': 'Ponto não encontrado.'}, status=status.HTTP_404_NOT_FOUND)
        if request.method == 'DELETE':
            title = pt.title
            if pt.image:
                pt.image.delete(save=False)
            pt.delete()
            _touch_unpublished(itinerary)
            _audit(request, 'delete', itinerary,
                   changes={'Ponto do mapa': {'antes': title or '—', 'depois': '—'}})
            return Response(status=status.HTTP_204_NO_CONTENT)
        data = request.data
        if 'title' in data:
            pt.title = (data.get('title') or '').strip()[:200]
        if 'description' in data:
            # A descrição do ponto é texto RICO (editor grande do sistema) e vai
            # parar no card do mapa — sanitiza como os demais campos ricos (A-12).
            from core.sanitize import sanitize_html
            pt.description = sanitize_html(data.get('description') or '')
        if 'color' in data:
            pt.color = (data.get('color') or '').strip()[:20]
        if 'icon' in data:
            pt.icon = (data.get('icon') or '').strip()[:64]
        # Trecho até o próximo ponto (linha do percurso).
        if 'leg_style' in data:
            style = (data.get('leg_style') or '').strip()
            valid = {c[0] for c in ItineraryMapPoint.LEG_STYLE_CHOICES}
            pt.leg_style = style if style in valid else ''
        if 'leg_color' in data:
            pt.leg_color = (data.get('leg_color') or '').strip()[:20]
        if 'leg_icon' in data:
            pt.leg_icon = (data.get('leg_icon') or '').strip()[:64]
        if 'leg_label' in data:
            pt.leg_label = (data.get('leg_label') or '').strip()[:120]
        # A volta tem aparência PRÓPRIA (ela e a saída de lá são duas viagens).
        if 'return_leg_style' in data:
            style = (data.get('return_leg_style') or '').strip()
            valid = {c[0] for c in ItineraryMapPoint.LEG_STYLE_CHOICES}
            pt.return_leg_style = style if style in valid else ''
        if 'return_leg_color' in data:
            pt.return_leg_color = (data.get('return_leg_color') or '').strip()[:20]
        if 'return_leg_icon' in data:
            pt.return_leg_icon = (data.get('return_leg_icon') or '').strip()[:64]
        if 'return_leg_label' in data:
            pt.return_leg_label = (data.get('return_leg_label') or '').strip()[:120]
        if 'leg_return_to' in data:
            # A VOLTA a um ponto que já está no mapa (sai de POA, dorme em SC,
            # volta a POA e segue). Vazio desfaz a volta.
            alvo_id = data.get('leg_return_to')
            if alvo_id in (None, '', 'null'):
                pt.leg_return_to = None
            else:
                alvo = itinerary.map_points.filter(pk=alvo_id).first()
                if alvo is None:
                    return Response({'leg_return_to': ['Ponto não encontrado neste roteiro.']},
                                    status=status.HTTP_400_BAD_REQUEST)
                if alvo.pk == pt.pk:
                    return Response({'leg_return_to': ['Um ponto não volta para ele mesmo.']},
                                    status=status.HTTP_400_BAD_REQUEST)
                # Só volta para trás: apontar adiante desenharia o percurso fora
                # de ordem, e o trecho seguinte partiria de um lugar onde a
                # viagem ainda não esteve.
                if (alvo.order, alvo.pk) >= (pt.order, pt.pk):
                    return Response({'leg_return_to': ['A volta é para um ponto ANTERIOR do roteiro.']},
                                    status=status.HTTP_400_BAD_REQUEST)
                pt.leg_return_to = alvo
        if 'latitude' in data or 'longitude' in data:
            try:
                pt.latitude, pt.longitude = self._parse_latlng(data)
            except (TypeError, ValueError):
                return Response({'detail': 'Coordenadas inválidas.'}, status=status.HTTP_400_BAD_REQUEST)
        pt.save()
        _touch_unpublished(itinerary)
        return Response(ItineraryMapPointSerializer(pt, context=self.get_serializer_context()).data)

    @action(detail=True, methods=['post', 'delete'], url_path=r'map-points/(?P<pt_id>[0-9]+)/image')
    def map_point_image(self, request, pk=None, pt_id=None):
        """POST (multipart: image) define a foto do ponto; DELETE remove a foto."""
        itinerary = self.get_object()
        pt = itinerary.map_points.filter(pk=pt_id).first()
        if pt is None:
            return Response({'detail': 'Ponto não encontrado.'}, status=status.HTTP_404_NOT_FOUND)
        if request.method == 'DELETE':
            if pt.image:
                pt.image.delete(save=False)
            pt.image = None
            pt.save(update_fields=['image'])
            _touch_unpublished(itinerary)
            return Response(ItineraryMapPointSerializer(pt, context=self.get_serializer_context()).data)
        upload = request.FILES.get('image')
        if not upload:
            return Response({'image': ['Arquivo obrigatório.']}, status=status.HTTP_400_BAD_REQUEST)
        from passengers.validators import validate_document_file
        from django.core.exceptions import ValidationError as DjangoValidationError
        try:
            # Pipeline central: devolve a imagem já convertida em WebP.
            upload = validate_document_file(upload, allow_images=True)
        except DjangoValidationError as e:
            return Response({'image': e.messages}, status=status.HTTP_400_BAD_REQUEST)
        # SUBSTITUIÇÃO SEGURA: grava a nova primeiro; só depois de a referência
        # nova estar no banco é que a antiga é apagada do storage (se a exclusão
        # viesse antes, uma falha no meio deixaria o ponto sem foto nenhuma).
        anterior = pt.image if pt.image else None
        pt.image = upload
        pt.save(update_fields=['image'])
        if anterior and anterior.name != pt.image.name:
            anterior.delete(save=False)
        _touch_unpublished(itinerary)
        return Response(ItineraryMapPointSerializer(pt, context=self.get_serializer_context()).data,
                        status=status.HTTP_201_CREATED)


    @action(detail=True, methods=['post'], url_path=r'map-points/(?P<pt_id>[0-9]+)/auto-photo')
    def map_point_auto_photo(self, request, pk=None, pt_id=None):
        """POST /api/itineraries/{id}/map-points/{pt_id}/auto-photo/
        body: {city?: id, country?: id, name?: 'Beijing'}

        Escolhe sozinha a melhor foto da galeria para o ponto e anexa (uma CÓPIA,
        como no seletor manual). A regra é a do negócio:
          1) fotos DA CIDADE do ponto;
          2) entre elas, a MAIS USADA (quantos roteiros já usaram aquela foto);
          3) empate, a usada mais RECENTEMENTE;
          4) sem foto da cidade, cai para uma foto DO PAÍS, na mesma ordem;
          5) e o país pode vir do ROTEIRO. Ponto marcado clicando no mapa não tem
             cidade nem título que case com o catálogo — a maioria dos pontos é
             assim —, e sem este passo a busca não tinha por onde começar: a
             resposta era sempre "a galeria não tem foto para este lugar", mesmo
             com o destino inteiro fotografado.
        Não mexe se o ponto já tiver foto — a não ser com `substituir: true`, que
        é o "recarregar fotos": depois de subir fotos novas na galeria, o ponto
        troca a que tem pela melhor de agora. Mesmo assim, SÓ troca quando existe
        candidata: um recarregar não pode deixar o ponto sem foto nenhuma. Se a
        melhor de agora já é a que está lá, nada muda (responde 200).

        Respostas: 201 = foto nova (ou trocada); 200 = ficou como estava;
        204 = a galeria não tem candidata para este lugar."""
        import os as _os
        from django.core.files.base import ContentFile
        from config_api.models import ConfigCity, ConfigCountry
        from config_api.textsearch import normalize_text

        itinerary = self.get_object()
        pt = itinerary.map_points.filter(pk=pt_id).first()
        if pt is None:
            return Response({'detail': 'Ponto não encontrado.'}, status=status.HTTP_404_NOT_FOUND)
        substituir = str(request.data.get('substituir') or '').lower() in ('1', 'true', 'sim', 'on')
        atuais = list(pt.photos.all())
        if atuais and not substituir:
            return Response(ItineraryMapPointSerializer(pt, context=self.get_serializer_context()).data)

        # ── Cidade e país do ponto ──
        # `city`/`country` chegam como ID (ponto criado a partir do catálogo) ou
        # como NOME (a importação com IA manda "Roma", "Itália" — ela lê texto,
        # não conhece id nenhum). Filtrar por `pk='Roma'` estourava ValueError e
        # a resposta era 500: o ponto ficava sem a foto automática, calado,
        # porque quem chama engole o erro para não travar a importação.
        def _cidade_ou_pais(modelo, valor, **extra):
            texto = str(valor or '').strip()
            if not texto:
                return None
            qs = modelo.objects.filter(**extra) if extra else modelo.objects.all()
            if texto.isdigit():
                return qs.filter(pk=int(texto)).first()
            return qs.filter(name_ascii=normalize_text(texto)).first()

        city = _cidade_ou_pais(ConfigCity, request.data.get('city'))
        nome = (request.data.get('name') or pt.title or '').strip()
        if city is None and nome:
            # Sem cidade, tenta pelo nome do ponto — é o caso do ponto criado à mão.
            city = ConfigCity.objects.filter(name_ascii=normalize_text(nome)).first()
        if city is not None:
            city = ConfigCity.objects.select_related('state__country').filter(pk=city.pk).first()
        country = _cidade_ou_pais(ConfigCountry, request.data.get('country'))
        if country is None and city is not None:
            country = getattr(getattr(city, 'state', None), 'country', None)
        # Sem cidade e sem país, os PAÍSES DO ROTEIRO (aba Destinos). É a última
        # âncora, e a única que existe para o ponto marcado no clique.
        paises_do_roteiro = [] if country is not None else list(itinerary.countries.all())

        def melhor(qs):
            """A mais usada; empate, a mais recente. `usos` = cópias + o próprio
            uso quando a imagem já pertence a um roteiro."""
            candidatas = [im for im in qs if im.image and not im.is_video]
            if not candidatas:
                return None
            def chave(im):
                usos = im.copies.filter(itinerary__isnull=False).count() + (1 if im.itinerary_id else 0)
                return (usos, im.created_at or im.id)
            return max(candidatas, key=chave)

        # Foto de PONTO ou de DIA é de outro lugar da tela, não da galeria — essas
        # ficam de fora. As deste MESMO roteiro entram: subir a foto do destino no
        # roteiro e mandar recarregar é justamente o que se faz depois de tirar a
        # foto boa, e excluí-las respondia "não tenho foto" com a foto ali do lado.
        base = (ItineraryImage.objects
                .filter(map_point__isnull=True, day__isnull=True)
                .select_related('city', 'country'))
        escolhida = melhor(base.filter(city=city)) if city else None
        if escolhida is None and country is not None:
            escolhida = melhor(base.filter(country=country))
        if escolhida is None and paises_do_roteiro:
            escolhida = melhor(base.filter(country__in=paises_do_roteiro))
        if escolhida is None:
            return Response(status=status.HTTP_204_NO_CONTENT)

        # A melhor de agora já é a que está no ponto? Então não há o que trocar —
        # copiar de novo só criaria um arquivo igual ocupando espaço.
        fonte_escolhida = escolhida.source_id or escolhida.id
        if atuais and any((im.source_id or im.id) == fonte_escolhida for im in atuais):
            return Response(ItineraryMapPointSerializer(pt, context=self.get_serializer_context()).data)

        try:
            escolhida.image.open('rb')
            data = escolhida.image.read()
        except Exception:
            return Response(status=status.HTTP_204_NO_CONTENT)
        finally:
            try:
                escolhida.image.close()
            except Exception:
                pass

        ext = _os.path.splitext(escolhida.image.name or '')[1] or '.jpg'
        nova = ItineraryImage(itinerary=itinerary, map_point=pt, kind='gallery',
                              source=escolhida.source or escolhida,
                              caption=escolhida.caption, subject_type=escolhida.subject_type,
                              city_id=escolhida.city_id, country_id=escolhida.country_id,
                              dominant_color=escolhida.dominant_color, color_bucket=escolhida.color_bucket)
        nova.image.save(f'auto{ext}', ContentFile(data), save=False)
        nova.save()
        # A troca acontece DEPOIS de a nova existir: se algo falhasse no meio, o
        # ponto ficaria sem foto por causa de um recarregar.
        for im in atuais:
            im.delete()
        _touch_unpublished(itinerary)
        return Response(ItineraryMapPointSerializer(pt, context=self.get_serializer_context()).data,
                        status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['post'], url_path='map-points/reorder')
    def reorder_map_points(self, request, pk=None):
        """POST /api/itineraries/{id}/map-points/reorder/ body: {"order": [id1, id2, ...]}."""
        itinerary = self.get_object()
        order = request.data.get('order') or []
        valid = set(itinerary.map_points.values_list('id', flat=True))
        with transaction.atomic():
            for pos, pid in enumerate(order):
                if pid in valid:
                    itinerary.map_points.filter(pk=pid).update(order=pos)
        _touch_unpublished(itinerary)
        return Response(status=status.HTTP_204_NO_CONTENT)


# Kinds que a tela mostra num campo SÓ. Lâminas e vídeos são o card "Anexos"
# (aba Imagens e vídeos): continuam dois `kind` no banco — é por eles que o site
# separa a galeria dos vídeos —, mas dividem a mesma fila de posições.
SECAO_DO_KIND = {'blocking': ('blocking', 'video'), 'video': ('blocking', 'video')}


def _next_image_order(itinerary, kind, day=None, map_point=None):
    """Próxima posição LIVRE no fim da seção (capa, galeria, anexos).

    `order` tem default 0. Enquanto ninguém reordena isso não incomoda — tudo é
    zero e vale a ordem de criação. Mas depois da primeira reordenação as
    posições viram 0,1,2… e a imagem nova, com order=0, empata com a PRIMEIRA e
    aparece lá no começo em vez de no fim, onde acabou de ser colocada.

    Lâmina e vídeo contam juntos (`SECAO_DO_KIND`): contados separados, o vídeo
    novo ganhava a posição 1 e caía no meio das lâminas, no card de Anexos.
    """
    from django.db.models import Max
    ultimo = (ItineraryImage.objects
              .filter(itinerary=itinerary, kind__in=SECAO_DO_KIND.get(kind, (kind,)), day=day, map_point=map_point)
              .aggregate(m=Max('order'))['m'])
    return 0 if ultimo is None else ultimo + 1


def _apply_dominant_color(img, source=None):
    """Calcula e grava a cor dominante da imagem (best-effort; ignora falhas).

    `source`: file-like dos bytes que acabaram de ser processados no upload —
    evita re-baixar do storage (era um GET no S3 do arquivo inteiro logo após
    o PUT) só para reduzir a imagem a 90px."""
    from .imagecolor import dominant_color
    hexc, bucket = '', ''
    try:
        if source is not None:
            try:
                source.seek(0)
            except Exception:
                source = None
        if source is not None:
            hexc, bucket = dominant_color(source)
        else:
            img.image.open('rb')
            hexc, bucket = dominant_color(img.image)
    except Exception:
        pass
    finally:
        try:
            img.image.close()
        except Exception:
            pass
    if hexc:
        img.dominant_color = hexc
        img.color_bucket = bucket
        img.save(update_fields=['dominant_color', 'color_bucket'])


def _start_video_processing(img, upload, request=None):
    """Registra os metadados do arquivo original e coloca o vídeo para NORMALIZAR
    (thread/worker). O card aparece como 'processando' até virar pronto/erro."""
    img.orig_size = getattr(upload, 'size', None)
    img.detected_mime = (getattr(upload, 'content_type', '') or '')[:100]
    img.status = 'pending'
    img.save(update_fields=['orig_size', 'detected_mime', 'status'])
    try:
        from audit.tracking import log_event
        from .gallery_naming import download_basename
        # O log diz o nome DESCRITIVO (o mesmo que o download vai dar), não o
        # nome que veio do celular de quem enviou.
        nome = download_basename(img)
        log_event('upload', model_name='ItineraryImage', model_label='Galeria de mídia',
                  object_id=str(img.pk), object_repr=nome,
                  changes={'Upload de vídeo': f'{nome} ({img.orig_size or "?"} bytes) — na fila'},
                  user=getattr(request, 'user', None))
    except Exception:
        pass
    from .video_processing import schedule_processing
    schedule_processing(img)


def _apply_image_meta(img, data):
    """Aplica subject_type/caption e a geo FLEXÍVEL (cidade OU país OU continente) a
    uma imagem (mutando-a) e devolve o conjunto de campos alterados. Precedência:
    cidade > país > continente — a mais específica preenchida deriva as demais.
    Fora de 'landscape' a geo é limpa. Levanta ValueError('city'|'country'|'continent')
    se um id for inválido."""
    from config_api.models import ConfigCity, ConfigCountry, ConfigContinent
    fields = set()
    if 'subject_type' in data:
        st = data.get('subject_type') or ''
        valid = {c[0] for c in ItineraryImage.SUBJECT_CHOICES}
        img.subject_type = st if st in valid else ''
        fields.add('subject_type')
    if 'caption' in data:
        img.caption = (data.get('caption') or '')[:300]
        fields.add('caption')
    if 'logo_slot' in data:
        # O retângulo onde a logo da agência entra, em frações da arte. Quem
        # limpa o que chega é o serializer (`validate_logo_slot`), que é onde
        # essa regra já estava escrita — aqui só se aplica.
        img.logo_slot = ItineraryImageSerializer().validate_logo_slot(data.get('logo_slot'))
        fields.add('logo_slot')
    # Geo: resolve na ordem cidade → país → continente. A primeira preenchida vence
    # e deriva as demais; as seguintes só se aplicam quando a mais específica está
    # ausente (por isso o país manual funciona mesmo com `city: null` no payload).
    city_set = country_set = False
    if 'city' in data:
        cid = data.get('city')
        if cid:
            city = ConfigCity.objects.select_related('state__country__continent').filter(pk=cid).first()
            if city is None:
                raise ValueError('city')
            img.city = city
            img.country_id = city.state.country_id
            img.continent_id = getattr(getattr(city.state, 'country', None), 'continent_id', None)
            fields.update({'city', 'country', 'continent'})
            city_set = True
        else:
            img.city = None
            fields.add('city')
    if not city_set and 'country' in data:
        cid = data.get('country')
        if cid:
            country = ConfigCountry.objects.select_related('continent').filter(pk=cid).first()
            if country is None:
                raise ValueError('country')
            img.country = country
            img.city = None
            img.continent_id = country.continent_id
            fields.update({'country', 'city', 'continent'})
            country_set = True
        else:
            img.country = None
            fields.update({'country'})
    if not city_set and not country_set and 'continent' in data:
        cid = data.get('continent')
        if cid:
            continent = ConfigContinent.objects.filter(pk=cid).first()
            if continent is None:
                raise ValueError('continent')
            img.continent = continent
            fields.add('continent')
        else:
            img.continent = None
            fields.add('continent')

    if img.subject_type in ('object', 'lamina'):
        img.city = None
        img.country = None
        img.continent = None
        fields.update({'city', 'country', 'continent'})
    return fields


# Permissões amplas (vêem/gerenciam TODOS os tipos) — atalho de compatibilidade.
# A galeria é controlada por permissões PRÓPRIAS: permissão de roteiro NÃO dá
# acesso à galeria (só 'roteiros_images_from_gallery', p/ escolher no picker).
GALLERY_BROAD = ('gallery_edit', 'gallery_delete')
# Qualquer uma destas dá ACESSO de leitura à galeria.
GALLERY_VIEW_PERMS = ('gallery_view', 'gallery_view_images', 'gallery_view_videos',
                      'gallery_view_laminas', 'roteiros_images_from_gallery') + GALLERY_BROAD

# Extensões de vídeo — fonte única no modelo (mantém front/serializer/validator alinhados).
VIDEO_EXTS_TUP = ItineraryImage.VIDEO_EXTS


def _gallery_laminas_only(user):
    """Visão restrita "só as lâminas padrão dos roteiros públicos e abertos" — é
    exclusiva das contas de OPERADORA (a restrição fina de conteúdo)."""
    return is_operadora_user(user)


def _gallery_allowed_types(user):
    """Quais tipos de mídia o usuário pode VER: {'image','video','lamina'}.
    Sem nenhum tipo específico marcado (só 'ver a galeria'/roteiros) → vê todos."""
    if getattr(user, 'is_superuser', False) or has_any_perm(user, *GALLERY_BROAD):
        return {'image', 'video', 'lamina'}
    types = set()
    if has_any_perm(user, 'gallery_view_images'):  types.add('image')
    if has_any_perm(user, 'gallery_view_videos'):  types.add('video')
    if has_any_perm(user, 'gallery_view_laminas'): types.add('lamina')
    if types:
        return types
    # 'ver a galeria' (base) ou o acesso do picker do roteiro → vê todos os tipos.
    if has_any_perm(user, 'gallery_view', 'roteiros_images_from_gallery'):
        return {'image', 'video', 'lamina'}
    return set()


def _gallery_can_upload(user, media):   # media: 'image' | 'video' | 'lamina'
    perm = {'image': 'gallery_upload_images', 'video': 'gallery_upload_videos',
            'lamina': 'gallery_upload_laminas'}[media]
    return getattr(user, 'is_superuser', False) or has_any_perm(user, perm, 'gallery_edit')


def _gallery_can_delete(user, media):
    perm = {'image': 'gallery_delete_images', 'video': 'gallery_delete_videos',
            'lamina': 'gallery_delete_laminas'}[media]
    return getattr(user, 'is_superuser', False) or has_any_perm(user, perm, 'gallery_delete')


def _gallery_media_of(img):
    if img.kind == 'blocking':
        return 'lamina'
    import os as _os
    return 'video' if _os.path.splitext(img.image.name or '')[1].lower() in VIDEO_EXTS_TUP else 'image'


class _GalleryReadPermission(RequirePermission(*GALLERY_VIEW_PERMS)):
    """Leitura da galeria: qualquer permissão de visão (geral ou por tipo), de
    roteiros, OU conta de operadora. O filtro por tipo é feito no queryset."""
    def has_permission(self, request, view):
        return super().has_permission(request, view) or is_operadora_user(request.user)


class GalleryImageViewSet(viewsets.ModelViewSet):
    """Galeria GLOBAL: todas as imagens dos roteiros + as do banco geral (itinerary
    nulo). GET lista com filtros (busca por descrição/cidade/país/roteiro, tipo,
    cor, cidade/país/continente, roteiro; lâminas ocultas por padrão); POST envia
    ao banco (sem roteiro); PATCH edita metadados; DELETE exclui.
    Ordem padrão: mais recentes primeiro."""
    serializer_class = ItineraryImageSerializer
    pagination_class = StandardResultsPagination
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    def get_permissions(self):
        if self.action in ('list', 'retrieve', 'download', 'download_item', 'video_status',
                           'export_options', 'exports', 'export_status', 'export_download'):
            return [_GalleryReadPermission()]
        if self.action == 'reprocess':
            return [RequirePermission('gallery_upload_videos', 'gallery_edit')()]
        if self.action == 'create':
            # Gate amplo aqui; o tipo específico (imagem/vídeo) é checado no create().
            return [RequirePermission('gallery_upload_images', 'gallery_upload_videos', 'gallery_edit')()]
        if self.action == 'destroy':
            return [RequirePermission('gallery_delete_images', 'gallery_delete_videos',
                                      'gallery_delete_laminas', 'gallery_delete')()]
        # Editar metadados (legenda/cidade) de um item — quem gerencia a galeria.
        return [RequirePermission('gallery_edit', 'gallery_upload_images',
                                  'gallery_upload_videos', 'gallery_upload_laminas')()]

    def _type_filter(self, qs):
        """Restringe a galeria aos tipos de mídia que o usuário pode ver."""
        from django.db.models import Q
        allowed = _gallery_allowed_types(self.request.user)
        vq = self._video_q()
        if 'lamina' not in allowed:
            qs = qs.exclude(kind='blocking')
        if 'video' not in allowed:
            qs = qs.exclude(vq & ~Q(kind='blocking'))
        if 'image' not in allowed:
            qs = qs.exclude(~vq & ~Q(kind='blocking'))
        return qs

    @staticmethod
    def _operadora_restrict(qs):
        """Galeria da OPERADORA: as lâminas NO AR HOJE de cada roteiro, e só de
        roteiros públicos (como no site) e ainda ABERTOS (que não terminaram).
        Roteiros que já passaram não mostram mais lâminas.

        No ar é a regra de `laminaDoRoteiro.no_ar` (a agenda do card Anexos): a
        lâmina está numa promoção no ar, OU é fixa dentro da vigência e nenhuma
        promoção no ar a esconde (todas as lâminas fixas, ou ela escolhida). Em
        SQL são EXISTS — promoção fora do prazo não entra nem por engano."""
        from django.db.models import Exists, Q, OuterRef
        from .models import ItineraryPromotion
        today = timezone.localdate()
        qs = qs.filter(
            kind='blocking',
            itinerary__isnull=False,
            itinerary__is_published=True,
            itinerary__status='ativo',
            itinerary__is_deleted=False,
        ).filter(Q(itinerary__end_date__isnull=True) | Q(itinerary__end_date__gte=today))
        no_ar = (ItineraryPromotion.objects
                 .filter(Q(starts_on__isnull=True) | Q(starts_on__lte=today))
                 .filter(Q(ends_on__isnull=True) | Q(ends_on__gte=today)))
        na_vigencia = (Q(is_fixed=True)
                       & (Q(live_from__isnull=True) | Q(live_from__lte=today))
                       & (Q(live_until__isnull=True) | Q(live_until__gte=today)))
        return qs.annotate(
            _em_promocao=Exists(no_ar.filter(images=OuterRef('pk'))),
            _todas_escondidas=Exists(no_ar.filter(itinerary=OuterRef('itinerary'), hides_laminas=True)),
            _escolhida_escondida=Exists(no_ar.filter(hides_images=OuterRef('pk'))),
        ).filter(Q(_em_promocao=True) | (na_vigencia & Q(_todas_escondidas=False) & Q(_escolhida_escondida=False)))

    VIDEO_EXTS = ItineraryImage.VIDEO_EXTS

    @classmethod
    def _video_q(cls):
        from django.db.models import Q
        vq = Q()
        for ext in cls.VIDEO_EXTS:
            vq |= Q(image__iendswith=ext)
        return vq

    @staticmethod
    def _apply_common_filters(qs, p):
        """Busca (descrição/cidade/país/roteiro) + filtros por tipo/cor/cidade/país/
        continente/roteiro. Compartilhado pela listagem e pelo download."""
        from django.db.models import Q
        search = (p.get('search') or '').strip()
        if search:
            qs = qs.filter(Q(caption__icontains=search)
                           | Q(city__name__icontains=search)
                           | Q(country__name__icontains=search)
                           | Q(itinerary__name__icontains=search))
        for field, param in [('subject_type', 'subject_type'), ('color_bucket', 'color'),
                             ('itinerary_id', 'itinerary')]:
            if p.get(param):
                qs = qs.filter(**{field: p[param]})
        # Geo: casa por campo explícito OU derivado da cidade (país/continente).
        if p.get('city'):
            qs = qs.filter(city_id=p['city'])
        if p.get('country'):
            qs = qs.filter(Q(country_id=p['country']) | Q(city__state__country_id=p['country']))
        if p.get('continent'):
            qs = qs.filter(Q(continent_id=p['continent'])
                           | Q(country__continent_id=p['continent'])
                           | Q(city__state__country__continent_id=p['continent']))
        return qs

    def get_queryset(self):
        p = self.request.query_params
        qs = (ItineraryImage.objects
              .select_related('city__state__country__continent', 'country__continent', 'itinerary'))
        # Visão "só lâminas" (operadora ou perfil com essa permissão): vê SÓ as
        # lâminas padrão dos roteiros públicos e abertos — ignora as abas/mídia;
        # ainda respeita a busca e os filtros comuns.
        if _gallery_laminas_only(self.request.user):
            qs = self._operadora_restrict(qs.filter(day__isnull=True))
            if self.action != 'list':
                return qs
            return self._apply_common_filters(qs, p).order_by('-created_at', '-id')
        # ── PEGAR UM ITEM PELO ID NÃO HERDA OS FILTROS DAS ABAS ───────────────
        # Os filtros daqui para baixo desenham a LISTAGEM (a aba aberta, a busca,
        # a cor, a cidade). Aplicá-los a quem pede UM item pelo id transforma
        # "não aparece nesta aba" em "não existe": era o que acontecia ao baixar
        # uma LÂMINA pelo visualizador — a listagem esconde lâminas por padrão,
        # então `get_object()` devolvia 404 e a tela dizia "não foi possível
        # baixar" (Fred, 02/10/2026: *"tentando baixar a imagem e não deixa"*).
        # É a mesma armadilha já documentada do `get_queryset` fatiado.
        #
        # O que NÃO cai aqui é a regra de PERMISSÃO (`_type_filter`): quem não
        # pode ver vídeos, lâminas ou imagens continua sem alcançá-los por id.
        if self.action != 'list':
            return self._type_filter(qs)
        qs = qs.filter(day__isnull=True)               # a listagem é só do "topo", não dos DIAS
        # Abas: kind explícito (ex.: 'blocking' = lâminas) tem prioridade; senão as
        # lâminas ficam ocultas, a não ser que include_laminas peça o contrário.
        if p.get('kind'):
            qs = qs.filter(kind=p['kind'])
        elif p.get('include_laminas') not in ('1', 'true', 'True'):
            qs = qs.exclude(kind='blocking')
        # Filtro por mídia (aba Imagens/Vídeos), pela extensão do arquivo.
        media = p.get('media')
        if media in ('image', 'video'):
            vq = self._video_q()
            qs = qs.filter(vq) if media == 'video' else qs.exclude(vq)
        qs = self._apply_common_filters(qs, p)
        qs = self._type_filter(qs)   # respeita as permissões de tipo (imagens/vídeos/lâminas)
        return qs.order_by('-created_at', '-id')

    def create(self, request, *args, **kwargs):
        """Upload de imagem/vídeo para o BANCO (sem roteiro)."""
        import os as _os
        from passengers.validators import validate_document_file, validate_video_file, GALLERY_VIDEO_EXTENSIONS
        from django.core.exceptions import ValidationError as DjangoValidationError
        ser = ItineraryImageSerializer(data=request.data, context=self.get_serializer_context())
        ser.is_valid(raise_exception=True)
        upload = ser.validated_data['image']
        is_video = _os.path.splitext(upload.name or '')[1].lower() in GALLERY_VIDEO_EXTENSIONS
        media = 'video' if is_video else 'image'
        if not _gallery_can_upload(request.user, media):
            return Response({'detail': f'Você não tem permissão para enviar {"vídeos" if is_video else "imagens"}.'},
                            status=status.HTTP_403_FORBIDDEN)
        try:
            if is_video:
                validate_video_file(upload, allowed_exts=GALLERY_VIDEO_EXTENSIONS)
            else:
                # Pipeline central: devolve a imagem já convertida em WebP.
                upload = validate_document_file(upload, allow_images=True)
                ser.validated_data['image'] = upload
        except DjangoValidationError as e:
            return Response({'image': e.messages}, status=status.HTTP_400_BAD_REQUEST)
        img = ser.save(itinerary=None, day=None, kind='gallery')
        if is_video:
            _start_video_processing(img, upload, request)
        else:
            _apply_dominant_color(img, source=upload)
        out = ItineraryImageSerializer(img, context=self.get_serializer_context())
        return Response(out.data, status=status.HTTP_201_CREATED)

    def partial_update(self, request, *args, **kwargs):
        img = self.get_object()
        try:
            fields = _apply_image_meta(img, request.data)
        except ValueError as e:
            key = str(e)
            msg = {'city': 'Cidade inválida.', 'country': 'País inválido.',
                   'continent': 'Continente inválido.'}.get(key, 'Valor inválido.')
            return Response({key: [msg]}, status=status.HTTP_400_BAD_REQUEST)
        if fields:
            img.save(update_fields=list(fields))
        return Response(ItineraryImageSerializer(img, context=self.get_serializer_context()).data)

    def destroy(self, request, *args, **kwargs):
        """Só imagens do BANCO (sem roteiro) podem ser excluídas pela galeria. Se
        estiver anexada a um roteiro, bloqueia e explica onde ela está sendo usada."""
        img = self.get_object()
        media = _gallery_media_of(img)
        if not _gallery_can_delete(request.user, media):
            label = {'image': 'imagens', 'video': 'vídeos', 'lamina': 'lâminas'}[media]
            return Response({'detail': f'Você não tem permissão para excluir {label}.'},
                            status=status.HTTP_403_FORBIDDEN)
        reasons = []
        if img.itinerary_id:
            kind_label = dict(ItineraryImage.KIND_CHOICES).get(img.kind, 'imagem')
            reasons.append(f'{kind_label} do roteiro "{img.itinerary.name}"')
        if reasons:
            return Response(
                {'detail': 'Não pode ser excluída porque está anexada a: ' + '; '.join(reasons)
                           + '. Remova-a de dentro do roteiro primeiro.',
                 'reasons': reasons},
                status=status.HTTP_409_CONFLICT)
        img.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=False, methods=['get'], url_path='facets')
    def facets(self, request):
        """GET /api/itineraries/gallery/facets/ — continentes, países e cidades que
        REALMENTE aparecem na galeria (por campo explícito OU derivado da cidade),
        para os filtros só listarem o que retorna resultado. Cada país traz seu
        continente e cada cidade traz país+continente (para os filtros se ligarem)."""
        base = ItineraryImage.objects.filter(day__isnull=True)
        if _gallery_laminas_only(request.user):
            base = self._operadora_restrict(base)

        continents = {}
        for src in (
            base.filter(continent__isnull=False).values_list('continent_id', 'continent__name'),
            base.filter(country__continent__isnull=False).values_list('country__continent_id', 'country__continent__name'),
            base.filter(city__state__country__continent__isnull=False).values_list('city__state__country__continent_id', 'city__state__country__continent__name'),
        ):
            for cid, name in src.distinct():
                if cid and cid not in continents:
                    continents[cid] = {'id': cid, 'name': name}

        countries = {}
        for src in (
            base.filter(country__isnull=False).values_list('country_id', 'country__name', 'country__continent_id'),
            base.filter(city__isnull=False).values_list('city__state__country_id', 'city__state__country__name', 'city__state__country__continent_id'),
        ):
            for cid, name, contid in src.distinct():
                if cid and cid not in countries:
                    countries[cid] = {'id': cid, 'name': name, 'continent': contid}

        cities = {}
        for cid, name, coid, contid, coname in base.filter(city__isnull=False).values_list(
                'city_id', 'city__name', 'city__state__country_id',
                'city__state__country__continent_id', 'city__state__country__name').distinct():
            if cid and cid not in cities:
                cities[cid] = {'id': cid, 'name': name, 'country': coid, 'continent': contid,
                               'label': f'{name}, {coname}' if coname else name}

        low = lambda k: (k or '').lower()
        return Response({
            'continents': sorted(continents.values(), key=lambda c: low(c['name'])),
            'countries':  sorted(countries.values(),  key=lambda c: low(c['name'])),
            'cities':     sorted(cities.values(),     key=lambda c: low(c['label'])),
        })

    @action(detail=False, methods=['get'], url_path='download')
    def download(self, request):
        """GET /api/itineraries/gallery/download/  — baixa um ZIP com os arquivos
        filtrados, organizados em pastas (imagens/, videos/, laminas/).
        `types`: quais incluir (image,video,lamina — padrão: todos). Os demais
        params são os mesmos filtros da listagem (search/color/subject_type/…)."""
        import io
        import os as _os
        import zipfile
        from django.db.models import Q
        from django.http import HttpResponse

        from .gallery_naming import download_basename, content_disposition

        p = request.query_params
        qs = (ItineraryImage.objects
              .select_related('city', 'country', 'itinerary')
              .filter(day__isnull=True))
        laminas_only = _gallery_laminas_only(request.user)
        if laminas_only:
            # Só baixa as lâminas que a pessoa pode ver (padrão / público / aberto).
            qs = self._apply_common_filters(self._operadora_restrict(qs), p)
        ids = [] if laminas_only else [int(x) for x in (p.get('ids') or '').split(',') if x.strip().isdigit()]
        if ids:
            # Seleção manual: baixa exatamente esses itens (ignora tipos/filtros).
            qs = qs.filter(pk__in=ids)
        elif not laminas_only:
            types = {t for t in (p.get('types') or 'image,video,lamina').split(',') if t}
            qs = self._apply_common_filters(qs, p)
            vq = self._video_q()
            typeq = Q(pk__in=[])
            if 'lamina' in types:
                typeq |= Q(kind='blocking')
            if 'image' in types:
                typeq |= (~vq & ~Q(kind='blocking'))
            if 'video' in types:
                typeq |= (vq & ~Q(kind='blocking'))
            qs = qs.filter(typeq)
        if not laminas_only:
            qs = self._type_filter(qs)   # respeita as permissões de tipo do usuário
        qs = qs.order_by('-created_at', '-id')

        buf = io.BytesIO()
        used = set()
        n_files = 0
        with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as zf:
            for img in qs.iterator():
                name = img.image.name or ''
                is_vid = _os.path.splitext(name)[1].lower() in self.VIDEO_EXTS
                # Vídeo: baixa a versão NORMALIZADA (MP4 válido/tocável) quando pronta;
                # senão o original. Imagens: o próprio arquivo.
                src = img.playable_file()
                ext = _os.path.splitext(src.name or name)[1].lower() or ('.mp4' if is_vid else '')
                folder = 'laminas' if img.kind == 'blocking' else ('videos' if is_vid else 'imagens')
                # O ARQUIVO DENTRO DO ZIP TEM O MESMO NOME QUE TERIA SOZINHO
                # (`gallery_naming`): era `461-torre-eiffel.jpg` — id na frente,
                # tudo minúsculo, sem dizer de que roteiro é.
                base = download_basename(img)
                fname = f'{folder}/{base}{ext}'
                i = 2
                while fname in used:
                    fname = f'{folder}/{base} ({i}){ext}'
                    i += 1
                used.add(fname)
                try:
                    src.open('rb')
                    zf.writestr(fname, src.read())
                    n_files += 1
                except Exception:
                    continue
                finally:
                    try:
                        src.close()
                    except Exception:
                        pass

        # Download em lote de mídia do roteiro precisa ficar rastreável (quem
        # baixou, quantos arquivos) — antes esse ZIP não deixava rastro nenhum.
        try:
            from audit.tracking import log_event
            log_event('download', model_name='ItineraryImage', model_label='Galeria de mídia',
                      object_repr='Galeria (ZIP)',
                      changes={'Galeria (ZIP)': f'{n_files} arquivo(s) baixado(s)'},
                      user=getattr(request, 'user', None))
        except Exception:
            pass

        resp = HttpResponse(buf.getvalue(), content_type='application/zip')
        # Até 05/10/2026 todo ZIP da galeria descia como "galeria.zip": baixar
        # três seleções deixava galeria.zip, galeria(1).zip e galeria(2).zip na
        # pasta de Downloads, sem dizer qual era qual.
        resp['Content-Disposition'] = content_disposition(
            f'Galeria - {n_files} arquivo' + ('s' if n_files != 1 else '') + '.zip')
        return resp

    @action(detail=True, methods=['get'], url_path='status')
    def video_status(self, request, pk=None):
        """GET /api/itineraries/gallery/{id}/status/ — status LEVE do processamento
        (sem binário), para o polling do modal. Se o item estiver ABANDONADO (preso
        em processing sem heartbeat), recupera na hora (self-heal ao ser consultado)."""
        img = self.get_object()
        from .video_processing import is_stuck, recover_stuck
        if img.is_video and is_stuck(img):
            recover_stuck()
            img.refresh_from_db()
        ser = ItineraryImageSerializer(img, context=self.get_serializer_context())
        d = ser.data
        return Response({
            'id': d['id'], 'status': d['status'], 'is_video': d['is_video'],
            'processing_stage': d.get('processing_stage'),
            'processing_progress': d.get('processing_progress'),
            'estimated_remaining_seconds': d.get('estimated_remaining_seconds'),
            'processing_elapsed_seconds': d.get('processing_elapsed_seconds'),
            'processing_heartbeat_at': d.get('processing_heartbeat_at'),
            'error': d.get('error'), 'video_url': d.get('video_url'),
            'webm_url': d.get('webm_url'), 'playback_sources': d.get('playback_sources'),
            'download_urls': d.get('download_urls'), 'downloads': d.get('downloads'),
            'thumb_url': d.get('thumb_url'), 'duration': d.get('duration'),
        })

    @action(detail=True, methods=['post'], url_path='reprocess')
    def reprocess(self, request, pk=None):
        """POST /api/itineraries/gallery/{id}/reprocess/ — reprocessa um vídeo
        (tenta de novo os que falharam ou força a renormalização). Idempotente:
        se já estiver processando, não duplica."""
        img = self.get_object()
        if not img.is_video:
            return Response({'detail': 'Só vídeos podem ser reprocessados.'},
                            status=status.HTTP_400_BAD_REQUEST)
        from .video_processing import schedule_processing
        schedule_processing(img, force=True)
        img.refresh_from_db()
        return Response(ItineraryImageSerializer(img, context=self.get_serializer_context()).data)

    @action(detail=True, methods=['get'], url_path='download')
    def download_item(self, request, pk=None):
        """GET /api/itineraries/gallery/{id}/download/?fmt=mp4|webm — baixa UM item
        como anexo. Vídeo: MP4 normalizado (padrão) ou WebM (?fmt=webm) quando pronto.
        (Usa `fmt`, não `format`: `format` é reservado pela negociação de conteúdo do DRF.)"""
        import os as _os
        img = self.get_object()
        fmt = (request.query_params.get('fmt') or '').lower()
        if img.is_video and fmt == 'webm' and img.video_normalized_webm and img.video_normalized_webm.name:
            src = img.video_normalized_webm
            ctype = 'video/webm'
        else:
            src = img.playable_file()                    # MP4 normalizado (ou original de imagem)
            ctype = 'video/mp4' if img.is_video else None
        if not src or not src.name:
            return Response({'detail': 'Arquivo indisponível.'}, status=status.HTTP_404_NOT_FOUND)
        ext = _os.path.splitext(src.name)[1].lower() or ('.mp4' if img.is_video else '')
        # Nome BONITO a partir dos metadados (fonte única no backend); NUNCA expõe o
        # nome físico (uuid) do storage. Content-Disposition com fallback ASCII + UTF-8.
        from .gallery_naming import download_filename, content_disposition
        fname = download_filename(img, ext)
        try:
            src.open('rb')
            resp = FileResponse(src, content_type=ctype)
            resp['Content-Disposition'] = content_disposition(fname)
        except Exception:
            return Response({'detail': 'Não foi possível ler o arquivo.'}, status=status.HTTP_404_NOT_FOUND)
        try:
            from audit.tracking import log_event
            from audit.files import meta_from_fieldfile
            _ch = {'Download': fname}
            _m = meta_from_fieldfile(img.image, original_name=fname)
            if _m:
                _ch['_file'] = _m
            log_event('download', model_name='ItineraryImage', model_label='Galeria de mídia',
                      object_id=str(img.pk), object_repr=fname,
                      changes=_ch, user=getattr(request, 'user', None))
        except Exception:
            pass
        return resp

    # ── Exportação avançada (sob demanda + cache) ─────────────────────────────
    @action(detail=True, methods=['get'], url_path='export-options')
    def export_options(self, request, pk=None):
        """GET /gallery/{id}/export-options/ — matriz de formatos/codecs/resoluções
        (fonte da verdade no backend), filtrando resoluções pela origem do vídeo."""
        img = self.get_object()
        from . import gallery_export_presets as P
        source_h = None
        source_fps = None
        try:
            src = img.image
            if getattr(src, 'path', None):
                source_h = vsvc_probe_height(src.path)
                source_fps = vsvc_probe_fps(src.path)
        except Exception:
            source_h = img.height
        return Response(P.options_payload(source_height=source_h, source_fps=source_fps))

    @action(detail=True, methods=['post'], url_path='exports')
    def exports(self, request, pk=None):
        """POST /gallery/{id}/exports/ — cria (ou reusa) uma exportação. 202 Accepted
        com o estado. Só ENUMS validados na allowlist; nunca args de FFmpeg do cliente."""
        img = self.get_object()
        if not img.is_video:
            return Response({'detail': 'Só vídeos podem ser exportados.'}, status=status.HTTP_400_BAD_REQUEST)
        from . import gallery_export_presets as P
        from .video_export import create_or_reuse, ExportBusy
        source_h = None
        try:
            if getattr(img.image, 'path', None):
                source_h = vsvc_probe_height(img.image.path)
        except Exception:
            source_h = img.height
        try:
            config = P.normalize_config(request.data, source_height=source_h)
        except P.ExportOptionError as e:
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)
        try:
            export, created = create_or_reuse(img, config, getattr(request, 'user', None))
        except ExportBusy as e:
            return Response({'detail': str(e)}, status=status.HTTP_429_TOO_MANY_REQUESTS)
        from .serializers import VideoExportSerializer
        data = VideoExportSerializer(export, context=self.get_serializer_context()).data
        return Response(data, status=(status.HTTP_202_ACCEPTED if export.status != 'ready' else status.HTTP_200_OK))

    @action(detail=True, methods=['get'], url_path=r'exports/(?P<export_id>[0-9]+)/status')
    def export_status(self, request, pk=None, export_id=None):
        """GET status/progresso de UMA exportação (self-heal de presos)."""
        img = self.get_object()
        from .models import VideoExport
        from .video_export import recover_stuck
        exp = VideoExport.objects.filter(pk=export_id, video=img).first()
        if exp is None:
            return Response({'detail': 'Exportação não encontrada.'}, status=status.HTTP_404_NOT_FOUND)
        if exp.status == 'processing':
            from django.utils import timezone as _tz
            hb = exp.heartbeat_at or exp.started_at
            if hb and (_tz.now() - hb).total_seconds() > getattr(settings, 'VIDEO_STUCK_HEARTBEAT_SECONDS', 120):
                recover_stuck(); exp.refresh_from_db()
        from .serializers import VideoExportSerializer
        return Response(VideoExportSerializer(exp, context=self.get_serializer_context()).data)

    @action(detail=True, methods=['get'], url_path=r'exports/(?P<export_id>[0-9]+)/download')
    def export_download(self, request, pk=None, export_id=None):
        """GET baixa o arquivo da exportação quando pronta (attachment, nome bonito)."""
        import os as _os
        img = self.get_object()
        from .models import VideoExport
        exp = VideoExport.objects.filter(pk=export_id, video=img).first()
        if exp is None:
            return Response({'detail': 'Exportação não encontrada.'}, status=status.HTTP_404_NOT_FOUND)
        if exp.status != 'ready' or not (exp.file and exp.file.name):
            return Response({'detail': 'A exportação ainda não está pronta.'}, status=status.HTTP_409_CONFLICT)
        from . import gallery_export_presets as P
        from .gallery_naming import download_basename, content_disposition
        ext = P.container_ext(exp.config())
        suffix = P.config_summary(exp.config()).replace(' · ', ' ').replace('.', '')
        fname = f'{download_basename(img)} - {suffix}'[:190] + ext
        ctype = P.container_mime(exp.config())
        try:
            exp.file.open('rb')
            resp = FileResponse(exp.file, content_type=ctype)
            resp['Content-Disposition'] = content_disposition(fname)
        except Exception:
            return Response({'detail': 'Não foi possível ler o arquivo.'}, status=status.HTTP_404_NOT_FOUND)
        from django.utils import timezone as _tz
        VideoExport.objects.filter(pk=exp.pk).update(last_downloaded_at=_tz.now())
        try:
            from audit.tracking import log_event
            from audit.files import meta_from_fieldfile
            _ch = {'Download (exportação)': fname}
            _m = meta_from_fieldfile(exp.file, original_name=fname)
            if _m:
                _ch['_file'] = _m
            log_event('download', model_name='VideoExport', model_label='Exportação de vídeo',
                      object_id=str(exp.pk), object_repr=fname,
                      changes=_ch, user=getattr(request, 'user', None))
        except Exception:
            pass
        return resp


def vsvc_probe_height(path):
    """Altura do vídeo de origem (para filtrar resoluções). None se falhar."""
    try:
        from .services import video as vsvc
        info = vsvc.probe(path)
        _w, h = info.display_dims
        return h or info.height
    except Exception:
        return None


def vsvc_probe_fps(path):
    """Cadência REAL da origem (fps efetivo) para avisar no seletor de taxa de quadros.
    Usa a mesma política adaptativa (avg_frame_rate/contagem real, nunca r_frame_rate).
    None se falhar."""
    try:
        from .services import video as vsvc
        from fractions import Fraction
        return float(Fraction(vsvc.plan_target_fps(path, override='auto')))
    except Exception:
        return None


# ═══════════ Precificação (aba Valores) ═══════════
class ItineraryCostItemViewSet(viewsets.ModelViewSet):
    """Itens de custo do roteiro (aba Valores). Filtra por ?itinerary=<id>."""
    serializer_class = ItineraryCostItemSerializer
    pagination_class = None
    get_permissions  = _roteiro_edit_permissions

    def get_queryset(self):
        qs = ItineraryCostItem.objects.select_related('accommodation_type')
        if self.action == 'list':
            it = self.request.query_params.get('itinerary')
            return qs.filter(itinerary_id=it) if it else qs.none()
        return qs

    # Qualquer mexida num custo acende "Público · pendente" (roteiro publicado).
    def perform_create(self, serializer):
        obj = serializer.save()
        _touch_unpublished(obj.itinerary)

    def perform_update(self, serializer):
        obj = serializer.save()
        _touch_unpublished(obj.itinerary)

    def perform_destroy(self, instance):
        it = instance.itinerary
        instance.delete()
        _touch_unpublished(it)

    @action(detail=False, methods=['post'], url_path='reorder')
    def reorder(self, request):
        ids = request.data.get('order') or []
        with transaction.atomic():
            for pos, cid in enumerate(ids):
                ItineraryCostItem.objects.filter(pk=cid).update(order=pos)
        first = ItineraryCostItem.objects.filter(pk__in=ids).select_related('itinerary').first()
        if first:
            _touch_unpublished(first.itinerary)
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=True, methods=['post'], url_path='duplicate')
    def duplicate(self, request, pk=None):
        obj = self.get_object()
        obj.pk = None
        obj.description = f'{obj.description} (cópia)'
        obj.save()
        _touch_unpublished(obj.itinerary)
        return Response(self.get_serializer(obj).data, status=status.HTTP_201_CREATED)


class ItineraryCurrencyRateViewSet(viewsets.ModelViewSet):
    """Cotações travadas do roteiro. Filtra por ?itinerary=<id>."""
    serializer_class = ItineraryCurrencyRateSerializer
    pagination_class = None
    get_permissions  = _roteiro_edit_permissions

    def get_queryset(self):
        qs = ItineraryCurrencyRate.objects.all()
        if self.action == 'list':
            it = self.request.query_params.get('itinerary')
            return qs.filter(itinerary_id=it) if it else qs.none()
        return qs


class ItineraryInventoryBlockViewSet(viewsets.ModelViewSet):
    """Bloqueios / disponibilidade do roteiro (aba Valores › Disponibilidade).
    Filtra por ?itinerary=<id>."""
    serializer_class = ItineraryInventoryBlockSerializer
    pagination_class = None
    get_permissions  = _roteiro_edit_permissions

    def get_queryset(self):
        qs = (ItineraryInventoryBlock.objects
              .select_related('ship_cabin', 'airline', 'flight_class')
              .prefetch_related('accommodations'))
        if self.action == 'list':
            it = self.request.query_params.get('itinerary')
            return qs.filter(itinerary_id=it) if it else qs.none()
        return qs

    # Qualquer mexida num bloqueio acende "Público · pendente" (roteiro publicado)
    # e reflete na lista de passageiros: é aqui que o MAPA DE ÔNIBUS da viagem é
    # escolhido, e a lista trabalha com esse mesmo mapa (assentos, embarque).
    # Sem isto o mapa só chegava lá no próximo save do roteiro inteiro.
    @staticmethod
    def _refletir_na_lista(itinerary):
        from trips.services import sync_passenger_list_for_itinerary
        sync_passenger_list_for_itinerary(itinerary)

    def perform_create(self, serializer):
        obj = serializer.save()
        _touch_unpublished(obj.itinerary)
        self._refletir_na_lista(obj.itinerary)

    def perform_update(self, serializer):
        obj = serializer.save()
        _touch_unpublished(obj.itinerary)
        self._refletir_na_lista(obj.itinerary)

    def perform_destroy(self, instance):
        it = instance.itinerary
        instance.delete()
        _touch_unpublished(it)
        self._refletir_na_lista(it)

    @action(detail=False, methods=['post'], url_path='reorder')
    def reorder(self, request):
        ids = request.data.get('order') or []
        with transaction.atomic():
            for pos, cid in enumerate(ids):
                ItineraryInventoryBlock.objects.filter(pk=cid).update(order=pos)
        first = ItineraryInventoryBlock.objects.filter(pk__in=ids).select_related('itinerary').first()
        if first:
            _touch_unpublished(first.itinerary)
            # A ordem decide qual é o ônibus principal do roteiro.
            self._refletir_na_lista(first.itinerary)
        return Response(status=status.HTTP_204_NO_CONTENT)


class ItineraryCostPaymentViewSet(viewsets.ModelViewSet):
    """Pagamentos reais dos custos (aba Valores › Custo real e Financeiro › Custo real).
    Filtra por ?itinerary=<id> (todos os pagamentos do roteiro) ou ?cost_item=<id>."""
    serializer_class = ItineraryCostPaymentSerializer
    pagination_class = None

    def get_permissions(self):
        # Ler: quem vê roteiros OU o Financeiro. Escrever: quem edita roteiros OU
        # cuida das contas a pagar do Financeiro (a aba Custo real vive nos dois lugares).
        if self.action in ('list', 'retrieve'):
            return [RequirePermission('roteiros_view', 'roteiros_edit', 'roteiros_delete', 'financeiro_view')()]
        return [RequirePermission('roteiros_edit', 'financeiro_payables')()]

    def get_queryset(self):
        qs = ItineraryCostPayment.objects.select_related('cost_item')
        if self.action == 'list':
            it = self.request.query_params.get('itinerary')
            ci = self.request.query_params.get('cost_item')
            if ci:
                return qs.filter(cost_item_id=ci)
            if it:
                return qs.filter(cost_item__itinerary_id=it)
            return qs.none()
        return qs

    def perform_create(self, serializer):
        serializer.save(created_by=self.request.user)
