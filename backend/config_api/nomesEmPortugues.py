"""O NOME PRINCIPAL DO LUGAR, EM PORTUGUÊS — como se troca sem quebrar nada.

O catálogo de lugares nasceu das fontes internacionais e guardava o nome que
elas dão: "Munich", "Bavaria", "Brussels", "Vietname". Quem vende viagem
escreve "Munique", "Baviera", "Bruxelas", "Vietnã", e é esse o nome que precisa
aparecer no roteiro, no contrato, no voucher, na lâmina e na busca.

O QUE MUDA, E O QUE NÃO PODE MUDAR

Muda UMA COLUNA: `name` (e o `name_ascii`, que é o mesmo nome normalizado para
a busca). Nada mais. O `id` não muda, o estado da cidade não muda, o país do
estado não muda. São treze chaves estrangeiras apontando para este catálogo —
dias de roteiro, hotéis, listas de passageiros, trechos aéreos e terrestres,
cidade de nascimento do passageiro — e todas continuam apontando para a MESMA
LINHA. Por isso o roteiro que vendia "Brussels" passa a mostrar "Bruxelas" sem
que ninguém precise reeditá-lo: o vínculo é o id, e o id não foi tocado.

O NOME ANTIGO NÃO SE PERDE

Ele vira um APELIDO do lugar, em duas frentes, porque há duas buscas:

  1. `ConfigPlaceName` — a tabela de outros nomes, que a busca do servidor
     consulta (ver `nomesDeLugar.ids_que_casam`). Quem digita "Brussels"
     continua achando Bruxelas.
  2. a coluna `aliases` da cidade — é ela que sai na API e é por ela que a
     importação por IA reconhece a cidade que o texto citou em inglês (ver
     `Uni_Front/src/utils/cidadeDoCatalogo.js`). Sem isto, colar um roteiro em
     inglês deixaria de achar as cidades.

O QUE FAZ O PASSO SER REPETÍVEL E REVERSÍVEL

  · **Repetível**: o mapa é lido por NOME ATUAL. Rodar duas vezes não faz nada
    na segunda — na segunda o lugar já tem o nome novo, e o nome do mapa não
    casa mais com ninguém.
  · **Reversível**: `--desfazer` aplica o mapa ao contrário. O nome antigo está
    no mapa (versionado) e no apelido (no banco), nos dois lugares.
  · **Conflito não vira bagunça**: se o nome novo já pertence a OUTRA linha do
    mesmo escopo (a mesma cidade cadastrada duas vezes, por exemplo), o lugar
    é PULADO e entra no relatório. Juntar duas linhas seria mexer em vínculo —
    exatamente o que não se pode fazer aqui.
"""
import json
from pathlib import Path

from django.db import IntegrityError, transaction

from .textsearch import normalize_text

#: O mapa de renomeação, versionado no repositório. Gerado por
#: `manage.py gerar_nomes_em_portugues`, aplicado por `manage.py nomes_em_portugues`.
CAMINHO_DO_MAPA = Path(__file__).resolve().parent / 'data' / 'nomes_pt.json'

#: Tamanho da coluna de nome (cidade e apelido têm 150; país e estado, 100).
MAX_TAMANHO = 100

NIVEIS = ('paises', 'estados', 'cidades')


def serve_como_nome_pt(texto, atual=''):
    """O nome em português limpo, ou '' quando não há o que trocar.

    Recusa o vazio, o grande demais, o que não tem letra nenhuma e o que é
    igual ao nome atual (trocar "Lisboa" por "Lisboa" é escrever no banco para
    nada).
    """
    t = ' '.join(str(texto or '').split())
    if not t or len(t) > MAX_TAMANHO:
        return ''
    n = normalize_text(t)
    if not n or not any(c.isalnum() for c in n):
        return ''
    if atual and n == normalize_text(atual):
        return ''
    return t


