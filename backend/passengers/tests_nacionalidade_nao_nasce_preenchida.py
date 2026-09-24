"""A NACIONALIDADE NÃO NASCE PREENCHIDA.

Pedido do Fred (24/09/2026): "o Brasil não pode vir pré-preenchido como
nacionalidade". O campo tinha `default='BRASILEIRA'` no model e a importação de
planilha completava o mesmo texto para quem não estivesse marcado como
estrangeiro — então o passageiro criado sem passar pelo campo (importação,
cadastro rápido, link do passageiro) nascia brasileiro.

Num campo de IDENTIDADE, preenchido sozinho é pior do que vazio: vazio a tela
cobra (é obrigatório e tem estrela ao lado); preenchido por ninguém passa por
conferido — e é assim que sai no bilhete.
"""
from django.test import TestCase

from passengers.importer import normalize_row
from passengers.models import Passenger


class NacionalidadeNaoNasceTest(TestCase):
    def test_passageiro_criado_sem_o_campo_fica_sem_nacionalidade(self):
        p = Passenger.objects.create(full_name='Fulano de Tal')
        self.assertEqual(p.nationality, '')
        p.refresh_from_db()
        self.assertEqual(p.nationality, '', 'nem o banco pode inventar uma')

    def test_o_model_nao_tem_mais_padrao(self):
        """Guarda a causa, e não só o sintoma: voltar o `default` faria o teste
        de cima continuar passando (ele passa o campo explícito? não — mas um
        `default` novo reapareceria aqui primeiro)."""
        campo = Passenger._meta.get_field('nationality')
        self.assertFalse(campo.has_default(), f'padrão de volta: {campo.default!r}')

    def test_planilha_sem_a_coluna_nao_ganha_nacionalidade(self):
        linha, _avisos = normalize_row({'full_name': 'Fulano de Tal'})
        self.assertEqual(linha['nationality'], '')

    def test_planilha_com_a_coluna_manda(self):
        linha, _avisos = normalize_row({'full_name': 'Hans', 'nationality': 'Alemã'})
        self.assertEqual(linha['nationality'], 'Alemã')

    def test_estrangeiro_tambem_continua_em_branco(self):
        """Antes o 'estrangeiro' era o único que escapava do palpite; agora não
        há palpite para escapar."""
        linha, _avisos = normalize_row({'full_name': 'Hans', 'is_foreign': 'sim'})
        self.assertEqual(linha['nationality'], '')
