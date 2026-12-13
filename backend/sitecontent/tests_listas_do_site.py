"""AS LISTAS DO SITE: parceiros, na mídia e fotos de capa.

Eram três listas escritas no código do site público; passaram a ser editadas
pela intranet (`/api/sitecontent/partners/`, `press/`, `hero-photos/`). O site
lê estas rotas no BUILD, com uma conta só de leitura — então o formato da
resposta é contrato: array simples, na ordem, sem os excluídos.
"""
import io
import json
import os
import tempfile
from unittest import mock

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings
from PIL import Image
from rest_framework.test import APIClient

from audit.models import AuditLog
from users_api.permissions import get_user_permissions

from .management.commands import semear_fotos_de_capa
from .models import SiteHeroPhoto, SitePartner, SitePressItem
from .serializers import SiteHeroPhotoSerializer, SitePartnerSerializer

# Os testes gravam arquivo de verdade: numa pasta temporária, nunca na mídia real.
_MEDIA = tempfile.mkdtemp()


def _imagem(w=40, h=30, modo='RGB', cor=(10, 20, 30), fmt='PNG'):
    buf = io.BytesIO()
    Image.new(modo, (w, h), cor).save(buf, fmt)
    return buf.getvalue()


def _upload(nome='foto.png', **kw):
    return SimpleUploadedFile(nome, _imagem(**kw), content_type='image/png')


def _usuario(nome, **perms):
    u = User.objects.create_user(nome, f'{nome}@x.com', 'pw12345678')
    p = get_user_permissions(u)
    for chave, valor in perms.items():
        setattr(p, chave, valor)
    p.save()
    return u


def _cliente(user):
    c = APIClient()
    c.force_authenticate(user)
    return c


class _Base(TestCase):
    def setUp(self):
        self.editor = _cliente(_usuario('editor', home_content_edit=True))
        self.leitor = _cliente(_usuario('leitor', home_content_view=True))
        self.estranho = _cliente(_usuario('estranho'))


class SeedDasListasTest(TestCase):
    """A migração 0004 deixa as duas listas como o site as mostra hoje."""

    def test_parceiros_semeados_na_ordem_do_site(self):
        nomes = list(SitePartner.objects.values_list('name', flat=True))
        self.assertEqual(nomes, ['Kompas', 'ABAV', 'NCL', 'Azamara', 'MSC', 'RIU', 'A-ROSA',
                                 'IATA', 'UGART', 'EMBRATUR', 'SINDETURSP'])
        kompas = SitePartner.objects.get(name='Kompas')
        self.assertEqual(kompas.link, 'https://www.kompas.net/')
        self.assertEqual(kompas.logo_url, 'https://uneworld.com.br/wp-content/uploads/2025/12/kompas.png')
        self.assertTrue(kompas.is_active)

    def test_na_midia_semeada_na_ordem_do_site(self):
        veiculos = list(SitePressItem.objects.values_list('outlet', flat=True))
        self.assertEqual(veiculos, ['Travel3', 'Mídia', 'Mercado & Eventos', 'Panrotas', 'Panrotas'])
        primeiro = SitePressItem.objects.first()
        self.assertEqual(primeiro.title, 'Uneworld chega oficialmente a Minas Gerais')
        self.assertTrue(primeiro.link.startswith('https://www.travel3.com.br/'))
        self.assertTrue(primeiro.logo_url.endswith('logo-travel3-2020.png'))

    def test_migracao_nao_semeia_fotos_de_capa(self):
        """As fotos de capa gravam ARQUIVO no storage, e migração roda na
        criação de todo banco de teste: quem as semeia é o comando
        `semear_fotos_de_capa` (ver `SeedDasFotosDeCapaTest`), não a migração."""
        self.assertEqual(SiteHeroPhoto.objects.count(), 0)

    def test_rodar_a_carga_de_novo_nao_duplica_nem_ressuscita(self):
        from importlib import import_module
        from django.apps import apps
        semear = import_module('sitecontent.migrations.0004_semear_parceiros_e_midia').semear
        SitePartner.objects.filter(name='Kompas').delete()
        semear(apps, None)
        self.assertEqual(SitePartner.objects.count(), 10)
        self.assertEqual(SitePressItem.objects.count(), 5)


