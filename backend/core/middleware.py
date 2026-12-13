"""Middlewares transversais de desempenho.

TextOnlyGZipMiddleware — compressão restrita ao que de fato comprime.

SlidingSessionMiddleware — mantém o timeout de INATIVIDADE da sessão (o prazo
renova enquanto a pessoa usa) sem o custo de SESSION_SAVE_EVERY_REQUEST=True,
que regravava a sessão no banco em TODO request autenticado (1 UPDATE por GET).

Como funciona: guarda na própria sessão o instante da última renovação e só
marca a sessão como modificada (o que faz o SessionMiddleware regravá-la e
empurrar a expiração) quando passaram mais de RENEW_WINDOW segundos. Na prática
a sessão expira após SESSION_COOKIE_AGE de inatividade, com folga máxima de
RENEW_WINDOW — mesmo comportamento, ~99% menos escritas.

Precisa ficar DEPOIS de SessionMiddleware na lista MIDDLEWARE (a fase de
resposta roda em ordem inversa, então este marca a sessão antes de o
SessionMiddleware decidir salvar).
"""
import logging
import time

from django.middleware.gzip import GZipMiddleware

logger = logging.getLogger(__name__)


class TextOnlyGZipMiddleware(GZipMiddleware):
    """GZip só para conteúdo que realmente comprime (JSON/HTML/CSS/JS/SVG/texto).

    O GZipMiddleware do Django não olha o Content-Type: ele comprime também os
    downloads de arquivo (FileResponse de PDF, imagem, vídeo, .docx). Nesses
    casos o resultado é PIOR — medido: 300 KB de vídeo viram 300.183 bytes —
    e, por serem respostas em streaming, o Django ainda REMOVE o Content-Length
    (a barra de progresso do download some) e joga o arquivo inteiro pelo zlib
    dentro do mesmo processo que atende a API.

    Aqui a compressão só é tentada quando o Content-Type é textual. O ganho que
    importa (JSON de listagem: medido 49,8 KB → 2,8 KB) é preservado.
    """

    COMPRESSIBLE_PREFIXES = ('text/', 'application/json', 'application/javascript',
                             'application/xml', 'application/manifest+json')
    COMPRESSIBLE_SUFFIXES = ('+json', '+xml')

    def process_response(self, request, response):
        ctype = (response.get('Content-Type') or '').split(';')[0].strip().lower()
        if not ctype:
            return response
        ok = (ctype.startswith(self.COMPRESSIBLE_PREFIXES)
              or ctype.endswith(self.COMPRESSIBLE_SUFFIXES))
        if not ok:
            return response
        return super().process_response(request, response)


class SlidingSessionMiddleware:
    RENEW_WINDOW = 300  # segundos entre renovações da expiração deslizante

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        session = getattr(request, 'session', None)
        if session is not None and not session.is_empty():
            now = int(time.time())
            if now - session.get('_uw_renewed_at', 0) > self.RENEW_WINDOW:
                session['_uw_renewed_at'] = now  # marca modified → regrava e renova a expiração
        return response


