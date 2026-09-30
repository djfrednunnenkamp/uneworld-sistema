"""O COMBO PRÉ-VIAGEM visto de fora: onde ele mora e o que já existe.

Duas regras moram aqui, as duas pedidas pelo Fred em 28/09/2026.

1. ELE NÃO É "MEU DOCUMENTO" — *"não são meus documentos e não precisa ficar
   ocupando a minha memória, esses documentos são da empresa"*. A pasta do
   combo nasce no espaço DA EMPRESA do Drive: continua tendo dono (quem gerou
   responde pelo link), aparece para quem tem `documentos_empresa_view` e não
   consome a cota pessoal de ninguém. Quem montou hoje pode estar de férias
   quando o guia ligar dizendo que perdeu o endereço.

2. CLICAR NO BOTÃO NÃO REFAZ O COMBO — *"toda vez que eu clico ali ele tá
   regenerando, mas eu geralmente só vou fazer isso uma vez"*. `estado_do_combo`
   conta o que já existe (a pasta, os arquivos, o endereço, até quando vale,
   quem consegue abrir) para o pop-up mostrar em vez de montar tudo de novo. Se
   a viagem mudou, quem percebe é o navegador, comparando a IMPRESSÃO DIGITAL
   guardada com a de agora — ver `utils/comboPreViagem.js`.
"""
from .models import ComboPreViagem


#: A pasta que GUARDA as pastas dos combos.
#:
#: Pedido do Fred (29/09/2026): *"ele vai gerar uma pasta pra cada voucher; faz
#: uma pasta e bota todas as subpastas dentro dela"*. Cada viagem vira uma
#: pasta, e num ano isso são dezenas delas soltas na raiz dos Documentos da
#: empresa — onde moram também os documentos que não têm nada a ver com combo.
#: Juntas num lugar só, elas viram UMA linha na raiz.
NOME_DA_PASTA_MAE = 'Combos pré-viagem'


def nome_da_pasta(pl):
    return f'Combo pré-viagem — {pl.name}'[:255]


def pasta_mae(criar_para=None):
    """A pasta que guarda os combos — achada de três jeitos, nesta ordem.

    1. O PAI DE UM COMBO QUE JÁ EXISTE. É o que faz a pasta continuar sendo a
       mesma depois de alguém renomeá-la na tela: procurar só pelo nome criaria
       uma segunda pasta no dia em que "Combos pré-viagem" virasse "Combos".
    2. Uma pasta com o nome padrão, na raiz da empresa.
    3. Não achou e pode criar? Cria.
    """
    from drive.models import DriveNode

    de_um_combo = (ComboPreViagem.objects
                   .exclude(folder__isnull=True)
                   .exclude(folder__parent__isnull=True)
                   .filter(folder__is_deleted=False, folder__parent__is_deleted=False)
                   .select_related('folder__parent')
                   .order_by('-gerado_em')
                   .first())
    if de_um_combo:
        return _para_a_empresa(de_um_combo.folder.parent)

    achada = DriveNode.objects.filter(kind='folder', parent__isnull=True, scope='empresa',
                                      name=NOME_DA_PASTA_MAE, is_deleted=False).first()
    if achada:
        return achada
    if criar_para is None:
        return None
    return DriveNode.objects.create(owner=criar_para, kind='folder',
                                    name=NOME_DA_PASTA_MAE, scope='empresa')


def pasta_do_combo(pl, criar_para=None):
    """A pasta desta viagem no Drive, no espaço da empresa.

    Ela vive DENTRO da pasta-mãe (ver `pasta_mae`). Procura em três lugares,
    nesta ordem: a memória do combo, uma pasta com o nome da viagem (na mãe ou
    na raiz) e — para os combos feitos antes desta regra — uma pasta PESSOAL com
    o mesmo nome. Nos dois últimos casos ela é mudada de lugar, em vez de virar
    uma segunda pasta com o mesmo nome: criar outra mataria o link que já foi
    mandado ao guia.
    """
    from drive.models import DriveNode

    memoria = ComboPreViagem.objects.filter(passenger_list=pl).select_related('folder').first()
    if memoria and memoria.folder and not memoria.folder.is_deleted:
        return _arrumar(memoria.folder, criar_para)

    nome = nome_da_pasta(pl)
    achada = (DriveNode.objects.filter(kind='folder', name=nome, is_deleted=False,
                                       scope='empresa').first()
              or DriveNode.objects.filter(kind='folder', name=nome, is_deleted=False).first())
    if achada:
        return _arrumar(achada, criar_para)
    if criar_para is None:
        return None
    return DriveNode.objects.create(owner=criar_para, kind='folder', name=nome, scope='empresa',
                                    parent=pasta_mae(criar_para))


