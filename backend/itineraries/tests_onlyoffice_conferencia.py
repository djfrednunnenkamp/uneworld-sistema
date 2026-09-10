"""A conferência da ligação com o OnlyOffice diz o que está quebrado.

O que estes testes protegem é o VALOR da ferramenta: um diagnóstico que diz
"falhou" sem dizer onde não serve para nada. Cada teste cobra a frase que
aponta o culpado — o nome da variável, ou o segredo diferente entre os dois
lados —, porque é ela que economiza a hora de quem vai consertar.
"""
import json
import urllib.error
from unittest.mock import patch

from django.test import SimpleTestCase, override_settings

from itineraries import onlyoffice
from itineraries.onlyoffice_conferencia import (conferir, conferir_allowed_hosts,
                                                diagnostico_da_conversao, _pedir_conversao)


class RespostaFalsa:
    """O mínimo de um objeto de resposta do urlopen usado como context manager."""

    def __init__(self, corpo):
        self._corpo = corpo if isinstance(corpo, bytes) else json.dumps(corpo).encode()

    def read(self):
        return self._corpo

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


@override_settings(ONLYOFFICE_DS_URL='', ONLYOFFICE_BACKEND_URL='', ONLYOFFICE_JWT_SECRET='')
class SemConfiguracaoTest(SimpleTestCase):
    def test_diz_qual_variavel_falta_e_o_que_ela_impede(self):
        por_titulo = {t: (ok, d) for t, ok, d in conferir()}

        for var in ('ONLYOFFICE_DS_URL', 'ONLYOFFICE_BACKEND_URL', 'ONLYOFFICE_JWT_SECRET'):
            ok, detalhe = por_titulo[var]
            self.assertFalse(ok, var)
            self.assertIn('VAZIO', detalhe, var)
        # O segredo vazio é o que faz TODO salvamento ser recusado — o callback é
        # fail-closed. Sem essa frase, ninguém liga uma coisa à outra.
        self.assertIn('recusad', por_titulo['ONLYOFFICE_JWT_SECRET'][1])

    def test_o_que_nao_pode_ser_conferido_nao_conta_como_falha(self):
        """Sem endereço do Document Server, os dois sentidos ficam em "não
        conferido" (None) — dizer "falhou" ali culparia a rede por um .env
        incompleto."""
        por_titulo = {t: (ok, d) for t, ok, d in conferir()}
        for titulo in ('Django -> Document Server (miniaturas)', 'Document Server -> Django'):
            ok, detalhe = por_titulo[titulo]
            self.assertIsNone(ok, titulo)
            self.assertIn('não conferido', detalhe, titulo)


@override_settings(ONLYOFFICE_DS_URL='http://ds:80', ONLYOFFICE_BACKEND_URL='http://backend:8000',
                   ONLYOFFICE_JWT_SECRET='segredo')
