"""O CATÁLOGO DE LUGARES SE ENCHE SOZINHO — uma vez, quando o sistema sobe.

Encher o catálogo era trabalho de BOTÃO: dois na aba Países & Estados
("Importar tudo da internet" e "Trazer do GeoNames") e um globo por coluna.
Botão de uso único é um mau lugar para isso — ele fica ali para sempre,
convidando a ser apertado de novo, e obriga alguém a lembrar de apertá-lo no
servidor novo. Os botões saíram; este comando é o que ficou no lugar deles, e o
`entrypoint.sh` o chama a cada subida.

    python manage.py preparar_catalogo_de_lugares --status     # como está o catálogo
    python manage.py preparar_catalogo_de_lugares --conferir   # o que ele faria
    python manage.py preparar_catalogo_de_lugares

O QUE FAZ ELE RODAR UMA VEZ SÓ NÃO É UMA MARCA, É O PRÓPRIO CATÁLOGO.

Cada etapa pergunta ao banco se ela ainda é necessária: país sem cidade nenhuma,
catálogo menor que o do planeta, poucos nomes alternativos. Marca de "já rodei"
mente — ela sobrevive a um banco restaurado de backup, e some quando alguém
recria o volume. Olhar o dado não mente, e ainda dá retomada de graça: se a
subida foi interrompida no meio do planeta, a próxima continua de onde parou
(as importações só INSEREM o que falta).

AS ETAPAS, na ordem em que precisam acontecer

  0. **os países** — sem país não há estado, e sem estado a importação de
     cidades pula tudo. Numa instalação nova é por aqui que o catálogo começa;
     num servidor que já tem os 249, é uma consulta e nada mais.
  1. **as cidades que faltam** — os 59 países que não tinham cidade nenhuma
     (Praga, Aruba, Hong Kong, Macau, Cayman…). Rápido: 13 MB.
  2. **o planeta** — os lugares habitados do GeoNames, país a país. É a etapa
     CARA (horas, e multiplica o catálogo); ela roda depois das outras
     justamente por isso.
  3. **os outros nomes** — traduções e grafias de cada lugar ("Munique" para
     Munich). Alguns minutos, 204 MB.
  4. **o português** — o nome principal em pt-BR, pelo mapa versionado. É a
     única etapa que não depende de internet, e a única que MUDA nome: as três
     de cima só inserem.

COMO SE ACOMPANHA O ANDAMENTO

Não há botão, mas há três janelas para o mesmo trabalho:

  · **a barra da lateral**, como em qualquer importação do sistema. Ele publica
    o progresso no mesmo canal dos outros trabalhos
    (`dashboard.jobs.publicar_progresso`), e em produção isso atravessa
    processos porque o canal é o Redis. A etapa do planeta manda a régua fina
    (país a país); as outras, a etapa em que está.
  · **`--status`**, que diz o tamanho do catálogo e o que ainda falta, sem
    baixar nada.
  · **o log do container** (`docker logs`), onde cada país do planeta sai numa
    linha `[37/249] BR: +12345`.

O QUE ELE NÃO PODE FAZER, NUNCA

  · **derrubar a subida do sistema.** Ele não roda dentro do `migrate`, e o
    `entrypoint.sh` o chama em segundo plano e com o erro engolido: sem
    internet, com o GeoNames fora do ar ou com qualquer falha no meio, o
    sistema sobe igual e a etapa tenta de novo na próxima subida.
  · **mexer em vínculo.** As importações só inserem; a renomeação troca uma
    coluna e guarda o nome antigo (ver `config_api/nomesEmPortugues.py`).
"""
import os

from django.core.management import call_command
from django.core.management.base import BaseCommand

