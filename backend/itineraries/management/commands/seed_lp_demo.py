"""
Semeia UM roteiro completo, pronto para ser publicado, para testar o site
estático (uneworld-lp) rodando local contra esta intranet.

Idempotente: rodar de novo não duplica — atualiza o roteiro de mesmo slug.
NÃO publica sozinho (não seta is_published) — isso é feito batendo no endpoint
real `POST /api/itineraries/<id>/publish/` (mesma lógica de produção), fora
deste comando. Ver instruções impressas no fim.
"""
from datetime import date, datetime

from django.contrib.auth.models import User
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils.timezone import make_aware

from config_api.models import (
    Airline, Airport, ConfigAccommodation, ConfigCity, ConfigContinent,
    ConfigCountry, ConfigItineraryType, ConfigListCategory, ConfigState,
)
from itineraries.models import (
    Itinerary, ItineraryAccommodationLine, ItineraryDay, ItineraryDeparture,
    ItineraryFlight, ItineraryHotel, ItineraryMapPoint,
)

SLUG_DEMO = 'patagonia-argentina-bariloche-em-grupo'


class Command(BaseCommand):
    help = 'Semeia um roteiro de demonstração completo (LP local <-> intranet local).'

    def handle(self, *args, **options):
        with transaction.atomic():
            it = self._seed()
        self.stdout.write(self.style.SUCCESS(f'Roteiro semeado: id={it.id} slug={it.slug}'))
        self.stdout.write(
            'Este comando NÃO publica o roteiro (isso usa o endpoint real de publish). '
            f'Depois de subir o backend, publique com:\n'
            f'  POST /api/itineraries/{it.id}/publish/  (autenticado, mesma sessão do login)'
        )

    def _seed(self) -> Itinerary:
        # ── Cadastros de apoio (Configurações) — cria se não existir ──────────
        continente, _ = ConfigContinent.objects.get_or_create(name='América do Sul')
        pais, _ = ConfigCountry.objects.get_or_create(name='Argentina', defaults={'code': 'AR', 'continent': continente})
        if pais.continent_id is None:
            pais.continent = continente
            pais.save(update_fields=['continent'])
        estado, _ = ConfigState.objects.get_or_create(country=pais, name='Río Negro', defaults={'code': 'RN'})
        cidade, _ = ConfigCity.objects.get_or_create(state=estado, name='Bariloche')

        categoria, _ = ConfigListCategory.objects.get_or_create(name='Internacional')
        tipo_roteiro, _ = ConfigItineraryType.objects.get_or_create(name='Grupos com Guia')

        aero_origem, _ = Airport.objects.get_or_create(
            iata_code='GRU', defaults={'name': 'Aeroporto Internacional de Guarulhos', 'city': 'São Paulo', 'country': 'Brasil'})
        aero_destino, _ = Airport.objects.get_or_create(
            iata_code='BRC', defaults={'name': 'Aeroporto de San Carlos de Bariloche', 'city': 'Bariloche', 'country': 'Argentina'})

        companhia = Airline.objects.filter(iata_code='G3').first() or Airline.objects.first()

        acomodacao, _ = ConfigAccommodation.objects.get_or_create(
            name='Duplo', itinerary=None, defaults={'capacity': 2, 'is_couple': True})

        criador, _ = User.objects.get_or_create(
            username='dev-local@uneworld.local', defaults={'email': 'dev-local@uneworld.local', 'is_superuser': True, 'is_staff': True})

        # ── Datas da viagem ────────────────────────────────────────────────────
        inicio = date(2027, 3, 10)
        fim = date(2027, 3, 18)

        # ── Roteiro (upsert por slug) ──────────────────────────────────────────
        it, criado = Itinerary.objects.get_or_create(
            slug=SLUG_DEMO,
            defaults={
                'name': 'Patagônia Argentina — Bariloche em Grupo',
                'start_date': inicio,
                'end_date': fim,
                'trip_type': 'aereo',
                'has_voo': True,
                'is_own_product': True,
                'category': categoria,
                'continent': continente,
                'itinerary_type': tipo_roteiro,
                'base_currency': 'BRL',
                'status': 'ativo',
                'visibility': 'unlisted',   # a publicação (endpoint) troca para 'public'
                'is_published': False,
                'created_by': criador,
                'info_general': (
                    '<p>Uma semana na Patagônia Argentina, com base em Bariloche: lagos, '
                    'montanhas e o Circuito Chico em um roteiro fechado, com guia em '
                    'português do início ao fim.</p>'
                ),
                'info_included': (
                    '<p>Passagem aérea ida e volta, traslados, hospedagem com café da manhã, '
                    'guia em português e city tour pelo Circuito Chico.</p>'
                ),
                'info_not_included': '<p>Refeições não mencionadas, bebidas e gastos pessoais.</p>',
                'info_documents': '<p>Passaporte válido (ou RG em bom estado, para o Mercosul).</p>',
                'payment_plans': [{
                    'name': 'Entrada + parcelas',
                    'a_vista': False,
                    'has_down_payment': True,
                    'down_payment_mode': 'percent',
                    'down_payment_value': 30,
                    'installments_count': 10,
                    'payment_method': 'Cartão de crédito',
                }],
            },
        )
        if not criado:
            # Reaplica os campos principais (idempotência ao rodar de novo).
            it.name = 'Patagônia Argentina — Bariloche em Grupo'
            it.start_date, it.end_date = inicio, fim
            it.trip_type = 'aereo'
            it.has_voo = True
            it.category = categoria
            it.continent = continente
            it.itinerary_type = tipo_roteiro
            it.base_currency = 'BRL'
            it.status = 'ativo'
            it.save()

        it.countries.set([pais])
        it.cities.set([cidade])
        it.airports.set([aero_origem, aero_destino])
        it.itinerary_types.set([tipo_roteiro])

        # ── Saída (Voo) + trechos ──────────────────────────────────────────────
        saida, _ = ItineraryDeparture.objects.get_or_create(
            itinerary=it, airport=aero_origem, defaults={'expected_pax': 20, 'order': 0})
        saida.expected_pax = 20
        saida.order = 0
        saida.save()
        # Limpa voos antigos desta saída e recria (evita duplicar ao rodar de novo).
        saida.flights.all().delete()
        def _hora(d: date, h: int, m: int) -> datetime:
            return make_aware(datetime.combine(d, datetime.min.time()).replace(hour=h, minute=m))

        ItineraryFlight.objects.create(
            departure=saida, airline=companhia, flight_number='G3 1750',
            origin=aero_origem, destination=aero_destino,
            departs_at=_hora(inicio, 7, 40),
            arrives_at=_hora(inicio, 11, 5),
            order=0,
        )
        ItineraryFlight.objects.create(
            departure=saida, airline=companhia, flight_number='G3 1751',
            origin=aero_destino, destination=aero_origem,
            departs_at=_hora(fim, 12, 30),
            arrives_at=_hora(fim, 16, 0),
            order=1,
        )

        # ── Hotel ────────────────────────────────────────────────────────────
        it.hotels.all().delete()
        ItineraryHotel.objects.create(
            itinerary=it, name='Hotel Amancay Bariloche', city='Bariloche',
            check_in=inicio, check_out=fim,
            address='Av. San Martín 400, Bariloche, Argentina',
            phone='+54 294 442-2999', order=0,
        )

        # ── Preço por pessoa (linha de acomodação) ─────────────────────────────
        it.accommodation_lines.all().delete()
        ItineraryAccommodationLine.objects.create(
            itinerary=it, accommodation_type=acomodacao, accommodation_label='Duplo',
            capacity=2, flight_departure=saida,
            value_per_person=8500, taxes=350, order=0,
        )

        # ── Dia a dia ────────────────────────────────────────────────────────
        it.days.all().delete()
        dias = [
            (1, 'Chegada em Bariloche', 'Voo até Bariloche, traslado ao hotel e tarde livre para conhecer o centro da cidade.'),
            (2, 'Circuito Chico', 'City tour pelo Circuito Chico: Cerro Campanario, Llao Llao e as margens do Lago Nahuel Huapi.'),
            (3, 'Cerro Catedral e dia livre', 'Manhã livre para subir o Cerro Catedral (opcional); tarde livre em Bariloche.'),
        ]
        for numero, titulo, desc in dias:
            ItineraryDay.objects.create(itinerary=it, day_number=numero, title=titulo, description=desc, city=cidade, order=numero - 1)

        # ── Ponto do mapa ────────────────────────────────────────────────────
        it.map_points.all().delete()
        ItineraryMapPoint.objects.create(
            itinerary=it, title='Bariloche', description='Centro da cidade e ponto de partida dos passeios pelo Circuito Chico.',
            latitude=-41.1335, longitude=-71.3103, order=0,
        )

        return it