class ComConfiguracaoTest(SimpleTestCase):
    def test_document_server_fora_do_ar_e_falha_do_primeiro_sentido(self):
        with patch('urllib.request.urlopen', side_effect=OSError('conexão recusada')):
            por_titulo = {t: (ok, d) for t, ok, d in conferir(timeout=1)}

        ok, detalhe = por_titulo['Django -> Document Server (miniaturas)']
        self.assertFalse(ok)
        self.assertIn('http://ds:80', detalhe)
        # O segundo sentido depende do primeiro: não é falha, é "não deu para ver".
        self.assertIsNone(por_titulo['Document Server -> Django'][0])

    def test_ligacao_completa_nos_dois_sentidos(self):
        def falso(req, *a, **k):
            url = req if isinstance(req, str) else req.full_url
            if url.endswith('/healthcheck'):
                return RespostaFalsa(b'true')
            return RespostaFalsa({'fileUrl': 'http://ds:80/cache/conv.docx'})

        with patch('urllib.request.urlopen', side_effect=falso):
            por_titulo = {t: (ok, d) for t, ok, d in conferir(timeout=1)}

        self.assertTrue(por_titulo['Django -> Document Server (miniaturas)'][0])
        self.assertTrue(por_titulo['Document Server -> Django'][0])

    def test_o_ds_que_nao_alcanca_o_django_aponta_a_variavel_certa(self):
        """-4 é o caso do cliente: o editor abre e nada baixa nem salva. A frase
        tem de dizer QUAL endereço está errado, não só "erro de download"."""
        def falso(req, *a, **k):
            url = req if isinstance(req, str) else req.full_url
            if url.endswith('/healthcheck'):
                return RespostaFalsa(b'true')
            return RespostaFalsa({'error': -4})

        with patch('urllib.request.urlopen', side_effect=falso):
            por_titulo = {t: (ok, d) for t, ok, d in conferir(timeout=1)}

        ok, detalhe = por_titulo['Document Server -> Django']
        self.assertFalse(ok)
        self.assertIn('ONLYOFFICE_BACKEND_URL', detalhe)
        self.assertIn('http://backend:8000', detalhe)

    def test_pede_a_conversao_do_healthz_e_assina_o_pedido(self):
        """O alvo é o /healthz porque é público e isento do redirect para HTTPS —
        um endereço que exigisse sessão daria "não alcanço" mesmo com a rede boa."""
        vistos = {}

        def falso(req, *a, **k):
            vistos['url'] = req.full_url
            vistos['corpo'] = json.loads(req.data.decode())
            vistos['headers'] = {k.lower(): v for k, v in req.headers.items()}
            return RespostaFalsa({'fileUrl': 'x'})

        with patch('urllib.request.urlopen', side_effect=falso):
            ok, _ = _pedir_conversao('http://backend:8000/healthz', timeout=1)

        self.assertTrue(ok)
        self.assertTrue(vistos['url'].endswith('/ConvertService.ashx'))
        self.assertEqual(vistos['corpo']['url'], 'http://backend:8000/healthz')
        # Com JWT_ENABLED no Document Server, pedido sem assinatura volta -5.
        self.assertIn('token', vistos['corpo'])
        self.assertIn('authorization', vistos['headers'])


class DiagnosticoDoCodigoTest(SimpleTestCase):
    @override_settings(ONLYOFFICE_BACKEND_URL='http://backend:8000')
    def test_menos_quatro_fala_de_endereco(self):
        self.assertIn('ONLYOFFICE_BACKEND_URL', diagnostico_da_conversao(-4))

    def test_menos_cinco_e_menos_oito_falam_do_segredo(self):
        for codigo in (-5, -8):
            self.assertIn('ONLYOFFICE_JWT_SECRET', diagnostico_da_conversao(codigo), codigo)

    def test_codigo_desconhecido_nao_finge_saber(self):
        texto = diagnostico_da_conversao(-99)
        self.assertIn('não catalogado', texto)
        self.assertIn('-99', texto)


class MotivoDaRecusaTest(SimpleTestCase):
    def test_recusa_responde_o_que_o_protocolo_espera_e_registra_o_motivo(self):
        """O corpo continua sendo `{"error": 1}` (é o que o Document Server lê);
        o motivo vai para o log, que é o único lugar onde ele pode existir."""
        with self.assertLogs('itineraries.onlyoffice', level='WARNING') as log:
            corpo = onlyoffice.recusar_callback('JWT do callback inválido', documento=42)

        self.assertEqual(corpo, {'error': 1})
        linha = '\n'.join(log.output)
        self.assertIn('JWT do callback inválido', linha)
        self.assertIn('documento=42', linha)


class EdicaoSoAbreQuandoPodeFuncionarTest(SimpleTestCase):
    """`is_configured` é o portão do editor: se ele disser sim, a tela abre o
    OnlyOffice; se disser não, mostra "não configurado" e o botão de baixar."""

    @override_settings(ONLYOFFICE_DS_URL='http://ds', ONLYOFFICE_BACKEND_URL='http://backend:8000',
                       ONLYOFFICE_JWT_SECRET='')
    def test_sem_segredo_o_editor_nao_abre(self):
        """O caso relatado pelo cliente em 10/09/2026: o editor abria, o
        documento não baixava e o salvamento era recusado. Faltava só o segredo
        — e sem ele nem o download assinado nem o callback funcionam."""
        self.assertFalse(onlyoffice.is_configured())
        # A prova de que o download também cai: sem segredo não há URL assinada,
        # e o chamador cairia em /media/, que não é servido em produção.
        self.assertIsNone(onlyoffice.ds_file_url('/api/drive/oo-download/', {'t': 'node', 'id': 1}))

    @override_settings(ONLYOFFICE_DS_URL='http://ds', ONLYOFFICE_BACKEND_URL='',
                       ONLYOFFICE_JWT_SECRET='segredo')
    def test_sem_endereco_de_volta_o_editor_nao_abre(self):
        self.assertFalse(onlyoffice.is_configured())

    @override_settings(ONLYOFFICE_DS_URL='http://ds', ONLYOFFICE_BACKEND_URL='http://backend:8000',
                       ONLYOFFICE_JWT_SECRET='segredo')
    def test_com_as_tres_variaveis_abre(self):
        self.assertTrue(onlyoffice.is_configured())
        self.assertTrue(onlyoffice.ds_file_url('/api/drive/oo-download/', {'t': 'node', 'id': 1}))


