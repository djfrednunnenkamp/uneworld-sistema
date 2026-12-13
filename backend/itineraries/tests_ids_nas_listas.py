"""A ABA "OPCIONAIS" DOS VALORES APARECE PORQUE O ITEM TEM id.

Fred, 24/09/2026: "tenho dois opcionais no roteiro, vou nos Valores pôr o preço
deles e a aba Opcionais não aparece. Se eu adicionar um opcional à mão, aparece;
se importei com IA, não".

A ligação é o `data-id` de cada `<li>`: o custo dos Valores aponta para ele. Sem
id não há opcional que um custo possa apontar, e a aba — que só existe quando há
— não aparecia. Adicionar um item à mão "consertava" porque a gravação pela tela
dava id a TODOS, inclusive aos que já estavam lá.

O id agora é garantido na GRAVAÇÃO do roteiro, e é isso que estes testes medem:
não importa por qual porta o texto entrou.
"""
import re

from django.contrib.auth.models import User
from rest_framework.test import APIClient, APITestCase

from itineraries.models import Itinerary
from users_api.models import UserPermissions

RE_ID = re.compile(r'data-id="([^"]+)"')
CRU = '<ul><li>Jantar com espetáculo de tango</li><li>Passeios do dia livre</li></ul>'


class IdNasListasTest(APITestCase):
    def setUp(self):
        self.op = User.objects.create_user('op', 'op@x.com', 'pw12345678')
        self.op.is_superuser = self.op.is_staff = True
        self.op.save()
        UserPermissions.objects.get_or_create(user=self.op)
        self.client = APIClient()
        self.client.force_authenticate(self.op)

    def test_gravar_direto_no_model_ja_poe_id(self):
        r = Itinerary.objects.create(name='Buenos Aires', info_optionals=CRU)
        r.refresh_from_db()
        self.assertEqual(len(RE_ID.findall(r.info_optionals)), 2)

    def test_gravar_pela_api_tambem(self):
        """É por aqui que entram a importação com IA e a duplicação."""
        r = Itinerary.objects.create(name='Buenos Aires')
        resp = self.client.patch(f'/api/itineraries/{r.id}/', {'info_optionals': CRU}, format='json')
        self.assertEqual(resp.status_code, 200, resp.data)
        r.refresh_from_db()
        self.assertEqual(len(RE_ID.findall(r.info_optionals)), 2)

    def test_o_id_nao_muda_na_gravacao_seguinte(self):
        """Se mudasse, o custo ligado ao opcional perderia o alvo a cada vez que
        alguém salvasse o roteiro — um defeito bem pior do que o que se conserta
        aqui, e muito mais difícil de ver."""
        r = Itinerary.objects.create(name='Buenos Aires', info_optionals=CRU)
        r.refresh_from_db()
        antes = RE_ID.findall(r.info_optionals)
        r.name = 'Buenos Aires 2'
        r.save()
        r.refresh_from_db()
        self.assertEqual(RE_ID.findall(r.info_optionals), antes)

    def test_as_tres_listas_entram_na_regra(self):
        r = Itinerary.objects.create(
            name='Buenos Aires', info_optionals=CRU,
            info_included='<ul><li>Café da manhã</li></ul>',
            info_not_included='<ul><li>Bebidas</li></ul>')
        r.refresh_from_db()
        for campo in ('info_optionals', 'info_included', 'info_not_included'):
            self.assertTrue(RE_ID.findall(getattr(r, campo)), campo)

    def test_texto_corrido_nao_e_lista(self):
        """A experiência, seguros e extras não têm item — não há o que
        identificar, e reescrevê-los seria mexer no texto de alguém por nada."""
        corrido = '<p>Uma viagem de quatro noites por Buenos Aires.</p>'
        r = Itinerary.objects.create(name='Buenos Aires', info_general=corrido)
        r.refresh_from_db()
        self.assertEqual(r.info_general, corrido)

    def test_o_texto_do_item_volta_igual(self):
        rico = '<ul><li>Jantar com <strong>espetáculo</strong> de tango</li></ul>'
        r = Itinerary.objects.create(name='Buenos Aires', info_optionals=rico)
        r.refresh_from_db()
        self.assertIn('<strong>espetáculo</strong> de tango', r.info_optionals)