class SeedDasFotosDeCapaTest(TestCase):
    """`semear_fotos_de_capa` deixa a lista com as 13 fotos que o site já
    mostrava (o catálogo embutido do `uneworld-lp`), e só na primeira vez."""

    TITULOS = ['Santorini', 'Machu Picchu', 'Roma', 'Sydney', 'Tailândia', 'Egito', 'Istambul',
               'Japão', 'Paris', 'Safári na África', 'Patagônia', 'Índia', 'Porto de Sydney']

    def setUp(self):
        # Pasta própria por teste: dá para contar os arquivos que ficaram.
        self.media = tempfile.mkdtemp()
        ajuste = override_settings(MEDIA_ROOT=self.media)
        ajuste.enable()
        self.addCleanup(ajuste.disable)

    def _semear(self):
        saida = io.StringIO()
        call_command('semear_fotos_de_capa', stdout=saida, stderr=saida)
        return saida.getvalue()

    def _arquivos_no_storage(self):
        pasta = os.path.join(self.media, 'sitecontent', 'hero')
        return sorted(os.listdir(pasta)) if os.path.isdir(pasta) else []

    def test_treze_fotos_na_ordem_do_site(self):
        self.assertIn('13 fotos semeadas', self._semear())
        fotos = list(SiteHeroPhoto.objects.all())
        self.assertEqual([f.title for f in fotos], self.TITULOS)
        self.assertEqual([f.order for f in fotos], list(range(13)))
        for f in fotos:
            self.assertTrue(f.is_active, f.title)
            self.assertFalse(f.is_deleted, f.title)
            self.assertEqual(f.pages, [], f.title)       # vazio = todas as páginas

    def test_ponto_focal_vem_do_enquadramento_do_site(self):
        self._semear()
        foco = {f.title: (f.focus_x, f.focus_y) for f in SiteHeroPhoto.objects.all()}
        # X = o do celular; Y = o da faixa de banner (lib/hero-fotos.ts).
        self.assertEqual(foco['Santorini'], (70, 55))
        self.assertEqual(foco['Machu Picchu'], (55, 62))
        self.assertEqual(foco['Japão'], (55, 42))
        self.assertEqual(foco['Tailândia'], (50, 50))
        self.assertEqual(foco['Porto de Sydney'], (60, 50))

    def test_arquivos_gravados_no_storage_e_legiveis(self):
        self._semear()
        nomes = []
        for foto in SiteHeroPhoto.objects.all():
            nome = foto.image.name
            nomes.append(nome)
            # Mesmo padrão do upload normal: pasta do campo + uuid, sem o nome original.
            self.assertRegex(nome, r'^sitecontent/hero/[0-9a-f]{32}\.webp$')
            self.assertTrue(foto.image.storage.exists(nome), foto.title)
            with foto.image.open('rb') as f:
                gravado = f.read()
            imagem = Image.open(io.BytesIO(gravado))
            self.assertEqual(imagem.format, 'WEBP', foto.title)
            self.assertGreaterEqual(imagem.size[0], 1600, foto.title)   # panorâmica, não miniatura
            imagem.load()                                               # decodifica até o fim
        self.assertEqual(len(set(nomes)), 13)
        self.assertEqual(len(self._arquivos_no_storage()), 13)

    def test_arquivos_entram_sem_recompressao(self):
        """As fotos já estão otimizadas para o site: byte a byte as mesmas."""
        self._semear()
        for foto, (arquivo, *_resto) in zip(SiteHeroPhoto.objects.all(), semear_fotos_de_capa.FOTOS):
            with foto.image.open('rb') as f, open(semear_fotos_de_capa.PASTA / arquivo, 'rb') as original:
                self.assertEqual(f.read(), original.read(), arquivo)

    def test_api_entrega_as_treze_com_url(self):
        self._semear()
        leitor = _cliente(_usuario('leitor_capas', home_content_view=True))
        dados = leitor.get('/api/sitecontent/hero-photos/').data
        self.assertEqual([f['title'] for f in dados], self.TITULOS)
        for f in dados:
            self.assertRegex(f['image_url'], r'sitecontent/hero/[0-9a-f]{32}\.webp$')

    def test_rodar_de_novo_nao_duplica(self):
        self._semear()
        ids = list(SiteHeroPhoto.objects.values_list('id', flat=True))
        self.assertIn('nada a semear', self._semear())
        self.assertEqual(list(SiteHeroPhoto.objects.values_list('id', flat=True)), ids)
        self.assertEqual(len(self._arquivos_no_storage()), 13)      # nem arquivo novo

    def test_nao_ressuscita_o_que_foi_excluido(self):
        """Lixeira conta: se o Fred apagou todas, a carga não as traz de volta."""
        self._semear()
        SiteHeroPhoto.objects.update(is_deleted=True)
        self.assertIn('nada a semear', self._semear())
        self.assertEqual(SiteHeroPhoto.objects.count(), 13)
        self.assertEqual(SiteHeroPhoto.objects.filter(is_deleted=False).count(), 0)

    def test_ignorar_lixeira_semeia_por_cima_de_foto_apagada(self):
        """O caso de 04/10: uma foto de teste cadastrada e apagada antes de a
        carga existir. Sem a opção a carga se recusa; com ela, entram as 13 e a
        foto apagada continua na lixeira."""
        SiteHeroPhoto.objects.create(title='Teste', image='sitecontent/hero/teste.webp', is_deleted=True)
        self.assertIn('nada a semear', self._semear())
        saida = io.StringIO()
        call_command('semear_fotos_de_capa', ignorar_lixeira=True, stdout=saida, stderr=saida)
        self.assertEqual(SiteHeroPhoto.objects.filter(is_deleted=False).count(), 13)
        self.assertEqual(SiteHeroPhoto.objects.filter(is_deleted=True).count(), 1)

    def test_ignorar_lixeira_nao_passa_por_cima_de_foto_no_ar(self):
        SiteHeroPhoto.objects.create(title='Do Fred', image='sitecontent/hero/dele.webp')
        saida = io.StringIO()
        call_command('semear_fotos_de_capa', ignorar_lixeira=True, stdout=saida, stderr=saida)
        self.assertIn('nada a semear', saida.getvalue())
        self.assertEqual(SiteHeroPhoto.objects.count(), 1)

    def test_nao_mexe_em_lista_que_ja_tem_foto(self):
        SiteHeroPhoto.objects.create(title='Do Fred', image='sitecontent/hero/dele.webp')
        self.assertIn('nada a semear', self._semear())
        self.assertEqual(list(SiteHeroPhoto.objects.values_list('title', flat=True)), ['Do Fred'])
        self.assertEqual(self._arquivos_no_storage(), [])

    def test_storage_que_falha_no_meio_nao_deixa_metade(self):
        """S3 fora do ar na 6ª foto: nenhuma linha, nenhum arquivo sobrando, e o
        comando sai com erro (o entrypoint o tolera e tenta na próxima subida)."""
        storage = SiteHeroPhoto._meta.get_field('image').storage
        salvar = storage.save
        chamadas = []

        def falha_na_sexta(nome, conteudo, *a, **kw):
            chamadas.append(nome)
            if len(chamadas) == 6:
                raise OSError('S3 indisponível')
            return salvar(nome, conteudo, *a, **kw)

        with mock.patch.object(storage, 'save', side_effect=falha_na_sexta):
            with self.assertRaises(CommandError) as erro:
                self._semear()
        self.assertIn('nada foi gravado', str(erro.exception))
        self.assertEqual(len(chamadas), 6)
        self.assertEqual(SiteHeroPhoto.objects.count(), 0)
        self.assertEqual(self._arquivos_no_storage(), [])
        # A subida seguinte, com o storage de volta, semeia tudo.
        self._semear()
        self.assertEqual(SiteHeroPhoto.objects.count(), 13)
        self.assertEqual(len(self._arquivos_no_storage()), 13)

    def test_banco_que_falha_apaga_os_arquivos_enviados(self):
        with mock.patch.object(SiteHeroPhoto.objects, 'bulk_create', side_effect=RuntimeError('banco caiu')):
            with self.assertRaises(CommandError):
                self._semear()
        self.assertEqual(SiteHeroPhoto.objects.count(), 0)
        self.assertEqual(self._arquivos_no_storage(), [])

    def test_os_treze_arquivos_estao_no_repositorio(self):
        """A carga depende de os `.webp` irem junto na imagem Docker."""
        self.assertEqual(len(semear_fotos_de_capa.FOTOS), 13)
        for arquivo, *_resto in semear_fotos_de_capa.FOTOS:
            self.assertTrue((semear_fotos_de_capa.PASTA / arquivo).is_file(), arquivo)


