"""AGENDA DOS ANEXOS — o que está no ar: FIXAS + PROMOÇÕES, peças independentes.

Promover um roteiro era arrastar a lâmina nova para o topo e, terminada a
campanha, lembrar de arrastar a antiga de volta. Depois virou uma janela gravada
na própria lâmina — uma promoção por lâmina, sem reutilizar. Desde 14/09/2026:

  · cada anexo tem a chave FIXA (no ar sempre) ou fica GUARDADO;
  · PROMOÇÃO é um cadastro próprio, com vários anexos, e o mesmo anexo pode
    estar em várias promoções;
  · a promoção no ar pode esconder as fixas (lâminas e/ou vídeos).
"""
from datetime import date, timedelta

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.utils import timezone

from itineraries.models import Itinerary, ItineraryImage, ItineraryPromotion
from itineraries.laminaDoRoteiro import no_ar, lamina_que_vale, promocao_no_ar, ids_no_ar


def _img(**kw):
    kw.setdefault('kind', 'blocking')
    return ItineraryImage(**kw)


def _promo(ids, **kw):
    "Promoção em dict (o formato serializado/foto publicada)."
    return {'image_ids': ids, 'hides_laminas': True, 'hides_videos': False, 'starts_on': None, 'ends_on': None, **kw}


class RegraDoDiaTests(TestCase):
    """A regra pura."""

    def setUp(self):
        self.hoje = date(2026, 9, 15)
        self.fixa = _img(id=1, order=0)
        self.l2 = _img(id=2, order=1, is_fixed=False)
        self.l3 = _img(id=3, order=2, is_fixed=False)

    def ids(self, anexos, promos, kind='blocking', dia=None):
        return [a.id for a in no_ar(anexos, promos, kind, dia or self.hoje)]

    def test_sem_promocao_ficam_as_fixas_e_as_guardadas_nao(self):
        self.assertEqual(self.ids([self.l3, self.fixa, self.l2], []), [1])

    def test_promocao_com_duas_laminas_esconde_a_fixa_e_ela_VOLTA(self):
        """O caso do Fred."""
        bf = _promo([2, 3], starts_on='2026-09-10', ends_on='2026-09-20')
        anexos = [self.fixa, self.l2, self.l3]
        self.assertEqual(self.ids(anexos, [bf], dia=date(2026, 9, 9)), [1])
        self.assertEqual(self.ids(anexos, [bf], dia=date(2026, 9, 15)), [2, 3])
        self.assertEqual(self.ids(anexos, [bf], dia=date(2026, 9, 21)), [1])

    def test_promocao_que_so_SOMA(self):
        extra = _promo([2], ends_on='2026-09-30', hides_laminas=False)
        self.assertEqual(self.ids([self.fixa, self.l2], [extra]), [1, 2])

    def test_a_mesma_lamina_em_DUAS_promocoes(self):
        """Reutilizar: a lâmina 2 está na Black Friday e no Natal."""
        bf = _promo([2], starts_on='2026-09-10', ends_on='2026-09-20')
        natal = _promo([2, 3], starts_on='2026-12-20', ends_on='2026-12-26')
        anexos = [self.fixa, self.l2, self.l3]
        self.assertEqual(self.ids(anexos, [bf, natal], dia=date(2026, 9, 15)), [2])
        self.assertEqual(self.ids(anexos, [bf, natal], dia=date(2026, 10, 1)), [1])
        self.assertEqual(self.ids(anexos, [bf, natal], dia=date(2026, 12, 24)), [2, 3])

    def test_lamina_de_promocao_que_vira_FIXA(self):
        bf = _promo([2], starts_on='2026-09-10', ends_on='2026-09-12')
        self.l2.is_fixed = True
        self.assertEqual(self.ids([self.fixa, self.l2], [bf], dia=date(2026, 9, 30)), [1, 2])

    def test_fixa_dentro_da_promocao_continua_no_ar(self):
        bf = _promo([1, 2], ends_on='2026-09-30')
        self.assertEqual(self.ids([self.fixa, self.l2], [bf]), [1, 2])

    def test_promocao_de_video_pode_esconder_as_laminas_fixas(self):
        video = _img(id=9, kind='video', order=5, is_fixed=False)
        promo = _promo([9], ends_on='2026-09-30', hides_laminas=True, hides_videos=True)
        self.assertEqual(self.ids([self.fixa, video], [promo]), [])
        self.assertEqual(self.ids([self.fixa, video], [promo], 'video'), [9])

    def test_videos_fixos_ficam_se_a_promocao_nao_pede(self):
        v = _img(id=8, kind='video', order=0)
        self.assertEqual(self.ids([v, self.l2], [_promo([2], ends_on='2026-09-30')], 'video'), [8])

    def test_promocao_VAZIA_nao_esconde_nada(self):
        self.assertEqual(self.ids([self.fixa], [_promo([], ends_on='2026-09-30')]), [1])

    def test_prazo_da_promocao(self):
        self.assertTrue(promocao_no_ar(_promo([1]), self.hoje), 'sem datas: no ar até alguém tirar')
        self.assertTrue(promocao_no_ar(_promo([1], ends_on='2026-09-15'), self.hoje), 'o último dia conta')
        self.assertFalse(promocao_no_ar(_promo([1], ends_on='2026-09-14'), self.hoje))
        self.assertFalse(promocao_no_ar(_promo([1], starts_on='2026-09-16'), self.hoje))

    def test_tudo_guardado_e_sem_promocao_nao_tem_cartaz(self):
        self.assertEqual(self.ids([self.l2, self.l3], []), [])
        self.assertIsNone(lamina_que_vale([self.l2], []))

    def test_dicionario_sem_is_fixed_conta_como_fixo(self):
        """Foto publicada antiga (sem a chave)."""
        self.assertEqual([a['id'] for a in no_ar([{'id': 1, 'order': 0}], [], 'blocking', self.hoje)], [1])


