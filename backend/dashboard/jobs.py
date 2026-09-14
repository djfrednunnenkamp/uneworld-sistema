"""Execução de tarefas longas em background (importações da internet,
exclusões em massa…), com progresso em tempo real via WebSocket (grupo
'dashboard') E um registro do que está rodando agora.

O registro existe por um motivo prático: quem recarrega a página, perde o
Wi-Fi ou fecha o navegador no meio de uma operação longa não pode ficar sem
saber o que aconteceu. O trabalho corre no SERVIDOR e não depende da aba
aberta; ao voltar, a tela pergunta "o que está rodando?" (GET
/api/dashboard/jobs/) e as barras reaparecem no ponto em que estão.

Uso:
    from dashboard.jobs import run_job

    def view(request):
        def task(progress):
            progress(0, total)
            ... progress(i, total) a cada item ...
            return {'created': n}
        job_id = run_job('vaccines', 'Vacinas', task)
        return Response({'job_id': job_id}, status=202)
"""
import threading
import time
import uuid
from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from django.db import close_old_connections, connection

GROUP = 'dashboard'

# Jobs em andamento (e os recém-terminados). Memória do processo: basta para o
# que se quer aqui — sobreviver ao NAVEGADOR, não ao servidor. Se o servidor
# reiniciar, o trabalho parou junto de qualquer jeito.
_ativos = {}
_trava = threading.Lock()

# Quanto tempo um job terminado continua na lista, para quem recarregou a
# página logo depois ainda ver como acabou.
TTL_TERMINADO = 60


def _guardar(payload):
    agora = time.time()
    with _trava:
        anterior = _ativos.get(payload['job_id']) or {}
        registro = {**anterior, **payload, '_em': agora}
        if payload.get('status') in ('done', 'error'):
            registro['_expira_em'] = agora + TTL_TERMINADO
        _ativos[payload['job_id']] = registro
        # Limpeza dos que já passaram do prazo (sem thread de faxina).
        for jid, j in list(_ativos.items()):
            if j.get('_expira_em') and j['_expira_em'] < agora:
                del _ativos[jid]


def jobs_ativos():
    """O que está rodando agora (e o que acabou de terminar), para a tela que
    está abrindo montar as barras de novo."""
    agora = time.time()
    with _trava:
        return [
            {k: v for k, v in j.items() if not k.startswith('_')}
            for j in _ativos.values()
            if not j.get('_expira_em') or j['_expira_em'] >= agora
        ]


def publicar_progresso(job_id, kind, label, done, total, status='running', **extra):
    """Publica o progresso de um trabalho que NÃO roda numa thread daqui.

    `run_job` serve para o que nasce de um clique: ele cria a thread, cuida do
    fim e do erro. O preparo do catálogo de lugares não nasce de clique nenhum
    — ele roda no `entrypoint.sh`, em OUTRO PROCESSO, quando o sistema sobe — e
    mesmo assim precisa aparecer na barra da lateral: é a única forma de alguém
    ver que as cidades do mundo estão entrando, já que não há mais botão para
    apertar.

    Em produção isso funciona entre processos porque o canal é o Redis. Sem
    Redis (desenvolvimento), o `group_send` não sai do processo — e aí o jeito
    de ver o andamento é o log do container ou
    `manage.py preparar_catalogo_de_lugares --status`.
    """
    _send({'job_id': job_id, 'kind': kind, 'label': label,
           'done': int(done), 'total': max(int(total), int(done), 1),
           'status': status, **extra})


def _send(payload):
    # Guarda ANTES de mandar: o WebSocket pode não existir (teste, sem Redis) e
    # mesmo assim a tela que recarregar precisa achar o job no registro.
    _guardar(payload)
    layer = get_channel_layer()
    if layer is None:
        return
    async_to_sync(layer.group_send)(GROUP, {'type': 'dashboard.job', **payload})


# Enquanto um job roda, os avisos por registro (dashboard/signals.py) ficam
# desligados NA THREAD DELE. Sem isso, importar 2.000 linhas mandava 2.000
# mensagens para cada tela aberta — medido: 4.231 numa importação de 400 linhas,
# porque cada gravação dispara mais de um sinal. Quem avisa passa a ser o job,
# no ritmo do progresso.
_silencio = threading.local()

# De quanto em quanto tempo o job manda as telas recarregarem a lista.
INTERVALO_AVISO = 1.0


def broadcasts_silenciados():
    return getattr(_silencio, 'ativo', False)


def _avisar_telas(scope):
    layer = get_channel_layer()
    if layer is None or not scope:
        return
    async_to_sync(layer.group_send)(GROUP, {'type': 'dashboard.refresh', 'scope': scope})


def run_job(kind, label, fn, scope='config'):
    """Executa fn(progress_callback) numa thread daemon, reportando progresso.

    fn deve chamar progress_callback(done, total) periodicamente e pode
    devolver um dict (mesclado no evento final de status='done').

    `scope` é a seção que as telas abertas devem recarregar (ex.: 'agencias').
    O aviso sai junto do progresso, no máximo uma vez por segundo, e uma última
    vez no fim — em vez de um por registro gravado. É isso que faz as linhas
    aparecerem na lista DURANTE a importação sem afogar o navegador."""
    job_id = uuid.uuid4().hex[:10]
    ultimo_aviso = [0.0]
    # QUEM disparou o trabalho. A thread não herda o thread-local da requisição,
    # então sem isto tudo o que o job grava sai no log assinado como "Sistema" —
    # inclusive a exclusão em massa e a importação de planilha, que são
    # exatamente as ações em que se quer saber de quem foi.
    from audit.middleware import contexto_atual, usar_contexto
    autor, ip, origem = contexto_atual()

    def progress(done, total):
        _send({'job_id': job_id, 'kind': kind, 'label': label,
               'done': done, 'total': max(total, done, 1), 'status': 'running'})
        agora = time.time()
        if agora - ultimo_aviso[0] >= INTERVALO_AVISO:
            ultimo_aviso[0] = agora
            _silencio.ativo = False        # o aviso do job não pode se silenciar
            try:
                _avisar_telas(scope)
            finally:
                _silencio.ativo = True

    def runner():
        _silencio.ativo = True
        # Cada thread usa a PRÓPRIA conexão DB; fecha conexões velhas herdadas ao
        # entrar e a sua ao sair (evita conexão pendurada — ver audit/models.py:
        # com CONN_MAX_AGE > 0, close_old_connections() manteria a conexão aberta
        # por "ainda ser nova", e como a thread morre logo em seguida, cada
        # importação vazaria uma conexão do Postgres até o GC).
        close_old_connections()
        progress(0, 1)
        try:
            with usar_contexto(autor, ip, origem):
                result = fn(progress) or {}
            _send({'job_id': job_id, 'kind': kind, 'label': label, 'status': 'done', **result})
        except Exception as e:
            _send({'job_id': job_id, 'kind': kind, 'label': label, 'status': 'error', 'error': str(e)})
        finally:
            # O último aviso vale mesmo se deu erro: o que já foi gravado até ali
            # precisa aparecer na tela.
            _silencio.ativo = False
            _avisar_telas(scope)
            # E a conexão desta thread morre com ela (ver o comentário acima).
            try:
                connection.close()
            except Exception:
                pass

    threading.Thread(target=runner, daemon=True).start()
    return job_id