class TwoFactorRequiredMiddleware:
    """Segundo fator OBRIGATÓRIO: a conta entra, mas não usa o sistema até configurar.

    Quando um administrador marca `require_two_factor` numa conta, a pessoa
    continua conseguindo fazer login (ela precisa entrar para poder configurar),
    mas TODA chamada de API é recusada até o 2FA estar ativo. A trava vive aqui,
    e não só na tela, porque tela se contorna: bastaria chamar o endpoint direto.

    Fica de fora o mínimo necessário para cumprir a exigência e para sair:

      * `/api/users/me/`      — o front precisa saber quem é e o que falta;
      * `/api/users/2fa/…`    — é onde o 2FA é configurado e confirmado;
      * `/api/users/login/…`  — inclusive a segunda etapa;
      * `/api/users/logout/`  — ninguém pode ficar preso dentro da conta;
      * o que não é `/api/`   — arquivos estáticos, mídia, admin do Django.

    A resposta traz `two_factor_setup_required` para o front distinguir isto de
    uma falta de permissão comum.
    """

    LIBERADOS = (
        '/api/users/me/',
        '/api/users/2fa/',
        '/api/users/login/',
        '/api/users/logout/',
    )

    # Leituras que a PRÓPRIA tela de bloqueio precisa para existir direito.
    # Barrá-las não protegia nada e fazia a tela aparecer sem logo, sem favicon
    # e sem o tema da pessoa — o aviso de segurança com cara de página quebrada.
    # Só GET: ler a identidade visual não é "usar o sistema"; gravar seria.
    LIBERADOS_GET = (
        '/api/config/branding/',      # logo, favicon, título da aba e cores
        '/api/agenda/preferences/',   # tema claro/escuro da própria conta
    )

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        caminho = request.path or ''
        liberado = (caminho.startswith(self.LIBERADOS)
                    or (request.method == 'GET' and caminho.startswith(self.LIBERADOS_GET)))
        if caminho.startswith('/api/') and not liberado:
            user = getattr(request, 'user', None)
            if (user is not None and user.is_authenticated
                    and self.precisa_configurar_agora(user, getattr(request, 'session', None))):
                from django.http import JsonResponse
                return JsonResponse({
                    'error': 'Configure a autenticação de dois fatores para usar o sistema.',
                    'two_factor_setup_required': True,
                }, status=403)
        return self.get_response(request)

    @staticmethod
    def precisa_configurar_agora(user, session=None):
        """A pessoa está TRAVADA nesta sessão?

        Exigido pelo admin, ainda não configurado — e a sessão começou DEPOIS de
        a exigência existir. Quem já estava com a conta aberta quando o admin
        ligou a chave não é derrubado no meio do trabalho: ela é avisada e a
        trava vale no próximo login. Sessão sem marca de hora é anterior a este
        recurso; vale a mesma regra (avisa agora, trava depois), e ela expira
        sozinha pela validade deslizante.

        Uma consulta só, e apenas para quem está sob a exigência — o
        `select_related` do `request.user` não traz estas tabelas, e não vale
        pagar consultas por request de todo mundo por algo que quase ninguém tem
        ligado.
        """
        from users_api.models import TwoFactorConfig, UserPermissions

        perms = (UserPermissions.objects
                 .filter(user_id=user.pk, require_two_factor=True)
                 .values('require_two_factor_since')
                 .first())
        if perms is None:
            return False
        if TwoFactorConfig.objects.filter(user_id=user.pk, is_enabled=True).exists():
            return False

        exigido_em = perms['require_two_factor_since']
        if exigido_em is None:
            return True          # exigência sem marca: vale desde sempre
        entrou_em = (session or {}).get('auth_at')
        if entrou_em is None:
            return False         # sessão anterior ao recurso: avisa, não trava
        return entrou_em >= exigido_em.timestamp()


class TetoDoCorpoNasPortasPublicasMiddleware:
    """Recusa com 413, pelo `Content-Length`, o envio grande demais para a porta.

    O "Trabalhe conosco" (`/api/curriculos/enviar/`) é aberto a qualquer um e
    recebe arquivo. O teto de 5 MB do serializer só era aplicado DEPOIS de o
    DRF ler o corpo inteiro e o parser multipart gravar o upload num arquivo
    temporário — um POST de 2 GB custava 2 GB de disco e o tempo de processar
    tudo só para ouvir "arquivo grande demais" no fim.

    Aqui o cabeçalho é conferido antes de qualquer coisa tocar no corpo. Não
    substitui o teto do serializer: um cliente pode mentir no `Content-Length`
    para menos ou mandar em pedaços sem ele, e aí quem barra é o serializer, como
    antes. Este só poupa o trabalho no caso honesto — que é também o do robô
    burro. (Sob ASGI o servidor já recebeu os bytes quando o Django entra em
    cena; o que se evita é o parsing e a cópia para o upload temporário. O teto
    de verdade para o tamanho do request é do proxy, se houver um na frente.)

    Fica DEPOIS do CorsMiddleware: a resposta 413 precisa sair com o
    `Access-Control-Allow-Origin` do site, senão o navegador a esconde do
    formulário e o candidato vê "falha de rede" em vez do motivo.
    """

    # caminho → (teto em bytes, mensagem). 6 MB = os 5 MB do arquivo
    # (curriculos/serializers.py › TAMANHO_MAXIMO) + folga para o envelope
    # multipart e os campos de texto. A mensagem fala dos 5 MB: é o limite que o
    # candidato conhece; a folga é detalhe do protocolo.
    TETOS = {
        '/api/curriculos/enviar/': (6 * 1024 * 1024, 'O arquivo passa de 5 MB.'),
    }

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        teto, mensagem = self.TETOS.get(request.path, (None, ''))
        if teto is not None:
            try:
                tamanho = int(request.META.get('CONTENT_LENGTH') or 0)
            except (TypeError, ValueError):
                tamanho = 0
            if tamanho > teto:
                from django.http import JsonResponse
                return JsonResponse({'detail': mensagem}, status=413)
        return self.get_response(request)


