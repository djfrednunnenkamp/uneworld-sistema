"""A VOLTA a uma cidade que já está no mapa.

Roteiro real vai e volta: sai de Porto Alegre, dorme em Santa Catarina, VOLTA
para Porto Alegre e de lá segue viagem. Antes, a única saída era marcar Porto
Alegre duas vezes — e no site a cidade aparecia repetida, com duas fotos e duas
descrições da mesma coisa.

O ponto guarda para onde volta (`leg_return_to`). O que estes testes cobram é o
que a API deixa gravar: a volta é para um ponto ANTERIOR, do MESMO roteiro, e
nunca para o próprio ponto — as três formas de escrever um percurso que não
existe. E que o campo chega ao front (serializer), senão o mapa não desenha.
"""
from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase

from itineraries.models import Itinerary, ItineraryMapPoint
from itineraries.serializers import ItineraryMapPointSerializer


def ponto(roteiro, titulo, lat, lng, ordem):
    return ItineraryMapPoint.objects.create(itinerary=roteiro, title=titulo,
                                            latitude=lat, longitude=lng, order=ordem)


class VoltaNoMapaTest(APITestCase):
    def setUp(self):
        User = get_user_model()
        self.user = User.objects.create_superuser('zz_mapa@teste.local', 'x')
        self.client.force_authenticate(self.user)
        self.roteiro = Itinerary.objects.create(name='ZZ Volta')
        self.poa = ponto(self.roteiro, 'Porto Alegre', -30.03, -51.23, 0)
        self.sc  = ponto(self.roteiro, 'Florianópolis', -27.59, -48.55, 1)
        self.gra = ponto(self.roteiro, 'Gramado', -29.37, -50.87, 2)

    def _patch(self, pt, dados):
        return self.client.patch(f'/api/itineraries/{self.roteiro.id}/map-points/{pt.id}/', dados, format='json')

    def test_voltar_para_um_ponto_anterior(self):
        r = self._patch(self.sc, {'leg_return_to': self.poa.id})
        self.assertEqual(r.status_code, 200, r.data)
        self.sc.refresh_from_db()
        self.assertEqual(self.sc.leg_return_to_id, self.poa.id)
        self.assertEqual(r.data['leg_return_to'], self.poa.id)

    def test_o_campo_chega_no_front(self):
        """Sem ele no serializer, o dado fica no banco e o mapa nunca desenha a
        curva — nem no site, que lê a mesma foto publicada."""
        self.sc.leg_return_to = self.poa
        self.sc.save()
        self.assertIn('leg_return_to', ItineraryMapPointSerializer(self.sc).data)

    def test_nao_volta_para_frente(self):
        r = self._patch(self.sc, {'leg_return_to': self.gra.id})
        self.assertEqual(r.status_code, 400)
        self.sc.refresh_from_db()
        self.assertIsNone(self.sc.leg_return_to_id)

    def test_nao_volta_para_ele_mesmo(self):
        self.assertEqual(self._patch(self.sc, {'leg_return_to': self.sc.id}).status_code, 400)

    def test_nao_volta_para_ponto_de_outro_roteiro(self):
        outro = Itinerary.objects.create(name='ZZ Outro')
        alheio = ponto(outro, 'Lisboa', 38.72, -9.14, 0)
        self.assertEqual(self._patch(self.sc, {'leg_return_to': alheio.id}).status_code, 400)

    def test_vazio_desfaz_a_volta(self):
        self.sc.leg_return_to = self.poa
        self.sc.save()
        self.assertEqual(self._patch(self.sc, {'leg_return_to': None}).status_code, 200)
        self.sc.refresh_from_db()
        self.assertIsNone(self.sc.leg_return_to_id)

    def test_apagar_a_cidade_de_destino_nao_leva_o_ponto_junto(self):
        """A volta some, o resto do roteiro fica — o contrário apagaria trechos
        inteiros por causa de uma linha."""
        self.sc.leg_return_to = self.poa
        self.sc.save()
        self.poa.delete()
        self.sc.refresh_from_db()
        self.assertIsNone(self.sc.leg_return_to_id)
        self.assertEqual(self.roteiro.map_points.count(), 2)
