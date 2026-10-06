from django.utils import timezone
from rest_framework import viewsets, status, serializers
from rest_framework.decorators import action
from rest_framework.parsers import MultiPartParser, FormParser, JSONParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from users_api.permissions import RequirePermission, agency_scope_ids, has_any_perm
from trips.models import PassengerList, ListEnrollment
from .models import (VoucherList, VoucherTemplate, VoucherFlightConfirmation, VoucherDownload,
                     ComboPreViagem, DEFAULT_VOUCHER_BLOCKS)
from .combo import _pecas_recebidas, estado_do_combo, link_do_combo, pasta_do_combo
from . import build
from core.diasDoRoteiro import duracao_em_texto


def _itin_cover_url(itin, request):
    """URL da capa do roteiro: imagem kind='cover'; senão a 1ª da galeria."""
    if not itin:
        return None
    imgs = list(itin.images.all())
    cover = next((i for i in imgs if i.kind == 'cover'), None) \
        or next((i for i in imgs if i.day_id is None), None)
    if not cover or not cover.image:
        return None
    return request.build_absolute_uri(cover.image.url) if request else cover.image.url


#: Os tipos de bloco que o voucher conhece. `roteiro` (com `source`) e `info`
#: (com `field`) são a família que PUXA DO ROTEIRO — voos, hotéis, o que não
#: inclui, observações. Eles faltavam nesta lista: o editor os criava e a
#: gravação os jogava fora em silêncio, então um bloco de "Voos" montado à mão
#: simplesmente sumia ao salvar.
_TIPOS_DE_BLOCO = {'title', 'text', 'image', 'day_by_day', 'inclusions', 'roteiro', 'info'}

#: O que se guarda de cada bloco. Nada além disto entra no banco — o resto do
#: que a tela manda (rótulos, estado de interface) não é conteúdo do voucher.
_CAMPOS_DE_BLOCO = ('id', 'type', 'text', 'content', 'heading', 'url', 'source', 'field')


def _sanitize_ajustes(valor):
    """O que ESTA lista muda na lista que vem do roteiro: itens escondidos e
    itens acrescentados (`utils/ajustesDoVoucher.js`, no front).

    Tetos generosos mas existentes: é um campo livre que vem da tela, e uma
    lista de dez mil itens num JSON do banco é um jeito silencioso de derrubar
    a geração do PDF depois.
    """
    if not isinstance(valor, dict):
        return None
    def _textos(v, teto):
        if not isinstance(v, list):
            return []
        saida = []
        for item in v[:teto]:
            if isinstance(item, (str, int)):
                texto = str(item).strip()[:300]
                if texto:
                    saida.append(texto)
        return saida
    ocultos = _textos(valor.get('ocultos'), 200)
    extras = _textos(valor.get('extras'), 100)
    if not ocultos and not extras:
        return None
    return {'ocultos': ocultos, 'extras': extras}


def _sanitize_blocks(blocks):
    """Guarda só o essencial de cada bloco (tipo conhecido + campos)."""
    if not isinstance(blocks, list):
        return []
    out = []
    for b in blocks[:60]:
        if not isinstance(b, dict) or b.get('type') not in _TIPOS_DE_BLOCO:
            continue
        limpo = {k: v for k, v in b.items() if k in _CAMPOS_DE_BLOCO}
        ajustes = _sanitize_ajustes(b.get('ajustes'))
        if ajustes:
            limpo['ajustes'] = ajustes
        out.append(limpo)
    return out


_BLOCK_TYPE_LABEL = {'title': 'Título', 'text': 'Texto', 'day_by_day': 'Dia a dia',
                     'inclusions': 'O que inclui', 'image': 'Imagem',
                     'roteiro': 'Conteúdo do roteiro', 'info': 'Informações do roteiro'}


def _voucher_blocks_summary(blocks):
    """Resumo legível dos blocos do voucher p/ o log — mostra ordem, tipo e o
    conteúdo/nome de cada bloco, então reordenar/renomear/adicionar/remover aparece
    no antes/depois."""
    if blocks is None:
        return 'Template padrão global'
    if not blocks:
        return '(sem blocos)'
    lines = []
    for i, b in enumerate(blocks, 1):
        t = _BLOCK_TYPE_LABEL.get(b.get('type'), b.get('type') or '?')
        val = (b.get('heading') or b.get('text') or b.get('content') or b.get('url') or '').strip()
        lines.append(f'{i}. {t}' + (f' — {val[:80]}' if val else ''))
    return '\n'.join(lines)


def _kit_addr_lines(obj):
    """Linhas de endereço a partir de um objeto com cep/street/number/etc
    (Agency ou Passenger). Devolve uma lista de linhas (sem vazias)."""
    if not obj:
        return []
    g = lambda a: (getattr(obj, a, '') or '').strip()
    street, number, comp = g('street'), g('number'), g('complement')
    bairro, city, state, cep, country = g('neighborhood'), g('city'), g('state'), g('cep'), g('country')
    lines = []
    line1 = street + (f', {number}' if number else '')
    if comp:
        line1 += f' — {comp}'
    if line1.strip():
        lines.append(line1.strip())
    if bairro:
        lines.append(bairro)
    citystate = ', '.join(p for p in [city, state] if p)
    if citystate:
        lines.append(citystate)
    tail = ' · '.join(p for p in [(f'CEP {cep}' if cep else ''), (country if country and country != 'Brasil' else '')] if p)
    if tail.strip():
        lines.append(tail.strip())
    return lines


def _kind_pedido(request):
    """Voo ou seguro — o tipo do anexo pedido, com o VOO como padrão.

    O padrão não é capricho: é o que mantém funcionando quem chama sem dizer o
    tipo (a tela antiga e qualquer integração), porque antes de 24/09/2026 só
    existia voo. Valor desconhecido também cai em voo, em vez de gravar um tipo
    que nenhuma tela sabe mostrar.
    """
    from .models import VoucherFlightConfirmation as _A
    valor = (request.query_params.get('kind') or request.data.get('kind') or '').strip().lower()
    return valor if valor in dict(_A.KIND_CHOICES) else _A.VOO