# ── O BANCO ATRÁS DO CÓDIGO (só em desenvolvimento) ─────────────────────────
_SINAIS_DE_ESQUEMA = (
    'no such column', 'no such table',                 # SQLite
    'does not exist', 'undefinedcolumn', 'undefinedtable',  # PostgreSQL
)


def _migracoes_que_faltam():
    """As migrações que o código tem e o banco não.

    `migration_plan` devolve pares `(migração, indo_para_trás)` — a MIGRAÇÃO em
    si, não um nó que a embrulha. A primeira versão disto escreveu
    `passo.migration`, o `AttributeError` caiu no `except` abaixo e a função
    respondia "não falta nada" para qualquer banco. Passou nos testes porque
    eles substituíam justamente esta função; quem pegou foi rodá-la contra o
    banco de verdade, atrasado, que existia ali do lado.
    """
    from django.db import connections, DEFAULT_DB_ALIAS
    from django.db.migrations.executor import MigrationExecutor
    try:
        executor = MigrationExecutor(connections[DEFAULT_DB_ALIAS])
        alvos = executor.loader.graph.leaf_nodes()
        return [migracao for migracao, _ in executor.migration_plan(alvos)]
    except Exception as erro:                                  # noqa: BLE001
        # Descobrir o motivo não pode virar um SEGUNDO erro por cima do
        # primeiro — mas também não pode ser silencioso, que foi como o defeito
        # acima sobreviveu.
        logger.warning('não consegui conferir as migrações pendentes: %s', erro)
        return []


class BancoAtrasDoCodigoMiddleware:
    """Traduz "no such column: …" para "rode o migrate" — em desenvolvimento.

    O servidor de desenvolvimento recarrega o CÓDIGO sozinho quando um arquivo
    muda, mas nunca o BANCO. Quem faz `git pull` (ou tem alguém mexendo nos
    arquivos) com o servidor de pé fica com um processo que conhece a coluna
    nova e um banco que não — e o `start.sh`, que aplica as migrações
    pendentes, já rodou faz horas.

    O aviso existe: o Django o imprime ao recarregar ("You have 7 unapplied
    migration(s)"). Ele só aparece no lugar errado — no terminal, e não na
    tela onde o botão acabou de falhar, que devolve uma pilha de execução de
    trinta linhas dentro de um aviso vermelho. Foi assim que o combo
    pré-viagem parou em 28/09/2026: `no such column:
    drive_drivepubliclink.senha_hash`.

    SÓ AFIRMA O QUE PODE PROVAR. A tradução acontece apenas quando há mesmo
    migração pendente; um defeito de esquema de verdade (nome de coluna errado
    no código, por exemplo) continua subindo com o erro original, que é o que
    permite consertá-lo. E nada disso vale em produção, onde o `entrypoint.sh`
    aplica as migrações antes de servir a primeira requisição.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_exception(self, request, exception):
        from django.conf import settings
        from django.db import OperationalError, ProgrammingError
        if not settings.DEBUG or not isinstance(exception, (OperationalError, ProgrammingError)):
            return None
        if not any(s in str(exception).lower() for s in _SINAIS_DE_ESQUEMA):
            return None
        faltam = _migracoes_que_faltam()
        if not faltam:
            return None
        apps = sorted({m.app_label for m in faltam})
        recado = (
            f'O banco está atrás do código: {len(faltam)} migração(ões) pendente(s) '
            f'em {", ".join(apps)}. Rode `python manage.py migrate` — o servidor de '
            'desenvolvimento recarrega o código sozinho, mas não o banco.'
        )
        logger.error('%s (erro original: %s)', recado, exception)
        from django.http import JsonResponse
        return JsonResponse({'error': recado}, status=500)