def carregar_mapa(caminho=None):
    """O mapa do arquivo. Arquivo ausente = nada a fazer (não é erro).

    O banco de teste e a instalação nova rodam a migração com o catálogo vazio;
    e alguém pode ter tirado o arquivo. Em nenhum dos casos isso deve derrubar
    o deploy.
    """
    caminho = Path(caminho) if caminho else CAMINHO_DO_MAPA
    if not caminho.exists():
        return {n: [] for n in NIVEIS}
    dados = json.loads(caminho.read_text(encoding='utf-8'))
    return {n: list(dados.get(n) or []) for n in NIVEIS}


#: O INVÓLUCRO ADMINISTRATIVO EM INGLÊS que o GeoNames põe no nome da divisão.
#: "Barcelona Province", "County Cork", "Metropolitan City of Bari", "Bolívar
#: Department" — o nome do lugar ali é Barcelona, Cork, Bari, Bolívar. Tirar a
#: embalagem não depende de fonte nenhuma, e é o que faz o estado criado no
#: servidor (que pode não existir no mapa) nascer sem uma palavra em inglês no
#: meio do cadastro.
#:
#: Note que ' State' NÃO está na lista, de propósito: "Free State" (África do
#: Sul) não é um "State" chamado "Free".
ENVELOPES_NO_FIM = (
    ' City Municipality', ' Province', ' County', ' District', ' Governorate',
    ' Prefecture', ' Regional Unit', ' Autonomous Region', ' Metropolitan Region',
    ' Voivodeship', ' Municipality', ' Division', ' Department', ' Region',
)
ENVELOPES_NO_COMECO = (
    'Metropolitan City of ', 'Autonomous City Of ', 'Province of ', 'Canton of ',
    'County of ', 'Governorate of ', 'District of ', 'Department of ',
    'Prefecture of ', 'Region of ', 'City of ', 'County ', 'Department de ',
)


def sem_o_envelope(nome):
    """O nome próprio, sem a embalagem administrativa inglesa. '' se não há.

    Uma embalagem por vez, até três (existe embalagem dupla: "Akmenė District
    Municipality"), e só se sobrar nome de verdade.
    """
    t = original = ' '.join(str(nome or '').split())
    for _ in range(3):
        antes = t
        baixo = t.lower()
        # A comparação ignora a CAIXA: o GeoNames escreve "Nyamira county" com
        # 'c' minúsculo ao lado de "Nairobi County", e a regra tem de pegar os
        # dois — senão sobra uma palavra em inglês no cadastro por causa de uma
        # letra.
        for fim in ENVELOPES_NO_FIM:
            if baixo.endswith(fim.lower()) and len(t) > len(fim) + 2:
                t = t[:-len(fim)].strip(' ,-')
                break
        else:
            for comeco in ENVELOPES_NO_COMECO:
                if baixo.startswith(comeco.lower()) and len(t) > len(comeco) + 2:
                    t = t[len(comeco):].strip(' ,-')
                    break
        if t == antes:
            break
    return t if t != original else ''


def mapa_para_quem_importa(caminho=None):
    """O mapa em forma de consulta rápida, para a IMPORTAÇÃO usar na criação.

    Cidade criada DEPOIS da renomeação nasceria em inglês: a importação do
    GeoNames grava o nome da fonte, e o mapa já foi aplicado. Foi o caso de
    Praga — o catálogo não tinha cidade nenhuma na República Tcheca, e
    completá-lo traria "Prague" para um cadastro onde tudo o mais já está em
    português. Consultando o mapa na hora de criar, ela nasce "Praga".

    Devolve (paises, estados, cidades): o primeiro é {sigla: nome}, e os outros
    dois são dicionários de chaves para o nome novo. A cidade é procurada de duas formas:

      · (país, estado, nome) — a forma exata do mapa;
      · (país, nome) — porque o `estado` do mapa é o nome que o estado tinha
        ANTES de ele próprio ser renomeado, e no servidor ele já mudou. Esta
        segunda forma só entra quando não é ambígua: nome de cidade que aparece
        em dois estados do mesmo país com nomes novos diferentes fica de fora,
        porque aí o atalho escolheria por sorteio.
    """
    mapa = carregar_mapa(caminho)
    # O país entra por SIGLA: é assim que a renomeação o acha, e é o nome que o
    # território de divisão única empresta ao estado dele (ver
    # `importar_cidades_do_mundo`). Sem isto, uma instalação nova ficava com um
    # estado chamado "ilha da Curação" — o nome que o país tinha ANTES da
    # tradução, porque as cidades entram antes dela.
    paises = {(x.get('sigla') or '').upper(): x['para'] for x in mapa['paises']}
    estados = {((x.get('sigla') or '').upper(), normalize_text(x['de'])): x['para']
               for x in mapa['estados']}
    exato, por_nome = {}, {}
    for x in mapa['cidades']:
        sigla = (x.get('sigla') or '').upper()
        exato[(sigla, normalize_text(x.get('estado') or ''), normalize_text(x['de']))] = x['para']
        por_nome.setdefault((sigla, normalize_text(x['de'])), set()).add(x['para'])
    for chave, nomes in por_nome.items():
        if len(nomes) == 1:
            exato[chave] = next(iter(nomes))
    return paises, estados, exato


