"""O GUIA É O NÚMERO 1 DA LISTA.

O relato do Fred (01/10/2026), olhando a lista 27: *"o guia aparece em primeiro
na lista, mas ele não é o número um — ele é o 40. Sempre que o guia for botado
na lista, ele vira o número um e reorganiza toda a lista nos números certos. E
isso vale lá pros PDFs também."*

O número que a tela e os PDFs mostram é a POSIÇÃO da inscrição
(`ListEnrollment.Meta.ordering`), então a regra vive no `order_in_list` — e não
em cada lugar que desenha um número. O que estes testes travam:

  · marcar a função "Guia" põe a pessoa em primeiro e renumera o resto;
  · quem não é equipe nunca troca de lugar entre si — só desce um;
  · entrar na lista como guia de cadastro já entra em primeiro;
  · desmarcar devolve a ordem;
  · quem entra DEPOIS entra no fim, e não na frente do guia (era o buraco: a
    criação pela tela não gravava `order_in_list` e o `0` de fábrica jogaria o
    recém-chegado para o topo de uma lista já numerada).
"""
from datetime import timedelta

from django.contrib.auth.models import User
from django.utils import timezone
from rest_framework.test import APITestCase

from passengers.models import Passenger
from trips.models import CrewRole, ListEnrollment, PassengerList
from trips.ordem_da_lista import ordenar_com_guia_primeiro, proxima_ordem
from users_api.models import UserPermissions