class PermissoesDasListasTest(_Base):
    ROTAS = ['partners', 'press', 'hero-photos']

    def test_sem_permissao_nao_le(self):
        for rota in self.ROTAS:
            r = self.estranho.get(f'/api/sitecontent/{rota}/')
            self.assertEqual(r.status_code, 403, rota)
            self.assertEqual(r.data, {'detail': 'Sem permissão.'})

    def test_anonimo_nao_le(self):
        for rota in self.ROTAS:
            self.assertIn(APIClient().get(f'/api/sitecontent/{rota}/').status_code, (401, 403), rota)

    def test_quem_so_ve_le_mas_nao_grava(self):
        alvo = SitePartner.objects.first()
        materia = SitePressItem.objects.first()
        for rota in self.ROTAS:
            self.assertEqual(self.leitor.get(f'/api/sitecontent/{rota}/').status_code, 200, rota)
            r = self.leitor.post(f'/api/sitecontent/{rota}/', {'name': 'X'}, format='json')
            self.assertEqual(r.status_code, 403, rota)
            self.assertEqual(r.data, {'detail': 'Sem permissão.'})
            r = self.leitor.post(f'/api/sitecontent/{rota}/reorder/', {'ids': []}, format='json')
            self.assertEqual(r.status_code, 403, rota)
        for url in (f'/api/sitecontent/partners/{alvo.id}/', f'/api/sitecontent/press/{materia.id}/'):
            self.assertEqual(self.leitor.patch(url, {'is_active': False}, format='json').status_code, 403)
            self.assertEqual(self.leitor.delete(url).status_code, 403)
        alvo.refresh_from_db()
        self.assertTrue(alvo.is_active)
        self.assertFalse(alvo.is_deleted)

    def test_quem_edita_tambem_le(self):
        for rota in self.ROTAS:
            self.assertEqual(self.editor.get(f'/api/sitecontent/{rota}/').status_code, 200, rota)


