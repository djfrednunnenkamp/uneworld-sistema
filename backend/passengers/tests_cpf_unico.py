"""A limpeza dos CPFs repetidos — e a trava que impede novos.

Pedido do Fred (24/09/2026): *"tu vai excluir o CPF que está na lixeira e só vai
deixar o cadastro ativo, e daí botar a regra de fato na migração — e isso também
tem que funcionar no servidor real de deploy"*.

Estes testes rodam a MESMA função que a migração roda (`passengers/cpf_unico`),
com os modelos de verdade: é o que dá para confiar que o deploy vai se comportar
como a máquina do Fred.
"""
from django.db import IntegrityError, transaction
from django.test import TestCase

from passengers.cpf_unico import (CpfsQueSoUmaPessoaResolve, Ficha, TentouApagarUmVivo,
                                  _apagar_de_vez, canonico, canonizar, decidir,
                                  grupos_repetidos, limpar)
from passengers.models import Passenger
from trips.models import ListEnrollment, PassengerList


class FormaUnicaDoCpfTest(TestCase):
    def test_o_mesmo_documento_vira_o_mesmo_texto(self):
        for cru in ('069.309.480-04', '06930948004', ' 069309480-04 ', '069.309.480 - 04'):
            self.assertEqual(canonico(cru), '069.309.480-04', cru)

    def test_o_que_nao_e_cpf_fica_como_est(self):
        """Documento estrangeiro, cadastro pela metade, lixo antigo: inventar um
        formato para isso seria estragar o dado em vez de arrumá-lo."""
        self.assertEqual(canonico(''), '')
        self.assertEqual(canonico(None), '')
        self.assertEqual(canonico('  X-99 '), 'X-99')

    def test_o_save_canoniza_por_qualquer_porta(self):
        p = Passenger.objects.create(first_name='Ana', last_name='Lima', cpf='06930948004')
        p.refresh_from_db()
        self.assertEqual(p.cpf, '069.309.480-04')

    def test_canonizar_arruma_o_que_ja_estava_gravado(self):
        # Escreve por baixo do `save()` (como as planilhas antigas fizeram).
        p = Passenger.objects.create(first_name='Ana', last_name='Lima', cpf='069.309.480-04')
        Passenger.objects.filter(pk=p.pk).update(cpf='06930948004')
        self.assertEqual(canonizar(Passenger), 1)
        p.refresh_from_db()
        self.assertEqual(p.cpf, '069.309.480-04')


