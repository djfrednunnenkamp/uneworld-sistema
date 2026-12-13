import json
from channels.generic.websocket import AsyncWebsocketConsumer

GROUP = 'dashboard'


class DashboardConsumer(AsyncWebsocketConsumer):
    """Um socket por sessão do painel — fica aberto por HORAS. A causa real do
    esgotamento de conexões do Postgres NÃO está aqui: está dentro do
    `AuthMiddlewareStack` do Channels (`channels/auth.py`), que autentica
    `scope['user']` via `get_user()` decorado com `@database_sync_to_async`.
    Esse decorator (`channels/db.py`) já chama `close_old_connections()` antes
    E depois de QUALQUER acesso síncrono ao banco vindo do lado async —
    inclusive esse. Então por que ainda vaza?

    `close_old_connections()` só fecha conexão que já passou do
    `CONN_MAX_AGE` (60s, ver core/settings.py). Uma conexão que acabou de
    abrir pra autenticar ainda não expirou — não é fechada nesse instante.
    Ela só seria fechada da PRÓXIMA vez que ALGUM código síncrono rodasse
    NAQUELA MESMA thread do SO. O problema: `sync_to_async(thread_sensitive=
    True)` do asgiref, sob o Daphne puro-ASGI (sem contexto síncrono externo),
    NÃO garante devolver a mesma thread do SO em chamadas diferentes — é
    perfeitamente possível (e, na prática, acontece) o connect() cair numa
    thread e o disconnect() do MESMO socket cair noutra completamente
    diferente. Uma tentativa anterior aqui fechava a conexão manualmente no
    disconnect() assumindo que seria a mesma thread do connect() — e isso
    CRASHAVA em produção (`DatabaseWrapper objects created in a thread can
    only be used in that same thread`), porque a suposição era falsa.

    Como a thread do connect() pode nunca mais ser tocada por código síncrono
    de novo, a conexão que ela abriu fica presa: nem `close_old_connections()`
    (não é chamado de novo naquela thread) nem qualquer coisa no disconnect()
    (thread errada) consegue fechá-la. Isso NÃO é exclusivo de WebSocket —
    é uma característica do Daphne/asgiref com `CONN_MAX_AGE > 0`: qualquer
    chamada síncrona ao banco despachada a partir do lado async pode acabar
    numa thread "descartável" que nunca mais roda nada. A correção estrutural
    é o `CONN_MAX_AGE` (ou uma limpeza periódica de conexões ociosas no
    Postgres) — não dá pra "fechar direito" daqui, porque fechar exige estar
    na thread certa, e essa garantia simplesmente não existe."""
    async def connect(self):
        if not self.scope['user'].is_authenticated:
            await self.close()
            return
        await self.channel_layer.group_add(GROUP, self.channel_name)
        await self.accept()

    async def disconnect(self, code):
        await self.channel_layer.group_discard(GROUP, self.channel_name)

    # Mensagem enviada pelo group_send com type='dashboard.refresh'
    async def dashboard_refresh(self, event):
        dados = {'type': 'refresh', 'scope': event.get('scope', 'all')}
        # `id` (quando vem) diz QUAL registro mudou: a tela troca só aquela linha.
        if event.get('id') is not None:
            dados['id'] = event['id']
        await self.send(text_data=json.dumps(dados))

    # Mensagem enviada pelo group_send com type='dashboard.job' (dashboard/jobs.py)
    async def dashboard_job(self, event):
        data = {k: v for k, v in event.items() if k != 'type'}
        data['type'] = 'job'
        # GUARDA O QUE VEIO DE FORA. O registro de "o que está rodando" é da
        # memória DESTE processo, e quem recarrega a página pergunta a ele
        # (GET /api/dashboard/jobs/). Um trabalho disparado em outro processo —
        # o preparo do catálogo de lugares, que roda no `entrypoint.sh` quando o
        # sistema sobe — chegava aqui só como evento de WebSocket: a barra
        # aparecia enquanto a aba estivesse aberta e sumia no primeiro F5.
        # Anotando o que passa, a barra volta depois de recarregar também.
        from .jobs import _guardar
        try:
            _guardar({k: v for k, v in data.items() if k != 'type'})
        except Exception:      # noqa: BLE001 — registro é conforto, não função
            pass
        await self.send(text_data=json.dumps(data))