@override_settings(MEDIA_ROOT=_MEDIA)
class ParceirosTest(_Base):
    URL = '/api/sitecontent/partners/'

    def test_lista_e_um_array_simples_na_ordem(self):
        r = self.leitor.get(self.URL)
        self.assertIsInstance(r.data, list)        # sem paginação
        self.assertEqual(len(r.data), 11)
        self.assertEqual([p['order'] for p in r.data], list(range(11)))
        self.assertEqual(set(r.data[0]), {'id', 'name', 'link', 'logo', 'logo_external_url',
                                          'logo_url', 'order', 'is_active'})

    def test_lista_traz_inativos_e_esconde_excluidos(self):
        SitePartner.objects.filter(name='ABAV').update(is_active=False)
        SitePartner.objects.filter(name='NCL').update(is_deleted=True)
        nomes = {p['name']: p for p in self.leitor.get(self.URL).data}
        self.assertIn('ABAV', nomes)
        self.assertFalse(nomes['ABAV']['is_active'])
        self.assertNotIn('NCL', nomes)

    def test_empate_de_ordem_desempata_pelo_id(self):
        SitePartner.objects.update(order=0)
        ids = [p['id'] for p in self.leitor.get(self.URL).data]
        self.assertEqual(ids, sorted(ids))

    def test_cria_no_fim_da_lista_e_ativo(self):
        r = self.editor.post(self.URL, {'name': 'Novo parceiro'}, format='json')
        self.assertEqual(r.status_code, 201, r.data)
        self.assertEqual(r.data['order'], 11)
        self.assertTrue(r.data['is_active'])
        self.assertEqual(r.data['link'], '')
        self.assertEqual(r.data['logo_url'], '')
        self.assertEqual(self.leitor.get(self.URL).data[-1]['name'], 'Novo parceiro')
        self.assertEqual(SitePartner.objects.get(pk=r.data['id']).created_by.username, 'editor')

    def test_primeiro_item_de_uma_lista_vazia_fica_na_posicao_zero(self):
        SitePartner.objects.all().delete()
        r = self.editor.post(self.URL, {'name': 'Primeiro'}, format='json')
        self.assertEqual(r.data['order'], 0)

    def test_ordem_enviada_e_respeitada(self):
        r = self.editor.post(self.URL, {'name': 'No meio', 'order': 3}, format='json')
        self.assertEqual(r.data['order'], 3)

    def test_nome_e_obrigatorio_e_link_tem_de_ser_url(self):
        r = self.editor.post(self.URL, {'link': 'https://x.com'}, format='json')
        self.assertEqual(r.status_code, 400)
        self.assertIn('name', r.data)
        r = self.editor.post(self.URL, {'name': 'X', 'link': 'nao sou url'}, format='json')
        self.assertEqual(r.status_code, 400)
        self.assertIn('link', r.data)

    def test_edita(self):
        p = SitePartner.objects.get(name='MSC')
        r = self.editor.patch(f'{self.URL}{p.id}/', {'name': 'MSC Cruzeiros', 'is_active': False}, format='json')
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data['name'], 'MSC Cruzeiros')
        self.assertFalse(r.data['is_active'])
        self.assertEqual(r.data['order'], p.order)      # o que não veio não muda

    def test_excluir_e_soft_delete(self):
        p = SitePartner.objects.get(name='MSC')
        self.assertEqual(self.editor.delete(f'{self.URL}{p.id}/').status_code, 204)
        p.refresh_from_db()
        self.assertTrue(p.is_deleted)
        self.assertIsNotNone(p.deleted_at)
        self.assertNotIn('MSC', [x['name'] for x in self.leitor.get(self.URL).data])
        # O excluído não se edita nem se exclui de novo.
        self.assertEqual(self.editor.patch(f'{self.URL}{p.id}/', {'name': 'Z'}, format='json').status_code, 404)
        self.assertEqual(self.editor.delete(f'{self.URL}{p.id}/').status_code, 404)

    def test_item_que_nao_existe_404(self):
        self.assertEqual(self.editor.patch(f'{self.URL}999999/', {'name': 'Z'}, format='json').status_code, 404)

    def test_logo_enviado_vence_o_link_externo(self):
        p = SitePartner.objects.get(name='IATA')
        externo = p.logo_external_url
        r = self.editor.patch(f'{self.URL}{p.id}/', {'logo': _upload('iata.png')}, format='multipart')
        self.assertEqual(r.status_code, 200, r.data)
        self.assertNotEqual(r.data['logo_url'], externo)
        self.assertIn('sitecontent/partners/', r.data['logo_url'])
        self.assertTrue(r.data['logo_url'].endswith('.webp'))
        self.assertEqual(r.data['logo'], r.data['logo_url'])
        self.assertEqual(r.data['logo_external_url'], externo)   # o link continua guardado
        # O nome no storage é do servidor (uuid), não o enviado.
        self.assertNotIn('iata', r.data['logo_url'])

        # Tirar o arquivo devolve o logo ao link externo.
        r = self.editor.patch(f'{self.URL}{p.id}/', {'logo': None}, format='json')
        self.assertEqual(r.status_code, 200, r.data)
        self.assertIsNone(r.data['logo'])
        self.assertEqual(r.data['logo_url'], externo)

        # E sem nenhum dos dois, vazio.
        r = self.editor.patch(f'{self.URL}{p.id}/', {'logo_external_url': ''}, format='json')
        self.assertEqual(r.data['logo_url'], '')

    def test_logo_que_nao_e_imagem_e_recusado(self):
        r = self.editor.post(self.URL, {
            'name': 'X', 'logo': SimpleUploadedFile('logo.png', b'<html>oi</html>', content_type='image/png'),
        }, format='multipart')
        self.assertEqual(r.status_code, 400)
        self.assertIn('logo', r.data)

    def test_logo_transparente_continua_transparente(self):
        """Logo de parceiro costuma ser PNG sem fundo. O pipeline re-encoda em
        WebP — e o WebP tem de sair COM alfa, senão o logo ganha fundo preto."""
        ser = SitePartnerSerializer(data={
            'name': 'ZZ', 'logo': _upload('logo.png', modo='RGBA', cor=(200, 10, 10, 0))})
        self.assertTrue(ser.is_valid(), ser.errors)
        arquivo = ser.validated_data['logo']
        self.assertTrue(arquivo.name.lower().endswith('.webp'))
        arquivo.seek(0)
        saida = Image.open(io.BytesIO(arquivo.read()))
        self.assertEqual(saida.mode, 'RGBA')
        self.assertEqual(saida.getpixel((5, 5))[3], 0)


