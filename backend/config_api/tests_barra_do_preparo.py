"""A BARRA DA LATERAL É PARA TRABALHO LONGO — não para a faxina da subida.

`preparar_catalogo_de_lugares` roda a cada subida do servidor. Numa subida
comum sobram só as etapas rápidas (pôr em português o que entrou e as três
conferências), e publicar o andamento delas fazia uma barra de progresso
aparecer sozinha no canto de quem estivesse com o sistema aberto, depois de
cada deploy — sem ninguém ter pedido nada (Fred, 25/09/2026).
"""
from unittest.mock import patch

from django.core.management import call_command
from django.test import TestCase

CAMINHO = 'dashboard.jobs.publicar_progresso'


class BarraDoPreparoTest(TestCase):
    """O que se mede aqui é QUEM aparece na barra — não o que cada etapa faz."""

    def test_so_as_rapidas_no_plano_nao_acende_a_barra(self):
        """A regra, sem depender do que o banco de teste tem: com apenas as
        etapas rápidas planejadas, `_na_barra` não publica nada."""
        from config_api.management.commands.preparar_catalogo_de_lugares import Command
        cmd = Command()
        cmd._com_barra = False
        with patch(CAMINHO) as barra:
            cmd._na_barra('os nomes em português', 0, 4)
        barra.assert_not_called()

    def test_com_etapa_longa_a_barra_acende(self):
        from config_api.management.commands.preparar_catalogo_de_lugares import Command
        cmd = Command()
        cmd._com_barra = True
        with patch(CAMINHO) as barra:
            cmd._na_barra('as cidades do mundo inteiro', 2, 7)
        barra.assert_called_once()
        self.assertEqual(barra.call_args.args[2], 'As cidades do mundo inteiro')

    def test_a_lista_das_longas_e_a_das_que_baixam_de_fora(self):
        from config_api.management.commands.preparar_catalogo_de_lugares import Command
        self.assertNotIn('os nomes em português', Command.ETAPAS_LONGAS)
        for conferencia in ('as cidades repetidas', 'a população conferida na fonte', 'os pontos no mapa'):
            self.assertNotIn(conferencia, Command.ETAPAS_LONGAS)
        self.assertIn('as cidades do mundo inteiro', Command.ETAPAS_LONGAS)
