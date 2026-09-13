"""ONDE FICA CADA ESTADO, PAÍS E CONTINENTE.

A cidade tem coordenada no cadastro; estado, país e continente não têm nenhuma —
e passaram a precisar quando a lista de lugares ganhou a prévia no mapa (quem
passa o mouse num estado quer ver onde ele fica, igual a quem passa numa
cidade). O ponto é calculado das cidades, que é a única fonte que o catálogo
tem — e é boa: um país é, para este fim, o lugar onde estão as cidades dele.
"""
from django.test import TestCase

from .models import ConfigCity, ConfigContinent, ConfigCountry, ConfigState
from .pontosNoMapa import calcular, faltam, preencher_coordenadas


class PontoDeCadaNivelTest(TestCase):
    def setUp(self):
        self.continente = ConfigContinent.objects.create(name='Américas')
        self.br = ConfigCountry.objects.create(name='Brasil', code='BR', continent=self.continente)
        self.rs = ConfigState.objects.create(country=self.br, name='Rio Grande do Sul', code='RS')
        for lat, lon in ((-30.0, -51.0), (-30.2, -51.4), (-29.8, -50.6)):
            ConfigCity.objects.create(state=self.rs, name=f'C {lat}', latitude=lat, longitude=lon)

    def test_o_estado_fica_no_meio_das_cidades_dele(self):
        calcular()
        self.rs.refresh_from_db()
        self.assertAlmostEqual(self.rs.latitude, -30.0, places=2)
        self.assertAlmostEqual(self.rs.longitude, -51.0, places=2)

    def test_o_pais_vem_dos_estados_e_o_continente_dos_paises(self):
        calcular()
        self.br.refresh_from_db()
        self.continente.refresh_from_db()
        self.assertAlmostEqual(self.br.latitude, -30.0, places=2)
        self.assertAlmostEqual(self.continente.latitude, -30.0, places=2)

    def test_lugar_pequeno_ganha_zoom_de_perto(self):
        calcular()
        self.rs.refresh_from_db()
        self.assertGreaterEqual(self.rs.zoom, 7, 'meio grau de espalhamento é um lugar pequeno')

    def test_lugar_espalhado_ganha_zoom_de_longe(self):
        grande = ConfigState.objects.create(country=self.br, name='Amazonas', code='AM')
        for lat, lon in ((-2.0, -60.0), (-8.0, -70.0), (2.0, -55.0)):
            ConfigCity.objects.create(state=grande, name=f'A {lat}', latitude=lat, longitude=lon)
        calcular()
        grande.refresh_from_db()
        self.assertLessEqual(grande.zoom, 5)

    def test_cidade_sem_coordenada_nao_puxa_o_ponto_para_lugar_nenhum(self):
        ConfigCity.objects.create(state=self.rs, name='Sem Coordenada')
        calcular()
        self.rs.refresh_from_db()
        self.assertAlmostEqual(self.rs.latitude, -30.0, places=2)

    def test_estado_sem_cidade_nenhuma_fica_sem_ponto(self):
        vazio = ConfigState.objects.create(country=self.br, name='Estado Vazio')
        calcular()
        vazio.refresh_from_db()
        self.assertIsNone(vazio.latitude, 'inventar um ponto seria pior que não ter')

    def test_o_TERRITORIO_SOLTO_nao_manda_no_zoom_do_pais(self):
        """É a França com a Guiana Francesa, e os Estados Unidos com o Havaí.

        Medindo o espalhamento pelo extremo, o zoom de qualquer um dos dois
        seria "o mundo inteiro" e a prévia não mostraria nada. O percentil corta
        as pontas: sobra onde o país realmente está.
        """
        fr = ConfigCountry.objects.create(name='França', code='FR', continent=self.continente)
        for i, (lat, lon) in enumerate([(48.8, 2.3), (45.7, 4.8), (43.6, 1.4), (47.2, -1.5),
                                        (48.5, 7.7), (44.8, -0.5), (43.2, 5.3), (49.4, 1.1),
                                        (50.6, 3.0), (45.1, 5.7),
                                        (4.9, -52.3)]):   # ← a Guiana Francesa
            estado = ConfigState.objects.create(country=fr, name=f'Região {i}')
            ConfigCity.objects.create(state=estado, name=f'F{i}', latitude=lat, longitude=lon)
        calcular()
        fr.refresh_from_db()
        self.assertGreaterEqual(fr.zoom, 4, f'a Guiana levou o zoom embora (saiu {fr.zoom})')
        self.assertGreater(fr.latitude, 30, 'o centro foi parar no Atlântico')

    def test_rodar_de_novo_nao_muda_nada(self):
        calcular()
        self.rs.refresh_from_db()
        antes = (self.rs.latitude, self.rs.longitude, self.rs.zoom)
        calcular()
        self.rs.refresh_from_db()
        self.assertEqual((self.rs.latitude, self.rs.longitude, self.rs.zoom), antes)

    def test_o_sinal_conta_quem_ainda_nao_tem_ponto(self):
        self.assertEqual(faltam(), 1)
        calcular()
        self.assertEqual(faltam(), 0)

    def test_a_api_entrega_o_ponto_nas_tres_listagens(self):
        from django.contrib.auth.models import User
        calcular()
        u = User.objects.create_user('pontos', password='pw12345678')
        u.is_staff = u.is_superuser = True
        u.save()
        self.client.force_login(u)
        for url, params in (('/api/config/continents/', {}),
                            ('/api/config/countries/', {}),
                            ('/api/config/states/', {'country_id': self.br.id})):
            r = self.client.get(url, params)
            self.assertEqual(r.status_code, 200, url)
            linha = (r.json().get('results') if isinstance(r.json(), dict) else r.json())[0]
            for campo in ('latitude', 'longitude', 'zoom'):
                self.assertIn(campo, linha, f'{url} não manda {campo}')


