"""DOIS PAÍSES COM A MESMA SIGLA ISO — a duplicata vazia sai.

O catálogo tinha "Suazilândia" e "Essuatíni", os dois com a sigla SZ (o país
trocou de nome em 2018 e a linha nova entrou ao lado da antiga em vez de no
lugar dela). Isso quebra em silêncio duas coisas:

  · a RENOMEAÇÃO — o mapa acha o país pela sigla, e `filter(code='SZ')` devolve
    duas linhas: o lugar é pulado (ver `nomesEmPortugues.achar_lugar`);
  · a IMPORTAÇÃO de cidades — o dicionário por sigla guarda UMA das duas, a que
    vier por último, e as cidades vão para essa; a outra fica vazia para sempre.

E, na tela, o campo de país oferece o mesmo país duas vezes.

A REGRA É ESTREITA: só sai a linha que está VAZIA e que NINGUÉM usa — sem
estados, sem apelidos e sem uma única referência das cinco chaves estrangeiras
que apontam para país. Duplicata com qualquer coisa pendurada nela FICA: juntar
duas linhas é mexer em vínculo, e isso não se faz aqui (é a mesma regra da
renomeação; ver `config_api/nomesEmPortugues.py`). Nesse caso ela aparece no
log, para alguém decidir à mão.
"""
from django.db import migrations

#: Onde um país pode estar pendurado: (app, modelo, campo). Enumerado à mão de
#: propósito — varrer os modelos em migração enxerga o histórico deles, não o
#: código de hoje, e um campo esquecido aqui é mais fácil de ver do que um
#: `getattr` que falha calado.
QUEM_APONTA_PARA_PAIS = [
    ('config_api', 'ConfigState', 'country'),
    ('config_api', 'ConfigPlaceName', 'country'),
    ('trips', 'PassengerList', 'departure_country'),
    ('trips', 'ListEnrollment', 'origin_country'),
    ('itineraries', 'Itinerary', 'countries'),
    ('itineraries', 'ItineraryImage', 'country'),
]


def tirar_duplicatas(apps, schema_editor):
    from collections import defaultdict

    Pais = apps.get_model('config_api', 'ConfigCountry')
    por_sigla = defaultdict(list)
    for p in Pais.objects.exclude(code='').order_by('id'):
        por_sigla[(p.code or '').upper()].append(p)

    for sigla, linhas in por_sigla.items():
        if len(linhas) < 2:
            continue
        # Fica a que tem estados (ou, em empate, a mais antiga).
        def peso(p):
            return (p.states.count(), -p.id)
        fica = max(linhas, key=peso)
        for p in linhas:
            if p.id == fica.id:
                continue
            usos = []
            for app, modelo, campo in QUEM_APONTA_PARA_PAIS:
                try:
                    M = apps.get_model(app, modelo)
                except LookupError:
                    continue
                # Campo que não existe MAIS (ou ainda) no histórico do modelo
                # não é motivo para parar a migração: ele só não conta.
                if not any(f.name == campo for f in M._meta.get_fields()):
                    continue
                n = M.objects.filter(**{campo: p}).count()
                if n:
                    usos.append(f'{modelo}.{campo}={n}')
            if usos:
                print(f'  país duplicado {sigla} "{p.name}" MANTIDO — está em uso: {", ".join(usos)}')
                continue
            print(f'  país duplicado {sigla} "{p.name}" removido (vazio; fica "{fica.name}")')
            p.delete()


class Migration(migrations.Migration):
    dependencies = [
        ('config_api', '0153_nomes_em_portugues'),
        ('trips', '0001_initial'),
        ('itineraries', '0001_initial'),
    ]

    operations = [
        # Não há volta: a linha removida estava vazia e não era referenciada por
        # ninguém, então recriá-la só devolveria a ambiguidade.
        migrations.RunPython(tirar_duplicatas, migrations.RunPython.noop),
    ]
