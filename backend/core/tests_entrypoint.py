"""O QUE ACONTECE QUANDO O CONTAINER SOBE — o `entrypoint.sh`, exercitado.

O arquivo é curto e ninguém o testa, mas é ele que decide três coisas que não
podem falhar num servidor: as migrações rodam, o preparo do catálogo de lugares
é disparado SOZINHO, e uma falha nesse preparo **não impede o sistema de subir**.

O teste roda o script de verdade com `python` e `daphne` trocados por dublês —
é a única forma de cobrar o comportamento do shell (o `&`, o `|| true`, o `if`)
sem subir o sistema.
"""
import os
import stat
import subprocess
import tempfile
from pathlib import Path

from django.test import SimpleTestCase

ENTRYPOINT = Path(__file__).resolve().parent.parent / 'entrypoint.sh'


class EntrypointTest(SimpleTestCase):
    def _rodar(self, ambiente=None, python_falha=False):
        """Roda o entrypoint com dublês e devolve (saída, o que o python fez)."""
        with tempfile.TemporaryDirectory() as pasta:
            registro = os.path.join(pasta, 'chamadas.txt')
            falha = '''
if [ "$2" = "preparar_catalogo_de_lugares" ]; then exit 1; fi''' if python_falha else ''
            (Path(pasta) / 'python').write_text(
                f'#!/bin/sh\necho "$@" >> {registro}{falha}\nexit 0\n')
            # `exec daphne` no fim do script: o dublê termina no lugar dele.
            (Path(pasta) / 'daphne').write_text(
                f'#!/bin/sh\necho "daphne $@" >> {registro}\nexit 0\n')
            for nome in ('python', 'daphne'):
                caminho = Path(pasta) / nome
                caminho.chmod(caminho.stat().st_mode | stat.S_IEXEC | stat.S_IXGRP | stat.S_IXOTH)
            env = {**os.environ, 'PATH': f'{pasta}:{os.environ["PATH"]}', 'DB_ENGINE': 'sqlite'}
            env.update(ambiente or {})
            r = subprocess.run(['sh', str(ENTRYPOINT)], capture_output=True, text=True,
                               env=env, timeout=60)
            # O preparo roda em segundo plano: dá um instante para ele registrar.
            import time
            time.sleep(1.5)
            feito = Path(registro).read_text() if os.path.exists(registro) else ''
            return r, feito

    def test_o_deploy_roda_migrate_e_dispara_o_preparo_do_catalogo(self):
        r, feito = self._rodar()
        self.assertIn('migrate', feito)
        self.assertIn('collectstatic', feito)
        self.assertIn('preparar_catalogo_de_lugares', feito,
                      'o preparo do catálogo não foi disparado na subida')
        self.assertIn('daphne', feito, 'o sistema não subiu')
        self.assertEqual(r.returncode, 0)

    def test_o_preparo_que_falha_nao_impede_o_sistema_de_subir(self):
        """É o caso do servidor sem internet. O sistema tem de subir igual."""
        r, feito = self._rodar(python_falha=True)
        self.assertIn('daphne', feito, 'a falha do preparo derrubou a subida')
        self.assertEqual(r.returncode, 0)
        self.assertIn('segue de pé', r.stdout)

    def test_PREPARAR_CATALOGO_0_desliga_o_preparo(self):
        r, feito = self._rodar({'PREPARAR_CATALOGO': '0'})
        self.assertNotIn('preparar_catalogo_de_lugares', feito)
        self.assertIn('daphne', feito, 'desligar o preparo não pode impedir a subida')

    def test_o_preparo_nao_bloqueia_a_subida(self):
        """Ele roda em segundo plano: a etapa do planeta leva HORAS, e o
        `daphne` não pode esperar por ela."""
        texto = ENTRYPOINT.read_text()
        linha = [l for l in texto.split('\n') if 'preparar_catalogo_de_lugares' in l and not l.strip().startswith('#')]
        self.assertTrue(linha, 'o entrypoint não chama o preparo')
        self.assertTrue(linha[0].rstrip().endswith('&'),
                        f'o preparo precisa rodar em segundo plano: {linha[0]!r}')