class GaleriaDaOperadoraTests(TestCase):
    """Ponta a ponta: é o que está no ar que a agência vê e baixa."""

    def setUp(self):
        self.it = Itinerary.objects.create(name='ZZ Promo', is_published=True, status='ativo',
                                           end_date=timezone.localdate() + timedelta(days=90))
        self.fixa = self._anexo('fixa.jpg', order=0)
        self.l2 = self._anexo('l2.jpg', order=1, is_fixed=False)
        self.l3 = self._anexo('l3.jpg', order=2, is_fixed=False)

    def _anexo(self, nome, order, kind='blocking', is_fixed=True, itinerary=None):
        return ItineraryImage.objects.create(itinerary=itinerary or self.it, kind=kind, order=order, is_fixed=is_fixed,
                                             image=SimpleUploadedFile(nome, b'x'))

    def _promo(self, imagens, de=-1, ate=5, itinerary=None, **kw):
        hoje = timezone.localdate()
        p = ItineraryPromotion.objects.create(itinerary=itinerary or self.it,
                                              starts_on=None if de is None else hoje + timedelta(days=de),
                                              ends_on=None if ate is None else hoje + timedelta(days=ate), **kw)
        p.images.set(imagens)
        return p

    def _visiveis(self):
        from itineraries.views import GalleryImageViewSet
        qs = GalleryImageViewSet._operadora_restrict(ItineraryImage.objects.all())
        return sorted(qs.values_list('id', flat=True))

    def confere_com_a_regra(self):
        "A conta em SQL e a conta em Python têm de dar o mesmo."
        self.assertEqual(self._visiveis(), sorted(ids_no_ar(self.it)))

    def test_sem_promocao_so_a_fixa(self):
        self.assertEqual(self._visiveis(), [self.fixa.id])
        self.confere_com_a_regra()

    def test_promocao_no_ar_com_duas_laminas_esconde_a_fixa(self):
        self._promo([self.l2, self.l3])
        self.assertEqual(self._visiveis(), sorted([self.l2.id, self.l3.id]))
        self.confere_com_a_regra()

    def test_promocao_vencida_ou_futura_nao_troca(self):
        self._promo([self.l2], de=-10, ate=-1)
        self._promo([self.l3], de=3, ate=9)
        self.assertEqual(self._visiveis(), [self.fixa.id])
        self.confere_com_a_regra()

    def test_o_dia_do_fim_ainda_conta(self):
        self._promo([self.l2], de=None, ate=0)
        self.assertEqual(self._visiveis(), [self.l2.id])

    def test_promocao_que_so_soma(self):
        self._promo([self.l2], hides_laminas=False)
        self.assertEqual(self._visiveis(), sorted([self.fixa.id, self.l2.id]))
        self.confere_com_a_regra()

    def test_mesma_lamina_em_duas_promocoes_no_ar_aparece_uma_vez(self):
        self._promo([self.l2])
        self._promo([self.l2, self.l3], hides_laminas=False)
        self.assertEqual(self._visiveis(), sorted([self.l2.id, self.l3.id]))
        self.confere_com_a_regra()

    def test_promocao_vazia_nao_esconde(self):
        self._promo([])
        self.assertEqual(self._visiveis(), [self.fixa.id])

    def test_promocao_de_video_escondendo_laminas(self):
        video = self._anexo('v.mp4', order=5, kind='video', is_fixed=False)
        self._promo([video], hides_laminas=True, hides_videos=True)
        self.assertEqual(self._visiveis(), [])
        self.confere_com_a_regra()

    def test_cada_roteiro_tem_a_propria_agenda(self):
        outro = Itinerary.objects.create(name='ZZ Outro', is_published=True, status='ativo',
                                         end_date=timezone.localdate() + timedelta(days=90))
        dele = self._anexo('d.jpg', order=0, itinerary=outro)
        self._promo([self.l2])
        self.assertEqual(self._visiveis(), sorted([self.l2.id, dele.id]))