def em_portugues_na_criacao(tabela, sigla, nome, estado=''):
    """O nome com que o lugar deve NASCER: o do mapa, ou o que veio da fonte."""
    sigla = (sigla or '').upper()
    return (tabela.get((sigla, normalize_text(estado), normalize_text(nome)))
            or tabela.get((sigla, normalize_text(nome)))
            or nome)


# ── achar o lugar ────────────────────────────────────────────────────────────
def _por_nome(modelo, filtro, nome, NomeDeLugar=None, campo_do_apelido=None):
    """A linha cujo nome — principal OU apelido — é exatamente `nome`.

    O apelido entra porque o mapa guarda o nome ANTIGO: depois de "Bavaria"
    virar "Baviera", procurar a cidade por `estado="Bavaria"` só acha se o nome
    antigo ainda for encontrável. E ele é: virou apelido na renomeação.
    """
    n = normalize_text(nome)
    achado = list(modelo.objects.filter(**filtro, name_ascii=n)[:2])
    if len(achado) == 1:
        return achado[0]
    if achado or not (NomeDeLugar and campo_do_apelido):
        return None
    ids = list(NomeDeLugar.objects.filter(name_ascii=n, **{f'{campo_do_apelido}__isnull': False})
               .values_list(campo_do_apelido, flat=True)[:50])
    if not ids:
        return None
    achado = list(modelo.objects.filter(**filtro, id__in=ids)[:2])
    return achado[0] if len(achado) == 1 else None


def achar_lugar(modelos, nivel, linha):
    """O lugar do catálogo que a linha do mapa descreve, ou None.

    A identidade é NATURAL, nunca o id: sigla ISO do país, nome do estado, nome
    da cidade. É o que permite gerar o mapa aqui e aplicá-lo no servidor de
    produção, onde os ids são outros.
    """
    Pais, Estado, Cidade = modelos['pais'], modelos['estado'], modelos['cidade']
    Nome = modelos.get('nome_de_lugar')
    sigla = (linha.get('sigla') or '').upper()
    if nivel == 'paises':
        achado = list(Pais.objects.filter(code__iexact=sigla)[:2]) if sigla else []
        return achado[0] if len(achado) == 1 else None
    pais = list(Pais.objects.filter(code__iexact=sigla)[:2]) if sigla else []
    if len(pais) != 1:
        return None
    if nivel == 'estados':
        return _por_nome(Estado, {'country': pais[0]}, linha['de'], Nome, 'state_id')
    estado = _por_nome(Estado, {'country': pais[0]}, linha.get('estado') or '', Nome, 'state_id')
    filtro = {'state': estado} if estado else {'state__country': pais[0]}
    return _por_nome(Cidade, filtro, linha['de'], Nome, 'city_id')


def _escopo_do_irmao(nivel, lugar):
    """Onde o nome tem de ser único — é aí que se procura conflito."""
    if nivel == 'paises':
        return {}
    if nivel == 'estados':
        return {'country_id': lugar.country_id}
    return {'state_id': lugar.state_id}


