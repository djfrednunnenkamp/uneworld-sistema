"""UM QUARTO, DUAS AGÊNCIAS — a cama sai do estoque uma vez só.

Relato do Fred (01/10/2026), vendo a tela recusar a reserva: *"pessoas que são
de agências diferentes podem compartilhar o mesmo quarto, e ele me deu essa
notificação — isso tá errado"*. E é o caso mais comum que existe: a operadora
vende um lugar direto, uma agência vende o outro, e os dois dormem no mesmo
twin.

A tela recusava porque uma reserva pertence a UMA agência: ela se parte em uma
reserva por agência ao gravar, e a unidade do quarto sairia do estoque DUAS
vezes — a mesma cama vendida duas vezes. A regra estava certa sobre o estoque e
errada sobre o mundo.

Como ficou (front: `utils/reservaPorAgencia.js`): a unidade sai UMA vez, na
reserva da agência de quem entrou primeiro, e vai VAZIA (`guests: []`, que o
servidor já entendia como "unidade segurada, gente ainda não"); as pessoas, de
todas as agências, entram pela ACOMODAÇÃO, cada uma na reserva dela.

Estes testes são o outro lado desse acordo: que o servidor aceite exatamente
esse formato, desconte uma unidade só e ponha as duas pessoas no mesmo quarto
da lista, cada uma com a agência certa.
"""
from django.contrib.auth.models import User
from rest_framework.test import APITestCase

from agencies.models import Agency, AgencyMember
from config_api.models import ConfigAccommodation
from itineraries.models import Itinerary, ItineraryInventoryBlock
from passengers.models import Passenger
from reservations.availability import pools_for
from trips.models import ListEnrollment, PassengerList, Room
from users_api.models import UserPermissions

NOME_DO_QUARTO = 'Duplo Twin 2'


