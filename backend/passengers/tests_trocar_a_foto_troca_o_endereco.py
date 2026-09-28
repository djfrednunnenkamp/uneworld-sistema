"""TROCOU A FOTO, TROCOU O ENDEREÇO — senão a tela mostra o que já foi trocado.

Pergunta do Fred (28/09/2026): *"essas mudanças de caixa vão funcionar se eu
vou lá e mudo uma foto? Ele vai apagar o caixa antigo e criar um novo, pra não
ter informação antiga mostrando na tela?"*.

A resposta do sistema é um mecanismo só, e ele não apaga cache nenhum: **muda
o endereço**. Um endereço novo não tem cache; o antigo simplesmente deixa de
ser pedido. É o que faz o prazo de uma hora no navegador ser seguro.

Para isso valer, tudo o que muda a imagem tem de mudar o endereço:

  · ENVIAR outra foto  → arquivo novo (o storage nunca sobrescreve);
  · GIRAR o documento  → arquivo novo, de propósito;
  · CORTAR             → o retângulo entra na marca;
  · DESFAZER o corte   → idem.

O caso que faltava era o do GIRO SEM CORTE: a marca só olhava o retângulo, e
um documento sem corte girado mantinha o mesmo endereço. A foto deitada ficava
na tela até o prazo vencer.
"""
import io

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image
from rest_framework.test import APIClient, APITestCase

from agencies.models import Agency
from passengers.models import Passenger, PassengerDocument
from users_api.models import UserPermissions


def _jpeg(largura=400, altura=300):
    buf = io.BytesIO()
    Image.new('RGB', (largura, altura), (200, 80, 60)).save(buf, 'JPEG')
    return buf.getvalue()


class TrocarAFotoTrocaOEnderecoTest(APITestCase):
    def setUp(self):
        u = User.objects.create_user('opfoto', 'opf@x.com', 'pw12345678')
        u.is_superuser = u.is_staff = True
        u.save()
        UserPermissions.objects.get_or_create(user=u)
        self.cli = APIClient()
        self.cli.force_authenticate(u)
        pax = Passenger.objects.create(first_name='Ana', last_name='Souza')
        pax.agencies.add(Agency.objects.create(name='Agência A'))
        self.doc = PassengerDocument.objects.create(
            passenger=pax, doc_type='rg', original_name='rg.jpg', mime_type='image/jpeg',
            file=SimpleUploadedFile('rg.jpg', _jpeg(), content_type='image/jpeg'))

    def _endereco(self):
        self.doc.refresh_from_db()
        return self.doc.preview_url

    def test_girar_SEM_corte_muda_o_endereco(self):
        """O caso que faltava. Girar grava um arquivo novo — e o endereço
        precisa acompanhar, senão o navegador serve a foto deitada."""
        antes = self._endereco()
        r = self.cli.post(f'/api/passengers/documents/{self.doc.id}/girar/', {'graus': 90}, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        self.assertNotEqual(self._endereco(), antes)

    def test_espelhar_tambem(self):
        antes = self._endereco()
        r = self.cli.post(f'/api/passengers/documents/{self.doc.id}/girar/',
                          {'espelho': 'horizontal'}, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        self.assertNotEqual(self._endereco(), antes)

    def test_cortar_muda_o_endereco(self):
        antes = self._endereco()
        self.doc.recorte = {'x': 0.1, 'y': 0.1, 'w': 0.5, 'h': 0.5}
        self.doc.save()
        self.assertNotEqual(self._endereco(), antes)

    def test_desfazer_o_corte_volta_ao_endereco_de_antes(self):
        """Desfazer devolve a MESMA imagem de antes do corte — e o mesmo
        endereço, que já está no cache do navegador. Isso é economia, não
        defeito: o conteúdo é idêntico."""
        original = self._endereco()
        self.doc.recorte = {'x': 0.1, 'y': 0.1, 'w': 0.5, 'h': 0.5}
        self.doc.save()
        cortado = self._endereco()
        self.doc.recorte = {}
        self.doc.save()
        self.assertNotEqual(cortado, original)
        self.assertEqual(self._endereco(), original)

    def test_o_arquivo_antigo_some_ao_girar(self):
        """Guardar as duas versões seria guardar documento pessoal em dobro."""
        import os
        antigo = self.doc.file.path
        self.cli.post(f'/api/passengers/documents/{self.doc.id}/girar/', {'graus': 180}, format='json')
        self.doc.refresh_from_db()
        self.assertNotEqual(self.doc.file.path, antigo)
        self.assertFalse(os.path.isfile(antigo), 'a versão torta não fica no disco')

    def test_a_prévia_sempre_leva_a_marca(self):
        """Sem marca nenhuma, o endereço nunca muda — e o prazo de uma hora
        passa a ser uma promessa de mostrar coisa velha."""
        self.assertIn('?r=', self._endereco())

    def test_documentos_diferentes_nao_dividem_a_mesma_marca(self):
        outro = PassengerDocument.objects.create(
            passenger=self.doc.passenger, doc_type='rg', original_name='rg2.jpg',
            mime_type='image/jpeg',
            file=SimpleUploadedFile('rg2.jpg', _jpeg(401, 301), content_type='image/jpeg'))
        self.assertNotEqual(self.doc.preview_url, outro.preview_url)