class CoordenadaQueFaltavaTest(TestCase):
    """AS CIDADES SEM COORDENADA SÃO AS QUE MAIS IMPORTAM.

    O catálogo tinha 138 mil cidades sem coordenada nenhuma — as ANTIGAS, as que
    entraram antes do planeta. E não são um canto esquecido do cadastro: são
    Xangai, Pequim, Istambul, Cidade do México, Bombaim, Porto, Porto Velho,
    Porto Seguro. Exatamente as que aparecem nos roteiros.

    Sem coordenada a prévia no mapa não abre para nenhuma delas — e, pior, o
    mapa da cidade anterior ficava na tela apontando para o lugar errado.
    """

    def setUp(self):
        self.cn = ConfigCountry.objects.create(name='China', code='CN')
        self.xangai_estado = ConfigState.objects.create(country=self.cn, name='Xangai')

    def _linha(self, nome, sigla, lat, lon):
        c = [''] * 19
        c[1] = c[2] = nome
        c[4], c[5] = str(lat), str(lon)
        c[6], c[7] = 'P', 'PPL'
        c[8] = sigla
        c[14] = '0'
        return c

    def test_o_nome_ANTERIOR_reconecta_a_cidade_traduzida(self):
        """"Xangai" não existe no GeoNames, que a chama de "Shanghai" — e é o
        próprio catálogo que guarda esse nome, na linha da renomeação."""
        from .models import ConfigPlaceName
        xangai = ConfigCity.objects.create(state=self.xangai_estado, name='Xangai')
        ConfigPlaceName.objects.create(city=xangai, name='Shanghai', name_ascii='shanghai',
                                       fonte='renomeacao')
        conta = preencher_coordenadas([self._linha('Shanghai', 'CN', 31.22222, 121.45806)])
        xangai.refresh_from_db()
        self.assertEqual((xangai.latitude, xangai.longitude), (31.22222, 121.45806))
        self.assertEqual(conta['preenchidas'], 1)

    def test_o_nome_principal_tambem_serve(self):
        cidade = ConfigCity.objects.create(state=self.xangai_estado, name='Wuhan')
        preencher_coordenadas([self._linha('Wuhan', 'CN', 30.58333, 114.26667)])
        cidade.refresh_from_db()
        self.assertEqual(cidade.latitude, 30.58333)

    def test_nome_que_serve_a_DOIS_lugares_nao_resolve(self):
        """Pôr a cidade no lugar errado no mapa é pior que não pô-la."""
        cidade = ConfigCity.objects.create(state=self.xangai_estado, name='Santa Maria')
        preencher_coordenadas([self._linha('Santa Maria', 'CN', 10.0, 20.0),
                               self._linha('Santa Maria', 'CN', 30.0, 40.0)])
        cidade.refresh_from_db()
        self.assertIsNone(cidade.latitude)

    def test_quem_ja_tem_coordenada_nao_e_tocado(self):
        cidade = ConfigCity.objects.create(state=self.xangai_estado, name='Wuhan',
                                           latitude=1.0, longitude=2.0)
        preencher_coordenadas([self._linha('Wuhan', 'CN', 30.58333, 114.26667)])
        cidade.refresh_from_db()
        self.assertEqual((cidade.latitude, cidade.longitude), (1.0, 2.0))

    def test_a_fonte_de_outro_pais_nao_serve(self):
        br = ConfigCountry.objects.create(name='Brasil', code='BR')
        estado = ConfigState.objects.create(country=br, name='Bahia')
        cidade = ConfigCity.objects.create(state=estado, name='Wuhan')
        preencher_coordenadas([self._linha('Wuhan', 'CN', 30.58333, 114.26667)])
        cidade.refresh_from_db()
        self.assertIsNone(cidade.latitude)

    def test_rodar_de_novo_nao_muda_nada(self):
        cidade = ConfigCity.objects.create(state=self.xangai_estado, name='Wuhan')
        fonte = [self._linha('Wuhan', 'CN', 30.58333, 114.26667)]
        preencher_coordenadas(fonte)
        self.assertEqual(preencher_coordenadas(fonte)['preenchidas'], 0)