# ── guardar o nome antigo ────────────────────────────────────────────────────
def guardar_apelido(modelos, nivel, lugar, nome_antigo, desfazendo=False):
    """O nome antigo passa a ser apelido do lugar. Devolve True se gravou algo.

    Duas frentes, porque há duas buscas — ver o cabeçalho deste arquivo.

    `desfazendo=True` é a volta, e ali o "nome antigo" é o nome em PORTUGUÊS
    (o lugar acabou de deixar de se chamar assim). Ele continua valendo como
    apelido — quem digita "Bruxelas" tem de achar Brussels —, mas não é "o nome
    anterior à renomeação": marcá-lo assim faria a marca de "este catálogo está
    renomeado" sobreviver ao desfazer, e é essa marca que impede o mapa de ser
    gerado de um catálogo já renomeado (ver
    `gerar_nomes_em_portugues._catalogo_esta_original`).
    """
    Nome = modelos.get('nome_de_lugar')
    gravou = False
    campo = {'paises': 'country_id', 'estados': 'state_id', 'cidades': 'city_id'}[nivel]
    marca = 'manual' if desfazendo else 'renomeacao'
    # APELIDO IGUAL AO NOME PRINCIPAL NÃO SERVE PARA NADA: a busca já acha pelo
    # principal, e na tela de "outros nomes" ele aparece como uma linha
    # repetida, sem origem, que ninguém sabe de onde veio. Ele nasce quando o
    # lugar volta ao nome que já era apelido dele (aplicar → desfazer →
    # aplicar), e é aqui que sai de cena.
    if Nome is not None:
        Nome.objects.filter(name_ascii=normalize_text(lugar.name),
                            **{campo: lugar.id}).filter(name=lugar.name).delete()
    if desfazendo and Nome is not None:
        # A volta apaga o próprio rastro: as linhas de "nome anterior" deste
        # lugar deixam de existir, porque ele voltou a se chamar como antes.
        Nome.objects.filter(fonte='renomeacao', **{campo: lugar.id}).delete()
    n = normalize_text(nome_antigo)
    if Nome is not None and n:
        # O lugar só pode ter UM apelido por nome normalizado (é o que o banco
        # garante). Quando aquele normalizado já está ocupado — e ele está
        # sempre que a troca é só de acento, porque a importação já havia
        # trazido "Pádua" como outro nome de "Padua" —, a linha existente passa
        # a guardar o nome ANTIGO em vez de criar uma segunda. A busca não muda
        # (as duas grafias têm o mesmo normalizado) e o caminho de volta passa
        # a existir.
        ja = Nome.objects.filter(name_ascii=n, **{campo: lugar.id}).first()
        if ja is None:
            Nome.objects.create(**{campo: lugar.id}, name=nome_antigo[:150], name_ascii=n[:150],
                                idioma='', fonte=marca)
            gravou = True
        elif ja.name != nome_antigo or ja.fonte != marca:
            ja.name = nome_antigo[:150]
            ja.fonte = marca
            ja.save(update_fields=['name', 'fonte'])
            gravou = True
    if nivel == 'cidades' and n:
        # A coluna `aliases` é uma lista de PALAVRAS normalizadas separadas por
        # espaço (ver `city_aliases.apply_aliases`): é assim que a busca por
        # pedaço e a API a usam.
        fichas = (lugar.aliases or '').split()
        for palavra in n.split():
            if palavra not in fichas:
                fichas.append(palavra)
        novo = ' '.join(fichas)[:255]
        if novo != (lugar.aliases or ''):
            lugar.aliases = novo
            gravou = True
    return gravou


