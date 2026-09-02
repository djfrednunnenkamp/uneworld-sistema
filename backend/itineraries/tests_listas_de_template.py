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

    def test_campo_de_texto_continua_substituindo(self):
        tpl = ItineraryFieldTemplate.objects.create(field='general', name='Padrão', content='<p>Novo texto</p>')
        it = Itinerary.objects.create(name='Roteiro', info_general='<p>Velho</p>',
                                      info_general_template=tpl, info_general_template_linked=True)
        tpl.apply_to_linked()
        it.refresh_from_db()
        self.assertEqual(it.info_general, '<p>Novo texto</p>')