class NaMidiaTest(_Base):
    URL = '/api/sitecontent/press/'

    def test_campos_da_lista(self):
        r = self.leitor.get(self.URL)
        self.assertIsInstance(r.data, list)
        self.assertEqual(len(r.data), 5)
        self.assertEqual(set(r.data[0]), {'id', 'outlet', 'title', 'link', 'logo', 'logo_external_url',
                                          'logo_url', 'order', 'is_active'})
        self.assertEqual(r.data[0]['logo_url'], r.data[0]['logo_external_url'])

    def test_veiculo_titulo_e_link_sao_obrigatorios(self):
        r = self.editor.post(self.URL, {}, format='json')
        self.assertEqual(r.status_code, 400)
        self.assertEqual({'outlet', 'title', 'link'} - set(r.data), set())

    def test_cria_edita_e_exclui(self):
        r = self.editor.post(self.URL, {
            'outlet': 'Folha', 'title': 'Uneworld na Folha', 'link': 'https://folha.com.br/x',
            'logo_external_url': 'https://folha.com.br/logo.png'}, format='json')
        self.assertEqual(r.status_code, 201, r.data)
        self.assertEqual(r.data['order'], 5)
        self.assertEqual(r.data['logo_url'], 'https://folha.com.br/logo.png')
        url = f"{self.URL}{r.data['id']}/"
        self.assertEqual(self.editor.patch(url, {'title': 'Outro'}, format='json').data['title'], 'Outro')
        self.assertEqual(self.editor.delete(url).status_code, 204)
        self.assertEqual(len(self.leitor.get(self.URL).data), 5)


