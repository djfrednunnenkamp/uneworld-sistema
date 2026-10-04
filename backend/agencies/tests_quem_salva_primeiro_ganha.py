"""QUEM SALVA PRIMEIRO FICA COM A AGÊNCIA — e quem chegou depois JUNTA os dados.

O gêmeo de `passengers/tests_quem_salva_primeiro_ganha.py`, pelo mesmo relato do
Fred (03/10/2026). Aqui o buraco era maior: a agência NÃO TINHA porta nenhuma de
documento único no salvamento.

O `check-cnpj` do pop-up "Nova agência" confere o documento na ENTRADA, e só
ali — e ele não vê (de propósito) o rascunho de outra pessoa. Então duas
pessoas cadastrando a mesma agência ao mesmo tempo terminavam as DUAS, e o
sistema ficava com dois cadastros do mesmo CNPJ, cada um com o seu pedaço dos
dados, e um usuário admin provisionado para o cadastro repetido. O passageiro
tinha a trava (até no banco); a agência passava reto.
"""
from django.contrib.auth.models import User
from rest_framework.test import APITestCase

from agencies.models import Agency
from users_api.models import UserPermissions

CNPJ = '12.345.678/0001-95'
SO_DIGITOS = '12345678000195'
CPF = '069.309.480-04'


def operador(username):
    u = User.objects.create_user(username, f'{username}@x.com', 'pw12345678',
                                 is_staff=True, is_superuser=True)
    UserPermissions.objects.get_or_create(user=u)
    return u


FICHA = dict(person_type='juridica', company_name='VIAGENS LTDA', name='VIAGENS',
             email='contato@viagens.com', phone='(47) 3333-0000',
             commission_rate='10.00', status='active')


