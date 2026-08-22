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


def _send(payload):
    # Guarda ANTES de mandar: o WebSocket pode não existir (teste, sem Redis) e
    # mesmo assim a tela que recarregar precisa achar o job no registro.
    _guardar(payload)
    layer = get_channel_layer()
    if layer is None:
        return
    async_to_sync(layer.group_send)(GROUP, {'type': 'dashboard.job', **payload})


def run_job(kind, label, fn):
    """Executa fn(progress_callback) numa thread daemon, reportando progresso.

    fn deve chamar progress_callback(done, total) periodicamente e pode
    devolver um dict (mesclado no evento final de status='done')."""
    job_id = uuid.uuid4().hex[:10]

    def progress(done, total):
        _send({'job_id': job_id, 'kind': kind, 'label': label,
               'done': done, 'total': max(total, done, 1), 'status': 'running'})

    def runner():
        progress(0, 1)
        try:
            result = fn(progress) or {}
            _send({'job_id': job_id, 'kind': kind, 'label': label, 'status': 'done', **result})
            # Avisa as telas abertas para recarregar a seção (uma única vez, no final)
            async_to_sync(get_channel_layer().group_send)(GROUP, {'type': 'dashboard.refresh', 'scope': 'config'}) \
                if get_channel_layer() else None
        except Exception as e:
            _send({'job_id': job_id, 'kind': kind, 'label': label, 'status': 'error', 'error': str(e)})

    threading.Thread(target=runner, daemon=True).start()
    return job_id
