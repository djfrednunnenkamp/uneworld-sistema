import asyncio
import logging
import re


class SkipClientCancelled(logging.Filter):
    """Descarta o ruído de CancelledError que aparece quando o cliente desconecta
    no meio da requisição (ex.: uma aba fechada cancela as requisições em
    andamento, ou o usuário navega antes da resposta chegar).

    Não é um erro da aplicação — a resposta já foi abandonada pelo cliente —,
    então esses tracebacks só poluem o console. Erros reais (com outra exceção)
    continuam passando normalmente."""

    def filter(self, record):
        exc = record.exc_info[1] if record.exc_info else None
        if isinstance(exc, asyncio.CancelledError):
            return False
        try:
            msg = record.getMessage()
        except Exception:
            msg = ''
        if 'CancelledError' in msg:
            return False
        return True


class NaoImplementadoNaoEhErro(logging.Filter):
    """501 NÃO É FALHA — é "este servidor não faz isso", e vira linha de INFO.

    O caso real (Fred, 05/10/2026): `/api/sitecontent/publish/status/` responde
    **501** quando a publicação automática do site não está configurada
    (`GITHUB_TOKEN`/`GITHUB_LP_REPO` ausentes no .env — o padrão no
    desenvolvimento). É um estado previsto e tratado: a tela pergunta uma vez por
    carregamento e, sem configuração, simplesmente não mostra a barra de
    publicação. Mas o Django registra QUALQUER 5xx como ERROR, e o log de acesso
    do Channels também — então cada abertura do sistema pintava duas linhas
    vermelhas no terminal por uma coisa que está funcionando como projetado.

    Linha vermelha que aparece todo dia e não significa nada é pior do que
    nenhuma: ela ensina a ignorar o vermelho, e aí o ERROR que importa passa
    batido.

    O registro NÃO é descartado — só rebaixado para INFO. Ele continua no log,
    ao lado das outras requisições, com o mesmo caminho e o mesmo status: quem
    for investigar por que a barra de publicação não aparece ainda acha o 501.
    5xx de verdade (500 de exceção, 502 do GitHub fora do ar) seguem ERROR.
    """

    # Log de acesso do Channels: "HTTP GET /api/... 501 [0.03, 127.0.0.1:40052]".
    # Esse registro não carrega `status_code`, então o status vem da própria linha.
    _LINHA_DE_ACESSO = re.compile(r'^(?:HTTP|HTTPS)\s+\S+\s+\S+\s+501\s*\[')

    def filter(self, record):
        if record.levelno < logging.ERROR:
            return True
        if getattr(record, 'status_code', None) == 501:
            self._rebaixar(record)
        elif record.name == 'django.channels.server':
            try:
                if self._LINHA_DE_ACESSO.match(record.getMessage()):
                    self._rebaixar(record)
            except Exception:                                # noqa: BLE001
                pass
        return True

    @staticmethod
    def _rebaixar(record):
        record.levelno = logging.INFO
        record.levelname = 'INFO'