#: Os países que não tinham cidade nenhuma. Os quatro que ficaram de fora —
#: Antártida, Bouvet, Heard e Ilhas Menores dos EUA — não têm cidade no
#: GeoNames, então pedi-los seria pedir o que não existe.
PAISES_SEM_CIDADE = (
    'AI,AS,AW,AX,BL,BQ,CC,CD,CK,CW,CX,CZ,EH,FJ,FK,FO,GF,GG,GI,GL,GM,GP,GS,GU,'
    'HK,IM,IO,JE,KY,MC,MH,MK,MO,MP,MQ,MS,NC,NF,NU,PF,PM,PN,PR,PS,RE,SH,SJ,ST,'
    'SX,SZ,TC,TF,TK,VA,VG,VI,WF,XK,YT'
)

#: Quantos países bastam para o catálogo ter "os países". São 250 na fonte;
#: abaixo de 200, alguém está com um catálogo pela metade (ou vazio).
PISO_DOS_PAISES = 200

#: De que tamanho o catálogo precisa ser para o planeta contar como importado.
#: O arquivo do GeoNames tem 5,1 milhões de lugares habitados e 3,4 milhões
#: deles encontram estado no catálogo (medido); abaixo de três milhões, o
#: planeta claramente não está lá.
PISO_DO_PLANETA = 3_000_000

#: DE ONDE SAI A POPULAÇÃO DE REFERÊNCIA. O `cities500` garante conter todo
#: lugar com mais de 500 habitantes, em 13 MB — e é só sobre esses que ele pode
#: dizer "não conheço, logo é pequeno" (ver `config_api/populacaoDaFonte.py`).
FONTE_DA_POPULACAO = 'cities500'

#: E de quantos nomes alternativos. A importação traz ~341 mil; abaixo de 200
#: mil, ela não rodou (ou rodou pela metade).
PISO_DOS_NOMES = 200_000