def validade_do_combo(fim_da_viagem):
    """Até quando o link do combo vale: o FIM DO DIA SEGUINTE ao fim da viagem.

    Fim do dia, e não a meia-noite em ponto: quem abre o material às 23h do dia
    11 ainda está dentro do que foi combinado. Sem data de fim, devolve None —
    e link sem prazo é o que o Drive sempre fez.
    """
    if not fim_da_viagem:
        return None
    from datetime import datetime, time, timedelta
    from django.utils import timezone
    fim = datetime.combine(fim_da_viagem + timedelta(days=1), time(23, 59, 59))
    return timezone.make_aware(fim) if timezone.is_naive(fim) else fim


class VoucherViewSet(viewsets.ViewSet):
    """Vouchers das listas de passageiros. `pk` = id da Lista de Passageiros
    (cada lista tem exatamente um voucher).

    Permissões:
      - voucher_view    → ver a aba e os vouchers (equipe interna);
      - voucher_edit    → editar o layout (template global e por lista);
      - voucher_publish → publicar / voltar para edição;
      - voucher_agency  → dedicada a usuários de AGÊNCIA: veem só vouchers
        PUBLICADOS e só os passageiros da própria agência naquela viagem."""
    permission_classes = [IsAuthenticated]

    def get_permissions(self):
        if self.action == 'set_status':
            return [IsAuthenticated(), RequirePermission('voucher_publish')()]
        if self.action in ('flight_confirmation', 'flight_confirmation_reorder'):
            return [IsAuthenticated(), RequirePermission('voucher_flight')()]
        if self.action == 'mark_downloaded':
            return [IsAuthenticated(), RequirePermission('voucher_view', 'voucher_agency')()]
        if self.action in ('partial_update', 'update'):
            return [IsAuthenticated(), RequirePermission('voucher_edit')()]
        if self.action == 'kit_labels':
            return [IsAuthenticated(), RequirePermission('voucher_labels')()]
        if self.action in ('combo', 'combo_zip', 'combo_enviar'):
            return [IsAuthenticated(), RequirePermission('voucher_combo')()]
        return [IsAuthenticated(), RequirePermission('voucher_view', 'voucher_agency')()]

    def _list_qs(self):
        return (PassengerList.objects.filter(is_deleted=False)
                .prefetch_related('roteiros', 'voucher').order_by('-start_date', 'name'))

    def list(self, request):
        scope = agency_scope_ids(request.user)
        qs = self._list_qs()
        if scope is not None:
            # Agência: só vouchers PUBLICADOS de listas onde ela tem passageiros.
            qs = qs.filter(voucher__status='publicado', list_enrollments__agency_id__in=scope).distinct()
            can_past = has_any_perm(request.user, 'voucher_agency_past')
        else:
            can_past = has_any_perm(request.user, 'voucher_past')
        # Sem a permissão de "viagens antigas", só as FUTURAS (não iniciadas).
        if not can_past:
            qs = qs.exclude(start_date__lte=timezone.localdate())
        rows = []
        for pl in qs:
            voucher = getattr(pl, 'voucher', None)
            pax_qs = ListEnrollment.objects.filter(passenger_list=pl, passenger__isnull=False)
            if scope is not None:
                pax_qs = pax_qs.filter(agency_id__in=scope)
            roteiros = list(pl.roteiros.all())
            row = {
                'id': pl.id,
                'name': pl.name,
                'start_date': pl.start_date,
                'end_date': pl.end_date,
                'roteiro_name': ', '.join(r.name for r in roteiros) or None,
                'roteiro_cover': _itin_cover_url(roteiros[0], request) if roteiros else None,
                'passenger_count': pax_qs.count(),
                'is_custom': bool(voucher and voucher.blocks),
                'status': (voucher.status if voucher else 'em_edicao'),
            }
            # Só a operadora (interno) vê o progresso de download por lista.
            if scope is None:
                entries = build.build_entries(pl, voucher=voucher)
                dl = [e for e in entries if e['downloaded']]
                row['entries_total'] = len(entries)
                row['downloaded_count'] = len(dl)
                row['downloaded_names'] = [', '.join(e['passengers']) for e in dl]
            rows.append(row)
        return Response(rows)

    def retrieve(self, request, pk=None):
        pl = PassengerList.objects.filter(pk=pk, is_deleted=False).first()
        if not pl:
            return Response({'error': 'Lista não encontrada.'}, status=status.HTTP_404_NOT_FOUND)
        voucher, _ = VoucherList.objects.get_or_create(passenger_list=pl)
        scope = agency_scope_ids(request.user)
        if scope is not None:
            # Agência só acessa voucher PUBLICADO e onde tem passageiros.
            if voucher.status != 'publicado' or not pl.list_enrollments.filter(agency_id__in=scope).exists():
                return Response({'error': 'Voucher não disponível.'}, status=status.HTTP_404_NOT_FOUND)
            can_past = has_any_perm(request.user, 'voucher_agency_past')
        else:
            can_past = has_any_perm(request.user, 'voucher_past')
        # Sem a permissão de "viagens antigas", viagens já iniciadas ficam bloqueadas.
        if pl.start_date and pl.start_date <= timezone.localdate() and not can_past:
            return Response({'error': 'Voucher não disponível.'}, status=status.HTTP_404_NOT_FOUND)
        blocks, is_custom = build.resolve_blocks(voucher)
        return Response({
            'id': pl.id,
            'name': pl.name,
            'start_date': pl.start_date,
            'end_date': pl.end_date,
            'blocks': blocks,
            'is_custom': is_custom,
            'status': voucher.status,
            'roteiro': build.roteiro_data(pl, request=request),
            # A CAPA do voucher (Fred, 25/09/2026): o guia com o telefone do
            # cadastro dele.
            'guides': build.guias_da_lista(pl),
            'entries': build.build_entries(pl, request=request, voucher=voucher, agency_ids=scope),
        })

    # ── COMBO PRÉ-VIAGEM ──────────────────────────────────────────────────────
    #
    # Pedido do Fred (25/09/2026): um botão que monta a pasta da viagem inteira —
    # o que o guia IMPRIME (listas por hotel, lista completa, acionamento do
    # seguro, roteiro) e o que ele LEVA em arquivo (passaportes, vistos, aéreos
    # do grupo) — e já entrega pronto para imprimir, baixar ou mandar.
    #
    # OS PDFs SÃO MONTADOS NO NAVEGADOR (é lá que vivem os geradores de PDF da
    # casa, com a logo, o tema e as mesmas folhas que a tela mostra) e SOBEM
    # para cá. Aqui eles viram arquivos do Drive numa pasta só, e a pasta ganha
    # o link público — que é o que viaja por e-mail e WhatsApp.
    #
    # POR QUE O DRIVE, e não uma tabela nova: arquivo guardado já tem dono,
    # auditoria, lixeira, teto de armazenamento, link que se desliga e registro
    # de quantas vezes foi aberto. Um armazém próprio começaria sem nada disso.
    #
    # O PORTEIRO É O VOUCHER (`voucher_combo`), e não as permissões do Drive:
    # quem monta o combo trabalha com vouchers e pode nem usar "Meus
    # Documentos" — mas é ele quem responde pelo link.
    #
    # ELE NÃO MORA EM "MEUS DOCUMENTOS", e sim no espaço DA EMPRESA. Pedido do
    # Fred (28/09/2026): *"não são meus documentos e não precisa ficar ocupando
    # a minha memória, esses documentos são da empresa"*. É o material de uma
    # viagem da casa — quem montou hoje pode estar de férias quando o guia
    # ligar. No espaço comum ele continua tendo dono (quem gerou responde pelo
    # link), aparece para quem tem `documentos_empresa_view` e **não consome a
    # cota pessoal de ninguém** (ver `drive/usage.py`).
    @action(detail=True, methods=['get', 'post'], url_path='combo')
    def combo(self, request, pk=None):
        """GET conta o que já existe; POST monta (ou refaz) o combo.

        Gerar de novo SUBSTITUI a pasta anterior (mesma viagem): o guia não
        precisa de três versões do mesmo combo, e o ENDEREÇO NÃO MUDA — ele
        passa a apontar para os arquivos novos. Trocar o token deixaria morto o
        link que já foi mandado, que é o pior desfecho possível: o guia com um
        endereço que não abre e ninguém para avisar.
        """
        from django.core.files.base import ContentFile
        from drive.models import DriveNode, DrivePublicLink
        from audit.tracking import log_event

        pl = PassengerList.objects.filter(pk=pk, is_deleted=False).first()
        if not pl:
            return Response({'error': 'Lista não encontrada.'}, status=status.HTTP_404_NOT_FOUND)
        if agency_scope_ids(request.user) is not None:
            # O combo é o material da OPERADORA (documentos de todo o grupo).
            return Response({'error': 'Combo indisponível.'}, status=status.HTTP_404_NOT_FOUND)

        if request.method == 'GET':
            return Response(estado_do_combo(pl, request))

        arquivos = request.FILES.getlist('file')
        if not arquivos:
            return Response({'error': 'Nenhum arquivo recebido.'}, status=status.HTTP_400_BAD_REQUEST)
        if any(not (f.name or '').lower().endswith('.pdf') for f in arquivos):
            # O combo é feito de PDF. Aceitar outra coisa aqui abriria um upload
            # sem as regras do Drive por uma porta que não é a dele.
            return Response({'error': 'O combo só aceita PDF.'}, status=status.HTTP_400_BAD_REQUEST)
        # SEM TETO PESSOAL AQUI, de propósito: o combo vai para o espaço da
        # empresa, que não consome a cota de ninguém (ver `drive/usage.py`).
        # Cobrar o teto pessoal de quem monta material da casa bloquearia
        # justamente quem organiza a viagem de todo mundo — e por um espaço
        # que o arquivo nem vai ocupar.

        pasta = pasta_do_combo(pl, criar_para=request.user)
        # Substitui o combo anterior: os arquivos velhos vão para a lixeira (de
        # onde dá para restaurar por 30 dias), e não somem do banco.
        pasta.children.filter(kind='file', is_deleted=False).update(is_deleted=True,
                                                                    deleted_at=timezone.now())

        criados = []
        for f in arquivos:
            no = DriveNode.objects.create(owner=request.user, parent=pasta, kind='file',
                                          scope=pasta.scope, name=f.name,
                                          file_size=f.size, mime_type='application/pdf')
            no.file.save(f.name, ContentFile(f.read()), save=True)
            criados.append(no)

        """O LINK VALE ATÉ O DIA SEGUINTE AO FIM DA VIAGEM.

        Pedido do Fred (25/09/2026): *"a viagem termina dia 10, o link fica
        válido até o dia 11, e depois perde a validade"*. O material é para a
        viagem: passaporte, visto e aéreo de quarenta pessoas num endereço que
        qualquer um abre. Ele existir para sempre é o tipo de coisa de que
        ninguém se lembra até vazar — e um dia de folga depois do fim cobre o
        atraso do voo de volta e o guia que só vai conferir no dia seguinte.

        Sem data de fim na lista, o link não ganha prazo (o comportamento de
        sempre): inventar um seria desligar o material de alguém sem aviso.
        """
        link = link_do_combo(pasta)
        if link is None:
            link = DrivePublicLink.objects.create(node=pasta, created_by=request.user)
        prazo = validade_do_combo(pl.end_date)
        senha = (request.data.get('senha') or '').strip()
        protegido = str(request.data.get('proteger') or '').lower() in ('1', 'true', 'sim')
        mudou = []
        if link.expires_at != prazo:
            link.expires_at = prazo
            mudou.append('expires_at')
        """A PORTA PEDE QUEM VOCÊ É — sempre, mesmo sem senha.

        Pedido do Fred (26/09/2026): *"mesmo se eu não exigir senha, é
        obrigatório a pessoa preencher o CPF e a data de nascimento dela, e
        isso tem que bater com o cadastro dela"*. O material do guia leva
        passaporte, visto e aéreo de quarenta pessoas; a senha é opcional e
        viaja na mesma conversa que o link. Amarrar o link à LISTA faz a porta
        conferir contra o cadastro do guia dela — e amarrar à lista, e não a
        uma cópia dos CPFs, faz trocar o guia da viagem trocar quem abre.

        Não é caixinha para marcar: é como o combo funciona.
        """
        if link.lista_do_guia_id != pl.id:
            link.lista_do_guia = pl
            mudou.append('lista_do_guia')
        # A SENHA SÓ MUDA QUANDO SE PEDE. Gerar o combo de novo (o caminho
        # normal: alguém acrescentou um passageiro) não pode trocar a senha que
        # já foi mandada para o guia, nem tirar a proteção sem querer.
        if protegido and senha:
            link.definir_senha(senha)
            mudou.extend(DrivePublicLink.CAMPOS_DA_SENHA)
        elif protegido is False and 'proteger' in request.data and link.exige_senha:
            link.definir_senha('')
            mudou.extend(DrivePublicLink.CAMPOS_DA_SENHA)
        if mudou:
            link.save(update_fields=mudou)
        log_event('create', model_name='VoucherList', model_label='Voucher',
                  object_id=pl.id, object_repr=pl.name, user=request.user,
                  changes={'Combo pré-viagem': f'{len(criados)} arquivo(s)'})
        # A MEMÓRIA DO QUE FOI MONTADO — é ela que faz o próximo clique mostrar
        # o combo em vez de refazê-lo. A impressão digital vem do navegador (é
        # lá que os PDFs são feitos); aqui ela é só guardada.
        ComboPreViagem.objects.update_or_create(
            passenger_list=pl,
            defaults={
                'folder': pasta,
                'impressao': (request.data.get('impressao') or '')[:64],
                'pecas': _pecas_recebidas(request.data.get('pecas')),
                'gerado_por': request.user,
            },
        )
        return Response(estado_do_combo(pl, request))

    @action(detail=True, methods=['get'], url_path='combo/zip')
    def combo_zip(self, request, pk=None):
        """O "Baixar tudo (.zip)" de quem MONTOU o combo.

        Ele existe separado do zip do link público por causa de quem passa por
        cada um. O link público tem PORTA: pede o CPF e a data de nascimento do
        GUIA. Quem montou o material não tem como passar por ali — é o
        documento de outra pessoa —, e era por isso que o botão não funcionava
        (Fred, 28/09/2026): a aba inteira saía do sistema para mostrar um 401.

        E também não dá para mandar essa pessoa pela porta do Drive: o porteiro
        do combo é o VOUCHER (`voucher_combo`), e quem trabalha com vouchers
        pode não ter permissão nenhuma de Documentos — pedir uma para baixar o
        próprio combo seria inventar uma exigência que o resto da tela não faz.
        O zip em si é montado pelo Drive, que é o dono dos arquivos.
        """
        from drive.views import zip_dos_arquivos_da_pasta

        pl = PassengerList.objects.filter(pk=pk, is_deleted=False).first()
        if not pl:
            return Response({'error': 'Lista não encontrada.'}, status=status.HTTP_404_NOT_FOUND)
        if agency_scope_ids(request.user) is not None:
            return Response({'error': 'Combo indisponível.'}, status=status.HTTP_404_NOT_FOUND)
        pasta = pasta_do_combo(pl)
        resposta = pasta and zip_dos_arquivos_da_pasta(pasta)
        if not resposta:
            return Response({'error': 'Não há combo montado para esta viagem.'},
                            status=status.HTTP_404_NOT_FOUND)
        return resposta

    @action(detail=True, methods=['post'], url_path='combo/enviar')
    def combo_enviar(self, request, pk=None):
        """Manda o link do combo por e-mail. O que viaja é o endereço da pasta,
        não os arquivos: anexo de dez megabytes é recusado por metade dos
        provedores e não se desliga depois — o link se desliga."""
        import re as _re
        from django.core.exceptions import ValidationError
        from django.core.validators import validate_email
        # (a pasta e o link vêm de `vouchers/combo.py`)
        from drive.views import _url_publica, _itens_da_pasta_publica
        from users_api.email_service import send_public_link

        pl = PassengerList.objects.filter(pk=pk, is_deleted=False).first()
        if not pl:
            return Response({'error': 'Lista não encontrada.'}, status=status.HTTP_404_NOT_FOUND)
        # A pasta é a MESMA de quem quer que tenha gerado o combo (ela é da
        # empresa): quem manda o e-mail hoje pode não ser quem montou ontem.
        pasta = pasta_do_combo(pl)
        link = link_do_combo(pasta)
        if not link:
            return Response({'error': 'Gere o combo antes de enviar.'}, status=status.HTTP_400_BAD_REQUEST)

        brutos = request.data.get('emails') or []
        if isinstance(brutos, str):
            brutos = [e for e in _re.split(r'[;,\s]+', brutos) if e]
        emails, invalidos = [], []
        for e in brutos[:20]:
            e = str(e).strip()
            try:
                validate_email(e); emails.append(e)
            except ValidationError:
                invalidos.append(e)
        if not emails:
            return Response({'error': 'Informe ao menos um e-mail válido.'},
                            status=status.HTTP_400_BAD_REQUEST)

        url = _url_publica(request, link)
        assinatura = (request.user.get_full_name() or request.user.username or '').strip()
        mensagem = str(request.data.get('mensagem') or '')[:2000]
        quantos = len(_itens_da_pasta_publica(pasta))
        # PREPARA QUEM RECEBE PARA A PORTA. Sem esta linha, o guia clica
        # esperando os arquivos, encontra um formulário e conclui que o link
        # veio quebrado — e liga para perguntar.
        avisos = []
        if link.exige_identificacao:
            avisos.append('Para abrir, confirme seu CPF e sua data de nascimento '
                          '(os mesmos do seu cadastro na viagem).')
        if link.exige_senha:
            avisos.append('O material também pede a senha que foi combinada — ela não vai neste e-mail.')
        aviso = ' '.join(avisos)
        enviados = [e for e in emails
                    if send_public_link(e, f'Combo pré-viagem — {pl.name}', url, mensagem,
                                        assinatura, quantos, aviso)]
        return Response({'ok': bool(enviados), 'enviados': enviados, 'invalidos': invalidos,
                         'falharam': [e for e in emails if e not in enviados], 'url': url})

    @action(detail=True, methods=['get', 'patch'], url_path='kit-labels')
    def kit_labels(self, request, pk=None):
        """Etiquetas do KIT (A4, recorte manual). GET monta os dados por passageiro
        (agência do passageiro + endereço + roteiro/período); PATCH salva a escolha
        de ENDEREÇO por passageiro (agência / casa / digitado), persistida na lista."""
        pl = PassengerList.objects.filter(pk=pk, is_deleted=False).first()
        if not pl:
            return Response({'error': 'Lista não encontrada.'}, status=status.HTTP_404_NOT_FOUND)
        voucher, _ = VoucherList.objects.get_or_create(passenger_list=pl)

        if request.method == 'PATCH':
            addrs = request.data.get('addresses')
            if not isinstance(addrs, dict):
                return Response({'error': 'addresses (objeto) é obrigatório.'}, status=400)
            KEYS = ('cep', 'street', 'number', 'complement', 'neighborhood', 'city', 'state')
            clean = {}
            for pid, cfg in addrs.items():
                if not isinstance(cfg, dict):
                    continue
                mode = cfg.get('mode') if cfg.get('mode') in ('agency', 'home', 'custom') else 'agency'
                raw = cfg.get('custom')
                custom = {k: str(raw.get(k) or '')[:120] for k in KEYS} if isinstance(raw, dict) else {}
                recipient = str(cfg.get('recipient') or '')[:120]   # nome de quem recebe (endereço digitado)
                clean[str(pid)] = {'mode': mode, 'custom': custom, 'recipient': recipient}
            voucher.kit_addresses = clean
            voucher.save(update_fields=['kit_addresses'])
            return Response({'ok': True})

        # GET — dados para renderizar
        from config_api.models import OperatingCompany
        oc = OperatingCompany.get()
        operadora = {'name': oc.company_name or 'Operadora', 'email': oc.email or '',
                     'address_lines': [oc.address] if (oc.address or '').strip() else []}
        saved = voucher.kit_addresses or {}
        scope = agency_scope_ids(request.user)
        enrolls = (ListEnrollment.objects.filter(passenger_list=pl, passenger__isnull=False)
                   .select_related('passenger', 'agency').order_by('passenger__full_name'))
        if scope is not None:
            enrolls = enrolls.filter(agency_id__in=scope)
        passengers = []
        for e in enrolls:
            p = e.passenger
            ag = e.agency or p.agencies.first()
            agency = ({'name': ag.display_name, 'email': ag.email or '', 'address_lines': _kit_addr_lines(ag)}
                      if ag else None)
            cfg = saved.get(str(p.id)) or {}
            passengers.append({
                'id': p.id, 'name': p.full_name or '—',
                'agency': agency,
                'home_address_lines': _kit_addr_lines(p),
                'mode': cfg.get('mode') if cfg.get('mode') in ('agency', 'home', 'custom') else 'agency',
                'custom': cfg.get('custom') if isinstance(cfg.get('custom'), dict) else {},
                'recipient': cfg.get('recipient') or '',
            })
        duration = ''
        if pl.start_date and pl.end_date:
            period = f'{pl.start_date.strftime("%d/%m/%Y")} a {pl.end_date.strftime("%d/%m/%Y")}'
            # A conta dos dias é uma só no sistema (core/diasDoRoteiro.py).
            duration = duracao_em_texto(pl.start_date, pl.end_date)
        elif pl.start_date:
            period = pl.start_date.strftime('%d/%m/%Y')
        else:
            period = ''
        roteiro_name = ', '.join(r.name for r in pl.roteiros.all()) or pl.name
        return Response({
            'roteiro_name': roteiro_name, 'period': period, 'duration': duration,
            'operadora': operadora, 'passengers': passengers,
        })

    @action(detail=True, methods=['post'], url_path='set_status')
    def set_status(self, request, pk=None):
        """Muda o status do voucher: 'em_edicao' ou 'publicado'."""
        pl = PassengerList.objects.filter(pk=pk, is_deleted=False).first()
        if not pl:
            return Response({'error': 'Lista não encontrada.'}, status=status.HTTP_404_NOT_FOUND)
        new_status = (request.data.get('status') or '').strip()
        if new_status not in dict(VoucherList.STATUS_CHOICES):
            return Response({'error': 'Status inválido.'}, status=status.HTTP_400_BAD_REQUEST)
        voucher, _ = VoucherList.objects.get_or_create(passenger_list=pl)
        voucher.status = new_status
        voucher.save(update_fields=['status', 'updated_at'])
        return self.retrieve(request, pk=pk)

    @action(detail=True, methods=['post'], url_path='mark_downloaded',
            parser_classes=[JSONParser, MultiPartParser, FormParser])
    def mark_downloaded(self, request, pk=None):
        """Registra o download do(s) voucher(s). Body: entry_key ou entry_keys.
        QUALQUER usuário gera log de auditoria ('download'); só a AGÊNCIA marca o
        progresso (VoucherDownload) que a operadora acompanha. Opcional (multipart):
        `file` = o PDF gerado no cliente → o log guarda o próprio arquivo baixado."""
        import json as _json
        pl = PassengerList.objects.filter(pk=pk, is_deleted=False).first()
        if not pl:
            return Response({'error': 'Lista não encontrada.'}, status=status.HTTP_404_NOT_FOUND)
        voucher, _ = VoucherList.objects.get_or_create(passenger_list=pl)
        scope = agency_scope_ids(request.user)
        keys = request.data.get('entry_keys')
        if isinstance(keys, str):   # multipart manda a lista como JSON string
            try:
                keys = _json.loads(keys)
            except Exception:
                keys = []
        if not isinstance(keys, list):
            k = request.data.get('entry_key')
            keys = [k] if k else []
        keys = [(k or '').strip() for k in keys if k]
        by_key = {e['key']: ', '.join(e['passengers']) for e in build.build_entries(pl, voucher=voucher, agency_ids=scope)}
        valid = [k for k in keys if k in by_key]
        if not valid:
            return Response({'ok': True})
        # Agência: registra o download (quem baixou e quantas vezes).
        if scope is not None:
            for k in valid:
                obj, created = VoucherDownload.objects.get_or_create(
                    voucher=voucher, entry_key=k, user=request.user, defaults={'count': 1})
                if not created:
                    obj.count = (obj.count or 0) + 1
                    obj.save(update_fields=['count', 'downloaded_at'])
        # Auditoria — qualquer usuário que baixa aparece no Log.
        names = [by_key[k] for k in valid]
        depois = names[0] if len(names) == 1 else f'{len(names)} vouchers — ' + ', '.join(names)
        changes = {'Voucher baixado': {'antes': '—', 'depois': depois[:480]}}
        # Se o cliente enviou o PDF gerado, guarda o próprio arquivo (mesmo log).
        up = request.FILES.get('file')
        if up:
            from django.core.files.storage import default_storage
            from django.core.files.base import ContentFile
            from audit.files import ext_of, guess_mime, kind_for
            import uuid as _uuid
            oname = (request.data.get('original_name') or up.name or 'voucher.pdf').strip()[:255]
            ext = ext_of(oname) or 'pdf'
            sname = f'audit_artifacts/{_uuid.uuid4().hex}.{ext}'
            default_storage.save(sname, ContentFile(up.read()))
            mime = (up.content_type or '').split(';')[0].strip() or guess_mime(oname)
            changes['_file'] = {'name': oname, 'storage_name': sname, 'ext': ext,
                                'mime': mime, 'size': up.size, 'kind': kind_for(mime, oname)}
        from audit.tracking import log_event
        log_event('download', model_name='VoucherList', model_label='Voucher',
                  object_id=pl.id, object_repr=pl.name, changes=changes, user=request.user)
        return Response({'ok': True})

    @action(detail=True, methods=['post'], url_path='mark_labels_downloaded')
    def mark_labels_downloaded(self, request, pk=None):
        """Registra o download das ETIQUETAS de passageiros (folha adesiva) — extração
        em massa de PII gerada no cliente. Body opcional: count, model, modes."""
        pl = PassengerList.objects.filter(pk=pk, is_deleted=False).first()
        if not pl:
            return Response({'error': 'Lista não encontrada.'}, status=status.HTTP_404_NOT_FOUND)
        count = request.data.get('count')
        model = str(request.data.get('model') or '').strip()[:120]
        modes = str(request.data.get('modes') or '').strip()[:120]
        detalhe = f'{count} etiqueta(s)' if count else 'etiquetas'
        if model:
            detalhe += f' · {model}'
        if modes:
            detalhe += f' · {modes}'
        from audit.tracking import log_event
        log_event('download', model_name='VoucherList', model_label='Etiquetas de passageiros',
                  object_id=pl.id, object_repr=pl.name,
                  changes={'Etiquetas baixadas': {'antes': '—', 'depois': detalhe[:480]}}, user=request.user)
        return Response({'ok': True})

    @action(detail=True, methods=['post', 'delete', 'patch'], url_path='flight_confirmation')
    def flight_confirmation(self, request, pk=None):
        """Anexos de UM voucher (passageiro/casal): confirmação de VOO ou SEGURO.

        Os dois se comportam igual — vários por voucher, ordenáveis, com título
        opcional, cada um virando uma página no PDF —, então são a mesma porta
        com `kind` ('voo' | 'seguro', padrão 'voo'). Aceita imagem OU PDF: o voo
        costuma ser uma captura de tela e o seguro quase sempre chega em PDF.

          POST   (multipart: entry_key + image [+ title, kind]) → ANEXA um arquivo;
          DELETE (?id=<fc_id>)                    → remove UM;
          DELETE (?entry_key=<key>[&kind=])       → remove TODOS daquele tipo;
          PATCH  ({id, title})                    → renomeia UM (título vazio = sem título);
          PATCH  ({id, passenger})                → troca o DONO ('' = dos dois)."""
        pl = PassengerList.objects.filter(pk=pk, is_deleted=False).first()
        if not pl:
            return Response({'error': 'Lista não encontrada.'}, status=status.HTTP_404_NOT_FOUND)
        voucher, _ = VoucherList.objects.get_or_create(passenger_list=pl)
        from audit.tracking import log_event

        # PATCH: renomear uma imagem específica (por id).
        if request.method == 'PATCH':
            fc = VoucherFlightConfirmation.objects.filter(voucher=voucher, id=request.data.get('id')).first()
            if not fc:
                return Response({'error': 'Comprovante não encontrado.'}, status=status.HTTP_404_NOT_FOUND)
            campos = []
            if 'title' in request.data:
                fc.title = (request.data.get('title') or '').strip()[:200]
                campos.append('title')
            # DE QUEM É O ANEXO. `passenger` vazio (ou ausente do valor) = DOS
            # DOIS, que é o caso comum do seguro: a apólice do casal é um
            # documento só, com os dois nomes dentro. Sem poder dizer isso, quem
            # anexava pela linha de cada um acabava com o mesmo PDF duas vezes
            # no voucher (relato do Fred, 06/10/2026).
            if 'passenger' in request.data:
                pid = request.data.get('passenger')
                fc.passenger_id = int(pid) if str(pid or '').strip().isdigit() else None
                campos.append('passenger')
            if campos:
                fc.save(update_fields=[*campos, 'updated_at'])
            return self.retrieve(request, pk=pk)

        # DELETE: por id (uma) OU por entry_key (todas do voucher).
        if request.method == 'DELETE':
            fc_id = request.query_params.get('id') or request.data.get('id')
            if fc_id:
                fc = VoucherFlightConfirmation.objects.filter(voucher=voucher, id=fc_id).first()
                who = next((', '.join(e['passengers']) for e in build.build_entries(pl, voucher=voucher)
                            if e['key'] == (fc.entry_key if fc else None)), (fc.entry_key if fc else ''))
                if fc:
                    fc.delete()
                    log_event('delete', model_name='VoucherFlightConfirmation', model_label='Comprovante de voo (imagem)',
                              object_id=pl.id, object_repr=f'{who} — {pl.name}',
                              changes={'Comprovante de voo': {'antes': 'imagem', 'depois': '—'}}, user=request.user)
                return self.retrieve(request, pk=pk)
            entry_key = (request.query_params.get('entry_key') or request.data.get('entry_key') or '').strip()
            if not entry_key:
                return Response({'error': 'Faltou id ou entry_key.'}, status=status.HTTP_400_BAD_REQUEST)
            who = next((', '.join(e['passengers']) for e in build.build_entries(pl, voucher=voucher) if e['key'] == entry_key), entry_key)
            # Sem `kind` apaga só os de VOO — quem chama sem dizer o tipo é o
            # caminho antigo, e ele nunca soube que existia seguro.
            apagaveis = VoucherFlightConfirmation.objects.filter(
                voucher=voucher, entry_key=entry_key, kind=_kind_pedido(request))
            # Com `passenger`, some só o daquela pessoa — no casal, o do outro
            # continua lá.
            de_quem = request.query_params.get('passenger') or request.data.get('passenger')
            if de_quem:
                apagaveis = apagaveis.filter(passenger_id=de_quem)
            apagaveis.delete()
            log_event('delete', model_name='VoucherFlightConfirmation', model_label='Comprovante de voo (imagem)',
                      object_id=pl.id, object_repr=f'{who} — {pl.name}',
                      changes={'Comprovante de voo': {'antes': 'imagem', 'depois': '—'}}, user=request.user)
            return self.retrieve(request, pk=pk)

        # POST: anexa uma nova imagem ao final da lista deste voucher.
        entry_key = (request.data.get('entry_key') or '').strip()
        if not entry_key:
            return Response({'error': 'Faltou entry_key.'}, status=status.HTTP_400_BAD_REQUEST)
        kind = _kind_pedido(request)
        # DE QUEM É O ANEXO. O voucher do casal é um só, mas o bilhete e o
        # seguro são de cada um — sem isto, anexar o de um faz o outro parecer
        # resolvido. Só entra passageiro que está NESTA lista (senão o anexo de
        # um voucher apareceria no de outro).
        passenger_id = request.data.get('passenger') or None
        if passenger_id:
            if not pl.list_enrollments.filter(passenger_id=passenger_id).exists():
                return Response({'error': 'Este passageiro não está nesta lista.'},
                                status=status.HTTP_400_BAD_REQUEST)
        who = next((', '.join(e['passengers']) for e in build.build_entries(pl, voucher=voucher) if e['key'] == entry_key), entry_key)
        image = request.FILES.get('image')
        if not image:
            return Response({'error': 'Faltou a imagem.'}, status=status.HTTP_400_BAD_REQUEST)
        # Valida e re-encoda a imagem (magic bytes + tamanho + remove payload/EXIF),
        # como todos os outros uploads. Sem isto um SVG/HTML/arquivo gigante seria
        # salvo cru (XSS no MEDIA / DoS).
        from passengers.validators import validate_document_file
        from django.core.exceptions import ValidationError as DjangoValidationError
        from django.db.models import Max
        try:
            # IMAGEM OU PDF. O voo costuma ser captura de tela; o seguro chega
            # em PDF da seguradora, e printá-lo para poder anexar seria trabalho
            # inventado. O PDF passa validado (sem conversão); a imagem é
            # re-encodada com o preset `captura` — ela é um DOCUMENTO PARA LER
            # que vira página de PDF, e não uma foto para ampliar: 1600 px no
            # lado maior cobrem a folha A4 a 150 dpi (ver core/images.py). Com o
            # padrão (4000 px) o voucher ficava pesado e lento à toa.
            # Sem `allowed_exts`: vale o padrão do validador, que é imagem
            # OU PDF. Passar só {'.pdf'} recusaria a imagem — o `allow_images`
            # sozinho não acrescenta nada quando a lista não tem imagem
            # nenhuma (é assim que o validador decide o que aceita).
            image = validate_document_file(image, allow_images=True, preset='captura')
        except DjangoValidationError as e:
            return Response({'error': (e.messages[0] if getattr(e, 'messages', None) else 'Imagem inválida.')},
                            status=status.HTTP_400_BAD_REQUEST)
        next_order = (VoucherFlightConfirmation.objects
                      .filter(voucher=voucher, entry_key=entry_key, kind=kind)
                      .aggregate(m=Max('order'))['m'])
        next_order = 0 if next_order is None else next_order + 1
        fc = VoucherFlightConfirmation.objects.create(
            voucher=voucher, entry_key=entry_key, image=image, kind=kind,
            passenger_id=passenger_id or None,
            title=(request.data.get('title') or '').strip()[:200], order=next_order)
        from audit.files import meta_from_fieldfile
        changes = {'Comprovante de voo': {'antes': '—', 'depois': 'imagem enviada'}}
        _m = meta_from_fieldfile(fc.image)
        if _m:
            changes['_file'] = _m
        # object_id aponta para o próprio comprovante (a imagem), para o preview no log.
        log_event('upload', model_name='VoucherFlightConfirmation', model_label='Comprovante de voo (imagem)',
                  object_id=fc.id, object_repr=f'{who} — {pl.name}', changes=changes, user=request.user)
        return self.retrieve(request, pk=pk)

    @action(detail=True, methods=['post'], url_path='flight_confirmation_reorder')
    def flight_confirmation_reorder(self, request, pk=None):
        """Reordena os anexos de um voucher. Body: {entry_key, order:[ids], kind?}.

        A ordem é POR TIPO: os anexos de voo e os de seguro são duas filas
        separadas no PDF, e misturá-las na conta faria a segunda começar com a
        numeração da primeira."""
        pl = PassengerList.objects.filter(pk=pk, is_deleted=False).first()
        if not pl:
            return Response({'error': 'Lista não encontrada.'}, status=status.HTTP_404_NOT_FOUND)
        voucher, _ = VoucherList.objects.get_or_create(passenger_list=pl)
        entry_key = (request.data.get('entry_key') or '').strip()
        order = request.data.get('order')
        if not entry_key or not isinstance(order, list):
            return Response({'error': 'Faltou entry_key ou order.'}, status=status.HTTP_400_BAD_REQUEST)
        from django.db import transaction
        valid = set(VoucherFlightConfirmation.objects
                    .filter(voucher=voucher, entry_key=entry_key, kind=_kind_pedido(request))
                    .values_list('id', flat=True))
        with transaction.atomic():
            for pos, fc_id in enumerate(order):
                if fc_id in valid:
                    VoucherFlightConfirmation.objects.filter(id=fc_id).update(order=pos)
        return self.retrieve(request, pk=pk)

    def partial_update(self, request, pk=None):
        """Salva os blocos PRÓPRIOS da lista. blocks=null → volta ao template padrão."""
        pl = PassengerList.objects.filter(pk=pk, is_deleted=False).first()
        if not pl:
            return Response({'error': 'Lista não encontrada.'}, status=status.HTTP_404_NOT_FOUND)
        voucher, _ = VoucherList.objects.get_or_create(passenger_list=pl)
        raw = request.data.get('blocks', ...)
        if raw is ...:
            return Response({'error': 'Faltou blocks.'}, status=status.HTTP_400_BAD_REQUEST)
        old_blocks = voucher.blocks
        new_blocks = None if raw is None else _sanitize_blocks(raw)
        voucher.blocks = new_blocks
        # O signal também rastreia VoucherList, mas o diff dele sairia como o JSON
        # inteiro dos blocos — ilegível. Aqui o log é o RESUMO (ordem, nomes,
        # blocos que entraram e saíram), então o do signal é suprimido.
        voucher._skip_audit_signal = True
        voucher.save(update_fields=['blocks', 'updated_at'])
        if old_blocks != new_blocks:
            from audit.tracking import log_event
            log_event('update', model_name='VoucherList', model_label='Voucher',
                      object_id=voucher.id, object_repr=f'Voucher: {pl.name}',
                      changes={'Conteúdo do voucher': {
                          'antes': _voucher_blocks_summary(old_blocks),
                          'depois': _voucher_blocks_summary(new_blocks)}})
        return self.retrieve(request, pk=pk)


