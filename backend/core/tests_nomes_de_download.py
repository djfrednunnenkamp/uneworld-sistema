"""O ARQUIVO BAIXADO SE EXPLICA SOZINHO — e o nome enviado não é guardado.

Pedido do Fred (05/10/2026): nada do nome que o cliente deu ao arquivo vai para o
banco, e todo download desce com um nome descritivo ("documento tal da pessoa tal
com validade tal", "lâmina tal do roteiro tal", "imagem do roteiro tal número 2").

Estes testes guardam as duas metades: a regra de montagem (com as bordas em que
ela quebraria em silêncio — caractere proibido, CRLF no cabeçalho, nome gigante)
e o fato de que as colunas de nome original não existem mais.
"""
import datetime

from django.db import models
from django.test import TestCase

from core import nomesDeDownload as nd


class MontagemTest(TestCase):
    def test_partes_viram_um_nome_so(self):
        self.assertEqual(nd.montar(['Passaporte', 'MARIA SOUZA'], '.pdf'),
                         'Passaporte - MARIA SOUZA.pdf')

    def test_parte_vazia_nao_deixa_separador_duplo(self):
        self.assertEqual(nd.montar(['Foto', '', None, 'ANA'], '.webp'), 'Foto - ANA.webp')

    def test_sem_parte_nenhuma_usa_a_reserva(self):
        self.assertEqual(nd.montar([], '.pdf', reserva='documento 7'), 'documento 7.pdf')

    def test_acento_fica_no_nome(self):
        self.assertEqual(nd.montar(['Currículo', 'João'], '.pdf'), 'Currículo - João.pdf')

    def test_caractere_de_caminho_nao_passa(self):
        saida = nd.montar(['a/b\\c:d*e?f"g<h>i|j'], '.pdf')
        for ch in '/\\:*?"<>|':
            self.assertNotIn(ch, saida.replace('.pdf', ''))

    def test_ponto_ponto_nao_passa(self):
        self.assertNotIn('..', nd.montar(['../../etc/passwd'], '.pdf'))

    def test_controle_e_crlf_somem(self):
        saida = nd.montar(['linha1\r\nlinha2\ttab\x00nul'], '.pdf')
        for ch in ('\r', '\n', '\t', '\x00'):
            self.assertNotIn(ch, saida)

    def test_nome_gigante_e_cortado(self):
        """Limite do sistema de arquivos (255 bytes): uma legenda de 500
        caracteres não pode empurrar o resto do nome para fora."""
        saida = nd.montar(['x' * 500, 'MARIA'], '.pdf')
        self.assertLessEqual(len(saida), 210)
        self.assertTrue(saida.endswith('.pdf'))

    def test_extensao_sai_minuscula_e_do_arquivo(self):
        self.assertEqual(nd.extensao('qualquer/coisa.JPEG'), '.jpeg')
        self.assertEqual(nd.extensao('sem-extensao', padrao='.webp'), '.webp')
        # Extensão esquisita é descartada em vez de entrar no nome.
        self.assertEqual(nd.extensao('arquivo.nome com espaco'), '')


class ContentDispositionTest(TestCase):
    def test_leva_ascii_e_utf8(self):
        cd = nd.content_disposition('Currículo - João.pdf')
        self.assertIn('attachment;', cd)
        self.assertIn('filename="', cd)
        self.assertIn("filename*=UTF-8''", cd)
        # A reserva ASCII perde o acento (é a função dela).
        self.assertIn('Curriculo', cd.split('filename*=')[0])

    def test_inline_quando_pedido(self):
        self.assertTrue(nd.content_disposition('a.pdf', inline=True).startswith('inline;'))

    def test_sem_quebra_de_linha_no_cabecalho(self):
        cd = nd.content_disposition('a";\r\nSet-Cookie: x=1.pdf')
        self.assertNotIn('\r', cd)
        self.assertNotIn('\n', cd)
        self.assertNotIn('"', cd.split('filename="')[1].split('";')[0])


class _Falso:
    """Objeto leve com os atributos que cada construtor lê."""
    def __init__(self, **kw):
        for k, v in kw.items():
            setattr(self, k, v)


