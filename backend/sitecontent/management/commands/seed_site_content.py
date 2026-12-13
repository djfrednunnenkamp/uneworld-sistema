"""Semeia SiteContent (rodapé + Especialidades + Trabalhe Conosco) com os
textos que já estão hardcoded em `uneworld-lp` hoje (Layout.astro,
especialidades-uneworld/index.astro, trabalhe-conosco/index.astro,
components/TrabalheConosco.astro) — idempotente, não sobrescreve edição.

Uso:
    python manage.py seed_site_content
"""
from django.core.management.base import BaseCommand

from sitecontent.models import SiteContent


class Command(BaseCommand):
    help = 'Semeia o rodapé e as páginas Especialidades/Trabalhe Conosco com os textos atuais (idempotente).'

    def handle(self, *args, **options):
        obj = SiteContent.get()
        defaults = {
            'footer_address': 'Av. Érico Veríssimo, 595 – salas 602 e 603\nMenino Deus – Porto Alegre/RS\nCEP 90160-181',
            'footer_email': 'uneworld@uneworld.com.br',
            'footer_emergency_phone': '+55 (51) 98186.0944',
            'footer_emergency_phone_link': '+5551981860944',
            'footer_emergency_schedule': 'Das 18h de sexta-feira até às 8h de segunda.',
            'footer_emergency_note': 'Nos demais horários contate seu agente de viagem ou os telefones de urgência mencionados no seu voucher.',
            'footer_facebook_url': 'https://www.facebook.com/uneworldviagens',
            'footer_instagram_url': 'https://www.instagram.com/uneworldviagens',
            'especialidades_title': 'Especialidades UNEWorld',
            'especialidades_subtitle': 'Descubra nossas categorias exclusivas de viagem',
            'especialidades_cta_label': 'Ver todos os roteiros',
            'trabalhe_title': 'Trabalhe Conosco',
            'trabalhe_subtitle': 'Faça parte do time UneWorld! Preencha o formulário abaixo e envie-nos o seu currículo em anexo. Nosso setor de RH entrará em contato com você o mais breve possível.',
        }
        changed = False
        for field, value in defaults.items():
            if not getattr(obj, field):
                setattr(obj, field, value)
                changed = True
        if changed:
            obj.save()

        self.stdout.write(self.style.SUCCESS(f'SiteContent {"atualizado" if changed else "já preenchido"}.'))
