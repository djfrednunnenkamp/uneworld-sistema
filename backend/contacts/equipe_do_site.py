"""A equipe da página pública `/contato`, montada a partir dos USUÁRIOS.

===========================================================================
POR QUE ISTO EXISTE
===========================================================================
A página `/contato` do site mostra as pessoas separadas por GRUPO ("Time de
FIT", "Comercial", "Cruzeiros", "Gestores"). Até 10/09/2026 esses grupos e
essas pessoas eram um cadastro paralelo — o app `contacts` —, e a mesma pessoa
existia duas vezes no sistema: uma como usuário, outra como "pessoa de
contato".

Isso foi sendo desmontado aos poucos. Foto, cargo e o "aparece no site" já
vinham do usuário (`ContactPersonSerializer`), e em 08/09 a região passou a vir
também. Sobrava o GRUPO, que só existia naquela tela — e era por isso que ela
não podia ser removida.

Com `ConfigTeam` (catálogo em Configurações) e `UserPermissions.team`, o grupo
tem lugar próprio. Este módulo é o que restou de `contacts`: a montagem da
resposta que o site consome, agora lendo os usuários.

===========================================================================
O FORMATO NÃO MUDA
===========================================================================
A resposta tem exatamente a forma que `/api/contacts/departments/?para=site`
sempre teve, porque o site (uneworld-lp, `lib/contatos.ts`) já está no ar
lendo aquilo. Trocar o formato exigiria publicar os dois lados ao mesmo tempo,
e o site não precisa saber que a fonte mudou.

`whatsapp_number` sai vazio de propósito: o usuário tem um telefone só, e o
site já cai nele quando o WhatsApp não vem (`whatsapp_number || phone`).
"""
from core.estados import limpar_estados


def _regiao(estados):
    """Os estados do cargo por extenso: "RS", ou "RS, SC e PR".

    Mesma escrita do `region_effective` do serializer de contatos — é o texto
    que o filtro por UF da página lê.
    """
    # `limpar_estados` descarta o que não é sigla e devolve na ordem oficial —
    # a mesma normalização que a gravação usa, então a página não inverte a
    # ordem que a intranet mostra.
    ufs = limpar_estados(estados)
    if not ufs:
        return ''
    if len(ufs) == 1:
        return ufs[0]
    return f'{", ".join(ufs[:-1])} e {ufs[-1]}'


def _pessoa(perms, ordem):
    """Uma pessoa do grupo, no formato que o site espera.

    O QUE ESTÁ DESMARCADO NÃO SAI DAQUI. Ao lado do "aparecer no site" há três
    marcas — telefone, e-mail e foto (pedido do Fred, 30/09/2026) —, e o que
    estiver desligado sai VAZIO, não sai com o valor para o site esconder: esta
    resposta é lida pelo build do site, e um telefone que ninguém quer
    publicado não tem por que atravessar a rede. O formato não muda: o site já
    sabe lidar com campo vazio, porque nem toda pessoa tem tudo preenchido.
    """
    u = perms.user
    nome = (u.get_full_name() or u.get_username() or '').strip()
    try:
        foto = perms.avatar.url if (perms.avatar and perms.site_show_photo) else ''
    except (ValueError, AttributeError):
        foto = ''
    return {
        'id': u.id,
        'name': nome,
        'email': (u.email or '') if perms.site_show_email else '',
        'phone': (perms.phone or '') if perms.site_show_phone else '',
        # O usuário tem um telefone só — o site cai nele sozinho.
        'whatsapp_number': '',
        'role': perms.job_role.name if perms.job_role_id else '',
        'role_effective': perms.job_role.name if perms.job_role_id else '',
        'region': _regiao(perms.job_role_states),
        'region_effective': _regiao(perms.job_role_states),
        'photo': foto,
        'photo_url': foto,
        'show_on_site': True,
        'order': ordem,
        'is_active': True,
        'is_deleted': False,
    }


def equipe_por_grupo():
    """Os grupos com as suas pessoas, prontos para a página do site.

    Entra quem tem: grupo escolhido, o "aparece no site" ligado, conta ativa e
    não excluída. Grupo sem ninguém nessas condições NÃO entra na resposta —
    uma seção vazia na página seria pior que a ausência dela.
    """
    from config_api.models import ConfigTeam
    from users_api.models import UserPermissions

    perms = (UserPermissions.objects
             .filter(show_on_site=True, is_deleted=False,
                     team__isnull=False, user__is_active=True)
             .select_related('user', 'job_role', 'team')
             # Nome da pessoa dentro do grupo; a ordem do GRUPO é a do catálogo.
             .order_by('team__order', 'team__name', 'user__first_name', 'user__last_name'))

    por_time = {}
    for p in perms:
        por_time.setdefault(p.team_id, []).append(p)

    saida = []
    for time in ConfigTeam.objects.all():
        pessoas = por_time.get(time.id) or []
        if not pessoas:
            continue
        saida.append({
            'id': time.id,
            'name': time.name,
            'order': time.order,
            'is_active': True,
            'is_deleted': False,
            'people': [_pessoa(p, i) for i, p in enumerate(pessoas)],
        })
    return saida
