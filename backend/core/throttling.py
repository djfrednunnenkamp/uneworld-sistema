"""Rate limiting dos endpoints públicos sensíveis (auditoria IDS — A-04).

Throttles nativos do DRF (SimpleRateThrottle), um por escopo, todos chaveados
pelo IP REAL do cliente. Atrás de Cloudflare/nginx o IP do cliente vem no início
do X-Forwarded-For — usamos a MESMA lógica do AuditMiddleware (audit.middleware)
para não punir todo mundo pelo IP do proxy.

Só as views que aplicam explicitamente estes throttles (via @throttle_classes)
são limitadas; os endpoints internos normais não são afetados. As taxas vêm de
DEFAULT_THROTTLE_RATES em settings."""
from django.conf import settings
from rest_framework.throttling import SimpleRateThrottle


def client_ip(request):
    """IP real do cliente para rate-limit/auditoria.

    O X-Forwarded-For é uma lista "cliente, proxy1, proxy2, …": o proxy mais
    próximo do Django ACRESCENTA à direita. O item da ESQUERDA é fornecido pelo
    cliente e pode ser forjado — usá-lo (como antes) deixava o atacante trocar a
    chave de rate-limit a cada request, burlando o limite de brute-force. Pegamos
    o IP a `TRUSTED_PROXY_COUNT` posições a partir da DIREITA (o que o nosso proxy
    de fato observou). Default 1 = um nginx na frente; ajuste para 2 atrás de
    Cloudflare→nginx. Cai para REMOTE_ADDR em dev (sem proxy)."""
    xff = request.META.get('HTTP_X_FORWARDED_FOR')
    if xff:
        parts = [p.strip() for p in xff.split(',') if p.strip()]
        if parts:
            n = getattr(settings, 'TRUSTED_PROXY_COUNT', 1) or 1
            return parts[-min(n, len(parts))]
    return request.META.get('REMOTE_ADDR')


class _IPScopedThrottle(SimpleRateThrottle):
    """Base: limita por (escopo, IP do cliente). A taxa é lida de
    DEFAULT_THROTTLE_RATES[self.scope]."""
    def get_cache_key(self, request, view):
        ident = client_ip(request)
        if not ident:
            return None  # sem IP identificável → não dá pra limitar com segurança
        return self.cache_format % {'scope': self.scope, 'ident': ident}


class LoginRateThrottle(_IPScopedThrottle):
    scope = 'login'


class TwoFactorVerifyRateThrottle(_IPScopedThrottle):
    """Segunda etapa do login (código do aplicativo ou de recuperação)."""
    scope = 'twofa_verify'


class TwoFactorManageRateThrottle(_IPScopedThrottle):
    """Ativar, desativar e regerar códigos — mexe na segurança da conta."""
    scope = 'twofa_manage'


class LinkPublicoSenhaRateThrottle(_IPScopedThrottle):
    """TENTAR A SENHA de um link público.

    A senha de um link é curta e a porta é aberta ao mundo: sem limite, ela cai
    por força bruta numa tarde. Dez por minuto por IP deixa quem digitou errado
    tentar de novo e torna a varredura inviável (o link ainda pode ser
    desligado a qualquer momento, que é a outra metade da defesa)."""
    scope = 'link_publico_senha'


class PasswordResetRateThrottle(_IPScopedThrottle):
    """PEDIR um link e TROCAR a senha — as ações caras, 5 por hora por IP."""
    scope = 'password_reset'


class TokenValidationRateThrottle(_IPScopedThrottle):
    """CONFERIR um token de link (redefinir senha, convite) — escopo PRÓPRIO.

    Esta checagem roda sozinha, ao ABRIR a página do link: ninguém a pede. Com
    ela na mesma cota de "pedir redefinição" (5/hora por IP), abrir o e-mail,
    recarregar a página ou voltar já queimava o limite — e aí a tela dizia
    "link inválido ou expirado", porque era isso que o front entendia de um
    429. Quem via essa frase pedia OUTRO link, que invalidava o anterior e
    esbarrava no mesmo bloqueio: um beco sem saída de uma hora. Um escritório
    inteiro sai pelo mesmo IP, então bastavam cinco pessoas para travar todo
    mundo.

    Conferir é LEITURA e o token é um UUID de 122 bits: adivinhar por força
    bruta não é caminho viável (seriam mais anos que a idade do universo). O
    limite aqui é só contra varredura boba, e por isso é largo.
    """
    scope = 'token_validate'


class InviteRateThrottle(_IPScopedThrottle):
    scope = 'invite'


class WebhookRateThrottle(_IPScopedThrottle):
    scope = 'webhook'


class DocRequestRateThrottle(_IPScopedThrottle):
    """Abrir e conferir um pedido de documento (a porta pública do cliente).

    O limite duro NÃO é este: cinco erros na data de nascimento queimam o
    pedido, como no desafio de 2FA. Este teto por IP existe para o barulho —
    varredura de tokens ao acaso."""
    scope = 'doc_request'


class DocRequestFotoRateThrottle(_IPScopedThrottle):
    """Subir a FOTO para a área de espera, antes do formulário.

    Mais folgado que o envio final: a mesma pessoa sobe a frente, o verso e,
    se endireitar a foto no meio do caminho, sobe de novo. Mas com teto — é
    upload de arquivo numa porta sem sessão."""
    scope = 'doc_request_foto'


class DocRequestSubmitRateThrottle(_IPScopedThrottle):
    """Enviar o arquivo. Poucas por hora: o pedido é de uso único, então mais
    de um envio por IP já é sinal de que algo está errado."""
    scope = 'doc_request_submit'


class LeadSubmitRateThrottle(_IPScopedThrottle):
    """Formulário de contato do site público.

    É a única porta em que qualquer um escreve no banco sem token nenhum na
    mão — o pedido de documento pelo menos exige o token na URL. Aqui só o IP
    identifica quem está do outro lado, então o teto por IP É a proteção
    principal, não o barulho de fundo."""
    scope = 'lead_submit'


class CurriculoSubmitRateThrottle(_IPScopedThrottle):
    """Envio de currículo pelo "Trabalhe conosco" do site.

    Junto com o envio de documento do passageiro, é uma das duas portas em que
    alguém de fora escreve um ARQUIVO no disco. A diferença é que aquela exige
    o token do pedido na URL e esta não exige nada — então o teto por IP é
    mais apertado."""
    scope = 'curriculo_submit'
