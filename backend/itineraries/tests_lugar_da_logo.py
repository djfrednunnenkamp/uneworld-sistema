"""O LUGAR DA LOGO DA AGÊNCIA NA LÂMINA.

Pedido do Fred (02/10/2026): *"quando eu enviar uma lâmina, abre uma página pra
eu posicionar um quadrado — é onde a logo da agência vai ficar. Daí eu gero a
lâmina com a logo da agência que eu escolher, e isso também vai ser usado no
site"*.

A lâmina guarda o LUGAR, nunca a logo: a mesma arte serve a duzentas agências, e
gravar uma imagem por agência seria duzentos arquivos para manter — um deles
sempre desatualizado no dia em que a agência trocasse de marca. Quem compõe é
quem entrega (hoje o download, amanhã o site).

O que estes testes guardam é o que chega do navegador. O retângulo é escrito com
o mouse, em frações de uma prévia reduzida, e um valor torto não pode ser motivo
para a lâmina não salvar: o que não faz sentido vira `{}` — "esta lâmina não tem
lugar de logo" —, que é o estado da maioria delas.
"""
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APITestCase

from itineraries.models import Itinerary, ItineraryImage
from users_api.models import UserPermissions

PNG = (b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00'
       b'\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82')


class LugarDaLogoTest(APITestCase):
    def setUp(self):
        u = User.objects.create_user('editor', 'e@x.com', 'pw12345678')
        p, _ = UserPermissions.objects.get_or_create(user=u)
        p.roteiros_edit = True
        p.save()
        self.client.force_authenticate(u)
        self.it = Itinerary.objects.create(name='China', base_currency='USD')
        self.lamina = ItineraryImage.objects.create(
            itinerary=self.it, kind='blocking',
            image=SimpleUploadedFile('lamina.png', PNG, content_type='image/png'))

    def marcar(self, slot):
        return self.client.patch(
            f'/api/itineraries/{self.it.id}/images/{self.lamina.id}/meta/',
            {'logo_slot': slot}, format='json')

    def guardado(self):
        self.lamina.refresh_from_db()
        return self.lamina.logo_slot

    def test_a_lamina_nasce_sem_lugar_de_logo(self):
        """E isso não é falta de preenchimento: é o estado normal dela."""
        self.assertEqual(self.guardado(), {})

    def test_o_retangulo_marcado_fica_guardado(self):
        r = self.marcar({'x': 0.38, 'y': 0.86, 'w': 0.24, 'h': 0.1})
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(self.guardado(), {'x': 0.38, 'y': 0.86, 'w': 0.24, 'h': 0.1})
        # E volta na resposta, para a tela não precisar recarregar o roteiro.
        self.assertEqual(r.json()['logo_slot']['w'], 0.24)

    def test_o_que_passa_da_borda_e_aparado_em_vez_de_recusado(self):
        """Arrastar até encostar na beirada é gesto comum; perder a marcação por
        causa de um centésimo seria castigo por mira boa."""
        self.marcar({'x': 0.9, 'y': 0.9, 'w': 0.5, 'h': 0.5})
        self.assertEqual(self.guardado(), {'x': 0.9, 'y': 0.9, 'w': 0.1, 'h': 0.1})

    def test_retangulo_sem_sentido_vira_sem_lugar(self):
        """Nenhum destes pode derrubar o salvamento da lâmina."""
        for torto in [
            {'x': 0.2, 'y': 0.2, 'w': 0, 'h': 0.2},          # sem área
            {'x': 1.5, 'y': 0.2, 'w': 0.2, 'h': 0.2},        # começa fora da arte
            {'x': -0.2, 'y': 0.2, 'w': 0.2, 'h': 0.2},       # fração negativa
            {'x': 'meio', 'y': 0.2, 'w': 0.2, 'h': 0.2},     # texto no lugar de número
            {'x': 0.2, 'y': 0.2},                            # faltando lados
            'qualquer coisa', [1, 2, 3], None, {},
        ]:
            r = self.marcar(torto)
            self.assertEqual(r.status_code, 200, f'{torto} derrubou o salvamento')
            self.assertEqual(self.guardado(), {}, f'{torto} virou lugar de logo')

    def test_tirar_o_lugar_depois_de_marcado(self):
        self.marcar({'x': 0.3, 'y': 0.8, 'w': 0.3, 'h': 0.1})
        self.assertNotEqual(self.guardado(), {})
        self.marcar({})
        self.assertEqual(self.guardado(), {})

    def test_mexer_no_lugar_nao_mexe_no_resto_da_lamina(self):
        """O PATCH é de um campo só: legenda, tipo e geo não podem ir junto."""
        self.lamina.caption = 'Promoção de março'
        self.lamina.subject_type = 'lamina'
        self.lamina.save()
        self.marcar({'x': 0.1, 'y': 0.1, 'w': 0.2, 'h': 0.2})
        self.lamina.refresh_from_db()
        self.assertEqual(self.lamina.caption, 'Promoção de março')
        self.assertEqual(self.lamina.subject_type, 'lamina')
