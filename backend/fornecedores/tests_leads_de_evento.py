"""O CARTÃO DE VISITA QUE VOLTA DO EVENTO.

Fred (02/10/2026): *"quando eu vou em eventos eu recebo muitos cartões de
fornecedores e preciso de um lugar para anotar. O catálogo também tem que
guardar coisa rápida — fornecedores que são LEADS, que a gente ainda não
trabalhou. Daí eu faço upload da foto do cartão, de onde eles são, e preciso
filtrar por região, estado, país."*

As três decisões que estes testes guardam:

  · O LEAD MORA NO MESMO CADASTRO, separado por `tipo`. Dois cadastros fariam a
    mesma empresa existir duas vezes e, no dia em que o lead vira fornecedor,
    obrigariam a redigitar tudo. Aqui virar fornecedor é trocar uma palavra.
  · O LUGAR VEM DO CATÁLOGO, não de texto livre: "Peru", "PERU" e "Perú" viram
    três filtros diferentes, e aí filtrar por região não quer dizer nada.
  · O CARTÃO É UMA FOTO (ou várias): cartão tem frente e verso, e de uma empresa
    grande voltam três cartões de três pessoas.
"""
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APITestCase

from config_api.models import ConfigContinent, ConfigCountry, ConfigState, ConfigCity
from core.storages import public_media_storage
from fornecedores.models import Fornecedor, FornecedorCartao
from users_api.models import UserPermissions

# PNG 1×1 de verdade: o pipeline de imagem abre o arquivo antes de aceitar.
PNG = (b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00'
       b'\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82')
URL = '/api/fornecedores/'


