"""O seletor tem de achar quem existe.

O relato: "procuro o nome da pessoa para adicionar na lista e não acho — mas
vou na página de Passageiros e ela está lá". Três causas, todas reproduzidas
antes de consertar:

  1. RASCUNHO. O cadastro nasce como rascunho no salvamento automático da ficha,
     e a busca excluía rascunho sempre. A pessoa aparecia na aba "Rascunhos" da
     página e sumia de toda busca — inclusive do seletor que a colocaria na
     viagem. É o "acho lá e não acho aqui", ao pé da letra.
  2. CPF COM PONTUAÇÃO. O banco guarda "069.309.480-04" e ninguém digita assim;
     digitando "069309" o servidor respondia nada. A página acha porque filtra
     no navegador, ignorando pontuação — mais uma razão para uma achar e a
     outra não.
  3. O NOME QUE CONGELA. Quem salvasse só `first_name` (com `update_fields`)
     deixava o `full_name` — o campo por onde a busca procura — no valor
     antigo. Ninguém faz isso hoje; a blindagem impede que volte.

E a correção de fundo, na segunda classe deste arquivo: quem entra numa viagem
deixa de ser rascunho. Alguém a colocou num grupo — não é mais um começo de
cadastro.
"""
from datetime import timedelta

from django.contrib.auth.models import User
from django.utils import timezone
from rest_framework.test import APIClient, APITestCase

from agencies.models import Agency
from passengers.models import Passenger
from trips.models import ListEnrollment, PassengerList
from users_api.models import UserPermissions


class SeletorAchaAPessoaTest(APITestCase):
    def setUp(self):
        self.u = User.objects.create_user('op', 'op@x.com', 'pw12345678')
        self.u.is_superuser = self.u.is_staff = True
        self.u.save()
        UserPermissions.objects.get_or_create(user=self.u)
        self.client = APIClient()
        self.client.force_authenticate(self.u)
        self.ag = Agency.objects.create(name='Agência A')

    def _buscar(self, termo, **extra):
        p = {'search': termo, 'page_size': 50}
        p.update(extra)
        r = self.client.get('/api/passengers/', p)
        self.assertEqual(r.status_code, 200, r.data)
        linhas = r.data.get('results', r.data if isinstance(r.data, list) else [])
        return [x.get('full_name') for x in linhas]

    # ── 1. O rascunho ───────────────────────────────────────────────────────
    def test_procurando_pelo_nome_o_rascunho_aparece(self):
        """O caso do relato: entrou sem nome, foi nomeado depois."""
        p = Passenger.objects.create(first_name='', last_name='',
                                     status='rascunho', created_by=self.u)
        p.first_name, p.last_name = 'MARIA', 'DAS DORES'
        p.save()
        self.assertIn('MARIA DAS DORES', self._buscar('MARIA'))
        self.assertIn('MARIA DAS DORES', self._buscar('DAS DORES'))

    def test_sem_termo_de_busca_o_rascunho_continua_fora_da_listagem(self):
        """Cadastro pela metade não polui a tela de trabalho — ele tem a aba
        dele. A regra muda só quando alguém PROCURA um nome."""
        Passenger.objects.create(first_name='MARIA', last_name='DAS DORES',
                                 status='rascunho', created_by=self.u)
        self.assertEqual(self._buscar(''), [])
        self.assertIn('MARIA DAS DORES', self._buscar('', status='rascunho'))

    def test_o_rascunho_de_outra_pessoa_continua_privado(self):
        """Rascunho é de quem criou — buscar não pode furar isso."""
        outro = User.objects.create_user('outro', 'o@x.com', 'pw12345678')
        Passenger.objects.create(first_name='SIGILO', last_name='ALHEIO',
                                 status='rascunho', created_by=outro)
        self.assertEqual(self._buscar('SIGILO'), [])

    # ── 2. O CPF ────────────────────────────────────────────────────────────
    def test_cpf_digitado_so_com_numeros_acha(self):
        Passenger.objects.create(first_name='JOANA', last_name='LIMA', cpf='069.309.480-04')
        self.assertIn('JOANA LIMA', self._buscar('069309'))
        self.assertIn('JOANA LIMA', self._buscar('06930948004'))
        # e continua achando do jeito que está gravado
        self.assertIn('JOANA LIMA', self._buscar('069.309.480-04'))

    def test_telefone_tambem_acha_pelos_numeros(self):
        Passenger.objects.create(first_name='CARLOS', last_name='REIS', phone1='(51) 99328-8377')
        self.assertIn('CARLOS REIS', self._buscar('99328'))

    # ── 5. Os outros documentos ─────────────────────────────────────────────
    def test_rg_e_passaporte_tambem_acham(self):
        """A página de Passageiros passou a procurar por qualquer atributo
        (Fred, 30/09/2026). O servidor procura pelos mesmos documentos: senão o
        mesmo termo acha na lista e não acha no seletor."""
        Passenger.objects.create(first_name='LUCIA', last_name='PRADO',
                                 rg='12.345.678-9', passport='FX998877')
        self.assertIn('LUCIA PRADO', self._buscar('FX998877'))
        self.assertIn('LUCIA PRADO', self._buscar('12.345.678-9'))
        self.assertIn('LUCIA PRADO', self._buscar('123456789'))

    def test_primeiro_e_ultimo_nome_tambem_acham(self):
        """Quem entrou sem `full_name` montado (importação, cadastro rápido)
        continua achável pelas partes do nome."""
        p = Passenger.objects.create(first_name='OTAVIO', last_name='BRANDAO')
        Passenger.objects.filter(pk=p.pk).update(full_name='')
        self.assertEqual(len(self._buscar('OTAVIO')), 1)
        self.assertEqual(len(self._buscar('BRANDAO')), 1)

    # ── 3. O nome que congela ───────────────────────────────────────────────
    def test_salvar_so_o_primeiro_nome_nao_deixa_a_busca_para_tras(self):
        p = Passenger.objects.create(first_name='ANTIGO', last_name='SOBRENOME')
        p.first_name = 'NOVO'
        p.save(update_fields=['first_name'])
        p.refresh_from_db()
        self.assertEqual(p.full_name, 'NOVO SOBRENOME')
        self.assertIn('NOVO SOBRENOME', self._buscar('NOVO'))

    # ── 4. O recorte por agência ────────────────────────────────────────────
    def test_o_recorte_por_agencia_esconde_quem_nao_tem_agencia(self):
        """A quarta causa, a que sobrou depois das três acima (relato repetido em
        22/09/2026): o seletor da RESERVA mandava `?agency=` e o servidor
        devolvia só quem está vinculado àquela agência. A ficha do passageiro
        não pede agência, então quase ninguém tem — e a pessoa recém-cadastrada
        na página de Passageiros "não existia" na reserva.

        O servidor continua honrando `?agency=` (é um recorte legítimo para
        quem o pede); o que muda é que o SELETOR não o pede mais — ele recebe
        `agency_ids` e ordena/etiqueta no navegador. Este teste trava os dois
        lados do contrato."""
        sem = Passenger.objects.create(first_name='SEM', last_name='AGENCIA')
        com = Passenger.objects.create(first_name='COM', last_name='AGENCIA')
        com.agencies.add(self.ag)
        # Com o recorte, quem não tem agência SOME — é o que o seletor fazia.
        self.assertEqual(self._buscar('AGENCIA', agency=self.ag.id), ['COM AGENCIA'])
        # Sem o recorte, os dois aparecem, e a resposta diz de quem cada um é.
        r = self.client.get('/api/passengers/', {'search': 'AGENCIA', 'page_size': 50})
        por_nome = {x['full_name']: x['agency_ids'] for x in r.data['results']}
        self.assertEqual(por_nome, {'SEM AGENCIA': [], 'COM AGENCIA': [self.ag.id]})
        self.assertIn(sem.full_name, por_nome)