# ── a passada ────────────────────────────────────────────────────────────────
def aplicar(modelos, mapa=None, conferir=False, desfazer=False, relatar=None):
    """Renomeia o catálogo segundo o mapa. Devolve o relatório.

    `modelos` é {'pais':…, 'estado':…, 'cidade':…, 'nome_de_lugar':…} — as
    classes vêm de fora para este código servir tanto ao comando (modelos de
    verdade) quanto à migração (modelos históricos do Django).

    `conferir=True` não grava nada: percorre tudo e devolve o mesmo relatório,
    que é como se olha o que vai acontecer antes de acontecer.
    """
    mapa = mapa if mapa is not None else carregar_mapa()
    relatorio = {n: {'renomeados': [], 'ja_aplicados': 0, 'nao_achados': [], 'conflitos': []}
                 for n in NIVEIS}
    for nivel in NIVEIS:
        modelo_do_nivel = {'paises': 'pais', 'estados': 'estado', 'cidades': 'cidade'}[nivel]
        for linha in mapa.get(nivel) or []:
            de, para = (linha['para'], linha['de']) if desfazer else (linha['de'], linha['para'])
            busca = {**linha, 'de': de}
            lugar = achar_lugar(modelos, nivel, busca)
            if lugar is None:
                # Já renomeado numa passada anterior? Então o nome de DESTINO é
                # que acha o lugar — e não há nada a fazer.
                if achar_lugar(modelos, nivel, {**linha, 'de': para}) is not None:
                    relatorio[nivel]['ja_aplicados'] += 1
                else:
                    relatorio[nivel]['nao_achados'].append(f"{linha.get('sigla','')} {de}")
                continue
            # A comparação é do nome EXATO, não do normalizado: "Ontario" e
            # "Ontário" têm o mesmo normalizado (é o que faz a busca achar os
            # dois), e comparar por ele daria a renomeação como já feita —
            # deixando de fora justamente as que só acrescentam o acento.
            if lugar.name == para:
                relatorio[nivel]['ja_aplicados'] += 1
                continue
            irmao = modelos[modelo_do_nivel].objects.filter(
                name_ascii=normalize_text(para), **_escopo_do_irmao(nivel, lugar)
            ).exclude(id=lugar.id).exists()
            if irmao:
                relatorio[nivel]['conflitos'].append(f"{linha.get('sigla','')} {de} → {para}")
                continue
            if conferir:
                relatorio[nivel]['renomeados'].append((lugar.id, de, para))
                continue
            antigo = lugar.name
            lugar.name = para[:MAX_TAMANHO if nivel != 'cidades' else 150]
            lugar.name_ascii = normalize_text(lugar.name)[:150]
            campos = ['name', 'name_ascii'] + (['aliases'] if nivel == 'cidades' else [])
            # UM PONTO DE SALVAMENTO POR LUGAR. No PostgreSQL — que é o banco do
            # servidor — um erro de integridade não fica contido: ele aborta a
            # TRANSAÇÃO INTEIRA, e daí em diante toda consulta responde "current
            # transaction is aborted". Numa migração, isso transformaria um
            # tropeço numa cidade em nenhuma cidade renomeada. Com o savepoint, o
            # tropeço é daquela linha: ela entra no relatório como conflito e a
            # passada segue.
            try:
                with transaction.atomic():
                    guardar_apelido(modelos, nivel, lugar, antigo, desfazendo=desfazer)
                    lugar.save(update_fields=campos)
            except IntegrityError:
                relatorio[nivel]['conflitos'].append(f"{linha.get('sigla','')} {de} → {para}")
                continue
            relatorio[nivel]['renomeados'].append((lugar.id, de, para))
        if relatar:
            r = relatorio[nivel]
            relatar(f"  {nivel}: {len(r['renomeados'])} renomeados · {r['ja_aplicados']} já estavam · "
                    f"{len(r['nao_achados'])} sem par · {len(r['conflitos'])} em conflito")
    return relatorio


