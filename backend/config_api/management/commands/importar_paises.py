"""OS PAÍSES DO MUNDO — a primeira pedra do catálogo de lugares.

Sem país não há estado, e sem estado a importação de cidades pula tudo: uma
instalação nova que não comece por aqui fica com o catálogo vazio para sempre,
por mais vezes que se rode o resto. Este comando é a etapa zero do
`preparar_catalogo_de_lugares`.

    python manage.py importar_paises

Ele era um BOTÃO ("Importar tudo da internet", na aba Países & Estados). O
botão saiu — era de uso único e obrigava alguém a lembrar de apertá-lo no
servidor novo —, e a lógica é esta, sem mudança nenhuma: o `mledoze/countries`
(250 linhas, 130 kB), o nome em PORTUGUÊS que ele já traz, a sigla ISO e o
continente pela região.

SÓ ACRESCENTA. País que já existe não é renomeado nem movido — no máximo ganha
o continente que faltava. É o que permite rodá-lo com o sistema em uso, e é o
que faz dele uma etapa segura de repetir a cada subida: na segunda vez não há o
que criar.

O NOME VEM EM PORTUGUÊS DE PORTUGAL ("Vietname", "Irão", "Polónia") — quem
passa isso para o português do Brasil é a etapa seguinte
(`nomes_em_portugues`), que tem a tabela das 249 siglas.
"""
import time

from django.core.management.base import BaseCommand

#: A MESMA lista, em dois endereços. O `raw.githubusercontent` responde 503
#: ("Backend.max_conn reached") quando está congestionado — aconteceu numa
#: instalação de teste e a etapa inteira se perdeu, deixando o catálogo vazio
#: até a próxima subida. O espelho da jsdelivr serve o mesmo arquivo do mesmo
#: repositório, por outra rede.
FONTES = (
    'https://raw.githubusercontent.com/mledoze/countries/master/dist/countries.json',
    'https://cdn.jsdelivr.net/gh/mledoze/countries@master/dist/countries.json',
)

#: A região do `mledoze` vira o continente do catálogo.
REGIAO_PARA_CONTINENTE = {
    'Africa': 'África', 'Americas': 'Américas', 'Asia': 'Ásia',
    'Europe': 'Europa', 'Oceania': 'Oceania', 'Antarctic': 'Antártida',
}


class Command(BaseCommand):
    help = 'Cria os países que faltam a partir do mledoze/countries. Só insere; nunca renomeia.'

    def add_arguments(self, p):
        p.add_argument('--conferir', action='store_true', help='Só conta o que criaria.')

    def handle(self, *a, **o):
        import requests

        from config_api.models import ConfigContinent, ConfigCountry

        # Nova tentativa pelo mesmo motivo das outras importações: o GitHub
        # devolve 503 ("Backend.max_conn reached") de vez em quando, e perder a
        # etapa inteira por causa de um segundo ruim é o que faz o catálogo
        # ficar pela metade.
        dados = None
        tentativas = [(url, n) for n in (1, 2) for url in FONTES]
        for i, (url, _) in enumerate(tentativas, 1):
            try:
                r = requests.get(url, timeout=60, headers={'User-Agent': 'UneWorld/1.0 (catalogo)'})
                r.raise_for_status()
                dados = r.json()
                break
            except Exception as e:                       # noqa: BLE001
                if i == len(tentativas):
                    raise
                espera = 5 * i
                self.stdout.write(self.style.WARNING(
                    f'  {type(e).__name__} em {url.split("/")[2]} — '
                    f'tentando o próximo endereço em {espera}s ({i}/{len(tentativas) - 1})'))
                time.sleep(espera)

        if not isinstance(dados, list):
            raise RuntimeError('Resposta inesperada da fonte de países.')

        continentes = {}

        def continente(regiao):
            nome = REGIAO_PARA_CONTINENTE.get(regiao or '')
            if not nome:
                return None
            if nome not in continentes:
                continentes[nome] = ConfigContinent.objects.get_or_create(name=nome)[0]
            return continentes[nome]

        criados = completados = 0
        for c in dados:
            if not isinstance(c, dict):
                continue
            nome = (c.get('translations') or {}).get('por', {}).get('common') or \
                   (c.get('name') or {}).get('common')
            if not nome:
                continue
            sigla = (c.get('cca2') or '').strip().upper()
            # A SIGLA ISO É O QUE DIZ QUE É O MESMO PAÍS — o nome, não.
            #
            # Casando pelo nome, o catálogo que tem "Swaziland" recebe do lado
            # um "Essuatíni" (o país trocou de nome em 2018), os dois com a sigla
            # SZ. E o estrago não para no cadastro duplo: a tradução para o
            # português acha o país pela sigla e, achando DOIS, pula — então o
            # "Swaziland" ficava em inglês para sempre. Medido numa simulação de
            # deploy sobre o banco do `main`: a migração 0154 tirava a duplicata
            # e este importador a recriava na mesma subida.
            #
            # Quem tem a sigla é o mesmo país, chame-se como se chamar hoje; o
            # nome só decide quando não há sigla para decidir.
            existente = (ConfigCountry.objects.filter(code__iexact=sigla).order_by('id').first()
                         if sigla else None)
            if o['conferir']:
                criados += 0 if (existente or ConfigCountry.objects.filter(name=nome).exists()) else 1
                continue
            cont = continente(c.get('region'))
            if existente is not None:
                pais, novo = existente, False
            else:
                pais, novo = ConfigCountry.objects.get_or_create(
                    name=nome, defaults={'code': sigla, 'continent': cont})
            if novo:
                criados += 1
            elif cont and not pais.continent_id:
                pais.continent = cont
                pais.save(update_fields=['continent'])
                completados += 1

        if o['conferir']:
            self.stdout.write(self.style.WARNING(f'  faltam {criados} países (nada foi gravado).'))
            return
        self.stdout.write(self.style.SUCCESS(
            f'  {criados} países novos · {completados} ganharam continente · '
            f'{ConfigCountry.objects.count()} no catálogo.'))
