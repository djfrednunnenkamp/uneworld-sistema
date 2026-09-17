"""RECARREGAR A FOTO dos pontos do mapa.

O mapa costuma ser montado antes de a galeria ter as fotos boas: marcam-se os
lugares, e só depois alguém sobe as fotos dos destinos. Sem um jeito de dizer
"pega de novo", a única saída era apagar a foto de cada ponto e escolher à mão.

O mesmo endereço da foto automática faz as duas coisas; o que muda é o
`substituir`. As regras que estes testes cobram são as que evitam estragar o que
já está bom:
  - sem `substituir`, ponto com foto continua intocado (é o comportamento de
    quando o ponto acaba de nascer);
  - com `substituir`, a foto troca pela melhor de agora;
  - se a melhor de agora JÁ é a que está lá, nada muda — copiar de novo só
    criaria um arquivo igual;
  - sem candidata na galeria, o ponto FICA COM A QUE TEM. Um "recarregar" que
    deixa o ponto sem foto nenhuma é pior do que não fazer nada.
"""
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APITestCase

from itineraries.models import Itinerary, ItineraryImage, ItineraryMapPoint

PNG_1PX = (b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00'
           b'\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00'
           b'\x00\x00IEND\xaeB`\x82')


class RecarregarFotoDoPontoTest(APITestCase):
    def setUp(self):
        User = get_user_model()
        self.client.force_authenticate(User.objects.create_superuser('zz_fotos@teste.local', 'x'))
        self.it = Itinerary.objects.create(name='ZZ Fotos')
        from config_api.models import ConfigCity, ConfigState, ConfigCountry
        pais = ConfigCountry.objects.create(name='México', code='MX')
        estado = ConfigState.objects.create(country=pais, name='CDMX')
        self.cidade = ConfigCity.objects.create(state=estado, name='Cancún')
        self.pt = ItineraryMapPoint.objects.create(itinerary=self.it, latitude=21.1, longitude=-86.8,
                                                   title='Cancún')

    def _galeria(self, **kw):
        return ItineraryImage.objects.create(
            image=SimpleUploadedFile('g.png', PNG_1PX, content_type='image/png'), **kw)

    def _pedir(self, **corpo):
        return self.client.post(
            f'/api/itineraries/{self.it.id}/map-points/{self.pt.id}/auto-photo/',
            {'city': self.cidade.id, **corpo}, format='json')

    def test_sem_substituir_a_foto_de_hoje_fica(self):
        antiga = self._galeria(city=self.cidade, caption='antiga')
        self.assertEqual(self._pedir().status_code, 201)
        primeira = self.pt.photos.first().id
        self._galeria(city=self.cidade, caption='nova')            # entrou depois na galeria
        r = self._pedir()
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.pt.photos.first().id, primeira)
        self.assertEqual(self.pt.photos.first().source_id, antiga.id)

    def test_com_substituir_a_foto_troca_pela_melhor_de_agora(self):
        antiga = self._galeria(city=self.cidade, caption='antiga')
        self._pedir()
        self.assertEqual(self.pt.photos.first().source_id, antiga.id)

        nova = self._galeria(city=self.cidade, caption='nova')
        outro = Itinerary.objects.create(name='Outro')
        for _ in range(3):                                          # a nova é a mais usada
            self._galeria(city=self.cidade, source=nova, itinerary=outro)

        r = self._pedir(substituir=True)
        self.assertEqual(r.status_code, 201, r.data)
        self.assertEqual(self.pt.photos.count(), 1, 'a antiga tem de sair; senão o ponto acumula fotos')
        self.assertEqual(self.pt.photos.first().source_id, nova.id)

    def test_se_a_melhor_ja_e_a_que_esta_la_nada_muda(self):
        self._galeria(city=self.cidade, caption='única')
        self._pedir()
        antes = self.pt.photos.first().id
        r = self._pedir(substituir=True)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.pt.photos.first().id, antes, 'copiou de novo a mesma foto')
        self.assertEqual(self.pt.photos.count(), 1)

    def test_sem_candidata_o_ponto_fica_com_a_foto_que_tem(self):
        """O caso que estraga o roteiro: recarregar num ponto cuja cidade não tem
        foto na galeria não pode apagar a que ele já tinha."""
        self._galeria(city=self.cidade)
        self._pedir()
        tinha = self.pt.photos.first().id
        solto = ItineraryMapPoint.objects.create(itinerary=self.it, latitude=0.5, longitude=0.5,
                                                 title='Lugar sem foto na galeria')
        r = self.client.post(f'/api/itineraries/{self.it.id}/map-points/{solto.id}/auto-photo/',
                             {'substituir': True}, format='json')
        self.assertEqual(r.status_code, 204)
        self.assertEqual(solto.photos.count(), 0)
        self.assertEqual(self.pt.photos.first().id, tinha)

    def test_a_foto_subida_NESTE_roteiro_serve(self):
        """O caso que trouxe o defeito: a pessoa tira a foto do destino, sobe na
        galeria DO ROTEIRO e manda recarregar. A busca excluía as imagens do
        próprio roteiro e respondia "não tenho foto" com a foto ali do lado."""
        self._galeria(city=self.cidade, itinerary=self.it, kind='cover')
        r = self._pedir()
        self.assertEqual(r.status_code, 201, r.data)
        self.assertEqual(self.pt.photos.count(), 1)

    def test_ponto_sem_cidade_usa_o_PAIS_DO_ROTEIRO(self):
        """Ponto marcado clicando no mapa não tem cidade nem título que case com
        o catálogo — a maioria dos pontos é assim. Sem esta âncora, a resposta
        era sempre "a galeria não tem foto para este lugar", mesmo com o destino
        inteiro fotografado."""
        from config_api.models import ConfigCountry
        pais = ConfigCountry.objects.get(name='México')
        self.it.countries.add(pais)
        self._galeria(country=pais, caption='foto do México')
        solto = ItineraryMapPoint.objects.create(itinerary=self.it, latitude=20.9, longitude=-100.8, title='')
        r = self.client.post(f'/api/itineraries/{self.it.id}/map-points/{solto.id}/auto-photo/',
                             {'name': ''}, format='json')
        self.assertEqual(r.status_code, 201, r.data)
        self.assertEqual(solto.photos.count(), 1)

    def test_o_pais_do_roteiro_e_a_ULTIMA_ancora(self):
        """Tendo foto da cidade do ponto, é ela que entra — o país do roteiro não
        pode atropelar a escolha certa."""
        from config_api.models import ConfigCountry
        outro_pais = ConfigCountry.objects.create(name='Chile', code='CL')
        self.it.countries.add(outro_pais)
        daqui = self._galeria(city=self.cidade, caption='da cidade')
        self._galeria(country=outro_pais, caption='do país do roteiro')
        r = self._pedir()
        self.assertEqual(r.status_code, 201)
        self.assertEqual(self.pt.photos.first().source_id, daqui.id)

    def test_ponto_sem_foto_ganha_uma_mesmo_com_substituir(self):
        self._galeria(city=self.cidade)
        r = self._pedir(substituir=True)
        self.assertEqual(r.status_code, 201)
        self.assertEqual(self.pt.photos.count(), 1)
