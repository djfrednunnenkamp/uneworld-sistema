"""QUEM SALVA PRIMEIRO FICA COM A FICHA — e quem chegou depois JUNTA os dados.

Relato do Fred (03/10/2026): *"uma pessoa já criou essa pessoa nos rascunhos, e
uma terceira pessoa vai tentar criar outra com aquele mesmo CPF... o sistema vai
bloquear isso? A pessoa que botar ela no sistema primeiro ganha. Não importa se
está nos rascunhos. A outra pessoa vai salvar agora a pessoa dos rascunhos, vai
dizer: não, essa pessoa já existe, você gostaria de juntar os itens? Aí só
preenche os campos que não estão preenchidos da pessoa"*.

A corrida, em três tempos:
  1. ANA começa o cadastro do CPF X. Vira rascunho (privado dela).
  2. BRUNO cadastra o MESMO CPF do zero e FINALIZA. Ele ganhou — rascunho não
     reserva documento.
  3. ANA volta ao rascunho e finaliza. A porta recusa, mas não é um beco: a
     recusa leva o bloco `duplicado` dizendo de quem é a ficha e que dá para
     juntar. O `juntar` então completa a ficha do Bruno com o que só a Ana
     tinha, e o rascunho dela some.
"""
from django.contrib.auth.models import User
from rest_framework.test import APITestCase

from agencies.models import Agency, AgencyMember
from passengers.models import Passenger
from users_api.models import UserPermissions

CPF = '069.309.480-04'
SO_DIGITOS = '06930948004'


def operador(username):
    u = User.objects.create_user(username, f'{username}@x.com', 'pw12345678',
                                 is_staff=True, is_superuser=True)
    UserPermissions.objects.get_or_create(user=u)
    return u


FICHA_COMPLETA = dict(
    first_name='ANA', last_name='SOUZA', email='ana@x.com', gender='Feminino',
    birth_date='1990-01-01', phone1='(47) 99999-0000', nationality='BRASILEIRA',
    status='active',
)


