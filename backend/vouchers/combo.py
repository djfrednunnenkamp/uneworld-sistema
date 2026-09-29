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


def nome_da_pasta(pl):
    return f'Combo pré-viagem — {pl.name}'[:255]


def pasta_do_combo(pl, criar_para=None):
    """A pasta desta viagem no Drive, no espaço da empresa.

    Procura em três lugares, nesta ordem: a memória do combo, uma pasta da
    empresa com o nome da viagem e — para os combos feitos antes desta regra —
    uma pasta PESSOAL com o mesmo nome, que é então mudada de espaço. Esse
    último caso é o do Fred: o combo que já estava em "Meus Documentos" muda de
    lugar sozinho no primeiro uso, sem virar uma segunda pasta com o mesmo nome.
    """
    from drive.models import DriveNode

    memoria = ComboPreViagem.objects.filter(passenger_list=pl).select_related('folder').first()
    if memoria and memoria.folder and not memoria.folder.is_deleted:
        return _para_a_empresa(memoria.folder)

    nome = nome_da_pasta(pl)
    achada = (DriveNode.objects.filter(kind='folder', parent__isnull=True, name=nome,
                                       is_deleted=False, scope='empresa').first()
              or DriveNode.objects.filter(kind='folder', parent__isnull=True, name=nome,
                                          is_deleted=False).first())
    if achada:
        return _para_a_empresa(achada)
    if criar_para is None:
        return None
    return DriveNode.objects.create(owner=criar_para, kind='folder', name=nome, scope='empresa')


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
