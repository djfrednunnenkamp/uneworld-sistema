"""O LINK DO COMBO VALE ATÉ O DIA SEGUINTE AO FIM DA VIAGEM.

Pedido do Fred (25/09/2026): *"a viagem termina dia 10, o link fica válido até
o dia 11, e depois perde a validade"*. O material é para a viagem — passaporte,
visto e aéreo de quarenta pessoas — e um endereço aberto para sempre é o tipo
de coisa de que ninguém lembra até vazar.
"""
import datetime

from django.test import TestCase
from django.utils import timezone

from vouchers.views import validade_do_combo


class ValidadeDoComboTest(TestCase):
    def test_a_viagem_termina_dia_10_o_link_vale_ate_o_fim_do_dia_11(self):
        vale = validade_do_combo(datetime.date(2026, 4, 10))
        local = timezone.localtime(vale)
        self.assertEqual((local.day, local.month), (11, 4))
        self.assertEqual((local.hour, local.minute), (23, 59),
                         'até o FIM do dia 11: quem abre às 23h ainda está dentro')

    def test_atravessa_o_mes_e_o_ano_sem_susto(self):
        self.assertEqual(timezone.localtime(validade_do_combo(datetime.date(2026, 4, 30))).day, 1)
        virada = timezone.localtime(validade_do_combo(datetime.date(2026, 12, 31)))
        self.assertEqual((virada.day, virada.month, virada.year), (1, 1, 2027))

    def test_sem_data_de_fim_o_link_NAO_ganha_prazo(self):
        """Inventar um prazo seria desligar o material de alguém sem aviso."""
        self.assertIsNone(validade_do_combo(None))

    def test_passada_a_data_o_link_esta_vencido(self):
        from drive.models import DrivePublicLink
        viagem_que_acabou = timezone.localdate() - datetime.timedelta(days=3)
        self.assertTrue(DrivePublicLink(expires_at=validade_do_combo(viagem_que_acabou)).expirado)
        viagem_que_vem = timezone.localdate() + datetime.timedelta(days=3)
        self.assertFalse(DrivePublicLink(expires_at=validade_do_combo(viagem_que_vem)).expirado)