class DocumentoUnicoDaAgenciaTest(APITestCase):
    def setUp(self):
        self.ana = operador('ana')
        self.bruno = operador('bruno')

    def test_o_rascunho_de_outro_nao_impede_o_cadastro_de_verdade(self):
        Agency.objects.create(name='VIAGENS', cnpj=CNPJ, status='rascunho', created_by=self.ana)
        self.client.force_authenticate(self.bruno)
        r = self.client.post('/api/agencies/', {**FICHA, 'cnpj': CNPJ}, format='json')
        self.assertEqual(r.status_code, 201, r.content[:400])

    def test_o_segundo_cadastro_do_mesmo_CNPJ_e_recusado(self):
        """Era isto que não existia: a segunda agência simplesmente nascia."""
        dona = Agency.objects.create(company_name='VIAGENS LTDA', cnpj=CNPJ,
                                     status='active', created_by=self.bruno)
        self.client.force_authenticate(self.ana)
        r = self.client.post('/api/agencies/', {**FICHA, 'cnpj': CNPJ}, format='json')
        self.assertEqual(r.status_code, 400, r.content[:400])
        self.assertIn('cnpj', r.data)
        dup = r.data.get('duplicado')
        self.assertIsNotNone(dup, 'sem o bloco, a tela só sabe dizer "já existe" e para')
        self.assertEqual(dup['id'], dona.id)
        self.assertTrue(dup['pode_juntar'])
        self.assertEqual(Agency.objects.filter(cnpj=CNPJ).count(), 1)

    def test_finalizar_o_rascunho_perdedor_e_recusado_COM_a_oferta_de_juntar(self):
        dona = Agency.objects.create(company_name='VIAGENS LTDA', cnpj=CNPJ,
                                     status='active', created_by=self.bruno)
        rascunho = Agency.objects.create(name='VIAGENS', cnpj=CNPJ, status='rascunho',
                                         created_by=self.ana)
        self.client.force_authenticate(self.ana)
        # Finalizar é mandar o `status` — o documento nem viaja no payload.
        r = self.client.patch(f'/api/agencies/{rascunho.id}/', {'status': 'active'}, format='json')
        self.assertEqual(r.status_code, 400, r.content[:400])
        self.assertEqual(r.data['duplicado']['id'], dona.id)
        self.assertTrue(r.data['duplicado']['pode_juntar'])

    def test_a_agencia_PESSOA_FISICA_tambem_e_conferida(self):
        """O documento dela mora na coluna `cpf`; olhar só `cnpj` a deixava passar."""
        dona = Agency.objects.create(person_type='fisica', company_name='ANA VIAGENS',
                                     cpf=CPF, status='active', created_by=self.bruno)
        self.client.force_authenticate(self.ana)
        r = self.client.post('/api/agencies/', {
            **FICHA, 'person_type': 'fisica', 'cpf': CPF, 'cnpj': '',
            'name': 'ANA', 'last_name': 'SOUZA',
        }, format='json')
        self.assertEqual(r.status_code, 400, r.content[:400])
        self.assertIn('cpf', r.data)
        self.assertEqual(r.data['duplicado']['id'], dona.id)

    def test_a_grafia_diferente_do_documento_nao_abre_a_porta(self):
        Agency.objects.create(company_name='VIAGENS LTDA', cnpj=SO_DIGITOS,
                              status='active', created_by=self.bruno)
        self.client.force_authenticate(self.ana)
        r = self.client.post('/api/agencies/', {**FICHA, 'cnpj': CNPJ}, format='json')
        self.assertEqual(r.status_code, 400, r.content[:400])

    def test_o_excluido_nao_se_junta_SE_REATIVA(self):
        morta = Agency.objects.create(company_name='VIAGENS LTDA', cnpj=CNPJ,
                                      status='active', is_deleted=True, created_by=self.bruno)
        self.client.force_authenticate(self.ana)
        r = self.client.post('/api/agencies/', {**FICHA, 'cnpj': CNPJ}, format='json')
        self.assertEqual(r.status_code, 400, r.content[:400])
        self.assertIn('EXCLUÍDA', str(r.data['cnpj']))
        self.assertEqual(r.data['duplicado']['id'], morta.id)
        self.assertFalse(r.data['duplicado']['pode_juntar'])

    def test_o_rascunho_CONTINUA_SALVANDO_SOZINHO_com_o_documento_ja_tomado(self):
        """A pedra do validador automático do DRF.

        Com a `UniqueConstraint` no model, o DRF pendura um `UniqueValidator`
        no campo — e ele procura em TODO mundo, ignorando a condição do
        índice (que deixa rascunho e lixeira de fora). Com ele no lugar, a
        ficha que se salva sozinha enquanto se digita PARAVA DE SALVAR assim
        que o documento batia com o de alguém: a pessoa continuava digitando e
        nada mais era gravado. É por isso que o `AgencySerializer` manda
        `extra_kwargs = {'cnpj': {'validators': []}, ...}`.
        """
        Agency.objects.create(company_name='VIAGENS LTDA', cnpj=CNPJ,
                              status='active', created_by=self.bruno)
        self.client.force_authenticate(self.ana)
        r = self.client.post('/api/agencies/',
                             {'cnpj': CNPJ, 'name': 'VIA', 'status': 'rascunho'}, format='json')
        self.assertEqual(r.status_code, 201, r.content[:400])
        rascunho = r.data['id']
        r2 = self.client.patch(f'/api/agencies/{rascunho}/',
                               {'cnpj': CNPJ, 'city': 'Blumenau', 'status': 'rascunho'},
                               format='json')
        self.assertEqual(r2.status_code, 200, r2.content[:400])

    def test_a_LIXEIRA_recebe_a_mensagem_de_reativar_e_nao_a_generica(self):
        """O validador automático diria só "já existe" — e o certo aqui é
        dizer que a agência está na lixeira e que o caminho é reativar."""
        Agency.objects.create(company_name='VIAGENS LTDA', cnpj=CNPJ,
                              status='active', is_deleted=True, created_by=self.bruno)
        self.client.force_authenticate(self.ana)
        r = self.client.post('/api/agencies/', {**FICHA, 'cnpj': CNPJ}, format='json')
        self.assertEqual(r.status_code, 400)
        self.assertIn('EXCLUÍDA', str(r.data['cnpj']))

    def test_salvar_a_propria_ficha_de_novo_continua_passando(self):
        a = Agency.objects.create(company_name='VIAGENS LTDA', cnpj=CNPJ,
                                  status='active', created_by=self.ana)
        self.client.force_authenticate(self.ana)
        r = self.client.patch(f'/api/agencies/{a.id}/', {'city': 'Blumenau'}, format='json')
        self.assertEqual(r.status_code, 200, r.content[:400])

    # ── Juntar ───────────────────────────────────────────────────────────────

    def _cenario(self):
        dona = Agency.objects.create(company_name='VIAGENS LTDA', cnpj=CNPJ, status='active',
                                     created_by=self.bruno, city='', phone='(47) 3333-0000')
        rascunho = Agency.objects.create(company_name='VIAGENS LTDA', cnpj=SO_DIGITOS,
                                         status='rascunho', created_by=self.ana,
                                         city='Blumenau', phone='(47) 3333-9999',
                                         website='https://viagens.com')
        return dona, rascunho

    def test_juntar_preenche_o_que_falta_e_o_rascunho_SOME(self):
        dona, rascunho = self._cenario()
        self.client.force_authenticate(self.ana)
        r = self.client.post('/api/agencies/juntar/', {
            'winner_id': dona.id, 'loser_ids': [rascunho.id],
            'fields': {'city': rascunho.id, 'website': rascunho.id},
        }, format='json')
        self.assertEqual(r.status_code, 200, r.content[:400])
        dona.refresh_from_db()
        self.assertEqual(dona.city, 'Blumenau')
        self.assertEqual(dona.website, 'https://viagens.com')
        self.assertEqual(dona.phone, '(47) 3333-0000', 'o conflito não escolhido não muda')
        self.assertFalse(Agency.objects.filter(pk=rascunho.pk).exists())

    def test_nao_da_para_juntar_uma_agencia_de_VERDADE_por_esta_porta(self):
        dona, _ = self._cenario()
        outra = Agency.objects.create(company_name='OUTRA', cnpj='22.222.222/0001-22',
                                      status='active', created_by=self.ana)
        self.client.force_authenticate(self.ana)
        r = self.client.post('/api/agencies/juntar/', {
            'winner_id': dona.id, 'loser_ids': [outra.id], 'fields': {},
        }, format='json')
        self.assertEqual(r.status_code, 403, r.content[:300])
        self.assertTrue(Agency.objects.filter(pk=outra.pk).exists())

    def test_nao_da_para_juntar_o_rascunho_DE_OUTRA_PESSOA(self):
        dona, rascunho = self._cenario()
        self.client.force_authenticate(self.bruno)
        r = self.client.post('/api/agencies/juntar/', {
            'winner_id': dona.id, 'loser_ids': [rascunho.id], 'fields': {},
        }, format='json')
        self.assertEqual(r.status_code, 403, r.content[:300])


# O gêmeo `ForaDoMeuAlcanceTest` existe só do lado do passageiro, e de
# propósito: usuário de agência enxerga (e cria) passageiros, mas em agências
# o `get_queryset` o prende à própria agência — ele não chega a cadastrar uma
# nova, então nunca entra nesta corrida. A cerca no `juntar` e o `pode_juntar`
# continuam sendo calculados aqui do mesmo jeito; é defesa de quem escreve a
# próxima permissão, não caminho de tela.