class Command(BaseCommand):
    help = 'Enche o catálogo de lugares (cidades, nomes alternativos) e o põe em português. Roda sozinho no deploy.'

    def add_arguments(self, p):
        p.add_argument('--status', action='store_true',
                       help='Diz como está o catálogo e o que ainda falta. Não baixa nada.')
        p.add_argument('--conferir', action='store_true',
                       help='Só diz o que faria, sem baixar nem gravar nada.')
        p.add_argument('--sem-planeta', action='store_true',
                       help='Pula a etapa das cidades do mundo inteiro (a que leva horas).')
        p.add_argument('--forcar', action='store_true',
                       help='Roda as etapas mesmo que o catálogo pareça pronto.')

    def handle(self, *a, **o):
        from config_api.models import ConfigCity, ConfigCountry, ConfigPlaceName

        conferir = o['conferir'] or o['status']
        sem_planeta = o['sem_planeta'] or os.environ.get('PREPARAR_CATALOGO_SEM_PLANETA') == '1'
        forcar = o['forcar']

        paises = ConfigCountry.objects.count()
        cidades = ConfigCity.objects.count()
        nomes = ConfigPlaceName.objects.count()
        vazios = self._paises_sem_cidade(ConfigCountry, ConfigCity)
        # AS DUAS PERGUNTAS DE QUALIDADE, e as duas são consultas ao próprio
        # catálogo — nenhuma baixa nada para decidir se precisa rodar.
        from config_api.cidadesRepetidas import grupos_repetidos
        from config_api.populacaoDaFonte import grupos_suspeitos
        from config_api.pontosNoMapa import faltam
        repetidas = len(grupos_repetidos(limite=1))
        suspeitas = grupos_suspeitos()
        # O SINAL É "FALTA PONTO DE ESTADO", e só. A etapa também preenche a
        # coordenada das cidades que não têm — mas trinta e nove mil delas não
        # TÊM COMO ser resolvidas (nome ambíguo, ou lugar que a fonte não
        # conhece): contá-las deixaria a etapa acesa para sempre, baixando a
        # fonte a cada subida para não poder fazer nada. É a mesma regra do
        # sinal da população: pergunta-se por trabalho que se consiga fazer.
        sem_ponto = faltam()
        self.stdout.write(self.style.MIGRATE_HEADING('Catálogo de lugares'))
        self.stdout.write(f'  {ConfigCountry.objects.count()} países · {cidades} cidades · '
                          f'{nomes} outros nomes · {len(vazios)} países sem cidade')

        etapas = []
        if forcar or paises < PISO_DOS_PAISES:
            etapas.append(('os países', self._paises))
        if forcar or vazios:
            etapas.append(('as cidades que faltam', self._cidades_que_faltam))
        if not sem_planeta and (forcar or cidades < PISO_DO_PLANETA):
            etapas.append(('as cidades do mundo inteiro', self._planeta))
        if forcar or nomes < PISO_DOS_NOMES:
            etapas.append(('os outros nomes de cada lugar', self._outros_nomes))
        # O português é sempre a última e roda SEMPRE: é barata, não usa
        # internet e é o que põe em português o que as etapas de cima trouxeram.
        etapas.append(('os nomes em português', self._portugues))
        # AS TRÊS DE CONFERÊNCIA, depois de tudo o que insere. Elas não trazem
        # cidade nenhuma: olham o que está lá e consertam.
        #
        # E ELAS ENTRAM SEMPRE — cada uma olha o catálogo NA HORA DE RODAR, não
        # aqui. A diferença importa numa instalação NOVA: aqui em cima o banco
        # ainda está vazio, então todo sinal dá zero e as três ficariam de fora
        # justamente da subida que enche o catálogo. Elas só rodariam na
        # SEGUNDA subida — e o servidor passaria o primeiro dia sem ponto no
        # mapa e sem as populações conferidas. Perguntar na hora custa 2,7
        # segundos no catálogo cheio (medido), e responde sobre o catálogo que
        # existe naquele momento, não sobre o de antes das importações.
        etapas.append(('as cidades repetidas', self._cidades_repetidas))
        etapas.append(('a população conferida na fonte', self._populacao))
        etapas.append(('os pontos no mapa', self._pontos_no_mapa))

        if o['status']:
            # O retrato do catálogo: o que já está lá e o que ainda falta. É a
            # resposta à pergunta "como sei se o planeta já entrou?".
            pendentes = [nome for nome, _ in etapas if nome != 'os nomes em português']
            self.stdout.write(f"  planeta: {'ENTROU' if cidades >= PISO_DO_PLANETA else 'FALTA'} "
                              f'({cidades} cidades; o mundo inteiro passa de {PISO_DO_PLANETA})')
            self.stdout.write(f"  outros nomes: {'ENTRARAM' if nomes >= PISO_DOS_NOMES else 'FALTAM'} "
                              f'({nomes})')
            self.stdout.write(f"  países: {'ok' if paises >= PISO_DOS_PAISES else 'FALTAM'} ({paises})")
            self.stdout.write(f'  países sem cidade nenhuma: {len(vazios)}'
                              + (f" ({', '.join(vazios[:12])}…)" if vazios else ''))
            self.stdout.write(f"  cidades repetidas: {'há' if repetidas else 'nenhuma'}")
            self.stdout.write(f"  população copiada entre homônimas: "
                              f"{f'{suspeitas} grupos suspeitos' if suspeitas else 'nenhum sinal'}")
            self.stdout.write(f"  pontos no mapa: "
                              f"{f'{sem_ponto} estados sem ponto' if sem_ponto else 'todos têm'}")
            self.stdout.write(self.style.SUCCESS('  nada pendente — o catálogo está completo.')
                              if not pendentes else
                              self.style.WARNING('  pendente: ' + ' · '.join(pendentes)))
            return

        if conferir:
            self.stdout.write('  faria, nesta ordem:')
            CONFEREM_SOZINHAS = ('as cidades repetidas', 'a população conferida na fonte',
                                 'os pontos no mapa')
            for nome, _ in etapas:
                self.stdout.write(f'    · {nome}'
                                  + ('  (olha o catálogo na hora; não faz nada se não houver o que fazer)'
                                     if nome in CONFEREM_SOZINHAS else ''))
            if sem_planeta:
                self.stdout.write('    (o planeta foi pulado a pedido)')
            return

        # A BARRA DA LATERAL É PARA TRABALHO LONGO — não para a faxina da subida.
        #
        # Este comando roda a CADA subida do servidor (`entrypoint.sh`), e numa
        # subida comum sobram só as etapas rápidas: pôr em português o que
        # entrou e as três conferências. Publicando o andamento delas, todo
        # mundo que estivesse com o sistema aberto via uma barra de progresso
        # aparecer sozinha no canto depois de cada deploy — "Os nomes em
        # português · 0/4" — sem ter pedido nada (Fred, 25/09/2026).
        #
        # Barra é para o que demora e para quem pediu. As etapas que baixam o
        # mundo levam minutos ou horas e merecem; a faxina não. Sem nenhuma
        # delas no plano, este comando trabalha calado.
        self._com_barra = any(nome in self.ETAPAS_LONGAS for nome, _ in etapas)

        for i, (nome, fazer) in enumerate(etapas):
            self.stdout.write(self.style.MIGRATE_HEADING(f'→ {nome}'))
            self._na_barra(nome, i, len(etapas))
            try:
                fazer()
            except Exception as e:      # noqa: BLE001 — nenhuma etapa pode derrubar as outras
                # Cada etapa é independente: a que falhou tenta de novo na
                # próxima subida, e as seguintes continuam agora. É o que faz
                # este comando ser seguro de chamar no `entrypoint.sh`.
                self.stderr.write(self.style.ERROR(
                    f'  {nome}: {type(e).__name__}: {e}\n'
                    '  (segue para a próxima etapa; esta tenta de novo na próxima subida)'))

        self._na_barra('pronto', len(etapas), len(etapas), status='done')
        self.stdout.write(self.style.SUCCESS(
            f'  pronto — {ConfigCity.objects.count()} cidades, '
            f'{ConfigPlaceName.objects.count()} outros nomes.'))

    # ── a barra da lateral ───────────────────────────────────────────────────
    #: Um id FIXO para o trabalho. Ele é um só, é do sistema e ninguém o dispara
    #: duas vezes de propósito — um id novo a cada subida deixaria barras
    #: fantasmas na tela de quem estivesse com o sistema aberto.
    JOB_ID = 'preparo-do-catalogo'

    #: As etapas que levam MINUTOS OU HORAS (baixam de fora). São as únicas que
    #: acendem a barra da lateral — ver o comentário em `handle`.
    ETAPAS_LONGAS = ('os países', 'as cidades que faltam',
                     'as cidades do mundo inteiro', 'os outros nomes de cada lugar')

    def _na_barra(self, etapa, feito, total, status='running'):
        """Põe o andamento na barra da lateral, como em qualquer importação.

        O RÓTULO É CURTO de propósito: a barra corta o texto em uns 130 pixels,
        e um prefixo comum a todas as etapas ("Catálogo de lugares — …") comia
        justamente a parte que muda, que é a única informação ali.

        Nunca derruba nada: sem Redis (desenvolvimento) ou sem canal, isto é um
        silêncio, e o trabalho segue igual."""
        if not getattr(self, '_com_barra', False):
            return
        try:
            from dashboard.jobs import publicar_progresso
            rotulo = etapa[:1].upper() + etapa[1:]
            publicar_progresso(self.JOB_ID, 'catalogo_lugares', rotulo, feito, total, status)
        except Exception:      # noqa: BLE001
            pass

    # ── as perguntas ao banco ────────────────────────────────────────────────
    def _paises_sem_cidade(self, ConfigCountry, ConfigCity):
        """As siglas que este comando sabe encher e que estão vazias."""
        pedidos = {s for s in PAISES_SEM_CIDADE.split(',') if s}
        com_cidade = set(
            ConfigCity.objects.filter(state__country__code__in=pedidos)
            .values_list('state__country__code', flat=True).distinct())
        return sorted(pedidos - {(c or '').upper() for c in com_cidade})

    # ── as etapas ────────────────────────────────────────────────────────────
    def _paises(self):
        call_command('importar_paises')

    def _cidades_que_faltam(self):
        from config_api.models import ConfigCity, ConfigCountry
        vazios = self._paises_sem_cidade(ConfigCountry, ConfigCity)
        if not vazios:
            self.stdout.write('  nada a fazer.')
            return
        call_command('importar_cidades_do_mundo', so=','.join(vazios), criar_estados=True)

    def _planeta(self):
        # : esta é a etapa de HORAS, e é a que precisa de barra.
        call_command('importar_cidades_do_mundo', planeta=True, criar_estados=True, painel=True)

    def _outros_nomes(self):
        call_command('importar_nomes_de_lugares', tudo=True)

    def _portugues(self):
        call_command('nomes_em_portugues', aplicar=True)

    def _cidades_repetidas(self):
        """A mesma cidade escrita duas vezes ("Barisal" e "Barisāl")."""
        from config_api.cidadesRepetidas import grupos_repetidos, juntar_repetidas
        if not grupos_repetidos(limite=1):
            self.stdout.write('  nada a fazer.')
            return
        grupos, apagadas = juntar_repetidas(
            ao_vivo=lambda i, n: self._na_barra('as cidades repetidas', i, n))
        self.stdout.write(f'  {grupos} repetidas juntadas ({apagadas} linhas a menos); '
                          'nenhum vínculo se moveu.')

    def _pontos_no_mapa(self):
        """Onde fica cada lugar no mapa.

        Primeiro a COORDENADA DAS CIDADES QUE NÃO TÊM — 138 mil, e são as
        antigas: Xangai, Pequim, Istambul, Porto. Só depois o ponto de estado,
        país e continente, que sai da média das cidades: com as coordenadas
        preenchidas, ele sai de um catálogo mais completo.
        """
        from config_api.models import ConfigCity as Cidade
        from config_api.pontosNoMapa import calcular, faltam, preencher_coordenadas

        # HÁ TRABALHO EM DUAS SITUAÇÕES, e a segunda não é hipótese: é o
        # servidor que já tem catálogo. Ou falta ponto a um estado que TEM
        # cidade localizada, ou nenhuma cidade do catálogo tem coordenada — que
        # é como o catálogo antigo chega aqui, e sem essa segunda pergunta a
        # etapa se declararia satisfeita sem nunca ter preenchido nada.
        #
        # O que NÃO entra é "há cidade sem coordenada": trinta e nove mil delas
        # não têm como ser resolvidas (nome ambíguo, ou lugar que a fonte não
        # conhece), e contá-las deixaria a etapa acesa para sempre.
        ha_cidade = Cidade.objects.exists()
        ha_localizada = ha_cidade and Cidade.objects.filter(latitude__isnull=False).exists()
        if not (faltam() or (ha_cidade and not ha_localizada)):
            self.stdout.write('  nada a fazer.')
            return
        Importar = __import__('config_api.management.commands.importar_cidades_do_mundo',
                              fromlist=['Command']).Command
        faltando = preencher_coordenadas(
            Importar()._linhas(FONTE_DA_POPULACAO),
            ao_vivo=lambda n: self._na_barra('as coordenadas que faltam', n, 140_000))
        self.stdout.write(f"  {faltando['preenchidas']} de {faltando['sem_coordenada']} cidades "
                          'sem coordenada ganharam a sua.')
        conta = calcular(ao_vivo=lambda nivel, n: self._na_barra(f'os pontos: {nivel}', n, n or 1))
        self.stdout.write(f"  {conta['estados']} estados · {conta['paises']} países · "
                          f"{conta['continentes']} continentes ganharam ponto no mapa.")

    def _populacao(self):
        """A população de cada cidade, conferida na fonte."""
        from config_api.populacaoDaFonte import conferir, grupos_suspeitos
        if not grupos_suspeitos():
            self.stdout.write('  nada a fazer.')
            return
        Importar = __import__('config_api.management.commands.importar_cidades_do_mundo',
                              fromlist=['Command']).Command
        conta = conferir(Importar()._linhas(FONTE_DA_POPULACAO),
                         ao_vivo=lambda n: self._na_barra('a população', n, 400_000))
        self.stdout.write(
            f"  {conta['conferidas']} conferidas · {conta['ja_certas']} já certas · "
            f"{conta['corrigidas']} corrigidas · {conta['zeradas']} sem confirmação (a zero).")