class EntrarNaViagemPromoveTest(APITestCase):
    """Quem entra numa lista de passageiros não é mais um cadastro pela metade."""

    def setUp(self):
        self.u = User.objects.create_user('op', 'op@x.com', 'pw12345678')
        self.u.is_superuser = self.u.is_staff = True
        self.u.save()
        UserPermissions.objects.get_or_create(user=self.u)
        self.client = APIClient()
        self.client.force_authenticate(self.u)
        hoje = timezone.localdate()
        self.lista = PassengerList.objects.create(name='Grupo', list_type='aereo',
                                                  start_date=hoje, end_date=hoje + timedelta(days=5))

    def test_entrar_na_lista_deixa_de_ser_rascunho(self):
        p = Passenger.objects.create(first_name='PEDRO', last_name='ALVES',
                                     status='rascunho', created_by=self.u)
        ListEnrollment.objects.create(passenger_list=self.lista, passenger=p)
        p.refresh_from_db()
        self.assertEqual(p.status, 'active')

    def test_quem_ja_estava_ativo_nao_e_tocado(self):
        p = Passenger.objects.create(first_name='ANA', last_name='DIAS', status='inativo')
        ListEnrollment.objects.create(passenger_list=self.lista, passenger=p)
        p.refresh_from_db()
        self.assertEqual(p.status, 'inativo', 'a promoção é só do rascunho')

    def test_linha_de_bloqueio_sem_passageiro_nao_quebra(self):
        e = ListEnrollment.objects.create(passenger_list=self.lista, passenger=None,
                                          is_block=True, block_agency='Agência X')
        self.assertIsNone(e.passenger)
