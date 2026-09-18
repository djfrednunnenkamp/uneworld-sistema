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
import time

from django.middleware.gzip import GZipMiddleware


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
