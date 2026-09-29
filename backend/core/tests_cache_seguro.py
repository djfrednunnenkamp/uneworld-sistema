"""O QUE FAZ TODO CACHE DESTE SISTEMA SER SEGURO: nada é reescrito no lugar.

Pergunta do Fred (28/09/2026): *"essas mudanças de caixa vão funcionar se eu
mudo uma foto? Ele vai apagar o caixa antigo e criar um novo?"*.

A resposta é que o sistema **não apaga cache nenhum** — ele muda o ENDEREÇO.
Endereço novo não tem cache; o antigo deixa de ser pedido e envelhece sozinho.
É isso que permite mandar `immutable` e prazo de um ano sem medo.

Mas essa resposta depende de UMA regra, e é ela que este arquivo protege:
**o arquivo nunca é sobrescrito no mesmo caminho**. Cada gravação gera um nome
novo. Se um dia alguém ligar o `file_overwrite`, todos os caches do sistema
passam a poder servir conteúdo velho de uma vez — o navegador, a cópia local
das miniaturas, a lembrança de "já existe" e o próprio bucket.
"""
import re
from pathlib import Path

from django.test import SimpleTestCase

from core import thumbs

RAIZ = Path(__file__).resolve().parent.parent


class CacheSeguroTest(SimpleTestCase):

    def test_o_bucket_publico_nunca_sobrescreve(self):
        """`file_overwrite=False` é o que garante nome novo a cada gravação."""
        settings_py = (RAIZ / 'core' / 'settings.py').read_text(encoding='utf-8')
        self.assertRegex(settings_py, r"'file_overwrite'\s*:\s*False",
                         'ligar o file_overwrite faz todo cache do sistema poder '
                         'servir imagem velha — o endereço deixaria de mudar')

    def test_a_miniatura_e_derivada_do_CAMINHO_do_original(self):
        """É o que liga uma coisa à outra: trocar a foto troca o caminho, que
        troca o nome da miniatura, que troca o endereço."""
        a = thumbs.caminho_da_miniatura('itineraries/aaa.jpg', 320)
        b = thumbs.caminho_da_miniatura('itineraries/bbb.jpg', 320)
        self.assertNotEqual(a, b, 'originais diferentes, miniaturas diferentes')
        self.assertEqual(a, thumbs.caminho_da_miniatura('itineraries/aaa.jpg', 320),
                         'o mesmo original dá sempre o mesmo nome — senão o cache nunca acertaria')

    def test_cada_largura_tem_o_seu_arquivo(self):
        self.assertNotEqual(thumbs.caminho_da_miniatura('itineraries/aaa.jpg', 320),
                            thumbs.caminho_da_miniatura('itineraries/aaa.jpg', 640))

    def test_o_giro_do_documento_grava_com_nome_NOVO(self):
        """Girar é a única operação que muda os pixels de um arquivo que já
        existe. Ela grava um arquivo novo e apaga o antigo, de propósito:
        sobrescrever deixaria o endereço igual e o cache serviria a foto
        deitada. O teste lê o código porque o que importa aqui é a DECISÃO."""
        views = (RAIZ / 'passengers' / 'views.py').read_text(encoding='utf-8')
        trecho = views[views.index('def girar('):]
        trecho = trecho[:trecho.index('def destroy(')]
        self.assertIn('doc.file.save(base, ContentFile(novo), save=False)', trecho)
        self.assertIn('os.remove(antigo_caminho)', trecho,
                      'a versão torta não pode ficar no disco')

    def test_o_endereco_da_previa_muda_com_o_arquivo_E_com_o_corte(self):
        from core.recorte import selo_da_previa
        base = selo_da_previa('docs/a.jpg', {})
        self.assertNotEqual(base, selo_da_previa('docs/b.jpg', {}), 'arquivo diferente')
        self.assertNotEqual(base, selo_da_previa('docs/a.jpg', {'x': .1, 'y': .1, 'w': .5, 'h': .5}),
                            'mesmo arquivo, corte diferente')
        self.assertEqual(base, selo_da_previa('docs/a.jpg', {}), 'estável para o mesmo estado')