class QuartoDeDuasAgencias(APITestCase):
    def setUp(self):
        self.op = User.objects.create_user(username='op', email='op@x.com', password='pw12345678')
        p, _ = UserPermissions.objects.get_or_create(user=self.op)
        p.reservas_create = True
        p.reservas_create_agency = True
        p.reservas_view = True
        p.reservas_view_all = True
        p.reservas_overbook = True      # tira a capacidade em ASSENTOS do caminho
        p.lists_edit = True
        p.save()
        self.client.force_authenticate(self.op)

        self.ag = Agency.objects.create(name='MILVIAGENS')
        self.vend = User.objects.create_user(username='v', email='v@x.com', password='pw12345678')
        AgencyMember.objects.create(agency=self.ag, user=self.vend)

        self.it = Itinerary.objects.create(name='China', base_currency='USD')
        self.duplo = ConfigAccommodation.objects.create(name='Duplo Twin', capacity=2)
        # UMA unidade bloqueada: é ela que não pode sair duas vezes.
        self.bloco = ItineraryInventoryBlock.objects.create(itinerary=self.it, kind='terrestre', quantity=1)
        self.bloco.accommodations.set([self.duplo])

        self.pl = PassengerList.objects.create(name='China · Março')
        self.pl.roteiros.add(self.it)
        # O quarto nasce na lista ANTES das reservas — é por ele que as pessoas
        # das duas agências se encontram (é o que o pop-up faz).
        Room.objects.create(passenger_list=self.pl, name=NOME_DO_QUARTO)

        self.ana = Passenger.objects.create(first_name='Ana', last_name='Silva')
        self.bruno = Passenger.objects.create(first_name='Bruno', last_name='Costa')

    # ── as duas chamadas que o pop-up faz, nesta ordem ───────────────────────
    def _dona_da_unidade(self):
        """A agência de quem entrou primeiro: segura a unidade, com a sua gente
        dentro, e diz COMO O QUARTO SE CHAMA na lista — é por esse nome que a
        outra agência encontra o mesmo quarto.

        A unidade vai com gente dentro, e não vazia, de propósito: unidade sem
        ninguém vira `capacity` lugares SEM NOME na lista (o bloqueio de
        agência, ver `rooms.unidades_da_reserva`), e o quarto apareceria com
        dois assentos fantasma além das duas pessoas de verdade."""
        tipo = pools_for(self.it)[0]['options'][0]
        return self.client.post('/api/reservations/', {
            'itinerary': self.it.id, 'agency': self.ag.id, 'reservation_type': 'sem_pagamento',
            'pax': 1,
            'rooms_input': [{'pool': self.bloco.id, 'kind': 'terrestre', 'id': tipo['id'],
                             'quantity': 1, 'room_name': NOME_DO_QUARTO,
                             'guests': [{'name': 'Ana Silva', 'passenger': self.ana.id}]}],
            'responsible_user': self.vend.id,
        }, format='json')

    def _a_outra(self):
        """A segunda agência (aqui, a venda DIRETA da operadora, sem agência):
        nenhuma unidade, só a pessoa na mesma acomodação."""
        return self.client.post('/api/reservations/', {
            'itinerary': self.it.id, 'agency': None, 'reservation_type': 'sem_pagamento',
            'pax': 1, 'rooms_input': [],
            'list_guests': [{'name': 'Bruno Costa', 'passenger': self.bruno.id, 'room': NOME_DO_QUARTO}],
        }, format='json')

    def test_as_duas_reservas_sao_aceitas(self):
        self.assertEqual(self._dona_da_unidade().status_code, 201)
        r = self._a_outra()
        self.assertEqual(r.status_code, 201, r.data)

    def test_a_unidade_sai_do_estoque_UMA_vez(self):
        """O que a regra antiga protegia continua protegido: com um bloqueio de
        uma unidade, sobra zero — e não menos que zero."""
        self.assertEqual(pools_for(self.it)[0]['available'], 1)
        self._dona_da_unidade()
        self._a_outra()
        self.assertEqual(pools_for(self.it)[0]['available'], 0,
                         'a mesma cama não pode sair duas vezes')

    def test_as_duas_pessoas_ficam_no_MESMO_quarto_da_lista(self):
        self._dona_da_unidade()
        self._a_outra()
        linhas = {e.passenger_id: e for e in ListEnrollment.objects.filter(passenger_list=self.pl)}
        self.assertEqual(set(linhas), {self.ana.id, self.bruno.id})
        self.assertEqual(linhas[self.ana.id].accommodation, NOME_DO_QUARTO)
        self.assertEqual(linhas[self.bruno.id].accommodation, NOME_DO_QUARTO)

    def test_cada_uma_mantém_a_AGÊNCIA_dela(self):
        """O ponto da divisão: o cliente da agência continua sendo dela, e a
        venda direta continua sem agência — pôr os dois na mesma reserva
        resolveria o quarto e estragaria isto."""
        self._dona_da_unidade()
        self._a_outra()
        linhas = {e.passenger_id: e for e in ListEnrollment.objects.filter(passenger_list=self.pl)}
        self.assertEqual(linhas[self.ana.id].agency_id, self.ag.id)
        self.assertIsNone(linhas[self.bruno.id].agency_id)

    def test_a_unidade_vazia_nao_deixa_quarto_fantasma_na_lista(self):
        """A unidade segurada sem gente cria um quarto sem ninguém dentro — e
        quarto vazio não existe na lista (trips/rooms.py)."""
        self._dona_da_unidade()
        self._a_outra()
        nomes = set(Room.objects.filter(passenger_list=self.pl).values_list('name', flat=True))
        self.assertIn(NOME_DO_QUARTO, nomes)
        self.assertEqual(nomes, {NOME_DO_QUARTO}, f'sobrou quarto sem ninguém: {nomes}')

    def test_a_segunda_agencia_nao_consegue_pedir_outra_unidade(self):
        """A trava de estoque do servidor continua de pé: se a tela (ou um
        pedido à mão) tentar segurar a mesma unidade duas vezes, o servidor
        recusa — é ele que manda, não a tela."""
        self._dona_da_unidade()
        tipo = pools_for(self.it)[0]['options'][0]
        r = self.client.post('/api/reservations/', {
            'itinerary': self.it.id, 'agency': None, 'reservation_type': 'sem_pagamento',
            'pax': 1,
            'rooms_input': [{'pool': self.bloco.id, 'kind': 'terrestre', 'id': tipo['id'],
                             'quantity': 1, 'guests': [{'name': 'Bruno Costa', 'passenger': self.bruno.id}]}],
        }, format='json')
        self.assertEqual(r.status_code, 400)
        self.assertIn('unidade', str(r.data).lower())