def _arrumar(pasta, criar_para=None):
    """Põe uma pasta de combo no espaço e no lugar certos, sem recriá-la.

    Os combos feitos antes desta regra estão na raiz (ou no Drive pessoal de
    quem gerou). Movê-los é o que faz a arrumação valer também para o que já
    existe — e mover não mexe no link: ele aponta para a pasta, não para o
    caminho dela.
    """
    pasta = _para_a_empresa(pasta)
    if pasta.parent_id is None:
        mae = pasta_mae(criar_para or pasta.owner)
        if mae is not None and mae.pk != pasta.pk:
            pasta.parent = mae
            pasta.save(update_fields=['parent'])
    return pasta


def _para_a_empresa(pasta):
    """Move a pasta (e o que está dentro) para o espaço da empresa, se ainda não
    estiver lá. Mudar só a pasta deixaria os arquivos com o espaço antigo, e a
    listagem da empresa mostra o que está marcado — a pasta apareceria vazia."""
    if pasta.scope != 'empresa':
        pasta.scope = 'empresa'
        pasta.save(update_fields=['scope'])
    pasta.children.exclude(scope='empresa').update(scope='empresa')
    return pasta


def link_do_combo(pasta):
    """O endereço público ATIVO da pasta, se houver um."""
    if pasta is None:
        return None
    return next((l for l in pasta.public_links.filter(revoked_at__isnull=True) if l.ativo), None)


def _pecas_recebidas(bruto):
    """As peças escolhidas, como o navegador mandou (JSON num campo de
    formulário, porque o upload vai em multipart). Lixo vira `{}` — a memória
    das peças é conveniência, não pode derrubar a geração do combo."""
    import json
    if isinstance(bruto, dict):
        return bruto
    try:
        valor = json.loads(bruto or '{}')
        return valor if isinstance(valor, dict) else {}
    except (TypeError, ValueError):
        return {}


def estado_do_combo(pl, request):
    """O que existe hoje, para o pop-up mostrar sem montar nada.

    `existe` só é verdade quando há as TRÊS coisas: pasta, arquivos dentro dela
    e um endereço que ainda abre. Faltando qualquer uma, o pop-up volta a
    oferecer montar — o que sobrou não serve para mandar ao guia.
    """
    from drive.identificacao import quem_pode_abrir
    from drive.views import _url_publica

    memoria = ComboPreViagem.objects.filter(passenger_list=pl).select_related('gerado_por').first()
    pasta = pasta_do_combo(pl)
    itens = ([] if pasta is None else
             [{'id': n.id, 'name': n.name, 'size': n.file_size}
              for n in pasta.children.filter(kind='file', is_deleted=False).order_by('name')
              if n.file])
    link = link_do_combo(pasta)
    return {
        'existe': bool(pasta and itens and link),
        'folder_id': pasta.id if pasta else None,
        'url': _url_publica(request, link) if link else None,
        'vale_ate': link.expires_at if link else None,
        'protegido': bool(link and link.exige_senha),
        # A SENHA, PARA QUEM PODE MANDAR O LINK. Quem chega aqui tem
        # `voucher_combo` — é a mesma pessoa que escolheu a senha e que a
        # combina com o guia. Sem isto, esquecer a senha obrigava a gerar outra
        # e avisar o guia de novo (Fred, 28/09/2026). Vazio com `protegido`
        # ligado quer dizer "há senha, mas não dá mais para lê-la" — link de
        # antes desta cópia existir. Ver `core/segredo.py`.
        'senha': (link.senha_visivel if (link and link.exige_senha) else ''),
        # QUEM VAI CONSEGUIR ABRIR, pelo nome — e o que falta no cadastro de
        # quem não vai. Vem do cadastro VIVO, então arrumar a ficha do guia faz
        # o mesmo endereço passar a abrir, sem refazer o combo.
        'quem_abre': quem_pode_abrir(pl),
        'itens': itens,
        'impressao': memoria.impressao if memoria else '',
        'pecas': (memoria.pecas or {}) if memoria else {},
        'gerado_em': memoria.gerado_em if memoria else None,
        'gerado_por': (memoria.gerado_por.get_full_name() or memoria.gerado_por.username)
                      if (memoria and memoria.gerado_por) else '',
    }
