"""BAIXAR UM ITEM DA GALERIA PELO ID — e por que a LÂMINA não baixava.

Fred (02/10/2026): *"tentando baixar a imagem e não tá me deixando; ele acha que
é um vídeo essa imagem"*. O aviso na tela falava de vídeo, mas o problema era
outro e estava aqui: o `get_queryset` da galeria desenha a LISTAGEM — a aba
aberta, a busca, a cor — e a listagem **esconde lâminas por padrão**. Como o DRF
usa o mesmo queryset no `get_object()`, pedir UMA lâmina pelo id caía em 404:
"não aparece nesta aba" virava "não existe".

É a armadilha já conhecida do `get_queryset` fatiado. A regra que estes testes
guardam: **filtro de listagem fica na listagem; filtro de PERMISSÃO vale sempre.**
"""
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APITestCase

from itineraries.models import Itinerary, ItineraryImage
from users_api.models import UserPermissions

PNG = (b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00'
       b'\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82')


class BaixarItemDaGaleriaTest(APITestCase):
    def setUp(self):
        self.it = Itinerary.objects.create(name='China', base_currency='USD')
        self.lamina = ItineraryImage.objects.create(
            itinerary=self.it, kind='blocking',
            image=SimpleUploadedFile('lamina.png', PNG, content_type='image/png'))
        self.foto = ItineraryImage.objects.create(
            itinerary=self.it, kind='gallery',
            image=SimpleUploadedFile('foto.png', PNG, content_type='image/png'))

    def entrar(self, **perms):
        u = User.objects.create_user(f'u{len(perms)}{id(perms)}', 'e@x.com', 'pw12345678')
        p, _ = UserPermissions.objects.get_or_create(user=u)
        for k, v in perms.items():
            setattr(p, k, v)
        p.save()
        self.client.force_authenticate(u)
        return u

    def baixar(self, img):
        return self.client.get(f'/api/itineraries/gallery/{img.id}/download/')

    def test_a_lamina_baixa_pelo_id(self):
        """O caso do Fred: a aba esconde lâminas, mas quem pede uma pelo id sabe
        muito bem qual quer — e o arquivo está ali."""
        self.entrar(gallery_view=True)
        r = self.baixar(self.lamina)
        # (a resposta é um FileResponse: não se lê `.content`, e nem é preciso)
        self.assertEqual(r.status_code, 200)
        self.assertIn('attachment', r['Content-Disposition'])

    def test_a_foto_continua_baixando(self):
        self.entrar(gallery_view=True)
        self.assertEqual(self.baixar(self.foto).status_code, 200)

    def test_a_listagem_continua_escondendo_lamina(self):
        """O conserto é no `get_object()`, não na aba: a listagem sem filtro
        nenhum continua sem lâmina (quem as quer pede `?kind=blocking`)."""
        self.entrar(gallery_view=True)
        ids = [i['id'] for i in self.client.get('/api/itineraries/gallery/').json()['results']]
        self.assertIn(self.foto.id, ids)
        self.assertNotIn(self.lamina.id, ids)
        so_laminas = self.client.get('/api/itineraries/gallery/?kind=blocking').json()['results']
        self.assertEqual([i['id'] for i in so_laminas], [self.lamina.id])

    def test_quem_nao_pode_ver_lamina_nao_baixa_lamina(self):
        """A regra de PERMISSÃO não é filtro de aba: ela continua valendo quando
        se pede o item pelo id — senão o conserto acima abriria uma porta."""
        self.entrar(gallery_view_images=True)
        self.assertEqual(self.baixar(self.lamina).status_code, 404)
        self.assertEqual(self.baixar(self.foto).status_code, 200)
