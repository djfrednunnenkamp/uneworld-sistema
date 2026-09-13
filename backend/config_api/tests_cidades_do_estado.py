"""A COLUNA "CIDADES" DE CONFIGURAÇÕES › PAÍSES & ESTADOS.

Clicar num estado não carregava as cidades. Medido antes: o endpoint mandava o
estado INTEIRO — São Paulo são 5.329 cidades e 1.036 kB, o Paraná 7.549 e 1.479
kB — para uma coluna que mostra quinze linhas de cada vez. O servidor nunca foi
o gargalo (174 ms e 291 ms); era o navegador tendo de desenhar sete mil linhas:
a aba ficava parada MAIS DE UM MINUTO (medido — o próprio depurador parava de
responder).

E havia um segundo defeito, mais silencioso, no mesmo lugar: editar ou apagar
uma cidade respondia 404 quando ela não estava entre as primeiras do alfabeto.
"""
from django.contrib.auth.models import User
from rest_framework.test import APITestCase

from .models import ConfigCity, ConfigCountry, ConfigState


class CidadesDoEstadoTests(APITestCase):
    @classmethod
    def setUpTestData(cls):
        br = ConfigCountry.objects.create(name='Brasil', code='BR')
        cls.sp = ConfigState.objects.create(country=br, name='São Paulo', code='SP')
        cls.rj = ConfigState.objects.create(country=br, name='Rio de Janeiro', code='RJ')
        # 250 cidades: mais que uma página, para a paginação ter o que paginar.
        ConfigCity.objects.bulk_create(
            [ConfigCity(state=cls.sp, name=f'Cidade {i:04d}', name_ascii=f'cidade {i:04d}')
             for i in range(250)])
        cls.campinas = ConfigCity.objects.create(state=cls.sp, name='Campinas')
        cls.niteroi = ConfigCity.objects.create(state=cls.rj, name='Niterói')

    def setUp(self):
        u = User.objects.create_user('geo', password='pw12345678')
        u.is_staff = u.is_superuser = True
        u.save()
        self.client.force_authenticate(user=u)

    def listar(self, **params):
        r = self.client.get('/api/config/cities/', {'state_id': self.sp.id, **params})
        self.assertEqual(r.status_code, 200, r.content)
        return r.data if isinstance(r.data, list) else r.data['results']

    # ── o que fazia a tela travar ────────────────────────────────────────────
    def test_o_estado_NAO_vem_inteiro(self):
        """É o defeito: 5.329 cidades numa resposta só, para mostrar quinze."""
        self.assertEqual(len(self.listar()), 100)

    def test_a_proxima_leva_vem_por_offset(self):
        primeira = self.listar()
        segunda = self.listar(offset=100)
        self.assertEqual(len(segunda), 100)
        self.assertFalse({c['id'] for c in primeira} & {c['id'] for c in segunda},
                         'a segunda leva repetiu cidades da primeira')

    def test_a_ultima_leva_vem_curta_e_e_assim_que_se_sabe_que_acabou(self):
        ultima = self.listar(offset=250)
        self.assertEqual(len(ultima), 1)

    def test_quem_pede_mais_recebe_mais_ate_o_teto(self):
        self.assertEqual(len(self.listar(limit=250)), 250)
        self.assertLessEqual(len(self.listar(limit=99999)), 1000)

    def test_limite_sem_sentido_cai_no_padrao(self):
        for valor in ('0', '-5', 'muitas', ''):
            self.assertEqual(len(self.listar(limit=valor)), 100, f'limit={valor!r}')

    # ── a busca é do servidor ────────────────────────────────────────────────
    def test_procura_DENTRO_do_estado(self):
        achados = self.listar(q='campinas')
        self.assertEqual([c['name'] for c in achados], ['Campinas'])

    def test_a_busca_nao_atravessa_para_outro_estado(self):
        self.assertEqual(self.listar(q='niteroi'), [])

    def test_acento_nao_atrapalha(self):
        r = self.client.get('/api/config/cities/', {'state_id': self.rj.id, 'q': 'niteroi'})
        self.assertEqual([c['name'] for c in r.data], ['Niterói'])

    def test_a_busca_acha_o_que_esta_FORA_da_primeira_leva(self):
        """É o motivo de a busca ter ido para o servidor: filtrando no
        navegador, ela só encontraria dentro das cem que chegaram."""
        self.assertEqual([c['name'] for c in self.listar(q='cidade 0249')], ['Cidade 0249'])

    # ── o 404 mentiroso ──────────────────────────────────────────────────────
    def test_editar_uma_cidade_FORA_da_fatia_funciona(self):
        """`get_object` procura dentro do que `get_queryset` devolve, e para uma
        listagem isso é uma FATIA. Sem sair antes, editar a cidade que não está
        entre as primeiras do alfabeto respondia "não encontrado" — e a tela só
        dizia "Erro ao salvar cidade"."""
        alvo = ConfigCity.objects.filter(state=self.sp).order_by('-name').first()
        r = self.client.patch(f'/api/config/cities/{alvo.id}/', {'name': 'Renomeada'}, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        alvo.refresh_from_db()
        self.assertEqual(alvo.name, 'Renomeada')

    def test_apagar_uma_cidade_FORA_da_fatia_funciona(self):
        alvo = ConfigCity.objects.filter(state=self.sp).order_by('-name').first()
        r = self.client.delete(f'/api/config/cities/{alvo.id}/')
        self.assertIn(r.status_code, (200, 204), r.content)
        self.assertFalse(ConfigCity.objects.filter(id=alvo.id).exists())

    def test_ler_uma_cidade_fora_da_fatia_tambem(self):
        alvo = ConfigCity.objects.filter(state=self.sp).order_by('-name').first()
        r = self.client.get(f'/api/config/cities/{alvo.id}/')
        self.assertEqual(r.status_code, 200, r.content)

    def test_a_busca_geral_de_cidade_continua_fatiada(self):
        """A listagem por `q` (o campo de cidade do sistema) não pode ter
        mudado: ela devolve no máximo o teto do ranking."""
        r = self.client.get('/api/config/cities/', {'q': 'cidade'})
        self.assertLessEqual(len(r.data), 60)


class ViewSetInstanciadoDiretoTest(APITestCase):
    """QUEM INSTANCIA O VIEWSET NA MÃO ESTÁ PEDINDO A LISTAGEM.

    O campo de cidade e os testes que cobram as três portas de busca chamam
    `CityViewSet().get_queryset()` direto, sem passar pelo roteador — e aí
    `self.action` não existe. Perguntar por ele sem `getattr` derrubava três
    testes com `AttributeError`, e derrubaria a busca de cidade junto.
    """

    def test_sem_roteador_o_queryset_e_o_da_listagem(self):
        from rest_framework.request import Request
        from rest_framework.test import APIRequestFactory

        from .views import CityViewSet

        br = ConfigCountry.objects.create(name='Brasil', code='BR')
        sp = ConfigState.objects.create(country=br, name='São Paulo', code='SP')
        ConfigCity.objects.create(state=sp, name='Campinas')

        v = CityViewSet()
        v.request = Request(APIRequestFactory().get('/', {'q': 'campinas'}))
        v.format_kwarg = None
        self.assertEqual([c.name for c in v.get_queryset()], ['Campinas'])
