"""As cláusulas presas a um item de OPCIONAL sobrevivem ao servidor.

O vínculo mora no próprio item da lista (`data-cls="3,c_ab12"`, ver
`Uni_Front/src/utils/clausulasDoOpcional.js`). O servidor não precisou de campo
novo para isso — mas ele MEXE nesse HTML em dois lugares, e é aí que a ligação
pode se perder em silêncio:

1. a mescla de listas (`itineraries/listas.py`), que o vínculo vivo reaplica
   quando o template é editado nas Configurações;
2. o sanitizador (`core/sanitize.py`), que remove `data-*` — hoje ele não é
   aplicado aos campos `info_*`, e este teste é quem avisa se um dia for.

E a cláusula escrita só para o roteiro vive em `custom_clauses` com um `uid`:
uma chave a mais num JSON que passa pelo sanitizador de cláusulas.
"""
from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APIClient

from itineraries.listas import ler_lista, mesclar_com_template
from itineraries.models import Itinerary, ItineraryFieldTemplate
from users_api.models import UserPermissions


class ClausulasNaListaDeOpcionaisTest(TestCase):
    def test_a_mescla_nao_perde_as_clausulas_do_item(self):
        """Reaplicar o template não pode apagar o que o item carrega."""
        tpl = '<ul><li data-id="t1" data-cls="9">Passeio de balão</li></ul>'
        rot = '<ul><li data-id="r1" data-cls="3,c_ab12">Mergulho</li></ul>'
        saida = mesclar_com_template(rot, tpl)
        por_id = {i['id']: i for i in ler_lista(saida)}
        self.assertEqual(por_id['t1']['clausulas'], ['9'])
        self.assertEqual(por_id['r1']['clausulas'], ['3', 'c_ab12'])
        self.assertIn('data-cls="3,c_ab12"', saida)

    def test_item_sem_clausula_nao_ganha_o_atributo(self):
        saida = mesclar_com_template('', '<ul><li data-id="t1">Seguro</li></ul>')
        self.assertNotIn('data-cls', saida)

    def test_vinculo_vivo_preserva_o_que_o_roteiro_anexou(self):
        tpl = ItineraryFieldTemplate.objects.create(
            field='optionals', name='Padrão',
            content='<ul><li data-id="t1" data-cls="9">Balão</li></ul>')
        it = Itinerary.objects.create(name='Roteiro', info_optionals_template=tpl,
                                      info_optionals_template_linked=True)
        tpl.apply_to_linked()
        it.refresh_from_db()
        # o roteiro escreve o dele e anexa uma cláusula
        it.info_optionals = it.info_optionals.replace(
            '</ul>', '<li data-id="r1" data-cls="3">Mergulho</li></ul>')
        it.save(update_fields=['info_optionals'])

        tpl.content = '<ul><li data-id="t1" data-cls="9">Balão ao amanhecer</li></ul>'
        tpl.save()
        tpl.apply_to_linked()
        it.refresh_from_db()
        por_id = {i['id']: i for i in ler_lista(it.info_optionals)}
        self.assertEqual(por_id['t1']['html'], 'Balão ao amanhecer')
        self.assertEqual(por_id['t1']['clausulas'], ['9'])   # a do template veio junto
        self.assertEqual(por_id['r1']['clausulas'], ['3'])   # e a do roteiro ficou


class ClausulasPelaApiTest(TestCase):
    """De ponta a ponta: o que a tela manda é o que o banco guarda."""
    def setUp(self):
        u = User.objects.create_user('op', 'op@x.com', 'pw12345678')
        u.is_superuser = True; u.is_staff = True; u.save()
        UserPermissions.objects.get_or_create(user=u)
        self.client = APIClient()
        self.client.force_authenticate(u)
        self.it = Itinerary.objects.create(name='Roteiro', base_currency='BRL')

    def test_data_cls_sobrevive_ao_patch(self):
        html = '<ul><li data-id="r1" data-cls="3,c_ab12">Mergulho</li></ul>'
        r = self.client.patch(f'/api/itineraries/{self.it.id}/', {'info_optionals': html}, format='json')
        self.assertEqual(r.status_code, 200, r.data)
        self.it.refresh_from_db()
        self.assertIn('data-cls="3,c_ab12"', self.it.info_optionals)

    def test_uid_da_clausula_do_roteiro_sobrevive_ao_patch(self):
        r = self.client.patch(f'/api/itineraries/{self.it.id}/', {'custom_clauses': [
            {'uid': 'c_ab12', 'name': 'Balão', 'content': '<p>Operado por terceiros.</p>'},
        ]}, format='json')
        self.assertEqual(r.status_code, 200, r.data)
        self.it.refresh_from_db()
        self.assertEqual(self.it.custom_clauses[0]['uid'], 'c_ab12')
        self.assertEqual(self.it.custom_clauses[0]['content'], '<p>Operado por terceiros.</p>')
