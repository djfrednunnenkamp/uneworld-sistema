"""O ônibus deixou de ser só um mapa de assentos: virou cadastro.

A tela de Configurações › Ônibus pede nome, classe, site, descrição, o que tem
a bordo e as fotos — a mesma ficha do navio e do trem —, e o mapa de assentos
passou a ser um pop-up de dentro dela. Estes testes travam o contrato da API
que a tela usa: a ficha salva junto com as fileiras, e as fotos entram por um
endpoint próprio (multipart), como no navio.
"""
import io

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APITestCase

from .models import BusMap, BusMapMedia


def _imagem_png():
    """PNG 1×1 de verdade — o upload passa pelo validador de mídia."""
    from PIL import Image
    buf = io.BytesIO()
    Image.new('RGB', (4, 4), (10, 40, 90)).save(buf, format='PNG')
    return SimpleUploadedFile('onibus.png', buf.getvalue(), content_type='image/png')


class CadastroDeOnibusTest(APITestCase):
    def setUp(self):
        self.user = User.objects.create_superuser('chefe', 'chefe@x.com', 'Senha!2345')
        self.client.force_authenticate(self.user)

    def test_cria_com_a_ficha_e_as_fileiras(self):
        r = self.client.post('/api/config/bus-maps/', {
            'key': 'spazzini_dd', 'label': 'Spazzini DD',
            'bus_class': 'Leito-cama', 'website': 'https://exemplo.com',
            'description': '<p>Ônibus de dois andares.</p>',
            'attractions': ['Wi-Fi', 'Banheiro'],
            'deck_count': 2,
            'rows': [{'deck': 1, 'order': 0, 'left_seats': 2, 'right_seats': 1,
                      'left_labels': ['1', '2'], 'right_labels': ['3']}],
        }, format='json')
        self.assertEqual(r.status_code, 201, r.content[:300])
        onibus = BusMap.objects.get(key='spazzini_dd')
        self.assertEqual(onibus.bus_class, 'Leito-cama')
        self.assertEqual(onibus.website, 'https://exemplo.com')
        self.assertIn('dois andares', onibus.description)
        self.assertEqual(onibus.attractions, ['Wi-Fi', 'Banheiro'])
        self.assertEqual(onibus.rows.count(), 1)

    def test_a_ficha_e_o_layout_se_editam_juntos(self):
        onibus = BusMap.objects.create(key='g7', label='Marcopolo G7')
        r = self.client.patch(f'/api/config/bus-maps/{onibus.id}/', {
            'bus_class': 'Executivo', 'attractions': ['Ar-condicionado'],
            'rows': [{'deck': 1, 'order': 0, 'left_seats': 2, 'right_seats': 2,
                      'left_labels': ['1', '2'], 'right_labels': ['3', '4']}],
        }, format='json')
        self.assertEqual(r.status_code, 200, r.content[:300])
        onibus.refresh_from_db()
        self.assertEqual(onibus.bus_class, 'Executivo')
        self.assertEqual(onibus.attractions, ['Ar-condicionado'])
        self.assertEqual(onibus.rows.count(), 1)

    def test_foto_entra_por_endpoint_proprio_e_sai_na_ficha(self):
        onibus = BusMap.objects.create(key='foto', label='Ônibus com foto')
        r = self.client.post('/api/config/bus-media/',
                             {'bus_map': onibus.id, 'file': _imagem_png()}, format='multipart')
        self.assertEqual(r.status_code, 201, r.content[:300])
        media_id = r.json()['id']
        self.assertEqual(r.json()['kind'], 'image')

        ficha = self.client.get(f'/api/config/bus-maps/{onibus.id}/').json()
        self.assertEqual([m['id'] for m in ficha['media']], [media_id])
        self.assertTrue(ficha['media'][0]['url'])

        # Excluir é soft-delete (como no navio): some da ficha, mas dá para restaurar.
        self.assertEqual(self.client.delete(f'/api/config/bus-media/{media_id}/').status_code, 204)
        self.assertEqual(self.client.get(f'/api/config/bus-maps/{onibus.id}/').json()['media'], [])
        self.assertTrue(BusMapMedia.objects.get(id=media_id).is_deleted)
        self.assertEqual(self.client.post(f'/api/config/bus-media/{media_id}/restore/').status_code, 200)
        self.assertFalse(BusMapMedia.objects.get(id=media_id).is_deleted)