class QuemFicaTest(TestCase):
    """A DECISÃO, sem banco — de propósito.

    Com o índice único no lugar, nem dá para CRIAR a repetição num teste: ela
    só existe em bancos anteriores à regra. A conta que a migração roda é pura
    (`decidir`), e é assim que ela se testa — os dados são o mínimo que ela
    precisa: quem está na lixeira e quem tem histórico.
    """
    CPF = '069.309.480-04'

    def _decidir(self, *fichas):
        return decidir({self.CPF: list(fichas)})

    def test_a_lixeira_perde_para_o_vivo(self):
        """A regra que o Fred deu: some o excluído, fica o ativo."""
        apagar, arquivar, impasses = self._decidir(Ficha(1, False, True), Ficha(2, True, True))
        self.assertEqual([(pk, m) for _, pk, m in apagar], [(2, 'estava na lixeira')])
        self.assertEqual(arquivar, [])
        self.assertEqual(impasses, [])

    def test_a_lixeira_perde_mesmo_tendo_historico(self):
        """Ele já estava fora do sistema; o que fica é a ficha que se usa."""
        apagar, _, _ = self._decidir(Ficha(1, False, False), Ficha(2, True, True))
        self.assertEqual([pk for _, pk, _ in apagar], [2])

    def test_so_na_lixeira_fica_o_mais_recente(self):
        apagar, _, _ = self._decidir(Ficha(1, True, False), Ficha(2, True, False))
        self.assertEqual([pk for _, pk, _ in apagar], [1])

    def test_o_vivo_repetido_vai_para_a_LIXEIRA_e_nao_some(self):
        """A exigência do Fred: cadastro vivo NUNCA é apagado por uma migração.

        O repetido sem história sai da lista pelo mesmo caminho que a tela usa
        — a lixeira —, e volta com um clique em "Restaurar". Como o índice
        único ignora quem está na lixeira, isso já resolve a repetição."""
        apagar, arquivar, impasses = self._decidir(Ficha(1, False, True), Ficha(2, False, False))
        self.assertEqual(apagar, [], 'nada de apagar de vez um cadastro vivo')
        self.assertEqual([pk for _, pk, _ in arquivar], [2])
        self.assertEqual(impasses, [])

    def test_a_sobra_vai_para_a_lixeira_mesmo_sendo_a_mais_antiga(self):
        apagar, arquivar, _ = self._decidir(Ficha(1, False, False), Ficha(2, False, True))
        self.assertEqual(apagar, [])
        self.assertEqual([pk for _, pk, _ in arquivar], [1])

    def test_sem_historia_em_nenhum_fica_o_mais_antigo(self):
        apagar, arquivar, _ = self._decidir(Ficha(1, False, False), Ficha(2, False, False), Ficha(3, False, False))
        self.assertEqual(apagar, [])
        self.assertEqual([pk for _, pk, _ in arquivar], [2, 3])

    def test_dois_com_historia_sao_um_impasse(self):
        """Escolher por conta própria seria esconder trabalho de alguém."""
        apagar, arquivar, impasses = self._decidir(Ficha(1, False, True), Ficha(2, False, True))
        self.assertEqual(apagar, [])
        self.assertEqual(arquivar, [])
        self.assertEqual(impasses, [(self.CPF, [1, 2])])

    def test_o_impasse_nao_impede_a_lixeira_de_ser_limpa_do_resto(self):
        """Um CPF em impasse não segura a limpeza de OUTRO — mas a migração só
        apaga quando não há impasse nenhum (ver `limpar`)."""
        apagar, _, impasses = decidir({
            '111.444.777-35': [Ficha(1, False, True), Ficha(2, True, False)],
            self.CPF: [Ficha(3, False, True), Ficha(4, False, True)],
        })
        self.assertEqual([pk for _, pk, _ in apagar], [2])
        self.assertEqual(impasses, [(self.CPF, [3, 4])])