class ApiDaAgendaTests(TestCase):
    """PUT .../promotions/agenda/ — a agenda inteira gravada de uma vez."""

    def setUp(self):
        User = get_user_model()
        self.admin = User.objects.create_superuser('agenda', 'agenda@x.com', 'x')
        self.client.force_login(self.admin)
        self.it = Itinerary.objects.create(name='ZZ Agenda')
        mk = lambda kind, nome, order: ItineraryImage.objects.create(  # noqa: E731
            itinerary=self.it, kind=kind, order=order, image=SimpleUploadedFile(nome, b'x'))
        self.lamina = mk('blocking', 'l.jpg', 0)
        self.lamina2 = mk('blocking', 'l2.jpg', 1)
        self.video = mk('video', 'v.mp4', 2)
        self.capa = mk('cover', 'c.jpg', 0)

    def _put(self, promotions, fixed=None):
        return self.client.put(f'/api/itineraries/{self.it.id}/promotions/agenda/',
                               data={'promotions': promotions, 'fixed': fixed or {}}, content_type='application/json')

    def test_cria_promocao_com_lamina_e_video_e_desliga_fixa(self):
        r = self._put([{'name': ' Black Friday ', 'starts_on': '2026-11-20', 'ends_on': '2026-11-30',
                        'hides_laminas': True, 'hides_videos': False, 'image_ids': [self.lamina2.id, self.video.id]}],
                      fixed={str(self.lamina2.id): False})
        self.assertEqual(r.status_code, 200, r.content[:300])
        p = ItineraryPromotion.objects.get(itinerary=self.it)
        self.assertEqual((p.name, p.starts_on, p.ends_on), ('Black Friday', date(2026, 11, 20), date(2026, 11, 30)))
        self.assertEqual(sorted(p.images.values_list('id', flat=True)), sorted([self.lamina2.id, self.video.id]))
        self.lamina2.refresh_from_db()
        self.assertFalse(self.lamina2.is_fixed)
        self.assertEqual(r.json()['promotions'][0]['image_ids'], sorted([self.lamina2.id, self.video.id]))

    def test_REUTILIZAR_a_mesma_lamina_em_duas_promocoes(self):
        r = self._put([{'name': 'BF', 'ends_on': '2026-11-30', 'image_ids': [self.lamina2.id]},
                       {'name': 'Natal', 'starts_on': '2026-12-20', 'image_ids': [self.lamina2.id]}])
        self.assertEqual(r.status_code, 200, r.content[:300])
        self.assertEqual(self.lamina2.promotions.count(), 2)

    def test_editar_e_apagar_pela_lista(self):
        r = self._put([{'name': 'A', 'image_ids': [self.lamina.id]}, {'name': 'B', 'image_ids': [self.video.id]}])
        a, b = r.json()['promotions']
        r = self._put([{**a, 'name': 'A2', 'image_ids': [self.lamina.id, self.lamina2.id]}])
        self.assertEqual(r.status_code, 200)
        self.assertEqual(list(ItineraryPromotion.objects.filter(itinerary=self.it).values_list('name', flat=True)), ['A2'])
        self.assertFalse(ItineraryPromotion.objects.filter(id=b['id']).exists())

    def test_TUDO_OU_NADA(self):
        r = self._put([{'name': 'ok', 'image_ids': [self.lamina.id]},
                       {'name': 'ruim', 'starts_on': '2026-10-20', 'ends_on': '2026-10-02', 'image_ids': [self.video.id]}],
                      fixed={str(self.lamina.id): False})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json()['index'], 1)
        self.assertFalse(ItineraryPromotion.objects.exists())
        self.lamina.refresh_from_db()
        self.assertTrue(self.lamina.is_fixed)

    def test_so_anexos_entram(self):
        self.assertEqual(self._put([{'image_ids': [self.capa.id]}]).status_code, 400)
        self.assertEqual(self._put([], fixed={str(self.capa.id): False}).status_code, 400)

    def test_quem_so_edita_videos(self):
        from users_api.models import UserPermissions
        User = get_user_model()
        u = User.objects.create_user('so_videos', 'sv@x.com', 'x')
        perms, _ = UserPermissions.objects.get_or_create(user=u)
        perms.roteiros_view = perms.roteiros_open = perms.roteiros_videos_edit = True
        perms.save()
        self.client.force_login(u)
        self.assertEqual(self._put([{'image_ids': [self.lamina.id], 'hides_laminas': False}]).status_code, 403)
        self.assertEqual(self._put([{'image_ids': [self.video.id], 'hides_laminas': True}]).status_code, 403,
                         'esconder as lâminas fixas é mexer nas lâminas')
        self.assertEqual(self._put([], fixed={str(self.lamina.id): False}).status_code, 403)
        r = self._put([{'image_ids': [self.video.id], 'hides_laminas': False, 'hides_videos': True}],
                      fixed={str(self.video.id): False})
        self.assertEqual(r.status_code, 200, r.content[:300])

    def test_duplicar_o_roteiro_leva_as_promocoes(self):
        self._put([{'name': 'BF', 'ends_on': '2026-11-30', 'image_ids': [self.lamina2.id, self.video.id]}])
        r = self.client.post(f'/api/itineraries/{self.it.id}/duplicate/', data={'name': 'ZZ Cópia'}, content_type='application/json')
        self.assertIn(r.status_code, (200, 201), r.content[:300])
        copia = Itinerary.objects.exclude(pk=self.it.pk).get(name='ZZ Cópia')
        p = copia.promotions.get()
        self.assertEqual(p.name, 'BF')
        self.assertEqual(p.images.count(), 2)
        self.assertTrue(all(im.itinerary_id == copia.id for im in p.images.all()))