@override_settings(ONLYOFFICE_BACKEND_URL='http://backend:8000')
class AllowedHostsTest(SimpleTestCase):
    """A conferência que encontrou o problema da produção da UneWorld: o Django
    respondia 400 a TODA requisição vinda do Document Server porque "backend"
    não estava no ALLOWED_HOSTS. Nenhuma mensagem do editor dizia isso."""

    def test_quatrocentos_e_allowed_hosts_e_diz_o_que_acrescentar(self):
        erro = urllib.error.HTTPError('http://backend:8000/healthz', 400, 'Bad Request', {}, None)
        with patch('urllib.request.urlopen', side_effect=erro):
            ok, detalhe = conferir_allowed_hosts(timeout=1)

        self.assertFalse(ok)
        self.assertIn('ALLOWED_HOSTS', detalhe)
        # O nome exato a acrescentar, não uma dica genérica: é o que resolve.
        self.assertIn('"backend"', detalhe)

    def test_duzentos_passa(self):
        class Ok:
            status = 200

            def __enter__(self): return self

            def __exit__(self, *a): return False

        with patch('urllib.request.urlopen', return_value=Ok()):
            ok, detalhe = conferir_allowed_hosts(timeout=1)

        self.assertTrue(ok)
        self.assertIn('backend', detalhe)

    def test_nome_que_nao_resolve_fala_de_rede_nao_de_allowed_hosts(self):
        with patch('urllib.request.urlopen', side_effect=OSError('Name or service not known')):
            ok, detalhe = conferir_allowed_hosts(timeout=1)

        self.assertFalse(ok)
        self.assertIn('resolve', detalhe)
        self.assertNotIn('ALLOWED_HOSTS', detalhe)

    @override_settings(ONLYOFFICE_BACKEND_URL='')
    def test_sem_endereco_nao_conta_como_falha(self):
        self.assertIsNone(conferir_allowed_hosts()[0])


@override_settings(ONLYOFFICE_DS_URL='https://office.exemplo.com', ONLYOFFICE_BACKEND_URL='http://backend:8000',
                   ONLYOFFICE_JWT_SECRET='segredo')
class CloudflareNaFrenteDoDsTest(SimpleTestCase):
    """O DS da UneWorld fica atrás da Cloudflare, que recusa com 403 ("error
    code: 1010") quem chega com o User-Agent padrão do Python. Isso deixava as
    MINIATURAS dos documentos sem aparecer, sem erro em lugar nenhum:
    `render_thumbnail` engole a exceção e devolve None."""

    def test_toda_chamada_ao_ds_se_identifica(self):
        vistos = []

        def falso(req, *a, **k):
            vistos.append({k.lower(): v for k, v in req.headers.items()})
            url = req.full_url
            return RespostaFalsa(b'true' if url.endswith('/healthcheck')
                                 else json.dumps({'fileUrl': 'x'}).encode())

        with patch('urllib.request.urlopen', side_effect=falso):
            conferir(timeout=1)

        self.assertTrue(vistos, 'nenhuma chamada saiu')
        for headers in vistos:
            self.assertIn('User-agent'.lower(), headers)
            self.assertEqual(headers['user-agent'], onlyoffice.AGENTE_HTTP)
        # Um nome honesto basta — não é preciso fingir ser navegador.
        self.assertNotIn('Mozilla', onlyoffice.AGENTE_HTTP)