class LimpezaNoBancoTest(TestCase):
    """A ponta que fala com o banco: o caso que o índice único ainda permite
    criar (um na lixeira, um ativo) — que é justamente o do relato."""
    CPF = '069.309.480-04'

    def test_a_trava_estoura_em_vez_de_apagar_um_vivo(self):
        """A promessa não é de intenção: é conferida no banco, na última linha
        antes do DELETE. Se a conta lá em cima errar um dia, a migração para."""
        vivo = Passenger.objects.create(first_name='Vivo', last_name='Teste', cpf=self.CPF)
        with self.assertRaises(TentouApagarUmVivo):
            _apagar_de_vez(Passenger, vivo.pk)
        self.assertTrue(Passenger.objects.filter(pk=vivo.pk).exists())

    # O CAMINHO "VIVO REPETIDO → LIXEIRA" NÃO SE CONSTRÓI AQUI, e isso é a
    # prova de que a trava funciona: com o índice único no lugar, nem
    # `queryset.update()` cria a repetição entre vivos (ver
    # `test_o_impasse_NAO_SE_CONSTROI_MAIS_no_banco`). Ele só existe em banco
    # anterior à regra — que é justamente onde a migração roda. A decisão está
    # coberta em `QuemFicaTest`, e o que este arquivo garante do lado do banco
    # é o que importa: apagar de vez SÓ quem está na lixeira (o teste acima).

    def test_o_excluido_some_e_o_ativo_fica(self):
        morto = Passenger.objects.create(first_name='Morto', last_name='Teste', cpf=self.CPF)
        Passenger.objects.filter(pk=morto.pk).update(is_deleted=True)
        vivo = Passenger.objects.create(first_name='Vivo', last_name='Teste', cpf=self.CPF)
        limpar(Passenger, escrever=lambda *_: None)
        self.assertTrue(Passenger.objects.filter(pk=vivo.pk).exists())
        self.assertFalse(Passenger.objects.filter(pk=morto.pk).exists())

    def test_a_forma_de_escrever_nao_esconde_a_repeticao(self):
        morto = Passenger.objects.create(first_name='Morto', last_name='Teste', cpf=self.CPF)
        Passenger.objects.filter(pk=morto.pk).update(is_deleted=True, cpf='06930948004')
        vivo = Passenger.objects.create(first_name='Vivo', last_name='Teste', cpf=self.CPF)
        canonizar(Passenger)
        limpar(Passenger, escrever=lambda *_: None)
        self.assertEqual(Passenger.objects.filter(pk__in=[vivo.pk, morto.pk]).count(), 1)

    def test_o_impasse_NAO_SE_CONSTROI_MAIS_no_banco(self):
        """E isto é a prova de que a trava funciona.

        O impasse (duas fichas vivas com o mesmo CPF) só existe em banco
        anterior a esta regra: aqui, nem `queryset.update()` — que passa por
        baixo do `save()` — consegue criar a repetição. Por isso a decisão do
        impasse é testada em `QuemFicaTest`, sem banco: é lá que ela cabe.
        """
        a = Passenger.objects.create(first_name='Um', last_name='Teste', cpf=self.CPF)
        b = Passenger.objects.create(first_name='Outro', last_name='Teste', cpf='111.444.777-35')
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Passenger.objects.filter(pk=b.pk).update(cpf=self.CPF)
        self.assertEqual(Passenger.objects.filter(pk=a.pk).count(), 1)

    def test_rascunho_nao_entra_na_conta(self):
        vivo = Passenger.objects.create(first_name='Vivo', last_name='Teste', cpf=self.CPF)
        rasc = Passenger.objects.create(first_name='Meio', last_name='Caminho', cpf=self.CPF, status='rascunho')
        self.assertEqual(grupos_repetidos(Passenger), {})
        limpar(Passenger, escrever=lambda *_: None)
        self.assertEqual(Passenger.objects.filter(pk__in=[vivo.pk, rasc.pk]).count(), 2)


class TravaNoBancoTest(TestCase):
    """O índice único: a trava que vale para QUALQUER caminho — inclusive a
    importação de planilha, que escreve direto no model."""
    CPF = '069.309.480-04'

    def test_o_banco_recusa_o_segundo_cadastro_ativo(self):
        Passenger.objects.create(first_name='Ana', last_name='Lima', cpf=self.CPF)
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Passenger.objects.create(first_name='Outra', last_name='Pessoa', cpf=self.CPF)

    def test_o_banco_recusa_mesmo_com_o_cpf_escrito_de_outro_jeito(self):
        """É o `save()` que canoniza — sem ele, as duas formas passariam."""
        Passenger.objects.create(first_name='Ana', last_name='Lima', cpf=self.CPF)
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Passenger.objects.create(first_name='Outra', last_name='Pessoa', cpf='06930948004')

    def test_a_lixeira_e_o_rascunho_ficam_de_fora_da_trava(self):
        """Excluir e recadastrar tem de continuar possível (o excluído guarda o
        CPF), e o rascunho é meio cadastro."""
        p = Passenger.objects.create(first_name='Ana', last_name='Lima', cpf=self.CPF)
        Passenger.objects.filter(pk=p.pk).update(is_deleted=True)
        Passenger.objects.create(first_name='Ana', last_name='Lima', cpf=self.CPF)
        Passenger.objects.create(first_name='Meio', last_name='Caminho', cpf=self.CPF, status='rascunho')

    def test_estrangeiro_sem_cpf_nao_disputa_nada(self):
        Passenger.objects.create(first_name='John', last_name='Doe', cpf='')
        Passenger.objects.create(first_name='Jane', last_name='Doe', cpf='')
