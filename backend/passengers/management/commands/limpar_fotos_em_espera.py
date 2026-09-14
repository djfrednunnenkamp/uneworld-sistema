"""Varredura das fotos que ficaram esperando um formulário que nunca chegou.

A desistência normal a própria página avisa (`descartar`, por `sendBeacon`), e
qualquer chamada da porta pública já limpa o que passou da idade. Este comando é
a rede embaixo disso: dá para agendar e dá para rodar à mão quando alguém quiser
ter certeza de que não sobrou nada no disco.
"""
import datetime

from django.core.management.base import BaseCommand
from django.utils import timezone

from passengers.models import DocumentUploadStaging
from passengers.views import HORAS_DA_FOTO_EM_ESPERA


class Command(BaseCommand):
    help = 'Apaga as fotos em espera mais velhas que o limite (padrão: %d horas).' % HORAS_DA_FOTO_EM_ESPERA

    def add_arguments(self, parser):
        parser.add_argument('--horas', type=int, default=HORAS_DA_FOTO_EM_ESPERA)

    def handle(self, *args, **opts):
        limite = timezone.now() - datetime.timedelta(hours=opts['horas'])
        antigas = list(DocumentUploadStaging.objects.filter(created_at__lt=limite))
        for espera in antigas:
            espera.apagar_com_arquivo()
        self.stdout.write(self.style.SUCCESS(
            f'{len(antigas)} foto(s) em espera apagada(s) (mais velhas que {opts["horas"]}h).'))
