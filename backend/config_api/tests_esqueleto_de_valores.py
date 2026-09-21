"""O ESQUELETO DE VALORES — a aba Valores já montada no roteiro novo.

Precificar começava da folha em branco: alguém tinha de lembrar quais custos
existem, em que moeda se cota, qual a quantidade-base e quanto é o markup — e
redigitar as mesmas taxas com os mesmos valores. Quem esquecia um custo, vendia
sem ele.

Havia duas seções tentando ajudar, cada uma com um pedaço ("Taxas padrão do
roteiro" e "Padrões dos Valores"), e nenhuma sabia da outra. Viraram uma só.

O que este arquivo trava é o que faz o esqueleto ser útil sem ser perigoso:

  · ele SERVE a um tipo de roteiro (categoria, modalidade, origem), e lista
    vazia quer dizer "qualquer um";
  · escolhendo sozinho, ganha o MAIS ESPECÍFICO — senão o genérico que atende a
    tudo venceria sempre, e ninguém entenderia por que o esqueleto certo não
    entrou;
  · ele é COPIADO, nunca ligado: mexer no cadastro não reescreve roteiro que já
    foi cotado;
  · custo SEM VALOR é o ponto, não um defeito — "Hotel 1" entra esperando a
    cotação;
  · roteiro que já tem custos não recebe nada (duplicação).
"""
from datetime import date
from decimal import Decimal

from django.contrib.auth.models import User
from rest_framework.test import APITestCase

from config_api.models import (ConfigItineraryCategory, ConfigPricingSkeleton,
                               ConfigPricingSkeletonItem)
from core.esqueletoDeValores import aplicar_esqueleto, esqueleto_para, esqueletos_do_roteiro
from itineraries.models import Itinerary, ItineraryPricingConfig
from users_api.models import UserPermissions


