"""501 não pinta o log de vermelho — e 5xx de verdade continua pintando.

O caso (Fred, 05/10/2026): o log do desenvolvimento mostrava duas linhas ERROR a
cada abertura do sistema, por `/api/sitecontent/publish/status/` responder 501
("publicação automática não configurada", o padrão sem `GITHUB_TOKEN` no .env).
É estado previsto e tratado — a tela só não mostra a barra de publicação.

O que estes testes guardam é o equilíbrio: o 501 continua NO log (rebaixado a
INFO, ao lado das outras requisições, com caminho e status), e nada mais é
rebaixado junto.
"""
import logging

from django.test import TestCase

from core.logging_filters import NaoImplementadoNaoEhErro


def _registro(nome, mensagem, nivel=logging.ERROR, **extra):
    r = logging.LogRecord(nome, nivel, __file__, 1, mensagem, None, None)
    for k, v in extra.items():
        setattr(r, k, v)
    return r


class NaoImplementadoNaoEhErroTest(TestCase):
    def setUp(self):
        self.filtro = NaoImplementadoNaoEhErro()

    def test_o_501_do_django_vira_info_e_continua_no_log(self):
        r = _registro('django.request', 'Not Implemented: /api/sitecontent/publish/status/',
                      status_code=501)
        self.assertTrue(self.filtro.filter(r), 'o registro não pode ser descartado')
        self.assertEqual(r.levelno, logging.INFO)
        self.assertEqual(r.levelname, 'INFO')
        self.assertIn('/api/sitecontent/publish/status/', r.getMessage())

    def test_o_501_do_log_de_acesso_do_channels_tambem(self):
        """Essa linha não carrega `status_code` — o status vem do próprio texto."""
        r = _registro('django.channels.server',
                      'HTTP GET /api/sitecontent/publish/status/ 501 [0.03, 127.0.0.1:40052]')
        self.assertTrue(self.filtro.filter(r))
        self.assertEqual(r.levelno, logging.INFO)

    def test_erro_de_verdade_segue_erro(self):
        for nome, msg, extra in [
            ('django.request', 'Internal Server Error: /api/passengers/', {'status_code': 500}),
            ('django.request', 'Bad Gateway: /api/sitecontent/publish/', {'status_code': 502}),
            ('django.channels.server', 'HTTP GET /api/passengers/ 500 [0.1, 127.0.0.1:1]', {}),
            ('django.channels.server', 'HTTP POST /api/sitecontent/publish/ 502 [0.2, 127.0.0.1:1]', {}),
            ('itineraries.video_processing', 'falha ao normalizar o vídeo #12', {}),
        ]:
            r = _registro(nome, msg, **extra)
            self.assertTrue(self.filtro.filter(r))
            self.assertEqual(r.levelno, logging.ERROR, msg)

    def test_501_no_corpo_de_outra_mensagem_nao_rebaixa_nada(self):
        """Só o STATUS conta — "501" solto no texto de um erro não o apaga."""
        r = _registro('django.channels.server', 'HTTP GET /api/x/501/ 500 [0.1, 127.0.0.1:1]')
        self.assertTrue(self.filtro.filter(r))
        self.assertEqual(r.levelno, logging.ERROR)

    def test_o_que_ja_e_info_passa_intacto(self):
        r = _registro('django.channels.server', 'HTTP GET /api/users/me/ 200 [0.06, 127.0.0.1:1]',
                      nivel=logging.INFO)
        self.assertTrue(self.filtro.filter(r))
        self.assertEqual(r.levelno, logging.INFO)
