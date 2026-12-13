"""O template de LISTA não substitui a lista do roteiro — ele a emoldura.

Os itens do template entram em cima e no rodapé (é o template que diz onde), e o
que o roteiro escreveu fica no meio. Reaplicar (vínculo vivo) troca só os itens
do template. As duas pontas — front e servidor — precisam produzir o mesmo HTML,
por isso a mescla existe também em Python.
"""
from django.test import TestCase

from itineraries.listas import ler_lista, mesclar_com_template
from itineraries.models import Itinerary, ItineraryFieldTemplate


def textos(html):
    return [i['html'] for i in ler_lista(html)]


class MesclarListaComTemplateTest(TestCase):
    def test_template_em_cima_e_no_rodape_com_o_do_roteiro_no_meio(self):
        tpl = '<ul><li data-id="t1">Seguro</li><li data-id="t2" data-pos="rodape">Taxas</li></ul>'
        rot = '<ul><li data-id="r1">Passeio de barco</li></ul>'
        self.assertEqual(textos(mesclar_com_template(rot, tpl)), ['Seguro', 'Passeio de barco', 'Taxas'])

    def test_reaplicar_troca_so_o_do_template(self):
        tpl = '<ul><li data-id="t1">Seguro</li></ul>'
        misto = mesclar_com_template('<ul><li data-id="r1">Passeio</li></ul>', tpl)
        novo = mesclar_com_template(misto, '<ul><li data-id="t1">Seguro premium</li></ul>')
        self.assertEqual(textos(novo), ['Seguro premium', 'Passeio'])

    def test_vinculo_vivo_reaplica_mesclando(self):
        """Editar o template no cadastro respeita o que o roteiro escreveu."""
        tpl = ItineraryFieldTemplate.objects.create(
            field='included', name='Padrão', content='<ul><li data-id="t1">Seguro</li></ul>')
        it = Itinerary.objects.create(name='Roteiro', info_included_template=tpl,
                                      info_included_template_linked=True)
        tpl.apply_to_linked()
        it.refresh_from_db()
        self.assertEqual(textos(it.info_included), ['Seguro'])

        # o roteiro escreve o dele…
        it.info_included = mesclar_com_template(
            it.info_included + '<ul><li data-id="r1">City tour</li></ul>', tpl.content)
        it.save(update_fields=['info_included'])
        # …e o template muda: o item do roteiro sobrevive
        tpl.content = '<ul><li data-id="t1">Seguro premium</li><li data-id="t9" data-pos="rodape">Água</li></ul>'
        tpl.save(update_fields=['content'])
        tpl.apply_to_linked()
        it.refresh_from_db()
        self.assertEqual(textos(it.info_included), ['Seguro premium', 'City tour', 'Água'])

    def test_item_reescrito_no_roteiro_nao_volta_nem_duplica(self):
        """O roteiro reescreveu um item do template: ele é dele agora.

        A marca `data-tpl` cai (é o front que a tira, ao editar) e o id fica.
        A próxima mudança do template não pode trazer o item de volta — nem
        como substituição, nem como uma segunda linha ao lado.
        """
        tpl = '<ul><li data-id="t1">Seguro</li><li data-id="t2">Traslado</li></ul>'
        # 'Seguro premium' é do roteiro (sem data-tpl) e carrega o id t1
        rot = '<ul><li data-id="t1">Seguro premium</li><li data-id="t2" data-tpl="1">Traslado</li></ul>'
        novo = mesclar_com_template(
            rot, '<ul><li data-id="t1">Seguro</li><li data-id="t2">Traslado 24h</li></ul>')
        self.assertEqual(textos(novo), ['Traslado 24h', 'Seguro premium'])

    def test_item_tirado_do_roteiro_nao_volta(self):
        """Tirou um item do template neste roteiro: fica tirado."""
        rot = '<ul data-tpl-off="t2"><li data-id="t1" data-tpl="1">Seguro</li><li data-id="r1">City tour</li></ul>'
        novo = mesclar_com_template(
            rot, '<ul><li data-id="t1">Seguro</li><li data-id="t2">Traslado</li></ul>')
        self.assertEqual(textos(novo), ['Seguro', 'City tour'])
        # e a memória continua lá, para a mudança seguinte
        self.assertIn('data-tpl-off="t2"', novo)

    def test_item_novo_do_template_chega_mesmo_com_itens_dispensados(self):
        rot = '<ul data-tpl-off="t2"><li data-id="t1" data-tpl="1">Seguro</li><li data-id="r1">City tour</li></ul>'
        novo = mesclar_com_template(
            rot, '<ul><li data-id="t1">Seguro</li><li data-id="t2">Traslado</li><li data-id="t3">Guia local</li></ul>')
        self.assertEqual(textos(novo), ['Seguro', 'Guia local', 'City tour'])

    def test_o_mesmo_html_do_front(self):
        """A mescla roda nos dois lados; um byte de diferença acende "pendente".

        Esta string é a MESMA de `Uni_Front/src/utils/listaInclusos.test.js`
        (CONTRATO_DA_MESCLA). Mudou de um lado, muda dos dois.
        """
        roteiro = ('<ul data-tpl-off="t9"><li data-id="t1" data-tpl="1">Seguro</li>'
                   '<li data-id="r1" data-qtd="2">City tour</li></ul>')
        template = ('<ul><li data-id="t1">Seguro premium</li>'
                    '<li data-id="t2" data-pos="rodape">Taxas</li><li data-id="t9">Água</li></ul>')
        esperado = ('<ul data-tpl-off="t9"><li data-id="t1" data-tpl="1">Seguro premium</li>'
                    '<li data-id="r1" data-qtd="2">City tour</li>'
                    '<li data-id="t2" data-pos="rodape" data-tpl="1">Taxas</li></ul>')
        self.assertEqual(mesclar_com_template(roteiro, template), esperado)

    def test_o_atributo_da_memoria_sobrevive_ao_sanitizador(self):
        """Salvar o roteiro não pode apagar a memória do que foi tirado.

        O bleach remove todo atributo fora da allowlist — foi assim que o id, a
        quantidade e a marca de template já sumiram em silêncio uma vez.
        """
        from core.sanitize import sanitize_html
        html = '<ul data-tpl-off="t2"><li data-id="t1" data-tpl="1">Seguro</li></ul>'
        self.assertIn('data-tpl-off="t2"', sanitize_html(html))

    def test_campo_de_texto_continua_substituindo(self):
        tpl = ItineraryFieldTemplate.objects.create(field='general', name='Padrão', content='<p>Novo texto</p>')
        it = Itinerary.objects.create(name='Roteiro', info_general='<p>Velho</p>',
                                      info_general_template=tpl, info_general_template_linked=True)
        tpl.apply_to_linked()
        it.refresh_from_db()
        self.assertEqual(it.info_general, '<p>Novo texto</p>')