@override_settings(MEDIA_ROOT=_MEDIA)
class FotosDeCapaTest(_Base):
    URL = '/api/sitecontent/hero-photos/'

    def _criar(self, **dados):
        dados.setdefault('image', _upload('capa.png'))
        return self.editor.post(self.URL, dados, format='multipart')

    def test_sem_a_carga_inicial_a_lista_e_vazia(self):
        # No servidor a lista nasce com as 13 do site (`semear_fotos_de_capa`,
        # no entrypoint); o banco de teste não passa pelo entrypoint.
        self.assertEqual(self.leitor.get(self.URL).data, [])

    def test_com_a_carga_inicial_a_lista_ja_abre_preenchida(self):
        call_command('semear_fotos_de_capa', stdout=io.StringIO())
        r = self.leitor.get(self.URL)
        self.assertEqual(len(r.data), 13)
        self.assertEqual([f['order'] for f in r.data], list(range(13)))
        self.assertEqual(r.data[0]['title'], 'Santorini')
        self.assertIn('sitecontent/hero/', r.data[0]['image_url'])
        self.assertTrue(all(f['is_active'] and f['pages'] == [] for f in r.data))
        # E são fotos como as outras: editar, excluir e cadastrar mais uma.
        url = f"{self.URL}{r.data[0]['id']}/"
        self.assertEqual(self.editor.patch(url, {'focus_x': 40}, format='json').data['focus_x'], 40)
        self.assertEqual(self.editor.delete(url).status_code, 204)
        self.assertEqual(self._criar().data['order'], 13)
        self.assertEqual(len(self.leitor.get(self.URL).data), 13)

    def test_foto_e_obrigatoria_na_criacao(self):
        r = self.editor.post(self.URL, {'title': 'Santorini'}, format='multipart')
        self.assertEqual(r.status_code, 400)
        self.assertIn('image', r.data)

    def test_cria_com_os_padroes(self):
        r = self._criar()
        self.assertEqual(r.status_code, 201, r.data)
        self.assertEqual(set(r.data), {'id', 'title', 'image', 'image_url', 'focus_x', 'focus_y',
                                       'pages', 'order', 'is_active'})
        self.assertEqual((r.data['focus_x'], r.data['focus_y']), (50, 45))
        self.assertEqual(r.data['pages'], [])           # vazio = todas as páginas
        self.assertEqual(r.data['title'], '')
        self.assertEqual(r.data['order'], 0)
        self.assertTrue(r.data['is_active'])
        self.assertIn('sitecontent/hero/', r.data['image_url'])
        self.assertTrue(r.data['image_url'].endswith('.webp'))
        self.assertEqual(self._criar().data['order'], 1)   # a seguinte entra no fim

    def test_paginas_em_multipart(self):
        # Chave repetida…
        r = self._criar(pages=['contato', 'home'])
        self.assertEqual(r.status_code, 201, r.data)
        self.assertEqual(r.data['pages'], ['home', 'contato'])
        # …ou um JSON num campo só.
        r = self._criar(pages=json.dumps(['sobre-nos', 'treinamentos']))
        self.assertEqual(r.data['pages'], ['sobre-nos', 'treinamentos'])

    def test_pagina_que_nao_existe_e_recusada(self):
        r = self._criar(pages=['home', 'blog'])
        self.assertEqual(r.status_code, 400)
        self.assertIn('pages', r.data)
        foto = self._criar().data
        r = self.editor.patch(f"{self.URL}{foto['id']}/", {'pages': ['roteiros']}, format='json')
        self.assertEqual(r.status_code, 400)
        self.assertIn('pages', r.data)
        r = self.editor.patch(f"{self.URL}{foto['id']}/", {'pages': 'home'}, format='json')
        self.assertEqual(r.status_code, 400)

    def test_edita_paginas_e_volta_a_valer_para_todas(self):
        foto = self._criar(pages=['home']).data
        url = f"{self.URL}{foto['id']}/"
        r = self.editor.patch(url, {'pages': ['home', 'contato', 'home']}, format='json')
        self.assertEqual(r.data['pages'], ['home', 'contato'])      # sem repetição
        self.assertEqual(self.editor.patch(url, {'pages': []}, format='json').data['pages'], [])
        # Em multipart a lista vazia só existe como JSON.
        self.editor.patch(url, {'pages': ['home']}, format='json')
        self.assertEqual(self.editor.patch(url, {'pages': '[]'}, format='multipart').data['pages'], [])

    def test_ponto_focal_fica_entre_0_e_100(self):
        foto = self._criar(focus_x=0, focus_y=100).data
        self.assertEqual((foto['focus_x'], foto['focus_y']), (0, 100))
        url = f"{self.URL}{foto['id']}/"
        for campo, valor in (('focus_x', 101), ('focus_y', -1), ('focus_x', 'meio')):
            r = self.editor.patch(url, {campo: valor}, format='json')
            self.assertEqual(r.status_code, 400, (campo, valor))
            self.assertIn(campo, r.data)

    def test_editar_sem_mandar_a_foto_nao_a_perde(self):
        foto = self._criar().data
        r = self.editor.patch(f"{self.URL}{foto['id']}/", {'title': 'Santorini', 'focus_x': 30}, format='json')
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data['title'], 'Santorini')
        self.assertEqual(r.data['image_url'], foto['image_url'])

    def test_excluir_tira_da_lista(self):
        foto = self._criar().data
        self.assertEqual(self.editor.delete(f"{self.URL}{foto['id']}/").status_code, 204)
        self.assertEqual(self.leitor.get(self.URL).data, [])
        self.assertTrue(SiteHeroPhoto.objects.get(pk=foto['id']).is_deleted)

    def test_foto_que_nao_e_imagem_e_recusada(self):
        r = self._criar(image=SimpleUploadedFile('capa.png', b'PK\x03\x04zip', content_type='image/png'))
        self.assertEqual(r.status_code, 400)
        self.assertIn('image', r.data)

    def test_panoramica_grande_nao_encolhe(self):
        """O banner ocupa a largura inteira da tela: uma foto de 2400px tem de
        sair com pelo menos 1920px — não pode cair num preset de logo/miniatura."""
        ser = SiteHeroPhotoSerializer(data={
            'image': SimpleUploadedFile('pano.jpg', _imagem(2400, 900, fmt='JPEG'), content_type='image/jpeg')})
        self.assertTrue(ser.is_valid(), ser.errors)
        arquivo = ser.validated_data['image']
        arquivo.seek(0)
        largura, altura = Image.open(io.BytesIO(arquivo.read())).size
        self.assertGreaterEqual(largura, 1920)
        self.assertEqual((largura, altura), (2400, 900))