class NomeDoDocumentoTest(TestCase):
    def _doc(self, **kw):
        base = dict(id=7, doc_type='passport', label='', passenger=_Falso(id=3, full_name='MARIA SOUZA'),
                    file=_Falso(name='passenger_docs/3/9f2a1c.jpg'),
                    expiry_date=None, issued_date=None)
        base.update(kw)
        return _Falso(**base)

    def test_tipo_pessoa_e_validade(self):
        doc = self._doc(expiry_date=datetime.date(2030, 5, 12))
        self.assertEqual(nd.nome_de_documento_de_passageiro(doc, rotulo='Passaporte'),
                         'Passaporte - MARIA SOUZA - validade 12-05-2030.jpg')

    def test_sem_validade_vale_a_emissao(self):
        doc = self._doc(issued_date=datetime.date(2020, 1, 2))
        self.assertEqual(nd.nome_de_documento_de_passageiro(doc, rotulo='Passaporte'),
                         'Passaporte - MARIA SOUZA - emitido 02-01-2020.jpg')

    def test_sem_data_nenhuma_basta_tipo_e_pessoa(self):
        self.assertEqual(nd.nome_de_documento_de_passageiro(self._doc(), rotulo='RG'),
                         'RG - MARIA SOUZA.jpg')

    def test_nome_personalizado_distingue_dois_do_mesmo_tipo(self):
        doc = self._doc(label='Passaporte Brasil')
        self.assertEqual(nd.nome_de_documento_de_passageiro(doc, rotulo='Passaporte'),
                         'Passaporte Brasil - MARIA SOUZA.jpg')

    def test_a_extensao_vem_do_arquivo_no_disco(self):
        doc = self._doc(file=_Falso(name='passenger_docs/3/9f2a1c.pdf'))
        self.assertTrue(nd.nome_de_documento_de_passageiro(doc, rotulo='RG').endswith('.pdf'))


class OutrosConstrutoresTest(TestCase):
    def test_documento_do_roteiro_diz_de_qual_roteiro_e(self):
        doc = _Falso(id=4, name='Contrato do hotel.docx', itinerary=_Falso(id=9, name='PARIS EM 7 DIAS'),
                     file=_Falso(name='itinerary_docs/ab12.docx'))
        self.assertEqual(nd.nome_de_documento_do_roteiro(doc),
                         'Documento - PARIS EM 7 DIAS - Contrato do hotel.docx')

    def test_a_extensao_nao_aparece_duas_vezes(self):
        doc = _Falso(id=4, name='ata.docx', itinerary=None, file=_Falso(name='x/ab12.docx'))
        self.assertEqual(nd.nome_de_documento_do_roteiro(doc), 'Documento - ata.docx')

    def test_arquivo_do_drive_e_o_titulo_de_quem_renomeia(self):
        """Em Meus Documentos quem nomeia é o dono — o sistema só garante a
        extensão. Era aqui que o download pegava a cópia velha do nome."""
        node = _Falso(id=2, name='Ata da reunião', file=_Falso(name='drive/1/ab.docx'))
        self.assertEqual(nd.nome_de_arquivo_do_drive(node), 'Ata da reunião.docx')

    def test_curriculo_diz_quem_e_o_candidato(self):
        class C(_Falso):
            AREAS = [('financeiro', 'Financeiro'), ('vendas', 'Vendas')]
        c = C(id=3, nome='Rodrigo Alves', areas='financeiro', arquivo=_Falso(name='curriculos/ab.pdf'))
        self.assertEqual(nd.nome_de_curriculo(c), 'Currículo - Rodrigo Alves - Financeiro.pdf')

    def test_contrato_assinado_e_comprovante(self):
        ct = _Falso(id=8, reservation_number='4821', contratante='MARIA SOUZA',
                    signed_file=_Falso(name='contracts/signed/ab.pdf'),
                    payment_receipt=_Falso(name='contracts/receipts/cd.pdf'))
        self.assertEqual(nd.nome_de_arquivo_de_contrato(ct),
                         'Contrato assinado - Reserva 4821 - MARIA SOUZA.pdf')
        self.assertEqual(nd.nome_de_arquivo_de_contrato(ct, 'payment_receipt'),
                         'Comprovante de pagamento - Reserva 4821 - MARIA SOUZA.pdf')

    def test_midia_de_catalogo_nao_desce_mais_com_o_uuid(self):
        self.assertEqual(nd.nome_de_midia_de_catalogo('Hotel Ibis Copacabana', 'image', 2, '.jpg'),
                         'Hotel Ibis Copacabana - imagem 2.jpg')