class GuiaEmPrimeiroTest(APITestCase):
    def setUp(self):
        self.u = User.objects.create_user('op', 'op@x.com', 'pw12345678',
                                          is_staff=True, is_superuser=True)
        UserPermissions.objects.get_or_create(user=self.u)
        self.client.force_authenticate(self.u)
        hoje = timezone.localdate()
        self.pl = PassengerList.objects.create(name='Grupo Japão', list_type='aereo',
                                               start_date=hoje, end_date=hoje + timedelta(days=10))
        self.guia_role = CrewRole.objects.create(name='Guia')
        self.motorista = CrewRole.objects.create(name='Motorista')
        # Quatro pessoas, na ordem em que entraram.
        self.pessoas = []
        for i, nome in enumerate(['ALDEMIR', 'ELIZABETE', 'SONIA', 'SUZANA']):
            p = Passenger.objects.create(first_name=nome, last_name='TESTE')
            self.pessoas.append(ListEnrollment.objects.create(
                passenger_list=self.pl, passenger=p, order_in_list=i))

    def _ordem(self):
        """Os nomes na ordem em que a lista é lida — a mesma que a tela e os PDFs."""
        return [(e.passenger.first_name if e.passenger else e.block_agency)
                for e in self.pl.list_enrollments.all()]

    def _marcar(self, inscricao, *papeis):
        r = self.client.patch(
            f'/api/trips/lists/{self.pl.id}/passageiros/{inscricao.id}/',
            {'crew_roles': [p.id for p in papeis]}, format='json')
        self.assertEqual(r.status_code, 200, r.content[:300])
        return r

    # ── A regra ──────────────────────────────────────────────────────────────
    def test_marcar_a_funcao_guia_poe_a_pessoa_em_primeiro(self):
        """O caso do relato: a última da lista é marcada guia e vira o número 1."""
        suzana = self.pessoas[3]
        self.assertEqual(self._ordem()[0], 'ALDEMIR')
        self._marcar(suzana, self.guia_role)
        self.assertEqual(self._ordem(), ['SUZANA', 'ALDEMIR', 'ELIZABETE', 'SONIA'])

    def test_quem_nao_e_equipe_so_desce_um(self):
        """A ordem relativa de quem não é equipe não muda — ninguém "embaralha"."""
        self._marcar(self.pessoas[3], self.guia_role)
        self.assertEqual(self._ordem()[1:], ['ALDEMIR', 'ELIZABETE', 'SONIA'])

    def test_os_numeros_ficam_densos_e_sem_buraco(self):
        self._marcar(self.pessoas[3], self.guia_role)
        ordens = list(self.pl.list_enrollments.values_list('order_in_list', flat=True))
        self.assertEqual(ordens, [0, 1, 2, 3])

    def test_o_resto_da_equipe_vem_logo_atras_do_guia(self):
        """Mesma regra que a tela já usa para pôr a acomodação da equipe no topo."""
        self._marcar(self.pessoas[3], self.guia_role)
        self._marcar(self.pessoas[2], self.motorista)
        self.assertEqual(self._ordem(), ['SUZANA', 'SONIA', 'ALDEMIR', 'ELIZABETE'])

    def test_desmarcar_devolve_a_pessoa_ao_lugar_dela(self):
        """A regra é REVERSÍVEL porque a ordem é calculada da chegada, e não
        empurrada a partir da anterior: se fosse empurrada, o lugar antigo não
        estaria guardado em parte nenhuma e a pessoa ficaria em primeiro para
        sempre."""
        suzana = self.pessoas[3]
        self._marcar(suzana, self.guia_role)
        self.assertEqual(self._ordem()[0], 'SUZANA')
        self._marcar(suzana)          # sem função nenhuma
        self.assertEqual(self._ordem(), ['ALDEMIR', 'ELIZABETE', 'SONIA', 'SUZANA'])

    def test_a_resposta_do_patch_ja_traz_a_ordem_nova(self):
        """A tela redesenha com o que o PATCH devolveu: se a resposta viesse com
        a ordem velha, o número certo só apareceria no próximo F5."""
        r = self._marcar(self.pessoas[3], self.guia_role)
        self.assertEqual(r.data['order_in_list'], 0)

    # ── Entrar na lista ──────────────────────────────────────────────────────
    def test_guia_de_cadastro_entra_ja_em_primeiro(self):
        """`is_guide` marca a função sozinho — e com ela vem o número 1."""
        p = Passenger.objects.create(first_name='FRED', last_name='GUIA', is_guide=True)
        r = self.client.post(f'/api/trips/lists/{self.pl.id}/passageiros/',
                             {'passenger': p.id}, format='json')
        self.assertEqual(r.status_code, 201, r.content[:300])
        self.assertEqual(self._ordem()[0], 'FRED')
        self.assertEqual(r.data['order_in_list'], 0, 'a resposta precisa trazer a ordem nova')

    def test_quem_entra_depois_entra_no_FIM_e_nao_na_frente_do_guia(self):
        """O buraco que a renumeração abriria: a criação pela tela não gravava
        `order_in_list`, e o `0` de fábrica jogaria o recém-chegado para o topo
        de uma lista já numerada."""
        self._marcar(self.pessoas[3], self.guia_role)
        novo = Passenger.objects.create(first_name='ULTIMO', last_name='A CHEGAR')
        r = self.client.post(f'/api/trips/lists/{self.pl.id}/passageiros/',
                             {'passenger': novo.id}, format='json')
        self.assertEqual(r.status_code, 201, r.content[:300])
        self.assertEqual(self._ordem(), ['SUZANA', 'ALDEMIR', 'ELIZABETE', 'SONIA', 'ULTIMO'])

    def test_bloqueio_criado_em_lote_tambem_entra_no_fim(self):
        self._marcar(self.pessoas[3], self.guia_role)
        r = self.client.post(f'/api/trips/lists/{self.pl.id}/passageiros/',
                             {'is_block': True, 'block_agency': 'PROMOTRIP', 'block_quantity': 3},
                             format='json')
        self.assertEqual(r.status_code, 201, r.content[:300])
        self.assertEqual(self._ordem()[0], 'SUZANA')
        self.assertEqual(self._ordem()[-3:], ['PROMOTRIP', 'PROMOTRIP', 'PROMOTRIP'])
        ordens = list(self.pl.list_enrollments.values_list('order_in_list', flat=True))
        self.assertEqual(len(set(ordens)), len(ordens), 'duas linhas com a mesma ordem')

    # ── A função em si ───────────────────────────────────────────────────────
    def test_renumerar_de_novo_nao_mexe_em_nada(self):
        """Idempotente: chamar à toa é barato e não gera linha de auditoria."""
        self._marcar(self.pessoas[3], self.guia_role)
        self.assertEqual(ordenar_com_guia_primeiro(self.pl), 0)

    def test_lista_vazia_nao_quebra(self):
        hoje = timezone.localdate()
        vazia = PassengerList.objects.create(name='Vazia', list_type='aereo',
                                             start_date=hoje, end_date=hoje)
        self.assertEqual(ordenar_com_guia_primeiro(vazia), 0)
        self.assertEqual(proxima_ordem(vazia), 0)

    def test_funcao_guia_com_acento_ou_caixa_diferente_conta_igual(self):
        """O catálogo de funções é editável: já houve "GUIA" e "Guia" convivendo."""
        gritado = CrewRole.objects.create(name='GUIA')
        self._marcar(self.pessoas[2], gritado)
        self.assertEqual(self._ordem()[0], 'SONIA')

    def test_cancelado_continua_na_ordem_e_nao_vira_o_primeiro(self):
        """Cancelado não ocupa número na tela, mas também não pode ser promovido
        a número 1 só por estar no topo da ordem gravada."""
        self.pessoas[0].enrollment_status = 'cancelado'
        self.pessoas[0].save(update_fields=['enrollment_status'])
        self._marcar(self.pessoas[3], self.guia_role)
        self.assertEqual(self._ordem()[0], 'SUZANA')