class ReordenarTest(_Base):
    def test_grava_a_ordem_pelo_indice_e_devolve_a_lista(self):
        ids = list(SitePressItem.objects.values_list('id', flat=True))
        nova = [ids[2], ids[0], ids[4], ids[1], ids[3]]
        r = self.editor.post('/api/sitecontent/press/reorder/', {'ids': nova}, format='json')
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual([m['id'] for m in r.data], nova)
        self.assertEqual([m['order'] for m in r.data], [0, 1, 2, 3, 4])
        self.assertEqual([m['id'] for m in self.leitor.get('/api/sitecontent/press/').data], nova)

    def test_parceiros_e_fotos_tambem(self):
        ids = list(SitePartner.objects.values_list('id', flat=True))[::-1]
        r = self.editor.post('/api/sitecontent/partners/reorder/', {'ids': ids}, format='json')
        self.assertEqual([p['id'] for p in r.data], ids)
        r = self.editor.post('/api/sitecontent/hero-photos/reorder/', {'ids': []}, format='json')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.data, [])

    def test_corpo_invalido_400(self):
        for corpo in ({}, {'ids': 'abc'}, {'ids': ['x']}, {'ids': [None]}):
            r = self.editor.post('/api/sitecontent/partners/reorder/', corpo, format='json')
            self.assertEqual(r.status_code, 400, corpo)
        self.assertEqual(list(SitePartner.objects.values_list('order', flat=True)), list(range(11)))

    def test_id_desconhecido_ou_excluido_e_ignorado(self):
        ids = list(SitePartner.objects.values_list('id', flat=True))
        SitePartner.objects.filter(pk=ids[0]).update(is_deleted=True)
        r = self.editor.post('/api/sitecontent/partners/reorder/', {'ids': [999999, ids[0], ids[5]]}, format='json')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(SitePartner.objects.get(pk=ids[5]).order, 2)
        self.assertEqual(SitePartner.objects.get(pk=ids[0]).order, 0)   # o excluído não mexe

    def test_reordenar_entra_no_log(self):
        ids = list(SitePartner.objects.values_list('id', flat=True))[::-1]
        self.editor.post('/api/sitecontent/partners/reorder/', {'ids': ids}, format='json')
        self.assertTrue(AuditLog.objects.filter(model_name='SitePartner', action='update').exists())