def desfazer_pelos_apelidos(modelos, conferir=False, relatar=None):
    """Volta o catálogo usando o que está GUARDADO NO BANCO, não o arquivo.

    O `--desfazer` normal lê o mapa e o aplica ao contrário, e isso só funciona
    com o mapa da versão que foi aplicada: atualizar o arquivo (acrescentar
    nomes, curar um caso) deixa o caminho de volta incompleto.

    Aqui o caminho de volta é o próprio banco. Cada renomeação deixou uma linha
    em `ConfigPlaceName` com `fonte='renomeacao'`, e essa linha diz como o lugar
    se chamava. Voltar é reler essas linhas.

    O LUGAR PODE TER MAIS DE UMA. Renomear duas vezes — o que acontece quando
    alguém gera o mapa com o catálogo já renomeado e aplica de novo — deixa um
    rastro de dois nomes ("Aizkraukle Municipality" → "Aizkraukle" →
    "Aizkraukle Municipality"), e voltar pelo rastro na ordem errada devolveria
    o nome do MEIO. Por isso as linhas são agrupadas por lugar e vale a MAIS
    ANTIGA, que é a única que guarda o nome original; as outras são rastro e
    saem de cena.

    A linha usada é apagada depois: ela existia para dizer "este lugar já se
    chamou assim", e depois de voltar quem fica como apelido é o nome em
    português — que continua achando o lugar na busca, o que é o que se quer.
    """
    Nome = modelos['nome_de_lugar']
    # Os ids primeiro, e só depois o trabalho: a volta apaga a linha e muda a
    # `fonte` dela, que é a coluna do filtro — não convém depender de como o
    # cursor se comporta quando o conjunto muda embaixo dele.
    linhas = list(Nome.objects.filter(fonte='renomeacao').order_by('id'))
    por_lugar = {}
    for linha in linhas:
        for campo, chave in (('country_id', 'pais'), ('state_id', 'estado'), ('city_id', 'cidade')):
            ident = getattr(linha, campo, None)
            if ident:
                por_lugar.setdefault((chave, campo, ident), []).append(linha)

    voltados = 0
    for (chave, campo, ident), doLugar in por_lugar.items():
        # A mais antiga (menor id) é a que guarda o nome ORIGINAL.
        original, rastro = doLugar[0], doLugar[1:]
        lugar = modelos[chave].objects.filter(id=ident).first()
        if lugar is None:
            continue
        if conferir:
            voltados += 1 if lugar.name != original.name else 0
            continue
        # Savepoint pelo mesmo motivo de `aplicar`: no PostgreSQL um erro de
        # integridade aborta a transação toda, e voltar 3 mil lugares não pode
        # depender de nenhum deles dar certo.
        try:
            with transaction.atomic():
                for sobra in rastro:
                    sobra.delete()
                em_pt = lugar.name
                if lugar.name != original.name:
                    # Comparação do nome EXATO, pelo mesmo motivo de `aplicar`:
                    # "Padua" e "Pádua" têm o mesmo normalizado, e comparar por
                    # ele fazia o desfazer pular justamente as trocas de acento.
                    lugar.name = original.name
                    lugar.name_ascii = normalize_text(original.name)[:150]
                    lugar.save(update_fields=['name', 'name_ascii'])
                    voltados += 1
                # O nome em português passa a ser o apelido, no lugar do antigo —
                # quando ele ainda não for apelido. A importação da internet já
                # trouxe "Bruxelas" como apelido de Brussels anos atrás, e nesse
                # caso a linha da renomeação simplesmente sai de cena: guardá-la
                # duas vezes é o que o banco proíbe.
                ja_apelido = (Nome.objects.filter(name_ascii=normalize_text(em_pt),
                                                  **{campo: ident})
                              .exclude(id=original.id).exists())
                if ja_apelido or normalize_text(em_pt) == normalize_text(original.name):
                    original.delete()
                else:
                    original.name = em_pt[:150]
                    original.name_ascii = normalize_text(em_pt)[:150]
                    original.fonte = 'manual'
                    original.save(update_fields=['name', 'name_ascii', 'fonte'])
        except IntegrityError:
            continue
    if relatar:
        relatar(f'  {voltados} lugares voltaram ao nome anterior (pelo que está no banco)')
    return voltados


# ── a foto publicada do roteiro ──────────────────────────────────────────────
#: As chaves do `published_data` que carregam lugar. A regra é o SUFIXO, não a
#: chave inteira: `city`, `city_data`, `departure_city_data`, `cities_data`,
#: `origin`/`destination` (trechos) — todos são cidade.
def _tipo_da_chave(chave):
    c = str(chave or '')
    for sufixo in ('_data', '_name', '_id'):
        if c.endswith(sufixo):
            c = c[:-len(sufixo)]
    if c in ('origin', 'destination'):
        return 'cidade'
    if c.endswith(('city', 'cities')):
        return 'cidade'
    if c.endswith(('country', 'countries')):
        return 'pais'
    if c.endswith(('state', 'states')):
        return 'estado'
    return None