class LeadsDeEventoTest(APITestCase):
    def setUp(self):
        u = User.objects.create_user('comercial', 'c@x.com', 'pw12345678')
        p, _ = UserPermissions.objects.get_or_create(user=u)
        p.fornecedores_view = True
        p.fornecedores_create = True
        p.fornecedores_edit = True
        p.save()
        self.client.force_authenticate(u)

        cont = ConfigContinent.objects.create(name='Europa')
        self.pais = ConfigCountry.objects.create(name='Portugal', continent=cont)
        self.estado = ConfigState.objects.create(name='Lisboa', country=self.pais)
        self.cidade = ConfigCity.objects.create(name='Lisboa', state=self.estado)
        self.outro_pais = ConfigCountry.objects.create(name='Peru', continent=cont)

    def criar(self, **extra):
        corpo = {'name': 'Hotel do Evento', 'tipo': 'lead'}
        corpo.update(extra)
        r = self.client.post(URL, corpo, format='json')
        self.assertEqual(r.status_code, 201, r.content[:300])
        return r.json()

    # ── O tipo ────────────────────────────────────────────────────────────────
    def test_fornecedor_nasce_fornecedor(self):
        """Quem já estava no cadastro (e quem é criado sem dizer nada) continua
        sendo fornecedor: a aba Leads não pode encher sozinha."""
        r = self.client.post(URL, {'name': 'Operadora de sempre'}, format='json')
        self.assertEqual(r.status_code, 201, r.content[:300])
        self.assertEqual(r.json()['tipo'], 'fornecedor')

    def test_o_lead_e_o_fornecedor_vivem_na_mesma_lista(self):
        self.criar()
        self.client.post(URL, {'name': 'Operadora de sempre'}, format='json')
        todos = self.client.get(URL).json()['results']
        self.assertEqual(len(todos), 2, 'sem `?tipo=` a lista traz os dois')
        so_leads = self.client.get(URL + '?tipo=lead').json()['results']
        self.assertEqual([x['name'] for x in so_leads], ['Hotel do Evento'])

    def test_promover_a_fornecedor_e_trocar_uma_palavra(self):
        """O ponto de morarem juntos: nada se redigita."""
        lead = self.criar(contatos=[{'name': 'Ana', 'email': 'ana@hotel.pt'}])
        r = self.client.patch(f'{URL}{lead["id"]}/', {'tipo': 'fornecedor'}, format='json')
        self.assertEqual(r.status_code, 200, r.content[:300])
        self.assertEqual(r.json()['tipo'], 'fornecedor')
        self.assertEqual(r.json()['contatos'][0]['name'], 'Ana', 'o que veio do cartão tem de ficar')

    def test_tipo_estranho_vira_fornecedor(self):
        """Um valor fora das duas palavras faria o cadastro sumir das duas abas."""
        novo = self.criar(tipo='qualquer coisa')
        self.assertEqual(novo['tipo'], 'fornecedor')

    # ── O cartão de visita ────────────────────────────────────────────────────
    def test_o_cartao_sobe_e_fica_no_cadastro(self):
        lead = self.criar()
        foto = SimpleUploadedFile('cartao.png', PNG, content_type='image/png')
        r = self.client.post(f'{URL}{lead["id"]}/cartoes/', {'image': foto}, format='multipart')
        self.assertEqual(r.status_code, 201, r.content[:300])
        ficha = self.client.get(f'{URL}{lead["id"]}/').json()
        self.assertEqual(len(ficha['cartoes']), 1)
        self.assertTrue(ficha['cartoes'][0]['image'], 'o endereço da imagem tem de vir')

    def test_sao_varios_cartoes(self):
        """Frente e verso, ou três pessoas da mesma empresa."""
        lead = self.criar()
        for nome in ('frente.png', 'verso.png'):
            self.client.post(f'{URL}{lead["id"]}/cartoes/',
                             {'image': SimpleUploadedFile(nome, PNG, content_type='image/png')},
                             format='multipart')
        ficha = self.client.get(f'{URL}{lead["id"]}/').json()
        self.assertEqual(len(ficha['cartoes']), 2)
        # E a listagem diz QUANTOS sem baixar as fotos.
        linha = [x for x in self.client.get(URL).json()['results'] if x['id'] == lead['id']][0]
        self.assertEqual(linha['cartoes_count'], 2)

    def test_dá_para_tirar_um_cartão(self):
        lead = self.criar()
        r = self.client.post(f'{URL}{lead["id"]}/cartoes/',
                             {'image': SimpleUploadedFile('c.png', PNG, content_type='image/png')},
                             format='multipart')
        cid = r.json()['id']
        self.assertEqual(self.client.delete(f'{URL}{lead["id"]}/cartoes/{cid}/').status_code, 204)
        self.assertEqual(self.client.get(f'{URL}{lead["id"]}/').json()['cartoes'], [])

    def test_a_foto_vai_para_o_storage_publico_convertida(self):
        """O caminho do arquivo é o padrão da casa: pasta própria, nome em uuid
        (o nome do celular não entra no storage) e WebP — o pipeline reencoda e
        joga fora o EXIF, que num cartão fotografado leva o GPS de onde se
        estava. Em produção este storage é o S3; no dev, o disco."""
        lead = self.criar()
        r = self.client.post(f'{URL}{lead["id"]}/cartoes/',
                             {'image': SimpleUploadedFile('IMG_20261002.png', PNG, content_type='image/png')},
                             format='multipart')
        self.assertEqual(r.status_code, 201, r.content[:300])
        cartao = FornecedorCartao.objects.get(pk=r.json()['id'])
        self.assertTrue(cartao.image.name.startswith('fornecedores/cartoes/'), cartao.image.name)
        self.assertTrue(cartao.image.name.endswith('.webp'), cartao.image.name)
        self.assertNotIn('IMG_20261002', cartao.image.name)
        # E é o storage de mídia pública — o mesmo das logos e das imagens de
        # roteiro (S3 em produção), não o disco do servidor.
        self.assertIs(cartao.image.storage, public_media_storage())

    def test_apagar_o_cartao_apaga_o_ARQUIVO(self):
        """Apagar só a linha deixaria a foto no bucket para sempre: ninguém mais
        sabe que ela existe, e ela continua sendo paga e continua acessível."""
        lead = self.criar()
        r = self.client.post(f'{URL}{lead["id"]}/cartoes/',
                             {'image': SimpleUploadedFile('c.png', PNG, content_type='image/png')},
                             format='multipart')
        cartao = FornecedorCartao.objects.get(pk=r.json()['id'])
        caminho, storage = cartao.image.name, cartao.image.storage
        self.assertTrue(storage.exists(caminho))
        self.client.delete(f'{URL}{lead["id"]}/cartoes/{cartao.pk}/')
        self.assertFalse(storage.exists(caminho), 'a foto ficou órfã no storage')

    def test_a_miniatura_do_cartao_e_servida(self):
        """A grade mostra o cartão em 112 px: sem a pasta na allowlist da
        miniatura, a tela pediria o arquivo CHEIO de cada cartão (e tomaria um
        400 antes, a cada foto)."""
        from core.thumbs import caminho_de_origem
        self.assertEqual(caminho_de_origem('fornecedores/cartoes/abc123.webp'),
                         'fornecedores/cartoes/abc123.webp')
        # E a fronteira do endpoint continua de pé.
        self.assertIsNone(caminho_de_origem('passenger_docs/segredo.webp'))
        self.assertIsNone(caminho_de_origem('fornecedores/../../etc/passwd'))

    def test_arquivo_que_nao_e_imagem_nao_entra(self):
        lead = self.criar()
        r = self.client.post(f'{URL}{lead["id"]}/cartoes/',
                             {'image': SimpleUploadedFile('c.txt', b'nao sou imagem', content_type='text/plain')},
                             format='multipart')
        self.assertEqual(r.status_code, 400)

    # ── Onde a empresa fica ───────────────────────────────────────────────────
    def test_a_cidade_do_catalogo_preenche_estado_pais_e_o_texto(self):
        """Escolhida a cidade, o resto vem dela — e o texto antigo (`city`,
        `country`), que é o que a busca indexa e a exportação leva, fica igual."""
        lead = self.criar(city_ref=self.cidade.id)
        self.assertEqual(lead['lugar']['state_name'], 'Lisboa')
        self.assertEqual(lead['lugar']['country_name'], 'Portugal')
        self.assertEqual(lead['lugar']['continent_name'], 'Europa')
        obj = Fornecedor.objects.get(pk=lead['id'])
        self.assertEqual((obj.city, obj.country), ('Lisboa', 'Portugal'))

    def test_so_o_pais_tambem_vale(self):
        """Cartão que só diz "Peru" não pode exigir cidade para ser guardado."""
        lead = self.criar(country_ref=self.outro_pais.id)
        self.assertEqual(lead['lugar']['country_name'], 'Peru')
        self.assertIsNone(lead['lugar']['city'])

    def test_filtrar_por_pais_estado_e_continente(self):
        a = self.criar(city_ref=self.cidade.id)
        b = self.criar(name='Receptivo Peru', country_ref=self.outro_pais.id)
        achados = lambda qs: [x['id'] for x in self.client.get(URL + qs).json()['results']]
        self.assertEqual(achados(f'?pais={self.pais.id}'), [a['id']])
        self.assertEqual(achados(f'?estado={self.estado.id}'), [a['id']])
        self.assertEqual(achados(f'?cidade={self.cidade.id}'), [a['id']])
        self.assertEqual(sorted(achados(f'?continente={self.pais.continent_id}')), sorted([a['id'], b['id']]))

    def test_filtro_da_lista_nao_quebra_editar(self):
        """A regra da casa: pegar um pelo id não herda os filtros da listagem."""
        lead = self.criar(city_ref=self.cidade.id)
        r = self.client.patch(f'{URL}{lead["id"]}/?pais={self.outro_pais.id}',
                              {'name': 'Outro nome'}, format='json')
        self.assertEqual(r.status_code, 200, r.content[:300])

    # ── O seletor ─────────────────────────────────────────────────────────────
    def test_o_lead_aparece_no_seletor_marcado(self):
        """Fred (02/10/2026) escolheu que ele apareça junto: quem lança um custo
        precisa ver que aquele contato ainda não é fornecedor de verdade."""
        lead = self.criar()
        linhas = self.client.get(URL + '?para=seletor').json()['results']
        achado = [x for x in linhas if x['id'] == lead['id']]
        self.assertEqual(len(achado), 1, 'o lead sumiu do seletor')
        self.assertEqual(achado[0]['tipo'], 'lead')

    # ── A busca ───────────────────────────────────────────────────────────────
    def test_procura_se_pelo_nome_da_pessoa_e_pelo_evento(self):
        """Meses depois, o que se lembra é "aquele cara do WTM"."""
        self.criar(contatos=[{'name': 'Mariana Alves'}], met_at='WTM Latin America 2026')
        self.assertEqual(len(self.client.get(URL + '?search=mariana').json()['results']), 1)
        self.assertEqual(len(self.client.get(URL + '?search=WTM').json()['results']), 1)

    # ── As pessoas da empresa ─────────────────────────────────────────────────
    def test_sao_varias_pessoas_da_mesma_empresa(self):
        """Fred (03/10/2026): *"se tiver várias pessoas que eu falei da mesma
        empresa"*. De um evento voltam três cartões da mesma operadora."""
        lead = self.criar(contatos=[
            {'name': 'Mariana Alves', 'role': 'Comercial Sul', 'email': 'mari@x.com'},
            {'name': 'João Dias', 'role': 'Grupos', 'phone': '11 99999-0000'},
        ])
        self.assertEqual([c['name'] for c in lead['contatos']], ['Mariana Alves', 'João Dias'])
        # A ordem é a da lista, e é ela que diz com quem se fala primeiro.
        self.assertEqual([c['order'] for c in lead['contatos']], [0, 1])
        # A listagem mostra a PRIMEIRA, sem baixar as outras.
        linha = [x for x in self.client.get(URL).json()['results'] if x['id'] == lead['id']][0]
        self.assertEqual(linha['contato']['name'], 'Mariana Alves')

    def test_as_pessoas_sao_salvas_junto_com_a_ficha(self):
        """Um "Salvar" só: some uma pessoa da lista, entra outra, e a lista que
        chega é a verdade."""
        lead = self.criar(contatos=[{'name': 'Mariana'}, {'name': 'João'}])
        ids = [c['id'] for c in lead['contatos']]
        r = self.client.patch(f'{URL}{lead["id"]}/', {'contatos': [
            {'id': ids[1], 'name': 'João Dias', 'role': 'Grupos'},     # fica, editado
            {'name': 'Paula'},                                          # nasce
        ]}, format='json')                                              # Mariana sai
        self.assertEqual(r.status_code, 200, r.content[:300])
        self.assertEqual([c['name'] for c in r.json()['contatos']], ['João Dias', 'Paula'])

    # ── As contas de pagamento ────────────────────────────────────────────────
    def test_o_fornecedor_tem_contas_de_pagamento(self):
        """Fred (03/10/2026): no lead *"a parte financeira não importa"*; no
        fornecedor de verdade, *"tu ainda vai ter a questão dos pagamentos, o
        banco deles"*. São VÁRIAS: o hotel lá fora manda IBAN, o receptivo daqui
        manda PIX, a operadora tem conta em dólar e em real."""
        f = self.criar(tipo='fornecedor', contas=[
            {'apelido': 'PIX', 'currency': 'BRL', 'pix_key': 'contato@hotel.com.br', 'holder': 'Hotel LTDA'},
            {'apelido': 'Exterior', 'currency': 'EUR', 'iban': 'PT50000201231234567890154', 'swift': 'BCOMPTPL'},
        ])
        self.assertEqual([c['currency'] for c in f['contas']], ['BRL', 'EUR'])
        self.assertEqual(f['contas'][1]['iban'], 'PT50000201231234567890154')

    def test_tirar_uma_conta_da_lista_apaga_ela(self):
        f = self.criar(tipo='fornecedor', contas=[{'apelido': 'PIX'}, {'apelido': 'Exterior'}])
        r = self.client.patch(f'{URL}{f["id"]}/', {'contas': [{'id': f['contas'][0]['id'], 'apelido': 'PIX'}]},
                              format='json')
        self.assertEqual([c['apelido'] for c in r.json()['contas']], ['PIX'])
