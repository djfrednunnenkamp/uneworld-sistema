"""OS OUTROS NOMES DE UM LUGAR — e a promessa de não mexer no catálogo.

O catálogo guarda um nome por lugar, na língua da fonte. Estes testes cobrem as
duas coisas que importam: a busca passa a achar pelos outros nomes, e NADA do
que os roteiros usam muda de lugar.
"""
from django.test import TestCase

from itineraries.models import Itinerary, ItineraryDay
from .buscaDeLugar import buscar_lugares
from .models import ConfigCity, ConfigCountry, ConfigPlaceName, ConfigState
from .nomesDeLugar import (LIMITE_POR_LUGAR, acrescentar_nome, acrescentar_varios,
                           por_utilidade, serve_como_nome)


class NomesDeLugarTest(TestCase):
    def setUp(self):
        self.pais = ConfigCountry.objects.create(name='Netherlands', code='NL')
        self.estado = ConfigState.objects.create(country=self.pais, name='North Holland', code='NH')
        self.cidade = ConfigCity.objects.create(state=self.estado, name='The Hague')

    # ── a busca ──────────────────────────────────────────────────────────────
    def test_busca_acha_pelo_outro_nome(self):
        self.assertEqual(buscar_lugares('holanda', ('pais',)), [])
        acrescentar_nome(self.pais, 'Holanda', 'pt')
        achados = buscar_lugares('holanda', ('pais',))
        self.assertEqual([a['pais'] for a in achados], ['Netherlands'])

    def test_vale_para_estado_e_cidade_tambem(self):
        acrescentar_nome(self.estado, 'Holanda do Norte')
        acrescentar_nome(self.cidade, 'Haia')
        self.assertEqual([a['estado'] for a in buscar_lugares('holanda do norte', ('estado',))],
                         ['North Holland'])
        self.assertEqual([a['cidade'] for a in buscar_lugares('haia', ('cidade',))], ['The Hague'])

    def test_nome_exato_vem_na_frente(self):
        """Quem escreve o nome inteiro quer AQUELE lugar — não o que vem antes
        no alfabeto e apenas contém o que foi escrito."""
        outra = ConfigCity.objects.create(state=self.estado, name='Haia do Norte')
        acrescentar_nome(self.cidade, 'Haia')
        nomes = [a['cidade'] for a in buscar_lugares('haia', ('cidade',))]
        self.assertEqual(nomes[0], 'The Hague', f'ordem saiu {nomes}')
        self.assertIn(outra.name, nomes)

    def test_sigla_de_duas_letras_nao_casa_no_meio_da_palavra(self):
        """'NY' não pode achar 'Sydney' — a regra é a mesma do nome principal."""
        acrescentar_nome(self.cidade, 'NY')
        ConfigCity.objects.create(state=self.estado, name='Sydney')
        nomes = [a['cidade'] for a in buscar_lugares('ny', ('cidade',))]
        self.assertIn('The Hague', nomes)
        self.assertNotIn('Sydney', nomes)

    # ── o que entra e o que não entra ────────────────────────────────────────
    def test_nome_igual_ao_principal_nao_vira_linha(self):
        """Ele já é buscável — guardá-lo seria uma linha que não muda nada."""
        self.assertIsNone(acrescentar_nome(self.cidade, 'the hague'))
        self.assertEqual(self.cidade.outros_nomes.count(), 0)

    def test_nome_repetido_nao_entra_duas_vezes(self):
        self.assertIsNotNone(acrescentar_nome(self.cidade, 'Haia'))
        self.assertIsNone(acrescentar_nome(self.cidade, 'HAIA'))
        self.assertIsNone(acrescentar_nome(self.cidade, 'haia'))
        self.assertEqual(self.cidade.outros_nomes.count(), 1)

    def test_lixo_nao_vira_nome(self):
        for ruim in ['', '   ', '---', 'x' * 200]:
            self.assertEqual(serve_como_nome(ruim), '')

    def test_tem_teto_por_lugar(self):
        """O GeoNames traz cidade com oitenta grafias; guardar tudo incharia a
        tabela sem melhorar busca nenhuma."""
        entraram = acrescentar_varios(self.cidade, [f'Nome {i}' for i in range(60)])
        self.assertEqual(entraram, LIMITE_POR_LUGAR)
        self.assertEqual(self.cidade.outros_nomes.count(), LIMITE_POR_LUGAR)

    def test_ordem_de_utilidade_salva_o_nome_que_alguem_digitaria(self):
        """Cortar a lista do GeoNames na ordem dela é um sorteio: Zürich ficava
        com 'Cjurikh' e 'Su-la-sie', e 'Zurique' ficava de fora."""
        candidatos = ['Cjurikh', 'Su-la-sie', 'Zurique', 'Cirihe']
        self.assertEqual(por_utilidade(candidatos, 'Zürich')[0], 'Zurique')

    def test_um_nome_pertence_a_um_lugar_so(self):
        """Linha presa a dois lugares (ou a nenhum) vira apelido que aparece na
        busca de quem não pediu."""
        from django.db.utils import IntegrityError
        with self.assertRaises(IntegrityError):
            ConfigPlaceName.objects.create(country=self.pais, city=self.cidade, name='Errado')


