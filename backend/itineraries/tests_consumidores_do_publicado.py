"""QUEM CONSOME O ROTEIRO DE FORA VÊ A VERSÃO PUBLICADA.

Um por consumidor, porque cada um errava sozinho: a lâmina que a agência
imprime, o card da vitrine, o contrato que se assina, a reserva que se manda por
e-mail. O que todos têm em comum é `itineraries/publicado.py`.
"""
from datetime import date, timedelta

from django.test import TestCase

from itineraries.models import Itinerary
from itineraries.views import _itinerary_cover_url, compute_site_order
from laminas.views import _card


def publicar(rot, **extra):
    foto = {
        'name': rot.name, 'start_date': rot.start_date.isoformat() if rot.start_date else None,
        'end_date': rot.end_date.isoformat() if rot.end_date else None,
        'nights_override': rot.nights_override, 'base_currency': rot.base_currency,
        'cities_data': [], 'images': [],
    }
    foto.update(extra)
    rot.published_data = foto
    rot.is_published = True
    rot.save(update_fields=['published_data', 'is_published'])
    return rot


class LaminaLeOPublicadoTest(TestCase):
    def setUp(self):
        self.rot = Itinerary.objects.create(name='PERU', start_date=date(2029, 2, 1),
                                            end_date=date(2029, 2, 10), nights_override=9)

    def test_titulo_datas_e_destinos_da_lamina_sao_os_publicados(self):
        publicar(self.rot, cities_data=[{'id': 1, 'name': 'Cusco'}])
        self.rot.name = 'PERU RASCUNHO'
        self.rot.start_date = date(2029, 6, 1)
        self.rot.nights_override = 30
        self.rot.save()

        card = _card(Itinerary.objects.get(pk=self.rot.pk), None)
        self.assertEqual(card['name'], 'PERU')
        self.assertEqual(card['start_date'], '2029-02-01')
        self.assertEqual(card['nights_override'], 9)
        self.assertEqual(card['cities'], ['Cusco'])

    def test_roteiro_sem_publicacao_entra_na_lamina_com_o_vivo(self):
        """O roteiro exclusivo (compartilhado com agências) nasce sem publicação
        e mesmo assim aparece na lâmina — ali o vivo é a única versão que há."""
        card = _card(self.rot, None)
        self.assertEqual(card['name'], 'PERU')
        self.assertEqual(card['start_date'], date(2029, 2, 1))


class VitrineOrdenaPeloPublicadoTest(TestCase):
    def test_a_ordem_da_vitrine_usa_a_data_publicada(self):
        """O card mostra a data publicada; a ordem usava a data viva, e um
        roteiro com a data em estudo caía no meio dos outros exibindo outra."""
        hoje = date.today()
        a = publicar(Itinerary.objects.create(name='A', start_date=hoje + timedelta(days=30)))
        b = publicar(Itinerary.objects.create(name='B', start_date=hoje + timedelta(days=60)))
        # B é adiantado no rascunho para antes de A, sem publicar.
        b.start_date = hoje + timedelta(days=10)
        b.save(update_fields=['start_date'])

        ordem = [r.name for r in compute_site_order([a, Itinerary.objects.get(pk=b.pk)])]
        self.assertEqual(ordem, ['A', 'B'])

    def test_roteiro_que_ja_comecou_na_versao_publicada_sai_da_vitrine(self):
        hoje = date.today()
        r = publicar(Itinerary.objects.create(name='PASSADO', start_date=hoje - timedelta(days=5)))
        r.start_date = hoje + timedelta(days=90)   # "adiado" no rascunho
        r.save(update_fields=['start_date'])
        self.assertEqual(compute_site_order([Itinerary.objects.get(pk=r.pk)]), [])


class CapaEhAPublicadaTest(TestCase):
    def test_sem_foto_a_capa_continua_sendo_a_do_roteiro(self):
        rot = Itinerary.objects.create(name='SEM FOTO')
        self.assertIsNone(_itinerary_cover_url(rot, None))

    def test_imagem_publicada_que_nao_existe_mais_cai_na_capa_de_hoje(self):
        rot = publicar(Itinerary.objects.create(name='CAPA'), images=[{'id': 999999, 'kind': 'cover'}])
        self.assertIsNone(_itinerary_cover_url(Itinerary.objects.get(pk=rot.pk), None),
                          'sem arquivo para servir, melhor nada do que um endereço quebrado')


class ContratoLeOPublicadoTest(TestCase):
    def test_nome_datas_e_moeda_do_contrato_sao_os_publicados(self):
        from contracts.serializers import ContractSerializer
        rot = publicar(Itinerary.objects.create(name='EGITO', start_date=date(2029, 5, 1),
                                                end_date=date(2029, 5, 12), base_currency='USD'))
        rot.name = 'EGITO RASCUNHO'
        rot.start_date = date(2030, 1, 1)
        rot.base_currency = 'EUR'
        rot.save()

        class FakeContrato:
            itinerary_id = rot.pk
            itinerary = Itinerary.objects.get(pk=rot.pk)

        dados = ContractSerializer.get_itinerary_data(None, FakeContrato())
        self.assertEqual(dados['name'], 'EGITO')
        self.assertEqual(dados['start_date'], '2029-05-01')
        self.assertEqual(dados['base_currency'], 'USD')

    def test_desconto_a_vista_do_roteiro_e_o_publicado(self):
        from contracts.serializers import avista_discount_source
        rot = publicar(Itinerary.objects.create(name='DESCONTO'),
                       a_vista_discount_mode='percent', a_vista_discount_value='5.00')
        rot.a_vista_discount_value = 50   # mexido no roteiro, sem publicar
        rot.save(update_fields=['a_vista_discount_value'])

        mode, valor = avista_discount_source(Itinerary.objects.get(pk=rot.pk))
        self.assertEqual(mode, 'percent')
        self.assertEqual(str(valor), '5.00', 'desconto é dinheiro: vale o que foi publicado')