class EsqueletoTest(APITestCase):

    def setUp(self):
        u = User.objects.create_user('op', 'op@x.com', 'pw12345678')
        u.is_superuser = u.is_staff = True
        u.save()
        UserPermissions.objects.get_or_create(user=u)
        self.client.force_authenticate(user=u)
        self.internacional, _ = ConfigItineraryCategory.objects.get_or_create(name='Internacional')
        self.nacional, _ = ConfigItineraryCategory.objects.get_or_create(name='Nacional')

    def _esqueleto(self, nome, **extra):
        itens = extra.pop('itens', [])
        e = ConfigPricingSkeleton.objects.create(name=nome, **extra)
        for i, linha in enumerate(itens):
            ConfigPricingSkeletonItem.objects.create(skeleton=e, order=i, **linha)
        return e

    def _roteiro(self, **extra):
        dados = dict(name='ZZ Roteiro', start_date=date(2027, 5, 1), end_date=date(2027, 5, 10),
                     product_kind='proprio', product_origin='uneworld')
        dados.update(extra)
        return Itinerary.objects.create(**dados)

    # ── A quem o esqueleto serve ────────────────────────────────────────────

    def test_lista_vazia_serve_a_qualquer_roteiro(self):
        """É o padrão, e é o que faz um esqueleto simples funcionar sem que
        ninguém precise entender os três eixos."""
        self._esqueleto('Geral')
        self.assertEqual(esqueleto_para(self._roteiro()).name, 'Geral')

    def test_o_eixo_que_nao_casa_tira_o_esqueleto_da_lista(self):
        self._esqueleto('Só nacional', categories=['Nacional'])
        it = self._roteiro(category=self.internacional)
        self.assertIsNone(esqueleto_para(it))

    def test_os_tres_eixos_valem_juntos(self):
        self._esqueleto('Certo', categories=['Internacional'],
                        product_kinds=['proprio'], product_origins=['uneworld'])
        it = self._roteiro(category=self.internacional)
        self.assertEqual(esqueleto_para(it).name, 'Certo')
        # troca UM eixo e ele deixa de servir
        it.product_origin = 'parceiros'
        self.assertIsNone(esqueleto_para(it))

    def test_entre_dois_que_servem_ganha_o_mais_especifico(self):
        """O genérico atende a tudo — se ele ganhasse, o esqueleto feito para
        aquele caso nunca entraria, e ninguém entenderia por quê.

        Os nomes e a ordem são de propósito CONTRA a resposta certa: o genérico
        vem antes por nome e por ordem, então só a especificidade pode salvar o
        outro. Com nomes inocentes este teste passava sozinho, sem exercer a
        regra que diz testar."""
        self._esqueleto('AAA genérico', order=0)
        self._esqueleto('ZZZ Europa aéreo', order=9, categories=['Internacional'],
                        product_kinds=['proprio'], product_origins=['uneworld'])
        it = self._roteiro(category=self.internacional)
        self.assertEqual(esqueleto_para(it).name, 'ZZZ Europa aéreo')

    def test_empate_de_especificidade_vale_a_ordem_do_cadastro(self):
        self._esqueleto('Segundo', categories=['Internacional'], order=2)
        self._esqueleto('Primeiro', categories=['Internacional'], order=1)
        it = self._roteiro(category=self.internacional)
        self.assertEqual(esqueleto_para(it).name, 'Primeiro')

    def test_esqueleto_desligado_nao_entra(self):
        self._esqueleto('Aposentado', is_active=False)
        self.assertIsNone(esqueleto_para(self._roteiro()))

    def test_a_lista_vem_do_mais_especifico_ao_menos(self):
        """É a ordem do dropdown de quem cria o roteiro: o que serve primeiro."""
        self._esqueleto('AAA genérico', order=0)
        self._esqueleto('ZZZ específico', order=9, categories=['Internacional'],
                        product_kinds=['proprio'])
        nomes = [e.name for e in esqueletos_do_roteiro('Internacional', 'proprio', 'uneworld')]
        self.assertEqual(nomes, ['ZZZ específico', 'AAA genérico'])

    # ── O que ele monta no roteiro ──────────────────────────────────────────

    def test_traz_a_configuracao_do_calculo(self):
        self._esqueleto('Com cálculo', base_pax=25, free_pax=2, margin_percent=Decimal('65'),
                        final_fee_percent=Decimal('3.5'))
        it = self._roteiro()
        aplicar_esqueleto(it)
        cfg = ItineraryPricingConfig.objects.get(itinerary=it)
        self.assertEqual(cfg.base_pax, 25)
        self.assertEqual(cfg.free_pax, 2)
        self.assertEqual(cfg.margin_percent, Decimal('65'))
        self.assertEqual(cfg.final_fee_percent, Decimal('3.500'))

    def test_traz_a_moeda_base(self):
        self._esqueleto('Em dólar', base_currency='USD')
        it = self._roteiro()
        aplicar_esqueleto(it)
        it.refresh_from_db()
        self.assertEqual(it.base_currency, 'USD')

    def test_esqueleto_sem_moeda_nao_opina(self):
        """Nem todo esqueleto quer decidir isso; o roteiro fica com a que tinha."""
        it = self._roteiro()
        antes = it.base_currency
        self._esqueleto('Sem moeda', base_currency='')
        aplicar_esqueleto(it)
        it.refresh_from_db()
        self.assertEqual(it.base_currency, antes)

    def test_traz_os_custos_com_e_sem_valor(self):
        """O ponto do esqueleto: o hotel entra DESCRITO e sem valor, esperando a
        cotação; a taxa, que é sempre a mesma, entra com valor e tudo."""
        self._esqueleto('Europa', itens=[
            dict(description='Hotel 1 — duplo', category='Hospedagem'),
            dict(description='Taxa de serviço', category='Taxas', is_fee=True,
                 unit_value=Decimal('180'), cost_type='per_person'),
        ])
        it = self._roteiro()
        aplicar_esqueleto(it)
        custos = list(it.cost_items.order_by('order'))
        self.assertEqual([c.description for c in custos], ['Hotel 1 — duplo', 'Taxa de serviço'])
        self.assertEqual(custos[0].unit_value, Decimal('0.000000'))
        self.assertEqual(custos[1].unit_value, Decimal('180.000000'))
        self.assertTrue(custos[1].is_fee)

    def test_por_pessoa_nao_tem_rateio(self):
        """Só o custo DO GRUPO se divide — a mesma regra do resto do sistema."""
        self._esqueleto('R', itens=[
            dict(description='Por pessoa', cost_type='per_person', rateio_rule='base'),
            dict(description='Do grupo', cost_type='group', rateio_rule='base'),
        ])
        it = self._roteiro()
        aplicar_esqueleto(it)
        por_pessoa, do_grupo = it.cost_items.order_by('order')
        self.assertEqual(por_pessoa.rateio_rule, 'none')
        self.assertEqual(do_grupo.rateio_rule, 'base')

    def test_linha_desligada_nao_vira_custo(self):
        self._esqueleto('Com aposentada', itens=[
            dict(description='Vale'), dict(description='Não vale', is_active=False),
        ])
        it = self._roteiro()
        aplicar_esqueleto(it)
        self.assertEqual([c.description for c in it.cost_items.all()], ['Vale'])

    # ── As bordas ───────────────────────────────────────────────────────────

    def test_roteiro_que_ja_tem_custos_nao_recebe_nada(self):
        """É a DUPLICAÇÃO: os custos vieram do roteiro de origem, e acrescentar
        o esqueleto por cima os deixaria em dobro."""
        from itineraries.models import ItineraryCostItem
        self._esqueleto('Geral', itens=[dict(description='Do esqueleto')])
        it = self._roteiro()
        ItineraryCostItem.objects.create(itinerary=it, description='Já existia')
        self.assertIsNone(aplicar_esqueleto(it))
        self.assertEqual([c.description for c in it.cost_items.all()], ['Já existia'])

    def test_sem_esqueleto_nenhum_o_roteiro_nasce_vazio_e_nao_quebra(self):
        it = self._roteiro()
        self.assertIsNone(aplicar_esqueleto(it))
        self.assertEqual(it.cost_items.count(), 0)

    def test_escolher_na_mao_vence_a_escolha_automatica(self):
        """Quem cria pode pegar um esqueleto que normalmente não serviria — o
        dropdown mostra todos, com os que servem em cima."""
        self._esqueleto('O automático', categories=['Internacional'])
        escolhido = self._esqueleto('O que eu quis', categories=['Nacional'],
                                    itens=[dict(description='Do escolhido')])
        it = self._roteiro(category=self.internacional)
        self.assertEqual(aplicar_esqueleto(it, escolhido).name, 'O que eu quis')
        self.assertEqual([c.description for c in it.cost_items.all()], ['Do escolhido'])

    def test_mexer_no_esqueleto_nao_reescreve_roteiro_que_ja_existe(self):
        """A regra da casa: o custo de um roteiro é o que foi cotado para aquela
        viagem. Um acerto de cadastro não pode mudar preço já vendido."""
        e = self._esqueleto('Geral', base_pax=10, itens=[dict(description='Hotel 1')])
        it = self._roteiro()
        aplicar_esqueleto(it)
        e.base_pax = 99
        e.save()
        ConfigPricingSkeletonItem.objects.create(skeleton=e, description='Custo novo')
        cfg = ItineraryPricingConfig.objects.get(itinerary=it)
        self.assertEqual(cfg.base_pax, 10)
        self.assertEqual(it.cost_items.count(), 1)

    # ── A API ───────────────────────────────────────────────────────────────

    def test_a_api_grava_o_esqueleto_com_as_linhas_juntas(self):
        """As linhas viajam DENTRO do esqueleto: em dois passos, a tela poderia
        gravar o esqueleto e falhar nos custos, deixando o cadastro pela metade."""
        r = self.client.post('/api/config/pricing-skeletons/', {
            'name': 'Europa aéreo', 'categories': ['Internacional'],
            'product_kinds': ['proprio'], 'base_currency': 'USD', 'base_pax': 20,
            'items': [{'description': 'Hotel 1'}, {'description': 'Taxa', 'unit_value': '180'}],
        }, format='json')
        self.assertEqual(r.status_code, 201, r.data)
        self.assertEqual(len(r.data['items']), 2)
        e = ConfigPricingSkeleton.objects.get(pk=r.data['id'])
        self.assertEqual([i.description for i in e.items.all()], ['Hotel 1', 'Taxa'])

    def test_a_api_aceita_linha_sem_campo_nenhum(self):
        """NADA é obrigatório na linha do esqueleto.

        Quem escreve o esqueleto está listando o que VAI ser cotado: não sabe o
        fornecedor, nem o valor, nem quando paga — às vezes nem o nome. Exigir
        qualquer campo ali seria pedir a resposta antes da pergunta."""
        r = self.client.post('/api/config/pricing-skeletons/', {
            'name': 'Em branco', 'items': [{}, {'category': 'Hospedagem'}],
        }, format='json')
        self.assertEqual(r.status_code, 201, r.data)
        e = ConfigPricingSkeleton.objects.get(pk=r.data['id'])
        self.assertEqual([i.description for i in e.items.all()], ['', ''])

    def test_custo_sem_nome_nao_chega_em_branco_no_roteiro(self):
        """A linha pode ser vazia no CADASTRO, mas no roteiro ela é uma linha
        da tabela de custos: sem nome nenhum, viraria uma linha em branco que
        ninguém sabe o que é. A categoria — que a sub-aba sempre preenche —
        serve de nome; sem ela, 'Custo'."""
        self._esqueleto('Vazios', itens=[
            dict(description='', category='Hospedagem'),
            dict(description='', category=''),
        ])
        it = self._roteiro()
        aplicar_esqueleto(it)
        self.assertEqual([c.description for c in it.cost_items.order_by('order')],
                         ['Hospedagem', 'Custo'])

    def test_o_esqueleto_nao_carrega_campo_que_ninguem_le(self):
        """Margem mínima, quantidade mínima e máxima NÃO voltam para cá.

        Vieram de espelhar o modelo do roteiro, onde também quase não fazem
        nada: a margem mínima marca a linha em `pricing.py`, mas "Preços
        finais" calcula no navegador e nunca pede essa conta; a quantidade
        mínima é o piso de um laço de `break_even()`, servido por um endpoint
        que nenhuma tela chama; a máxima não é lida em lugar nenhum — quem
        manda na capacidade é a Disponibilidade.

        O único efeito de preenchê-los era ruim: entram na foto publicada, e
        mexer neles apagava o selo "publicado" sem nada ter mudado. Um campo
        que só sabe causar dano é pior que um campo ausente."""
        for campo in ('min_pax', 'max_pax', 'min_margin_percent'):
            self.assertNotIn(campo, [f.name for f in ConfigPricingSkeleton._meta.fields],
                             f'{campo} voltou ao esqueleto')
            self.assertNotIn(campo, ConfigPricingSkeleton.CAMPOS_DO_CALCULO,
                             f'{campo} voltou a ser copiado para o roteiro')
        # e a API não pode aceitá-los de fininho
        r = self.client.post('/api/config/pricing-skeletons/',
                             {'name': 'X', 'min_pax': 5, 'max_pax': 40, 'min_margin_percent': 30},
                             format='json')
        self.assertEqual(r.status_code, 201, r.data)
        for campo in ('min_pax', 'max_pax', 'min_margin_percent'):
            self.assertNotIn(campo, r.data)

    def test_a_api_recusa_eixo_que_o_roteiro_nao_conhece(self):
        """Guardado, ele viraria um filtro que nunca casa — e o esqueleto
        sumiria da lista sem explicação nenhuma."""
        r = self.client.post('/api/config/pricing-skeletons/',
                             {'name': 'X', 'product_kinds': ['inventado']}, format='json')
        self.assertEqual(r.status_code, 400)
        r2 = self.client.post('/api/config/pricing-skeletons/',
                              {'name': 'X', 'categories': ['Interplanetário']}, format='json')
        self.assertEqual(r2.status_code, 400)

    def test_reordenar_muda_o_desempate(self):
        """A ordem da lista NÃO é enfeite: é o desempate da escolha automática.

        Dois jeitos de montar o mesmo "Internacional · bloqueios · UneWorld"
        empatam em especificidade — e aí entra o primeiro da lista. Sem poder
        arrastar, o preferido seria o que tem o nome alfabeticamente menor."""
        a = self._esqueleto('AAA', categories=['Internacional'], order=0,
                            itens=[dict(description='Do AAA')])
        z = self._esqueleto('ZZZ', categories=['Internacional'], order=1,
                            itens=[dict(description='Do ZZZ')])
        it = self._roteiro(category=self.internacional)
        self.assertEqual(esqueleto_para(it).name, 'AAA')

        # arrasta o ZZZ para cima
        r = self.client.post('/api/config/pricing-skeletons/reorder/',
                             {'ids': [z.id, a.id]}, format='json')
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(esqueleto_para(it).name, 'ZZZ',
                         'a ordem da lista tem de mandar no desempate')

    def test_a_ordem_nao_vence_a_especificidade(self):
        """Pôr o genérico em primeiro não pode fazer ele ganhar do específico:
        a ordem desempata QUEM JÁ EMPATOU, não decide a disputa."""
        generico = self._esqueleto('Genérico', order=0)
        especifico = self._esqueleto('Específico', categories=['Internacional'], order=9)
        self.client.post('/api/config/pricing-skeletons/reorder/',
                         {'ids': [generico.id, especifico.id]}, format='json')
        it = self._roteiro(category=self.internacional)
        self.assertEqual(esqueleto_para(it).name, 'Específico')

    def test_reordenar_com_lista_vazia_nao_quebra(self):
        r = self.client.post('/api/config/pricing-skeletons/reorder/', {'ids': []}, format='json')
        self.assertEqual(r.status_code, 200)

    def test_duplicar_traz_as_linhas_junto(self):
        """Duplicar existe para mexer num item sem desmontar o que já funciona —
        uma cópia sem os custos não serviria para isso."""
        e = self._esqueleto('Original', itens=[dict(description='Hotel 1'), dict(description='Guia')])
        r = self.client.post(f'/api/config/pricing-skeletons/{e.id}/duplicar/', {}, format='json')
        self.assertEqual(r.status_code, 201, r.data)
        self.assertEqual(r.data['name'], 'Original (cópia)')
        copia = ConfigPricingSkeleton.objects.get(pk=r.data['id'])
        self.assertEqual([i.description for i in copia.items.all()], ['Hotel 1', 'Guia'])
        self.assertEqual(e.items.count(), 2, 'a original não pode perder as linhas')

    def test_campo_vazio_quer_dizer_NENHUM_esqueleto(self):
        """O × do dropdown não é "deixa o sistema escolher" — é "nenhum".

        A tela mostra na caixa o esqueleto que vai entrar; limpar a caixa é uma
        decisão, e cair no automático depois disso montaria a aba Valores com
        números que a pessoa acabou de tirar da frente."""
        self._esqueleto('Serve a tudo', itens=[dict(description='Hotel 1')])
        r = self.client.post('/api/itineraries/', {
            'name': 'ZZ Sem esqueleto', 'start_date': '2027-05-01', 'end_date': '2027-05-10',
            'category': self.internacional.id, 'pricing_skeleton': '',
        }, format='json')
        self.assertEqual(r.status_code, 201, r.data)
        it = Itinerary.objects.get(pk=r.data['id'])
        self.assertEqual(it.cost_items.count(), 0)
        self.assertFalse(ItineraryPricingConfig.objects.filter(itinerary=it).exists())

    def test_quem_nao_fala_de_esqueleto_continua_no_automatico(self):
        """Uma integração, ou qualquer porta que não conheça o campo, continua
        ganhando o que serve ao roteiro. NÃO mandar é diferente de mandar
        vazio — e é essa diferença que deixa o × existir."""
        self._esqueleto('Serve a tudo', itens=[dict(description='Hotel 1')])
        r = self.client.post('/api/itineraries/', {
            'name': 'ZZ Sem falar', 'start_date': '2027-05-01', 'end_date': '2027-05-10',
            'category': self.internacional.id,
        }, format='json')
        self.assertEqual(r.status_code, 201, r.data)
        it = Itinerary.objects.get(pk=r.data['id'])
        self.assertEqual([c.description for c in it.cost_items.all()], ['Hotel 1'])

    def test_esqueleto_apagado_entre_abrir_e_criar_nao_vira_outro(self):
        """Pedir um esqueleto que não existe mais nasce SEM esqueleto: entrar
        com OUTRO seria montar a aba Valores com números que ninguém escolheu,
        e com o nome de um esqueleto que a tela nunca mostrou."""
        self._esqueleto('Serve a tudo', itens=[dict(description='Hotel 1')])
        r = self.client.post('/api/itineraries/', {
            'name': 'ZZ Fantasma', 'start_date': '2027-05-01', 'end_date': '2027-05-10',
            'category': self.internacional.id, 'pricing_skeleton': 999999,
        }, format='json')
        self.assertEqual(r.status_code, 201, r.data)
        self.assertEqual(Itinerary.objects.get(pk=r.data['id']).cost_items.count(), 0)

    def test_o_roteiro_novo_nasce_com_o_esqueleto_escolhido(self):
        e = self._esqueleto('Escolhido', itens=[dict(description='Hotel 1')], base_pax=22)
        r = self.client.post('/api/itineraries/', {
            'name': 'ZZ Novo', 'start_date': '2027-05-01', 'end_date': '2027-05-10',
            'category': self.internacional.id, 'pricing_skeleton': e.id,
        }, format='json')
        self.assertEqual(r.status_code, 201, r.data)
        it = Itinerary.objects.get(pk=r.data['id'])
        self.assertEqual([c.description for c in it.cost_items.all()], ['Hotel 1'])
        self.assertEqual(ItineraryPricingConfig.objects.get(itinerary=it).base_pax, 22)