class CatalogoIntactoTest(TestCase):
    """A PROMESSA: acrescentar nomes não mexe no que os roteiros usam.

    São treze chaves estrangeiras apontando para o catálogo. Um roteiro que
    perde a cidade não avisa ninguém — só aparece meses depois, num PDF sem o
    destino."""

    def setUp(self):
        self.pais = ConfigCountry.objects.create(name='Italy', code='IT')
        self.estado = ConfigState.objects.create(country=self.pais, name='Veneto', code='VN')
        self.cidade = ConfigCity.objects.create(state=self.estado, name='Venice')
        self.roteiro = Itinerary.objects.create(name='ZZ Roteiro de teste')
        self.dia = ItineraryDay.objects.create(itinerary=self.roteiro, day_number=1, city=self.cidade)

    def test_acrescentar_nome_nao_muda_a_cidade_nem_o_vinculo(self):
        antes = (self.cidade.id, self.cidade.name, self.cidade.state_id)
        acrescentar_varios(self.cidade, ['Veneza', 'Venezia', 'Venedig'])
        self.cidade.refresh_from_db()
        self.dia.refresh_from_db()
        self.assertEqual((self.cidade.id, self.cidade.name, self.cidade.state_id), antes)
        self.assertEqual(self.dia.city_id, self.cidade.id)
        self.assertEqual(ConfigCity.objects.count(), 1)

    def test_apagar_um_nome_alternativo_nao_toca_na_cidade(self):
        acrescentar_nome(self.cidade, 'Veneza')
        ConfigPlaceName.objects.all().delete()
        self.dia.refresh_from_db()
        self.assertEqual(self.dia.city_id, self.cidade.id)
        self.assertTrue(ConfigCity.objects.filter(id=self.cidade.id).exists())

    def test_apagar_a_cidade_leva_os_nomes_junto(self):
        """O contrário também vale: nome órfão ficaria aparecendo na busca
        apontando para uma cidade que não existe mais."""
        acrescentar_nome(self.cidade, 'Veneza')
        cid = self.cidade.id
        self.cidade.delete()
        self.assertFalse(ConfigPlaceName.objects.filter(city_id=cid).exists())


class PortaDosNomesTest(TestCase):
    """A porta é de NOMES — não dá para renomear nem apagar lugar por ela."""

    def setUp(self):
        from django.contrib.auth import get_user_model
        from rest_framework.test import APIClient
        U = get_user_model()
        self.user = U.objects.create_user(username='zz_geo', email='zz_geo@x.com',
                                          password='x', is_superuser=True, is_staff=True)
        self.cli = APIClient()
        self.cli.force_authenticate(self.user)
        self.pais = ConfigCountry.objects.create(name='Germany', code='DE')
        self.cidade = ConfigCity.objects.create(
            state=ConfigState.objects.create(country=self.pais, name='Bavaria', code='BY'),
            name='Munich')

    def test_lista_e_acrescenta_pela_api(self):
        r = self.cli.post('/api/config/place-names/', {'city': self.cidade.id, 'name': 'Munique'})
        self.assertEqual(r.status_code, 201, r.content)
        r = self.cli.get('/api/config/place-names/', {'city': self.cidade.id})
        self.assertEqual([x['name'] for x in r.json()], ['Munique'])
        # E o que entra pela mão fica marcado como tal: importar de novo não
        # pode passar por cima do que alguém daqui decidiu.
        self.assertEqual(r.json()[0]['fonte'], 'manual')

    def test_sem_lugar_na_pergunta_nao_devolve_o_mundo(self):
        """Sem `?city=`/`?country=` a lista viria com 136 mil linhas."""
        self.assertEqual(self.cli.get('/api/config/place-names/').json(), [])

    def test_remover_o_nome_nao_remove_a_cidade(self):
        r = self.cli.post('/api/config/place-names/', {'city': self.cidade.id, 'name': 'Munique'})
        self.cli.delete(f"/api/config/place-names/{r.json()['id']}/")
        self.assertTrue(ConfigCity.objects.filter(id=self.cidade.id).exists())
        self.assertEqual(ConfigPlaceName.objects.count(), 0)


class PortaDaImportacaoTest(TestCase):
    """O BOTÃO que traz o mundo é só do superusuário.

    A ação roda por horas, baixa centenas de megabytes e multiplica o catálogo
    que o sistema inteiro usa para achar lugar. Quem a dispara tem de ser quem
    responde pelo sistema — não quem recebeu a permissão de mexer em
    Configurações."""

    def setUp(self):
        from django.contrib.auth import get_user_model
        from rest_framework.test import APIClient
        U = get_user_model()
        self.su = U.objects.create_user(username='zz_su', email='zz_su@x.com', password='x',
                                        is_superuser=True, is_staff=True)
        self.comum = U.objects.create_user(username='zz_comum', email='zz_comum@x.com', password='x')
        self.cli = APIClient()

    def test_usuario_comum_nao_pode(self):
        self.cli.force_authenticate(self.comum)
        r = self.cli.post('/api/config/geo/nomes/importar/', {'escopo': 'nomes'})
        self.assertEqual(r.status_code, 403)

    def test_sem_entrar_nao_pode(self):
        r = self.cli.post('/api/config/geo/nomes/importar/', {'escopo': 'nomes'})
        self.assertIn(r.status_code, (401, 403))

    def test_superusuario_dispara_a_tarefa(self):
        """A resposta é o id da tarefa — o trabalho corre no servidor e a barra
        da lateral acompanha, mesmo se a pessoa fechar o navegador."""
        from unittest.mock import patch
        self.cli.force_authenticate(self.su)
        with patch('config_api.views.run_job', return_value='abc123') as run:
            r = self.cli.post('/api/config/geo/nomes/importar/', {'escopo': 'nomes'})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json(), {'job_id': 'abc123'})
        self.assertTrue(run.called)

    def test_o_planeta_avisa_no_rotulo_o_que_vai_fazer(self):
        """A barra fica horas na tela: ela tem de dizer o que está rodando."""
        from unittest.mock import patch
        self.cli.force_authenticate(self.su)
        with patch('config_api.views.run_job', return_value='x') as run:
            self.cli.post('/api/config/geo/nomes/importar/', {'escopo': 'planeta'})
        self.assertIn('Cidades do mundo', run.call_args[0][1])