class QuemSalvaPrimeiroGanhaTest(APITestCase):
    def setUp(self):
        self.ana = operador('ana')
        self.bruno = operador('bruno')

    # ── 1 e 2: o rascunho não reserva o documento ────────────────────────────

    def test_o_rascunho_de_outro_nao_impede_o_cadastro_de_verdade(self):
        """O rascunho da Ana não pode travar o Bruno: meio cadastro, privado
        dela, não é cadastro."""
        Passenger.objects.create(first_name='ANA', cpf=CPF, status='rascunho',
                                 created_by=self.ana)
        self.client.force_authenticate(self.bruno)
        r = self.client.post('/api/passengers/', {**FICHA_COMPLETA, 'cpf': CPF}, format='json')
        self.assertEqual(r.status_code, 201, r.content[:400])

    # ── 3: a recusa que oferece saída ────────────────────────────────────────

    def test_finalizar_o_rascunho_perdedor_e_recusado_COM_a_oferta_de_juntar(self):
        dono = Passenger.objects.create(full_name='ANA SOUZA', cpf=CPF, status='active',
                                        created_by=self.bruno)
        rascunho = Passenger.objects.create(first_name='ANA', cpf=SO_DIGITOS,
                                            status='rascunho', created_by=self.ana)
        self.client.force_authenticate(self.ana)
        r = self.client.patch(f'/api/passengers/{rascunho.id}/',
                              {'cpf': SO_DIGITOS, 'status': 'active'}, format='json')
        self.assertEqual(r.status_code, 400, 'a segunda ficha não pode nascer')
        self.assertIn('cpf', r.data, 'o campo tem de acender vermelho')
        dup = r.data.get('duplicado')
        self.assertIsNotNone(dup, 'sem o bloco, a tela só sabe dizer "já existe" e para')
        self.assertEqual(dup['id'], dono.id)
        self.assertEqual(dup['nome'], 'ANA SOUZA')
        self.assertTrue(dup['pode_juntar'])
        self.assertFalse(dup['excluido'])

    def test_a_grafia_diferente_do_CPF_nao_abre_a_porta(self):
        """Um digitou com ponto, o outro sem: é o mesmo documento."""
        Passenger.objects.create(full_name='ANA SOUZA', cpf=SO_DIGITOS, status='active',
                                 created_by=self.bruno)
        self.client.force_authenticate(self.ana)
        r = self.client.post('/api/passengers/', {**FICHA_COMPLETA, 'cpf': CPF}, format='json')
        self.assertEqual(r.status_code, 400, r.content[:300])
        self.assertIsNotNone(r.data.get('duplicado'))

    def test_o_excluido_nao_se_junta_SE_REATIVA(self):
        morto = Passenger.objects.create(full_name='ANA SOUZA', cpf=CPF, status='active',
                                         is_deleted=True, created_by=self.bruno)
        self.client.force_authenticate(self.ana)
        r = self.client.post('/api/passengers/', {**FICHA_COMPLETA, 'cpf': CPF}, format='json')
        self.assertEqual(r.status_code, 400)
        self.assertIn('EXCLUÍDO', str(r.data['cpf']))
        self.assertEqual(r.data['duplicado']['id'], morto.id)
        self.assertFalse(r.data['duplicado']['pode_juntar'],
                         'juntar com um excluído esconderia a ficha de novo')

    def test_salvar_a_propria_ficha_de_novo_continua_passando(self):
        """O CPF que não mudou nunca é cobrado — senão a edição travaria."""
        p = Passenger.objects.create(full_name='ANA SOUZA', cpf=CPF, status='active',
                                     created_by=self.ana)
        self.client.force_authenticate(self.ana)
        r = self.client.patch(f'/api/passengers/{p.id}/', {'city': 'Blumenau'}, format='json')
        self.assertEqual(r.status_code, 200, r.content[:300])

    # ── E-mail: o mesmo impasse, com UMA diferença de banco ─────────────────

    def test_o_email_repetido_tambem_oferece_juntar(self):
        dono = Passenger.objects.create(full_name='ANA SOUZA', cpf='111.222.333-96',
                                        email='ana@x.com', status='active',
                                        created_by=self.bruno)
        self.client.force_authenticate(self.ana)
        r = self.client.post('/api/passengers/', {**FICHA_COMPLETA, 'cpf': CPF}, format='json')
        self.assertEqual(r.status_code, 400, r.content[:300])
        self.assertIn('email', r.data)
        self.assertEqual(r.data['duplicado']['id'], dono.id)
        self.assertEqual(r.data['duplicado']['campo'], 'email')
        self.assertTrue(r.data['duplicado']['pode_juntar'])

    def test_o_CPF_fala_primeiro_quando_os_dois_batem(self):
        """Choque de documento E de e-mail na mesma ficha: a oferta é a do
        documento, que é quem diz que são a mesma pessoa."""
        Passenger.objects.create(full_name='ANA SOUZA', cpf=CPF, email='ana@x.com',
                                 status='active', created_by=self.bruno)
        self.client.force_authenticate(self.ana)
        r = self.client.post('/api/passengers/', {**FICHA_COMPLETA, 'cpf': CPF}, format='json')
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.data['duplicado']['campo'], 'cpf')

    def test_o_email_preso_num_rascunho_ALHEIO_explica_o_que_houve(self):
        """AQUI O RASCUNHO RESERVA, e não é escolha nossa: o `unique` do
        e-mail é do campo, sem condição (o do CPF é índice condicional e deixa
        rascunho de fora). Ignorar o rascunho trocaria um 400 explicado por um
        500 do banco — então a saída é a frase dizer por que a ficha que está
        no caminho não aparece em lugar nenhum: ela é privada de quem a criou."""
        Passenger.objects.create(first_name='ANA', email='ana@x.com',
                                 status='rascunho', created_by=self.bruno)
        self.client.force_authenticate(self.ana)
        r = self.client.post('/api/passengers/', {**FICHA_COMPLETA, 'cpf': CPF}, format='json')
        self.assertEqual(r.status_code, 400)
        self.assertIn('outra pessoa ainda não terminou', str(r.data['email']))
        self.assertNotIn('duplicado', r.data, 'rascunho alheio não se oferece para juntar')

    def test_o_email_preso_num_rascunho_MEU_me_manda_de_volta_para_ele(self):
        Passenger.objects.create(first_name='ANA', email='ana@x.com',
                                 status='rascunho', created_by=self.ana)
        self.client.force_authenticate(self.ana)
        r = self.client.post('/api/passengers/', {**FICHA_COMPLETA, 'cpf': CPF}, format='json')
        self.assertEqual(r.status_code, 400)
        self.assertIn('Rascunhos', str(r.data['email']))

    def test_o_proprio_rascunho_continua_salvando_sozinho_com_o_email_dele(self):
        """O autosave reenvia o mesmo e-mail a cada tecla: se ele se cobrasse,
        a ficha parava de salvar sozinha no meio da digitação."""
        rascunho = Passenger.objects.create(first_name='ANA', email='ana@x.com',
                                            status='rascunho', created_by=self.ana)
        self.client.force_authenticate(self.ana)
        r = self.client.patch(f'/api/passengers/{rascunho.id}/',
                              {'email': 'ana@x.com', 'city': 'Blumenau',
                               'status': 'rascunho'}, format='json')
        self.assertEqual(r.status_code, 200, r.content[:300])

    # ── Juntar ───────────────────────────────────────────────────────────────

    def _cenario(self):
        """A ficha que venceu (crua) e o rascunho que perdeu (cheio)."""
        dono = Passenger.objects.create(
            first_name='ANA', last_name='SOUZA', cpf=CPF, status='active',
            created_by=self.bruno, city='', phone1='', profession='Dentista')
        rascunho = Passenger.objects.create(
            first_name='ANA', last_name='SOUZA', cpf=SO_DIGITOS, status='rascunho',
            created_by=self.ana, city='Blumenau', phone1='(47) 98888-1111',
            passport='AB123456', profession='Médica')
        return dono, rascunho

    def test_juntar_preenche_o_que_falta_e_o_rascunho_SOME(self):
        dono, rascunho = self._cenario()
        self.client.force_authenticate(self.ana)
        r = self.client.post('/api/passengers/juntar/', {
            'winner_id': dono.id, 'loser_ids': [rascunho.id],
            # o que faltava na ficha que venceu vem do rascunho
            'fields': {'city': rascunho.id, 'phone1': rascunho.id, 'passport': rascunho.id},
        }, format='json')
        self.assertEqual(r.status_code, 200, r.content[:400])
        dono.refresh_from_db()
        self.assertEqual(dono.city, 'Blumenau')
        self.assertEqual(dono.phone1, '(47) 98888-1111')
        self.assertEqual(dono.passport, 'AB123456')
        self.assertFalse(Passenger.objects.filter(pk=rascunho.pk).exists(),
                         'o rascunho nunca foi um cadastro — não vai para a lixeira')

    def test_juntar_respeita_o_campo_escolhido_no_conflito(self):
        """Onde os dois tinham valor, vale o que a pessoa escolheu no pop-up.

        Profissão: a ficha que venceu diz "Dentista", o rascunho diz "Médica".
        O pop-up pergunta, e aqui a resposta foi o rascunho."""
        dono, rascunho = self._cenario()
        self.client.force_authenticate(self.ana)
        r = self.client.post('/api/passengers/juntar/', {
            'winner_id': dono.id, 'loser_ids': [rascunho.id],
            'fields': {'profession': rascunho.id},
        }, format='json')
        self.assertEqual(r.status_code, 200, r.content[:400])
        dono.refresh_from_db()
        self.assertEqual(dono.profession, 'Médica')

    def test_o_que_nao_foi_escolhido_fica_como_estava_na_ficha_que_venceu(self):
        """O silêncio do pop-up é "não mexe": quem venceu mantém o dela."""
        dono, rascunho = self._cenario()
        self.client.force_authenticate(self.ana)
        r = self.client.post('/api/passengers/juntar/', {
            'winner_id': dono.id, 'loser_ids': [rascunho.id],
            'fields': {'city': rascunho.id},
        }, format='json')
        self.assertEqual(r.status_code, 200, r.content[:400])
        dono.refresh_from_db()
        self.assertEqual(dono.city, 'Blumenau', 'o buraco se preenche')
        self.assertEqual(dono.profession, 'Dentista', 'o conflito não escolhido não muda')

    def test_juntar_leva_junto_os_documentos_do_rascunho(self):
        from passengers.models import PassengerDocument
        dono, rascunho = self._cenario()
        doc = PassengerDocument.objects.create(passenger=rascunho, doc_type='rg')
        self.client.force_authenticate(self.ana)
        r = self.client.post('/api/passengers/juntar/', {
            'winner_id': dono.id, 'loser_ids': [rascunho.id], 'fields': {},
        }, format='json')
        self.assertEqual(r.status_code, 200, r.content[:400])
        doc.refresh_from_db()
        self.assertEqual(doc.passenger_id, dono.id, 'o documento anexado não pode sumir junto')

    # ── As cercas do `juntar` ────────────────────────────────────────────────

    def test_nao_da_para_juntar_uma_ficha_de_VERDADE_por_esta_porta(self):
        """`juntar` é edição; apagar cadastro de verdade é o `merge` da lista."""
        dono, _ = self._cenario()
        outra = Passenger.objects.create(full_name='BIA', cpf='111.222.333-96',
                                         status='active', created_by=self.ana)
        self.client.force_authenticate(self.ana)
        r = self.client.post('/api/passengers/juntar/', {
            'winner_id': dono.id, 'loser_ids': [outra.id], 'fields': {},
        }, format='json')
        self.assertEqual(r.status_code, 403, r.content[:300])
        self.assertTrue(Passenger.objects.filter(pk=outra.pk).exists())

    def test_nao_da_para_juntar_o_rascunho_DE_OUTRA_PESSOA(self):
        dono, rascunho = self._cenario()
        self.client.force_authenticate(self.bruno)   # o rascunho é da Ana
        r = self.client.post('/api/passengers/juntar/', {
            'winner_id': dono.id, 'loser_ids': [rascunho.id], 'fields': {},
        }, format='json')
        self.assertEqual(r.status_code, 403, r.content[:300])
        self.assertTrue(Passenger.objects.filter(pk=rascunho.pk).exists())


