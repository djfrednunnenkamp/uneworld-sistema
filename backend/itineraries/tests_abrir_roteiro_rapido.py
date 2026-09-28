"""ABRIR UM ROTEIRO NÃO PODE CUSTAR CENTO E DEZENOVE CONSULTAS.

Pedido do Fred (28/09/2026): *"quando eu clico pra entrar no roteiro, demora
tanto pra carregar"*.

Medido no banco dele: a ficha fazia **119 consultas**, das quais 85 eram
continente, país, estado e cidade — os mesmos poucos registros, buscados de
novo a cada dia, a cada imagem e a cada ponto do mapa. Em SQLite isso é lento;
em Postgres, onde cada consulta é uma ida à rede, é o que fazia a ficha
demorar a abrir.

A causa: toda cidade que o roteiro mostra é escrita como "Cidade · Estado ·
País · Continente", e o prefetch parava na cidade. Completar a cadeia (e o
`itinerary` que o serializer da imagem lê) levou de 119 para 41.

Este teste trava o número. Ele não é sobre o valor exato — é sobre a ORDEM DE
GRANDEZA: um teto que só se ultrapassa voltando a ter N+1, que é o defeito que
ninguém vê até a tela ficar lenta.
"""
from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APIClient

from itineraries.models import Itinerary
from users_api.models import UserPermissions

#: O teto. Hoje a ficha faz 41 consultas com os dados de teste; a folga cobre
#: uma variação de dados sem deixar passar um N+1 novo.
TETO_DA_FICHA = 60
#: A listagem já era enxuta (`_slim_list_queryset`) e não pode deixar de ser.
TETO_DA_LISTA = 25


class AbrirRoteiroRapidoTest(TestCase):
    def setUp(self):
        u = User.objects.create_user('opr', 'opr@x.com', 'pw12345678')
        u.is_superuser = u.is_staff = True
        u.save()
        UserPermissions.objects.get_or_create(user=u)
        self.cli = APIClient()
        self.cli.force_authenticate(u)
        self.it = Itinerary.objects.create(name='ROTEIRO DE TESTE', created_by=u)
        """UM ROTEIRO COM DADOS, senão não há N+1 para observar.

        O defeito é "uma consulta POR dia e POR foto": num roteiro vazio ele
        simplesmente não acontece, e um teste de contagem sobre um roteiro
        vazio passa sempre — decorativo. Estes dias e fotos, cada um com a sua
        cidade, são o que faz a conta subir quando o prefetch quebra."""
        from config_api.models import ConfigCity, ConfigState, ConfigCountry, ConfigContinent
        from itineraries.models import ItineraryDay, ItineraryImage
        cont = ConfigContinent.objects.create(name='América do Sul')
        pais = ConfigCountry.objects.create(name='Brasil', continent=cont)
        for n in range(1, 7):
            estado = ConfigState.objects.create(name=f'Estado {n}', country=pais)
            cidade = ConfigCity.objects.create(name=f'Cidade {n}', state=estado)
            dia = ItineraryDay.objects.create(itinerary=self.it, day_number=n,
                                              title=f'Dia {n}', city=cidade)
            for k in range(2):
                ItineraryImage.objects.create(itinerary=self.it, day=dia, kind='gallery',
                                              city=cidade, order=k)
            self.it.cities.add(cidade)

    def test_abrir_um_roteiro_nao_dispara_uma_consulta_por_dia_e_por_foto(self):
        from django.test.utils import CaptureQueriesContext
        from django.db import connection
        with CaptureQueriesContext(connection) as capturadas:
            r = self.cli.get(f'/api/itineraries/{self.it.id}/')
        self.assertEqual(r.status_code, 200)
        self.assertLess(len(capturadas), TETO_DA_FICHA,
                        f'abrir o roteiro fez {len(capturadas)} consultas — passou do teto. '
                        'Provável N+1 novo: veja se algum campo novo do serializer anda '
                        'pela cadeia cidade→estado→país→continente sem prefetch.')

    def test_a_listagem_continua_enxuta(self):
        from django.test.utils import CaptureQueriesContext
        from django.db import connection
        with CaptureQueriesContext(connection) as capturadas:
            r = self.cli.get('/api/itineraries/')
        self.assertEqual(r.status_code, 200)
        self.assertLess(len(capturadas), TETO_DA_LISTA,
                        f'a listagem fez {len(capturadas)} consultas — ela desenha nome, '
                        'datas e capa, e não pode voltar a puxar a ficha inteira.')

    def test_a_cadeia_do_lugar_esta_no_prefetch(self):
        """O que conserta o N+1 é a cadeia INTEIRA. Parar na cidade é o que
        havia antes — e o sintoma só aparece com dados de verdade, num roteiro
        com muitos dias e fotos."""
        from itineraries.views import ItineraryViewSet
        pf = ItineraryViewSet._PREFETCH_DA_FICHA
        for caminho in ('days__city__state__country__continent',
                        'images__city__state__country__continent',
                        'days__images__city__state__country__continent',
                        'map_points__photos__city__state__country__continent'):
            self.assertIn(caminho, pf, f'falta {caminho} — volta o N+1 de lugar')