def _percorrer(no, chave_pai, visita):
    """Percorre o JSON chamando `visita(tipo, dicionário_ou_par)` nos lugares.

    Dois formatos aparecem na foto, e os dois precisam ser cobertos:
      · o objeto: `{"id": 18410, "name": "Porto Alegre", "state_name": …}`
      · o par:    `{"city": 18410, "city_name": "Porto Alegre"}`
    """
    if isinstance(no, dict):
        tipo = _tipo_da_chave(chave_pai)
        if tipo and isinstance(no.get('id'), int):
            visita(tipo, no, 'name')
        for chave, valor in list(no.items()):
            t = _tipo_da_chave(chave)
            if t and isinstance(valor, int) and isinstance(no.get(f'{chave}_name'), str):
                visita(t, no, f'{chave}_name', valor)
            _percorrer(valor, chave, visita)
    elif isinstance(no, list):
        for item in no:
            _percorrer(item, chave_pai, visita)


def atualizar_fotos_publicadas(Roteiro, modelos, conferir=False, relatar=None):
    """Põe o nome de agora nos nomes de lugar da FOTO PUBLICADA do roteiro.

    Publicar um roteiro tira uma foto dele (`published_data`), e é a foto que a
    vitrine pública lê — de propósito: alterar o roteiro depois de publicado
    não pode mudar o que o cliente já viu. Só que o nome do lugar não é
    conteúdo do roteiro; é a mesma cidade, escrita como se escreve aqui. Se a
    foto não for atualizada, o roteiro publicado continua dizendo "Brussels"
    para sempre, ou até alguém republicar.

    A correção é conservadora e cirúrgica: cada nome é relido do catálogo PELO
    ID que a própria foto guarda ao lado dele. Nada mais da foto é tocado — não
    se republica, não se recalcula preço, não se mexe em "tem alteração não
    publicada".
    """
    mudados = 0
    for roteiro in Roteiro.objects.exclude(published_data=None).only('id', 'published_data').iterator():
        foto = roteiro.published_data
        if not isinstance(foto, dict):
            continue
        # 1. que lugares a foto cita
        ids = {'cidade': set(), 'estado': set(), 'pais': set()}

        def coletar(tipo, dono, campo, ident=None):
            ids[tipo].add(ident if ident is not None else dono['id'])
        _percorrer(foto, None, coletar)
        if not any(ids.values()):
            continue
        # 2. como eles se chamam agora
        nomes = {'cidade': {}, 'estado': {}, 'pais': {}}
        if ids['cidade']:
            nomes['cidade'] = {c.id: c for c in modelos['cidade'].objects
                               .filter(id__in=ids['cidade']).select_related('state__country')}
        if ids['estado']:
            nomes['estado'] = {s.id: s for s in modelos['estado'].objects.filter(id__in=ids['estado'])}
        if ids['pais']:
            nomes['pais'] = {p.id: p for p in modelos['pais'].objects.filter(id__in=ids['pais'])}
        alterou = [False]

        def corrigir(tipo, dono, campo, ident=None):
            lugar = nomes[tipo].get(ident if ident is not None else dono['id'])
            if lugar is None:
                return
            if dono.get(campo) != lugar.name:
                dono[campo] = lugar.name
                alterou[0] = True
            if tipo != 'cidade' or campo != 'name':
                return
            # O objeto da cidade carrega o caminho inteiro; ele também envelhece.
            estado = getattr(lugar, 'state', None)
            if 'state_name' in dono and estado and dono['state_name'] != estado.name:
                dono['state_name'] = estado.name
                alterou[0] = True
            pais = getattr(estado, 'country', None) if estado else None
            if 'country_name' in dono and pais and dono['country_name'] != pais.name:
                dono['country_name'] = pais.name
                alterou[0] = True
        _percorrer(foto, None, corrigir)
        if not alterou[0]:
            continue
        mudados += 1
        if not conferir:
            roteiro.published_data = foto
            roteiro.save(update_fields=['published_data'])
    if relatar:
        relatar(f'  fotos publicadas com nome atualizado: {mudados}')
    return mudados
