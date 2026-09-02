"""Semeia os departamentos e pessoas de contato reais que já existiam no site
antigo (uneworld-painel-api) — o dado que a intranet nunca teve modelo pra
guardar. Pedido explícito: "em prod já temos alguns (no site anterior), já
deixe isso cadastrado" (30/08/2026).

Idempotente: cada departamento é único pelo nome; cada pessoa é única por
(departamento, nome, e-mail) — rodar de novo não duplica.

Uso:
    python manage.py seed_contacts
"""
from django.core.management.base import BaseCommand

from contacts.models import ContactDepartment, ContactPerson

# (departamento, [(nome, cargo_ou_regiao, email, telefone), ...])
DADOS = [
    ('TIME DE FIT', [
        ('Fabiano Nunes', '', 'vendas02@uneworld.com.br', '+55 (11) 98869-0856'),
        ('Tati Fontes', '', 'vendas04@uneworld.com.br', '+55 (11) 94545-5820'),
        ('Mara', '', 'vendas05@uneworld.com.br', '+55 (31) 98307-0774'),
        ('Rejane', '', 'vendas08@uneworld.com.br', '+55 (51) 99630-1670'),
        ('Juliana', '', 'vendas07@uneworld.com.br', '+55 (11) 99330-2726'),
        ('Cris Silva', '', 'vendas06@uneworld.com.br', '+55 (51) 98299-0344'),
    ]),
    ('TIME DE COMERCIAL', [
        ('Luciano', 'RS e SC', 'promocao01@uneworld.com.br', '+55 (51) 98299-0335'),
        ('Luciano', 'Serra Gaúcha-RS', 'promocao01@uneworld.com.br', '+55 (54) 98158-0036'),
        ('Vanessa', 'PR e MT', 'promocaoparana@uneworld.com.br', '+55 (41) 98806-2468'),
        ('Fabricio', 'MG', 'promocaomg@uneworld.com.br', '+55 (31) 98236-4426'),
        ('Tatiane Silva', 'SP 1 (Sul,Oeste,Leste) GRU e Vale do Paraíba', 'promocaosp@uneworld.com.br', '+55 (11) 99304-2784'),
        ('Artur Fernando', 'SP 2 (Norte,Centro) ABC e Litoral', 'promocao02@uneworld.com.br', '+55 (11) 98813-6304'),
    ]),
    ('TIME CRUZEIROS', [
        ('Tatiana Carlos', '', 'cruzeiros02@uneworld.com.br', '+55 (51) 98969-4798'),
        ('Amanda Xavier', '', 'cruzeiros01@uneworld.com.br', '+55 (51) 99984-6726'),
    ]),
    ('ONLINE E INFOTERA', [
        ('Francyne', '', 'operacional04@uneworld.com.br', '+55 (51) 99657-0257'),
        ('Nelson', '', 'operacional03@uneworld.com.br', '+55 (11) 94545-5692'),
    ]),
    ('GRUPOS', [
        ('Zane Silveira', '', 'grupos01@uneworld.com.br', '+55 (51) 99773-1704'),
        ('Marizete Rieter', '', 'grupos02@uneworld.com.br', '+55 (51) 98322-364'),
    ]),
    ('GESTORES', [
        ('Humberto Capelin', 'Nacional', 'humberto@uneworld.com.br', '+55 (11) 97886-6682'),
        ('Jacqueline Sousa', 'Coordenadora de Produtos Internacionais', 'operacional01@uneworld.com.br', '+55 (11) 98807-6290'),
        ('Leonardo Costa', 'Gestor de Produtos', 'operacional02@uneworld.com.br', '+55 (51) 99771-8252'),
    ]),
]


class Command(BaseCommand):
    help = 'Semeia os departamentos e pessoas de contato reais (idempotente).'

    def handle(self, *args, **options):
        dep_count = 0
        person_count = 0
        for dep_order, (dep_name, people) in enumerate(DADOS):
            dep, created = ContactDepartment.objects.get_or_create(
                name=dep_name, defaults={'order': dep_order, 'is_active': True},
            )
            if created:
                dep_count += 1
            for person_order, (name, role, email, phone) in enumerate(people):
                _, created = ContactPerson.objects.get_or_create(
                    department=dep, name=name, email=email,
                    defaults={'role': role, 'phone': phone, 'order': person_order, 'is_active': True},
                )
                if created:
                    person_count += 1

        self.stdout.write(self.style.SUCCESS(
            f'{dep_count} departamento(s) e {person_count} pessoa(s) criados '
            f'(o resto já existia — comando idempotente).'
        ))
