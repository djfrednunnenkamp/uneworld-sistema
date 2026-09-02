"""Semeia HomeContent/HomeDestinationCard com os textos que já estão
hardcoded em `uneworld-lp/src/pages/index.astro` hoje — assim o painel
mostra o conteúdo REAL da home desde o primeiro acesso, em vez de campos
vazios (idempotente: não sobrescreve o que já foi editado).

Uso:
    python manage.py seed_home_content
"""
from django.core.management.base import BaseCommand

from sitecontent.models import HomeContent, HomeDestinationCard

CARD_TITLES = {
    'brasil': 'BRASIL',
    'america-central': 'CARIBE E AMÉRICA CENTRAL',
    'america-do-sul': 'AMÉRICA DO SUL',
    'america-do-norte': 'AMÉRICA DO NORTE',
    'europa': 'EUROPA',
    'asia': 'ÁSIA',
    'africa': 'ÁFRICA',
    'oriente-medio': 'ORIENTE MÉDIO',
}


class Command(BaseCommand):
    help = 'Semeia o conteúdo da home com os textos atuais do site (idempotente).'

    def handle(self, *args, **options):
        obj = HomeContent.get()
        defaults = {
            'hero_eyebrow': '35 anos de roteiros sob medida',
            'hero_title': 'Cada viagem, documentada como deveria ser.',
            'hero_lede': 'Há 35 anos montamos roteiros internacionais dia a dia — voos, hospedagem e passeios confirmados antes de chegar ao seu agente de viagens.',
            'hero_cta_primary_label': 'Ver roteiros',
            'hero_cta_secondary_label': 'Sou agente de viagens',
            'hero_meta_1': '35 anos de operação',
            'hero_meta_2': '100% através de agentes',
            'hero_meta_3': 'Saídas o ano todo',
            'destinations_title': 'Conheça o mundo com a Uneworld',
            'roteiros_title': 'Nossos roteiros',
            'roteiros_subtitle': 'Viagens inesquecíveis pensadas para você',
            'roteiros_cta_label': 'Ver todos os roteiros',
            'newsletter_title': 'Receba nossos pacotes exclusivos',
            'newsletter_subtitle': 'Participe das nossas listas de transmissão do WhatsApp e receba informações sobre promoções e pacotes exclusivos.',
            'newsletter_cta_passenger_label': 'Sou passageiro',
            'newsletter_cta_agent_label': 'Sou agente de viagens',
        }
        changed = False
        for field, value in defaults.items():
            if not getattr(obj, field):
                setattr(obj, field, value)
                changed = True
        if changed:
            obj.save()

        card_count = 0
        for order, (slug, title) in enumerate(CARD_TITLES.items()):
            _, created = HomeDestinationCard.objects.get_or_create(
                destino_slug=slug, defaults={'title': title, 'order': order},
            )
            if created:
                card_count += 1

        self.stdout.write(self.style.SUCCESS(
            f'HomeContent {"atualizado" if changed else "já preenchido"}; '
            f'{card_count} card(s) de destino criado(s) (o resto já existia).'
        ))
