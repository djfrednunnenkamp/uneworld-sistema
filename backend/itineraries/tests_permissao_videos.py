"""Permissões restritas do card Anexos: só lâminas / só vídeos.

`roteiros_laminas_edit` libera mexer SÓ nas lâminas (kind='blocking');
`roteiros_videos_edit` é a mesma ideia para os vídeos dos anexos (kind='video').
Quem tem só uma delas não toca no resto do roteiro — nem no outro kind do mesmo
card. As duas juntas liberam o card inteiro; `roteiros_edit` libera tudo.
"""
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APITestCase

from users_api.models import UserPermissions
from itineraries.models import Itinerary, ItineraryImage

PNG_1PX = (
    b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00'
    b'\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00'
    b'\x00\x00IEND\xaeB`\x82'
)


class PermissaoRestritaDosAnexosTest(APITestCase):
    def setUp(self):
        self.it = Itinerary.objects.create(name='Cancún', base_currency='USD')
        self.video = ItineraryImage.objects.create(itinerary=self.it, kind='video', order=0,
                                                  image=SimpleUploadedFile('v.mp4', b'x', content_type='video/mp4'))
        self.lamina = ItineraryImage.objects.create(itinerary=self.it, kind='blocking', order=1,
                                                   image=SimpleUploadedFile('l.png', PNG_1PX, content_type='image/png'))
        self.capa = ItineraryImage.objects.create(itinerary=self.it, kind='cover', order=0,
                                                 image=SimpleUploadedFile('c.png', PNG_1PX, content_type='image/png'))

    def entrar(self, **perms):
        u = User.objects.create_user(username='restrito', email='r@x.com', password='pw12345678')
        p, _ = UserPermissions.objects.get_or_create(user=u)
        p.roteiros_view = True
        p.roteiros_open = True
        for k, v in perms.items():
            setattr(p, k, v)
        p.save()
        self.client.force_authenticate(u)

    def url(self, sufixo=''):
        return f'/api/itineraries/{self.it.id}/images/{sufixo}'

    def enviar(self, kind):
        return self.client.post(self.url(), {'image': SimpleUploadedFile('f.png', PNG_1PX, content_type='image/png'),
                                             'kind': kind}, format='multipart')

    # ── Só vídeos ────────────────────────────────────────────────────────────
    def test_so_videos_mexe_no_video(self):
        self.entrar(roteiros_videos_edit=True)
        r = self.client.patch(self.url(f'{self.video.id}/meta/'), {'caption': 'Tour'}, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(self.client.delete(self.url(f'{self.video.id}/') + '?scope=roteiro').status_code, 204)

    def test_so_videos_nao_mexe_na_lamina_nem_no_resto(self):
        self.entrar(roteiros_videos_edit=True)
        self.assertEqual(self.enviar('blocking').status_code, 403)
        self.assertEqual(self.enviar('cover').status_code, 403)
        self.assertEqual(self.client.delete(self.url(f'{self.lamina.id}/')).status_code, 403)
        self.assertEqual(self.client.patch(self.url(f'{self.capa.id}/meta/'), {'caption': 'x'}, format='json').status_code, 403)
        r = self.client.post(self.url(f'{self.video.id}/kind/'), {'kind': 'gallery'}, format='json')
        self.assertEqual(r.status_code, 403)   # tirar o vídeo dos anexos é mexer na galeria

    def test_so_videos_reordena_so_os_videos(self):
        self.entrar(roteiros_videos_edit=True)
        r = self.client.post(self.url('reorder/'), {'order': [self.lamina.id, self.capa.id, self.video.id]}, format='json')
        self.assertEqual(r.status_code, 204)
        self.video.refresh_from_db(); self.lamina.refresh_from_db(); self.capa.refresh_from_db()
        self.assertEqual(self.video.order, 2)
        self.assertEqual((self.lamina.order, self.capa.order), (1, 0))   # intocadas

    def test_so_videos_nao_edita_o_roteiro(self):
        self.entrar(roteiros_videos_edit=True)
        r = self.client.patch(f'/api/itineraries/{self.it.id}/', {'name': 'Outro'}, format='json')
        self.assertEqual(r.status_code, 403)

    # ── Só lâminas continua como era ─────────────────────────────────────────
    def test_so_laminas_nao_mexe_no_video(self):
        self.entrar(roteiros_laminas_edit=True)
        self.assertEqual(self.enviar('blocking').status_code, 201)
        self.assertEqual(self.client.delete(self.url(f'{self.video.id}/')).status_code, 403)

    # ── As duas juntas: o card Anexos inteiro, e só ele ──────────────────────
    def test_as_duas_liberam_os_anexos_e_nada_mais(self):
        self.entrar(roteiros_laminas_edit=True, roteiros_videos_edit=True)
        self.assertEqual(self.client.patch(self.url(f'{self.video.id}/meta/'), {'caption': 'a'}, format='json').status_code, 200)
        self.assertEqual(self.client.patch(self.url(f'{self.lamina.id}/meta/'), {'caption': 'b'}, format='json').status_code, 200)
        self.assertEqual(self.enviar('cover').status_code, 403)
