"""A LÂMINA PROMOCIONAL TOMA O LUGAR DA PADRÃO — e devolve sozinha no fim.

Promover um roteiro era arrastar a lâmina nova para o topo e, terminada a
campanha, lembrar de arrastar a antiga de volta. Quem esquecesse deixava a
promoção vencida no ar — e quem via era a agência, na galeria da operadora.
"""
from datetime import date, timedelta

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.utils import timezone

from itineraries.models import Itinerary, ItineraryImage
from itineraries.laminaDoRoteiro import lamina_que_vale, promocao_no_prazo


def _img(**kw):
    return ItineraryImage(**kw)


class RegraDaLaminaTests(TestCase):
    """A regra pura: quem vale hoje."""

    def setUp(self):
        self.hoje = date(2026, 9, 10)

    def test_sem_promocao_vale_a_padrao(self):
        laminas = [_img(id=2, order=1), _img(id=1, order=0)]
        self.assertEqual(lamina_que_vale(laminas, self.hoje).id, 1)

    def test_promocao_no_prazo_ganha_da_padrao(self):
        padrao = _img(id=1, order=0)
        promo = _img(id=2, order=5, promo_until=date(2026, 9, 22))
        self.assertEqual(lamina_que_vale([padrao, promo], self.hoje).id, 2)

    def test_o_ULTIMO_dia_ainda_conta(self):
        promo = _img(id=2, order=5, promo_until=self.hoje)
        self.assertTrue(promocao_no_prazo(promo, self.hoje))
        self.assertEqual(lamina_que_vale([_img(id=1, order=0), promo], self.hoje).id, 2)

    def test_promocao_vencida_some_e_a_padrao_volta(self):
        promo = _img(id=2, order=5, promo_until=self.hoje - timedelta(days=1))
        self.assertFalse(promocao_no_prazo(promo, self.hoje))
        self.assertEqual(lamina_que_vale([_img(id=1, order=0), promo], self.hoje).id, 1)

    def test_entre_duas_promocoes_vale_a_que_TERMINA_primeiro(self):
        """É a campanha que está fechando; quando ela acabar, a seguinte assume
        sozinha — uma fila de promoções que anda no calendário."""
        cedo  = _img(id=2, order=9, promo_until=date(2026, 9, 22))
        tarde = _img(id=3, order=1, promo_until=date(2026, 11, 30))
        self.assertEqual(lamina_que_vale([cedo, tarde, _img(id=1, order=0)], self.hoje).id, 2)
        # Passado o dia 22, a de novembro assume — sem ninguém mexer em nada.
        self.assertEqual(lamina_que_vale([cedo, tarde, _img(id=1, order=0)], date(2026, 9, 23)).id, 3)

    def test_roteiro_sem_lamina_nenhuma(self):
        self.assertIsNone(lamina_que_vale([], self.hoje))
        self.assertIsNone(lamina_que_vale(None, self.hoje))

    def test_a_regra_aceita_dicionario_tambem(self):
        """O front manda a lista serializada; a foto publicada também é dict."""
        laminas = [{'id': 1, 'order': 0}, {'id': 2, 'order': 1, 'promo_until': '2026-09-22'}]
        self.assertEqual(lamina_que_vale(laminas, self.hoje)['id'], 2)


class GaleriaDaOperadoraTests(TestCase):
    """Ponta a ponta: é a lâmina que vale que a agência vê e baixa."""

    def setUp(self):
        User = get_user_model()
        self.admin = User.objects.create_superuser('lam', 'lam@x.com', 'x')
        self.it = Itinerary.objects.create(name='ZZ Promo', is_published=True, status='ativo',
                                           end_date=timezone.localdate() + timedelta(days=90))
        self.padrao = self._lamina('padrao.jpg', order=0)
        self.promo = self._lamina('promo.jpg', order=1)

    def _lamina(self, nome, order, promo_until=None):
        return ItineraryImage.objects.create(
            itinerary=self.it, kind='blocking', order=order, promo_until=promo_until,
            image=SimpleUploadedFile(nome, b'x', content_type='image/jpeg'))

    def _visiveis(self):
        from itineraries.views import GalleryImageViewSet
        qs = GalleryImageViewSet._operadora_restrict(ItineraryImage.objects.all())
        return sorted(qs.values_list('id', flat=True))

    def test_sem_promocao_a_agencia_ve_a_padrao(self):
        self.assertEqual(self._visiveis(), [self.padrao.id])

    def test_com_promocao_no_prazo_a_agencia_ve_SO_a_promocional(self):
        self.promo.promo_until = timezone.localdate() + timedelta(days=12)
        self.promo.save(update_fields=['promo_until'])
        self.assertEqual(self._visiveis(), [self.promo.id],
                         'a padrão tem de sumir enquanto a promoção vale')

    def test_promocao_vencida_nao_aparece_e_a_padrao_volta(self):
        self.promo.promo_until = timezone.localdate() - timedelta(days=1)
        self.promo.save(update_fields=['promo_until'])
        self.assertEqual(self._visiveis(), [self.padrao.id])

    def test_o_dia_do_fim_ainda_e_da_promocao(self):
        self.promo.promo_until = timezone.localdate()
        self.promo.save(update_fields=['promo_until'])
        self.assertEqual(self._visiveis(), [self.promo.id])

    def test_continua_UMA_lamina_por_roteiro(self):
        outra = self._lamina('outra.jpg', order=2, promo_until=timezone.localdate() + timedelta(days=30))
        self.promo.promo_until = timezone.localdate() + timedelta(days=5)
        self.promo.save(update_fields=['promo_until'])
        self.assertEqual(self._visiveis(), [self.promo.id], 'duas promoções válidas: vale a que fecha antes')
        self.assertNotIn(outra.id, self._visiveis())


class ApiDaPromocaoTests(TestCase):
    """Marcar e desmarcar a promoção pela tela (PATCH .../images/{id}/meta/)."""

    def setUp(self):
        User = get_user_model()
        self.admin = User.objects.create_superuser('promo', 'promo@x.com', 'x')
        self.client.force_login(self.admin)
        self.it = Itinerary.objects.create(name='ZZ Promo API')
        self.img = ItineraryImage.objects.create(
            itinerary=self.it, kind='blocking', order=0,
            image=SimpleUploadedFile('l.jpg', b'x', content_type='image/jpeg'))

    def _patch(self, valor):
        return self.client.patch(f'/api/itineraries/{self.it.id}/images/{self.img.id}/meta/',
                                 data={'promo_until': valor}, content_type='application/json')

    def test_marca_a_data(self):
        r = self._patch('2026-09-22')
        self.assertEqual(r.status_code, 200, r.content[:300])
        self.img.refresh_from_db()
        self.assertEqual(self.img.promo_until, date(2026, 9, 22))
        self.assertEqual(r.json()['promo_until'], '2026-09-22')

    def test_desmarca_com_vazio(self):
        self.img.promo_until = date(2026, 9, 22)
        self.img.save(update_fields=['promo_until'])
        self.assertEqual(self._patch(None).status_code, 200)
        self.img.refresh_from_db()
        self.assertIsNone(self.img.promo_until)

    def test_data_invalida_e_RECUSADA(self):
        """Virar "sem promoção" em silêncio tiraria a lâmina do ar sem motivo."""
        r = self._patch('22/09/2026')
        self.assertEqual(r.status_code, 400)
        self.assertIn('promo_until', r.json())
        self.img.refresh_from_db()
        self.assertIsNone(self.img.promo_until)
