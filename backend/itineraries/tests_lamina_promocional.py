"""A LÂMINA PROMOCIONAL TOMA O LUGAR DA PADRÃO — e devolve sozinha no fim.

(Desde 14/09/2026 a regra é a da AGENDA dos anexos — `laminaDoRoteiro.no_ar`:
o período põe no ar TODAS as suas lâminas, e fora dele valem todas as de Sempre.)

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
from itineraries.laminaDoRoteiro import lamina_que_vale, no_ar, promocao_no_prazo, janela_da_promocao, tem_promocao


def _img(**kw):
    kw.setdefault('kind', 'blocking')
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

    def test_entre_duas_promocoes_valendo_ganha_a_MAIS_ACIMA_na_lista(self):
        """Uma regra só para aprender: a lista manda. Quem quiser trocar a
        prioridade arrasta o card — o mesmo gesto que escolhe a padrão."""
        emcima = _img(id=3, order=1, promo_until=date(2026, 11, 30))
        embaixo = _img(id=2, order=9, promo_until=date(2026, 9, 22))
        self.assertEqual(lamina_que_vale([embaixo, emcima, _img(id=1, order=0)], self.hoje).id, 3)

    def test_a_seguinte_assume_quando_a_janela_da_primeira_acaba(self):
        setembro = _img(id=2, order=1, promo_until=date(2026, 9, 22))
        outubro  = _img(id=3, order=2, promo_from=date(2026, 9, 23), promo_until=date(2026, 10, 5))
        laminas = [_img(id=1, order=0), setembro, outubro]
        self.assertEqual(lamina_que_vale(laminas, self.hoje).id, 2)
        self.assertEqual(lamina_que_vale(laminas, date(2026, 9, 23)).id, 3)
        self.assertEqual(lamina_que_vale(laminas, date(2026, 10, 6)).id, 1, 'acabou tudo: a padrão volta')

    def test_JANELA_do_dia_2_ao_dia_4(self):
        """O caso do Fred: a promoção vale só naqueles dias — nem antes, nem
        depois. Deixa o calendário de campanhas montado com antecedência."""
        promo = _img(id=2, order=5, promo_from=date(2026, 10, 2), promo_until=date(2026, 10, 4))
        laminas = [_img(id=1, order=0), promo]
        self.assertEqual(lamina_que_vale(laminas, date(2026, 10, 1)).id, 1, 'véspera: ainda é a padrão')
        for dia in (2, 3, 4):
            self.assertEqual(lamina_que_vale(laminas, date(2026, 10, dia)).id, 2, f'dia {dia} é da promoção')
        self.assertEqual(lamina_que_vale(laminas, date(2026, 10, 5)).id, 1, 'no dia seguinte a padrão volta')

    def test_so_o_INICIO_vale_ate_alguem_tirar(self):
        promo = _img(id=2, order=5, promo_from=date(2026, 10, 2))
        laminas = [_img(id=1, order=0), promo]
        self.assertEqual(lamina_que_vale(laminas, date(2026, 10, 1)).id, 1)
        self.assertEqual(lamina_que_vale(laminas, date(2030, 1, 1)).id, 2)

    def test_janela_e_marca_de_promocao(self):
        self.assertEqual(janela_da_promocao(_img(promo_from=date(2026, 10, 2), promo_until=date(2026, 10, 4))),
                         (date(2026, 10, 2), date(2026, 10, 4)))
        self.assertTrue(tem_promocao(_img(promo_from=date(2026, 10, 2))))
        self.assertFalse(tem_promocao(_img(order=0)))

    def test_roteiro_sem_lamina_nenhuma(self):
        self.assertIsNone(lamina_que_vale([], self.hoje))
        self.assertIsNone(lamina_que_vale(None, self.hoje))

    # ── Agenda: o período põe no ar TODOS os seus anexos ─────────────────────
    def test_periodo_poe_no_ar_todas_as_suas_laminas(self):
        """"Essas duas lâminas vão aparecer de X a X": as duas, não só a de cima."""
        sempre = _img(id=1, order=0)
        a = _img(id=2, order=1, promo_from=date(2026, 9, 1), promo_until=date(2026, 9, 30))
        b = _img(id=3, order=2, promo_from=date(2026, 9, 1), promo_until=date(2026, 9, 30))
        self.assertEqual([l.id for l in no_ar([b, sempre, a], 'blocking', self.hoje)], [2, 3])

    def test_fora_dos_periodos_valem_TODAS_as_de_sempre(self):
        s1, s2 = _img(id=1, order=0), _img(id=2, order=1)
        futura = _img(id=3, order=2, promo_from=date(2026, 12, 1))
        self.assertEqual([l.id for l in no_ar([futura, s2, s1], 'blocking', self.hoje)], [1, 2])

    def test_periodos_em_sequencia_e_depois_sempre(self):
        """O caso do Fred: setembro, depois outubro, depois as de sempre para todo o sempre."""
        set_ = _img(id=2, order=1, promo_from=date(2026, 9, 1), promo_until=date(2026, 9, 30))
        out = _img(id=3, order=2, promo_from=date(2026, 10, 1), promo_until=date(2026, 10, 31))
        sempre = _img(id=1, order=0)
        itens = [set_, out, sempre]
        self.assertEqual([l.id for l in no_ar(itens, 'blocking', date(2026, 9, 30))], [2])
        self.assertEqual([l.id for l in no_ar(itens, 'blocking', date(2026, 10, 1))], [3])
        self.assertEqual([l.id for l in no_ar(itens, 'blocking', date(2027, 1, 1))], [1])

    def test_sem_ninguem_em_sempre_a_primeira_da_lista_segura_o_cartaz(self):
        vencida = _img(id=2, order=0, promo_until=date(2026, 9, 1))
        futura = _img(id=3, order=1, promo_from=date(2026, 12, 1))
        self.assertEqual([l.id for l in no_ar([futura, vencida], 'blocking', self.hoje)], [2])
        self.assertEqual(no_ar([], 'blocking', self.hoje), [])

    # ── Esconder as normais é ESCOLHA da promoção ────────────────────────────
    def test_promocao_que_so_SOMA_nao_esconde_a_normal(self):
        normal = _img(id=1, order=0)
        extra = _img(id=2, order=1, promo_until=date(2026, 9, 30), promo_hides_laminas=False)
        self.assertEqual([l.id for l in no_ar([normal, extra], 'blocking', self.hoje)], [1, 2])

    def test_promocao_com_duas_laminas_esconde_a_normal_e_ela_VOLTA(self):
        """O caso do Fred: duas lâminas na promoção, a normal some e volta no fim."""
        normal = _img(id=1, order=0)
        p1 = _img(id=2, order=1, promo_from=date(2026, 9, 10), promo_until=date(2026, 9, 20))
        p2 = _img(id=3, order=2, promo_from=date(2026, 9, 10), promo_until=date(2026, 9, 20))
        itens = [normal, p1, p2]
        self.assertEqual([l.id for l in no_ar(itens, 'blocking', date(2026, 9, 9))], [1])
        self.assertEqual([l.id for l in no_ar(itens, 'blocking', date(2026, 9, 15))], [2, 3])
        self.assertEqual([l.id for l in no_ar(itens, 'blocking', date(2026, 9, 21))], [1])

    def test_promocao_de_VIDEO_pode_esconder_as_laminas_normais(self):
        normal = _img(id=1, order=0)
        video = _img(id=9, kind='video', order=5, promo_until=date(2026, 9, 30),
                     promo_hides_laminas=True, promo_hides_videos=True)
        self.assertEqual(no_ar([normal, video], 'blocking', self.hoje), [], 'escondeu de propósito: vale o que ela manda')
        self.assertEqual([v.id for v in no_ar([normal, video], 'video', self.hoje)], [9])

    def test_videos_normais_ficam_se_a_promocao_nao_pede(self):
        v_normal = _img(id=8, kind='video', order=0)
        lam = _img(id=2, order=1, promo_until=date(2026, 9, 30))   # esconde lâminas, não vídeos
        self.assertEqual([v.id for v in no_ar([v_normal, lam], 'video', self.hoje)], [8])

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

    def test_sem_promocao_a_agencia_ve_as_de_sempre(self):
        """Nenhuma das duas tem período: as duas estão em Sempre, e as duas aparecem."""
        self.assertEqual(self._visiveis(), sorted([self.padrao.id, self.promo.id]))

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

    def test_janela_futura_ainda_nao_troca_a_lamina(self):
        """Campanha marcada para semana que vem não pode entrar hoje."""
        self.promo.promo_from = timezone.localdate() + timedelta(days=7)
        self.promo.promo_until = timezone.localdate() + timedelta(days=10)
        self.promo.save(update_fields=['promo_from', 'promo_until'])
        self.assertEqual(self._visiveis(), [self.padrao.id])

    def test_dentro_da_janela_a_promocional_assume(self):
        self.promo.promo_from = timezone.localdate() - timedelta(days=1)
        self.promo.promo_until = timezone.localdate() + timedelta(days=1)
        self.promo.save(update_fields=['promo_from', 'promo_until'])
        self.assertEqual(self._visiveis(), [self.promo.id])

    def test_periodo_com_duas_laminas_a_agencia_ve_AS_DUAS(self):
        """Decisão do Fred (14/09/2026): o período mostra todas as suas lâminas."""
        outra = self._lamina('outra.jpg', order=2, promo_until=timezone.localdate() + timedelta(days=30))
        self.promo.promo_until = timezone.localdate() + timedelta(days=5)
        self.promo.save(update_fields=['promo_until'])
        self.assertEqual(self._visiveis(), sorted([self.promo.id, outra.id]))

    def test_sem_periodo_a_agencia_ve_TODAS_as_de_sempre(self):
        outra = self._lamina('outra.jpg', order=2)
        self.promo.promo_from = timezone.localdate() + timedelta(days=7)
        self.promo.save(update_fields=['promo_from'])
        self.assertEqual(self._visiveis(), sorted([self.padrao.id, outra.id]))

    def test_sem_ninguem_em_sempre_a_primeira_segura_o_cartaz(self):
        ontem = timezone.localdate() - timedelta(days=1)
        for img in (self.padrao, self.promo):
            img.promo_until = ontem
            img.save(update_fields=['promo_until'])
        self.assertEqual(self._visiveis(), [self.padrao.id])

    def test_promocao_que_so_soma_a_agencia_ve_as_duas(self):
        self.promo.promo_until = timezone.localdate() + timedelta(days=5)
        self.promo.promo_hides_laminas = False
        self.promo.save(update_fields=['promo_until', 'promo_hides_laminas'])
        self.assertEqual(self._visiveis(), sorted([self.padrao.id, self.promo.id]))

    def test_promocao_de_video_escondendo_laminas_a_agencia_nao_ve_a_normal(self):
        self.promo.promo_from = timezone.localdate() + timedelta(days=30)   # fora do ar
        self.promo.save(update_fields=['promo_from'])
        ItineraryImage.objects.create(itinerary=self.it, kind='video', order=5, promo_hides_laminas=True,
                                      promo_until=timezone.localdate() + timedelta(days=3),
                                      image=SimpleUploadedFile('v.mp4', b'x'))
        self.assertEqual(self._visiveis(), [])

    def test_cada_roteiro_tem_a_propria_agenda(self):
        outro = Itinerary.objects.create(name='ZZ Outro', is_published=True, status='ativo',
                                         end_date=timezone.localdate() + timedelta(days=90))
        dele = ItineraryImage.objects.create(itinerary=outro, kind='blocking', order=0,
                                             image=SimpleUploadedFile('d.jpg', b'x', content_type='image/jpeg'))
        self.promo.promo_until = timezone.localdate() + timedelta(days=5)
        self.promo.save(update_fields=['promo_until'])
        # O período DESTE roteiro não esconde as de sempre do outro.
        self.assertEqual(self._visiveis(), sorted([self.promo.id, dele.id]))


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

    def test_marca_a_janela_inteira(self):
        r = self.client.patch(f'/api/itineraries/{self.it.id}/images/{self.img.id}/meta/',
                              data={'promo_from': '2026-10-02', 'promo_until': '2026-10-04'},
                              content_type='application/json')
        self.assertEqual(r.status_code, 200, r.content[:300])
        self.img.refresh_from_db()
        self.assertEqual((self.img.promo_from, self.img.promo_until), (date(2026, 10, 2), date(2026, 10, 4)))

    def test_janela_ao_contrario_e_RECUSADA(self):
        """Fim antes do início: a lâmina nunca entraria no ar, e ninguém
        entenderia por quê."""
        r = self.client.patch(f'/api/itineraries/{self.it.id}/images/{self.img.id}/meta/',
                              data={'promo_from': '2026-10-10', 'promo_until': '2026-10-02'},
                              content_type='application/json')
        self.assertEqual(r.status_code, 400)
        self.img.refresh_from_db()
        self.assertIsNone(self.img.promo_from)

    def test_data_invalida_e_RECUSADA(self):
        """Virar "sem promoção" em silêncio tiraria a lâmina do ar sem motivo."""
        r = self._patch('22/09/2026')
        self.assertEqual(r.status_code, 400)
        self.assertIn('promo_until', r.json())
        self.img.refresh_from_db()
        self.assertIsNone(self.img.promo_until)


class ApiDaAgendaTests(TestCase):
    """POST .../images/agenda/ — a agenda do card Anexos gravada de uma vez."""

    def setUp(self):
        User = get_user_model()
        self.admin = User.objects.create_superuser('agenda', 'agenda@x.com', 'x')
        self.client.force_login(self.admin)
        self.it = Itinerary.objects.create(name='ZZ Agenda')
        mk = lambda kind, nome, order: ItineraryImage.objects.create(  # noqa: E731
            itinerary=self.it, kind=kind, order=order, image=SimpleUploadedFile(nome, b'x'))
        self.lamina = mk('blocking', 'l.jpg', 0)
        self.video = mk('video', 'v.mp4', 1)
        self.capa = mk('cover', 'c.jpg', 0)

    def _post(self, items):
        return self.client.post(f'/api/itineraries/{self.it.id}/images/agenda/', data={'items': items},
                                content_type='application/json')

    def test_grava_lamina_e_video_no_mesmo_periodo(self):
        r = self._post([{'id': self.lamina.id, 'promo_from': '2026-10-01', 'promo_until': '2026-10-15'},
                        {'id': self.video.id, 'promo_from': '2026-10-01', 'promo_until': '2026-10-15'}])
        self.assertEqual(r.status_code, 200, r.content[:300])
        self.assertEqual(len(r.json()), 2)
        for img in (self.lamina, self.video):
            img.refresh_from_db()
            self.assertEqual((img.promo_from, img.promo_until), (date(2026, 10, 1), date(2026, 10, 15)))

    def test_grava_nome_e_escolhas_da_promocao(self):
        r = self._post([{'id': self.video.id, 'promo_from': '2026-11-20', 'promo_until': '2026-11-30',
                         'promo_label': '  Black Friday ', 'promo_hides_laminas': False, 'promo_hides_videos': True}])
        self.assertEqual(r.status_code, 200, r.content[:300])
        self.video.refresh_from_db()
        self.assertEqual((self.video.promo_label, self.video.promo_hides_laminas, self.video.promo_hides_videos),
                         ('Black Friday', False, True))
        # Voltar a normal zera nome e escolhas.
        self._post([{'id': self.video.id, 'promo_from': None, 'promo_until': None, 'promo_label': 'x'}])
        self.video.refresh_from_db()
        self.assertEqual((self.video.promo_label, self.video.promo_hides_laminas, self.video.promo_hides_videos), ('', True, False))

    def test_voltar_para_sempre_limpa_as_datas(self):
        self.video.promo_until = date(2026, 10, 1)
        self.video.save(update_fields=['promo_until'])
        self.assertEqual(self._post([{'id': self.video.id, 'promo_from': None, 'promo_until': None}]).status_code, 200)
        self.video.refresh_from_db()
        self.assertIsNone(self.video.promo_until)

    def test_TUDO_OU_NADA(self):
        """Um item com erro não deixa o outro gravado pela metade."""
        r = self._post([{'id': self.lamina.id, 'promo_from': '2026-10-01', 'promo_until': '2026-10-15'},
                        {'id': self.video.id, 'promo_from': '2026-10-20', 'promo_until': '2026-10-02'}])
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json()['id'], self.video.id)
        self.lamina.refresh_from_db()
        self.assertIsNone(self.lamina.promo_from)

    def test_so_anexos_entram_na_agenda(self):
        r = self._post([{'id': self.capa.id, 'promo_from': '2026-10-01', 'promo_until': None}])
        self.assertEqual(r.status_code, 400)

    def test_quem_so_edita_videos_nao_agenda_lamina(self):
        from users_api.models import UserPermissions
        User = get_user_model()
        u = User.objects.create_user('so_videos', 'sv@x.com', 'x')
        p, _ = UserPermissions.objects.get_or_create(user=u)
        p.roteiros_view = p.roteiros_open = p.roteiros_videos_edit = True
        p.save()
        self.client.force_login(u)
        self.assertEqual(self._post([{'id': self.lamina.id, 'promo_from': '2026-10-01'}]).status_code, 403)
        self.assertEqual(self._post([{'id': self.video.id, 'promo_from': '2026-10-01'}]).status_code, 200)