class VoucherTemplateSerializer(serializers.ModelSerializer):
    class Meta:
        model = VoucherTemplate
        fields = ['id', 'name', 'blocks', 'is_default', 'created_at']
        read_only_fields = ['created_at']

    def validate_blocks(self, value):
        return _sanitize_blocks(value)


class VoucherTemplateViewSet(viewsets.ModelViewSet):
    """Biblioteca de templates de voucher (Configurações). Um é o padrão (is_default),
    herdado pelas listas novas. Ver exige voucher_view; editar, voucher_edit."""
    serializer_class = VoucherTemplateSerializer
    queryset = VoucherTemplate.objects.all()

    def get_permissions(self):
        if self.action in ('list', 'retrieve'):
            return [IsAuthenticated(), RequirePermission('voucher_view')()]
        return [IsAuthenticated(), RequirePermission('voucher_edit')()]

    @action(detail=True, methods=['post'], url_path='set_default')
    def set_default(self, request, pk=None):
        """Marca este como o template PADRÃO (desmarca os outros)."""
        tpl = self.get_object()
        VoucherTemplate.objects.exclude(pk=tpl.pk).update(is_default=False)
        tpl.is_default = True
        tpl.save(update_fields=['is_default'])
        return Response(self.get_serializer(tpl).data)

    def _normalize_default(self, tpl):
        """Garante um único padrão: se este é o padrão, desmarca os outros; se é o
        1º template do sistema, vira padrão automaticamente."""
        is_first = not VoucherTemplate.objects.exclude(pk=tpl.pk).exists()
        if is_first and not tpl.is_default:
            tpl.is_default = True
            tpl.save(update_fields=['is_default'])
        if tpl.is_default:
            VoucherTemplate.objects.exclude(pk=tpl.pk).update(is_default=False)

    def perform_create(self, serializer):
        self._normalize_default(serializer.save())

    def perform_update(self, serializer):
        self._normalize_default(serializer.save())