class MigracaoDasPromocoesTests(TestCase):
    """A 0156 converte o modelo antigo (janela na própria lâmina)."""

    def test_grupos_viram_promocoes_e_quem_estava_nelas_deixa_de_ser_fixo(self):
        from importlib import import_module
        from django.apps import apps
        mig = import_module('itineraries.migrations.0156_promocao_vira_cadastro')
        it = Itinerary.objects.create(name='ZZ Mig')
        mk = lambda nome, **kw: ItineraryImage.objects.create(itinerary=it, kind='blocking', image=SimpleUploadedFile(nome, b'x'), **kw)  # noqa: E731
        fixa = mk('f.jpg')
        a = mk('a.jpg', promo_from=date(2026, 10, 1), promo_until=date(2026, 10, 5), promo_label='Out')
        b = mk('b.jpg', promo_from=date(2026, 10, 1), promo_until=date(2026, 10, 5), promo_label='Out')
        c = mk('c.jpg', promo_until=date(2026, 9, 1))
        mig.promocoes_viram_cadastro(apps, None)
        promos = list(it.promotions.order_by('order'))
        self.assertEqual(len(promos), 2)
        out = next(p for p in promos if p.name == 'Out')
        self.assertEqual(sorted(out.images.values_list('id', flat=True)), sorted([a.id, b.id]))
        for img, fixo in ((fixa, True), (a, False), (b, False), (c, False)):
            img.refresh_from_db()
            self.assertEqual(img.is_fixed, fixo)
