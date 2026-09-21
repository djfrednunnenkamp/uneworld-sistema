"""O VOUCHER É FEITO DA FOTO PUBLICADA DO ROTEIRO.

O voucher é o papel que o passageiro leva na viagem. Ele era montado do roteiro
AO VIVO: um hotel trocado "para ver como fica", um dia reescrito pela metade ou
um voo ainda em negociação saíam impressos no mesmo instante, sem ninguém ter
publicado nada.

Sem publicação (roteiro exclusivo, ou ainda em criação) vale o vivo — ali não há
versão a respeitar, e um voucher em branco seria pior que um voucher do rascunho.
"""
from datetime import date

from django.test import TestCase

from itineraries.models import Itinerary, ItineraryDay
from trips.models import PassengerList
from vouchers.build import roteiro_data


class VoucherLeOPublicadoTest(TestCase):
    def setUp(self):
        self.rot = Itinerary.objects.create(name='CHINA', start_date=date(2027, 3, 22),
                                            end_date=date(2027, 4, 11), info_included='Aéreo e hotel')
        ItineraryDay.objects.create(itinerary=self.rot, day_number=1, title='Chegada', description='<p>Dia 1</p>')
        self.lista = PassengerList.objects.create(name='CHINA', list_type='aereo')
        self.lista.roteiros.add(self.rot)

    def publicar(self, **extra):
        """A foto como a publicação a monta (os campos que o voucher usa)."""
        foto = {
            'name': self.rot.name,
            'info_included': self.rot.info_included,
            'info_not_included': '',
            'days': [{'day_number': d.day_number, 'title': d.title, 'description': d.description}
                     for d in self.rot.days.all()],
            'inclusions_data': [{'id': 1, 'name': 'Aéreo'}],
            'cities_data': [{'id': 9, 'name': 'Pequim', 'state_name': '', 'country_name': 'China',
                             'continent_name': 'Ásia'}],
            'images': [],
            'map_points': [],
            'pricing_snapshot': {
                'flights': [{'id': 1, 'airline_data': {'name': 'Azul'}, 'flight_number': 'AD123',
                             'origin_data': {'iata_code': 'GRU', 'name': 'Guarulhos'},
                             'destination_data': {'iata_code': 'PEK', 'name': 'Pequim'},
                             'departs_at': '2027-03-22T10:00:00', 'arrives_at': '2027-03-23T05:00:00'}],
                'hotels': [{'id': 1, 'name': 'HOTEL PUBLICADO', 'city': 'Pequim',
                            'check_in': '2027-03-23', 'check_out': '2027-03-28', 'notes': ''}],
                'boats': [], 'terrestre_legs': [],
            },
        }
        foto.update(extra)
        self.rot.published_data = foto
        self.rot.is_published = True
        self.rot.save(update_fields=['published_data', 'is_published'])

    def test_sem_publicacao_o_voucher_usa_o_roteiro_vivo(self):
        dados = roteiro_data(self.lista)
        self.assertEqual(dados['name'], 'CHINA')
        self.assertEqual([d['title'] for d in dados['days']], ['Chegada'])

    def test_dia_reescrito_sem_publicar_nao_sai_no_voucher(self):
        self.publicar()
        dia = self.rot.days.first()
        dia.title = 'RASCUNHO NOVO'
        dia.save(update_fields=['title'])

        dados = roteiro_data(self.lista)
        self.assertEqual([d['title'] for d in dados['days']], ['Chegada'])

    def test_nome_e_informacoes_saem_da_foto(self):
        self.publicar()
        self.rot.name = 'CHINA RASCUNHO'
        self.rot.info_included = 'texto novo não publicado'
        self.rot.save(update_fields=['name', 'info_included'])

        dados = roteiro_data(self.lista)
        self.assertEqual(dados['name'], 'CHINA')
        self.assertEqual(dados['info_included'], 'Aéreo e hotel')
        self.assertEqual(dados['info']['info_included'], 'Aéreo e hotel')

    def test_voos_e_hoteis_vem_da_foto_dos_valores(self):
        self.publicar()
        dados = roteiro_data(self.lista)
        self.assertEqual(dados['flights'], [{
            'airline': 'Azul', 'number': 'AD123',
            'origin': 'GRU · Guarulhos', 'destination': 'PEK · Pequim',
            'departs': '22/03/2027 10:00', 'arrives': '23/03/2027 05:00',
        }])
        self.assertEqual(dados['hotels'][0]['name'], 'HOTEL PUBLICADO')
        self.assertEqual(dados['hotels'][0]['check_in'], '23/03/2027')

    def test_nome_do_aeroporto_e_o_de_HOJE_mesmo_vindo_da_foto(self):
        """Quem é o aeroporto vem da foto; como ele se chama vem do catálogo.

        Nome de lugar não é conteúdo publicado — é a mesma cidade escrita como
        se escreve agora. A foto do roteiro da China guardava "GRU · Souto
        Baraes", de quando o catálogo estava errado, e imprimir isso no voucher
        seria congelar um erro que a casa já corrigiu."""
        from config_api.models import Airport
        gru = Airport.objects.create(iata_code='GRU', name='Guarulhos')
        self.publicar()
        foto = dict(self.rot.published_data)
        voo = dict(foto['pricing_snapshot']['flights'][0])
        voo['origin'] = gru.id
        voo['origin_data'] = {'iata_code': 'GRU', 'name': 'NOME ERRADO DE ANTES'}
        foto['pricing_snapshot'] = {**foto['pricing_snapshot'], 'flights': [voo]}
        self.rot.published_data = foto
        self.rot.save(update_fields=['published_data'])

        dados = roteiro_data(self.lista)
        self.assertEqual(dados['flights'][0]['origin'], 'GRU · Guarulhos')
        self.assertEqual(dados['flights'][0]['departs'], '22/03/2027 10:00',
                         'o HORÁRIO continua sendo o publicado — isso é conteúdo')

    def test_destinos_e_inclusoes_vem_da_foto(self):
        self.publicar()
        dados = roteiro_data(self.lista)
        self.assertEqual(dados['inclusions'], ['Aéreo'])
        self.assertEqual(dados['cities'], [{'name': 'Pequim', 'state': '', 'country': 'China', 'continent': 'Ásia'}])

    def test_foto_sem_os_valores_nao_inventa_voo_nem_hotel(self):
        """Publicação antiga (sem `pricing_snapshot`): os blocos ficam vazios em
        vez de trazerem o que está sendo negociado agora."""
        self.publicar()
        foto = dict(self.rot.published_data)
        foto.pop('pricing_snapshot')
        self.rot.published_data = foto
        self.rot.save(update_fields=['published_data'])

        dados = roteiro_data(self.lista)
        self.assertEqual(dados['flights'], [])
        self.assertEqual(dados['hotels'], [])
        self.assertEqual(dados['name'], 'CHINA', 'o resto da foto continua valendo')

    def test_mapa_sai_dos_pontos_publicados(self):
        self.publicar(map_points=[
            {'id': 1, 'title': 'A', 'description': '', 'latitude': -25.4, 'longitude': -49.2, 'image': None},
            {'id': 2, 'title': 'B', 'description': '', 'latitude': 39.9, 'longitude': 116.4, 'image': None},
        ])
        dados = roteiro_data(self.lista)
        self.assertEqual(dados['map_url'], 'https://www.google.com/maps/dir/-25.4,-49.2/39.9,116.4')
        self.assertEqual([p['title'] for p in dados['map_points']], ['A', 'B'])