class ForaDoMeuAlcanceTest(APITestCase):
    """Usuário de agência não escreve — nem espia — na ficha de outra agência.

    Para ele a recusa continua sendo uma recusa: o bloco vem sem `pode_juntar`,
    e a porta do `juntar` responde 403 mesmo que ele invente o id."""

    def setUp(self):
        self.minha = Agency.objects.create(name='MINHA', cnpj='11.111.111/0001-11')
        self.outra = Agency.objects.create(name='OUTRA', cnpj='22.222.222/0001-22')
        self.eu = User.objects.create_user('agente', 'a@x.com', 'pw12345678')
        p = UserPermissions.objects.create(user=self.eu)
        for k in ('passengers_view_basic', 'passengers_view_full', 'passengers_edit'):
            setattr(p, k, True)
        p.save()
        AgencyMember.objects.create(agency=self.minha, user=self.eu, role='admin')
        self.client.force_authenticate(self.eu)

    def test_a_ficha_da_outra_agencia_nao_vira_oferta_de_juntar(self):
        alheia = Passenger.objects.create(full_name='ANA SOUZA', cpf=CPF, status='active')
        alheia.agencies.set([self.outra])
        rascunho = Passenger.objects.create(first_name='ANA', cpf=CPF, status='rascunho',
                                            created_by=self.eu)
        rascunho.agencies.set([self.minha])
        r = self.client.patch(f'/api/passengers/{rascunho.id}/',
                              {'cpf': CPF, 'status': 'active'}, format='json')
        self.assertEqual(r.status_code, 400)
        self.assertFalse(r.data['duplicado']['pode_juntar'])

        r2 = self.client.post('/api/passengers/juntar/', {
            'winner_id': alheia.id, 'loser_ids': [rascunho.id], 'fields': {'city': rascunho.id},
        }, format='json')
        self.assertEqual(r2.status_code, 403, r2.content[:300])