class LogDasListasTest(_Base):
    """Os três modelos entram no Log do Sistema pelos signals."""

    def test_criar_editar_e_excluir_ficam_no_log(self):
        r = self.editor.post('/api/sitecontent/partners/', {'name': 'Logado'}, format='json')
        url = f"/api/sitecontent/partners/{r.data['id']}/"
        self.editor.patch(url, {'name': 'Logado 2'}, format='json')
        self.editor.delete(url)
        acoes = list(AuditLog.objects.filter(model_name='SitePartner', object_id=str(r.data['id']))
                     .order_by('id').values_list('action', flat=True))
        self.assertEqual(acoes, ['create', 'update', 'delete'])


@override_settings(GITHUB_TOKEN='tok', GITHUB_LP_REPO='PersonalizeIT/uneworld-lp', MEDIA_ROOT=_MEDIA)
class SalvarNaoPublicaTest(_Base):
    """Salvar uma lista NÃO dispara build do site: montar a lista são vários
    salvamentos, e cada um viraria um deploy. Quem publica é o botão."""

    def test_nenhuma_gravacao_chama_o_github(self):
        with mock.patch('sitecontent.publicacao.requests.post') as post, \
                self.captureOnCommitCallbacks(execute=True):
            r = self.editor.post('/api/sitecontent/partners/', {'name': 'Novo'}, format='json')
            url = f"/api/sitecontent/partners/{r.data['id']}/"
            self.editor.patch(url, {'is_active': False}, format='json')
            self.editor.post('/api/sitecontent/partners/reorder/', {'ids': [r.data['id']]}, format='json')
            self.editor.delete(url)
            self.editor.post('/api/sitecontent/press/', {
                'outlet': 'V', 'title': 'T', 'link': 'https://x.com/a'}, format='json')
            self.editor.post('/api/sitecontent/hero-photos/', {'image': _upload()}, format='multipart')
        post.assert_not_called()
