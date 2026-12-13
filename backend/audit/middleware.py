import threading
from contextlib import contextmanager

_local = threading.local()


def get_current_user():
    return getattr(_local, 'user', None)


def get_current_ip():
    return getattr(_local, 'ip', None)


def get_current_source():
    """Origem explícita da requisição atual ('csv' quando o front marca uma
    importação de planilha via header X-Audit-Source). None = derivar."""
    return getattr(_local, 'source', None)


def contexto_atual():
    """(usuário, ip, origem) da requisição em curso — para levar junto a trabalho
    que roda FORA dela."""
    return get_current_user(), get_current_ip(), get_current_source()


@contextmanager
def usar_contexto(user, ip=None, source=None):
    """Assina como `user` o que for gravado aqui dentro.

    Existe por causa do trabalho em SEGUNDO PLANO: exclusão em massa,
    importação de planilha, carga de cidades. Tudo isso roda numa thread
    própria, e a thread não herda o thread-local da requisição — então cada
    linha gravada saía no log como "Sistema", justamente nas ações que mais
    precisam de dono (apagar 400 passageiros de uma vez tem um responsável).
    Restaura o que havia antes ao sair: a thread pode ser reaproveitada."""
    anterior = contexto_atual()
    _local.user, _local.ip, _local.source = user, ip, source
    try:
        yield
    finally:
        _local.user, _local.ip, _local.source = anterior


class AuditMiddleware:
    """Armazena o usuário e IP da requisição atual em thread-local para uso nos sinais."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        try:
            _local.user = request.user if request.user.is_authenticated else None
        except Exception:
            _local.user = None

        # IP real do cliente com a MESMA lógica anti-spoof do rate-limit (pega o
        # IP observado pelo proxy confiável, não o item forjável da esquerda do XFF).
        from core.throttling import client_ip
        _local.ip = client_ip(request)

        # Origem explícita marcada pelo front (só aceitamos 'csv' — importação de
        # planilha; qualquer outro valor é ignorado e a origem é derivada).
        hdr = request.headers.get('X-Audit-Source', '')
        _local.source = 'csv' if hdr == 'csv' else None

        try:
            return self.get_response(request)
        finally:
            # Threads de worker são reaproveitadas entre requisições. Se não limparmos,
            # uma requisição posterior que não passe por aqui (ou sinais disparados depois)
            # herdam o usuário/IP da requisição anterior — atribuindo ações ao usuário errado.
            _local.user = None
            _local.ip = None
            _local.source = None