class NomeDaMidiaDaGaleriaTest(TestCase):
    """A lâmina e a imagem dizem de que ROTEIRO são e em que POSIÇÃO estão."""

    def _img(self, **kw):
        from itineraries.models import ItineraryImage
        base = dict(id=461, kind='gallery', subject_type='lamina', caption='',
                    city=None, city_id=None, country=None, country_id=None,
                    continent=None, continent_id=None, order=1,
                    itinerary=_Falso(id=9, name='PARIS EM 7 DIAS'), itinerary_id=9,
                    is_video=False, SUBJECT_CHOICES=ItineraryImage.SUBJECT_CHOICES)
        base.update(kw)
        return _Falso(**base)

    def test_lamina_do_roteiro_com_posicao(self):
        from itineraries.gallery_naming import download_filename
        self.assertEqual(download_filename(self._img(kind='blocking'), '.jpg'),
                         'Lâmina - PARIS EM 7 DIAS - nº 2 - 461.jpg')

    def test_imagem_do_roteiro_com_posicao_e_lugar(self):
        from itineraries.gallery_naming import download_filename
        img = self._img(subject_type='landscape', order=0,
                        city=_Falso(name='Paris', state=None, state_id=None), city_id=1)
        self.assertEqual(download_filename(img, '.jpg'),
                         'Paisagem - PARIS EM 7 DIAS - nº 1 - Paris - 461.jpg')

    def test_midia_do_banco_geral_nao_cita_roteiro(self):
        from itineraries.gallery_naming import download_filename
        img = self._img(subject_type='landscape', itinerary=None, itinerary_id=None)
        self.assertEqual(download_filename(img, '.jpg'), 'Paisagem - 461.jpg')


class SemNomeOriginalNoBancoTest(TestCase):
    """A regra estrutural: nenhuma tabela guarda o nome do arquivo enviado.

    Este teste é a cerca — alguém que acrescente de novo uma coluna de "nome
    original" (em qualquer app) precisa justificar aqui, e não num `create()`
    perdido numa view.
    """
    PROIBIDOS = ('original_name', 'orig_name', 'arquivo_nome', 'nome_original',
                 'nome_do_arquivo', 'filename', 'original_filename')
    # Onde o nome é TÍTULO de quem usa, e por isso pode existir: Meus Documentos
    # e o painel de documentos do roteiro (a pessoa vê, renomeia e procura).
    PERMITIDOS = {('drive', 'drivenode', 'name'),
                  ('itineraries', 'itinerarydocument', 'name')}

    def test_nenhum_modelo_guarda_o_nome_enviado(self):
        from django.apps import apps
        achados = []
        for modelo in apps.get_models():
            rotulo = modelo._meta.app_label
            if rotulo in ('contenttypes', 'auth', 'admin', 'sessions'):
                continue
            for f in modelo._meta.concrete_fields:
                chave = (rotulo, modelo._meta.model_name, f.name)
                if chave in self.PERMITIDOS:
                    continue
                if f.name in self.PROIBIDOS and isinstance(f, (models.CharField, models.TextField)):
                    achados.append('.'.join(chave))
        self.assertEqual(achados, [], 'nome de arquivo enviado voltou ao banco: %s' % achados)


class CaminhoNoDiscoNaoVemDoClienteTest(TestCase):
    """E o nome no DISCO também não é o do cliente — nem dentro do caminho.

    `upload_to='pasta/'` (texto) faz o Django gravar o arquivo com o nome que
    recebeu, e o caminho inteiro vai para a coluna do banco: era assim em cinco
    campos ("passengers/IMG_20260114_093512.jpg"). Com callable, o nome é
    sorteado no servidor e só a extensão vem de fora. Este teste é a cerca: um
    campo de arquivo novo com `upload_to` de texto não passa.
    """
    def test_todo_campo_de_arquivo_sorteia_o_nome(self):
        from django.apps import apps
        texto = []
        for modelo in apps.get_models():
            if modelo._meta.app_label in ('contenttypes', 'auth', 'admin', 'sessions'):
                continue
            for f in modelo._meta.concrete_fields:
                if isinstance(f, models.FileField) and not callable(f.upload_to):
                    texto.append(f'{modelo._meta.app_label}.{modelo.__name__}.{f.name}')
        self.assertEqual(texto, [], 'upload_to de TEXTO deixa o nome do cliente virar '
                                    'caminho no banco; use um callable com uuid: %s' % texto)
