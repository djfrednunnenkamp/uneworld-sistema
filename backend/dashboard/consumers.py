import json
from asgiref.sync import sync_to_async
from channels.generic.websocket import AsyncWebsocketConsumer
from django.db import close_old_connections, connection

GROUP = 'dashboard'


class DashboardConsumer(AsyncWebsocketConsumer):
    """Um socket por sessão do painel — fica aberto por HORAS (é o socket que
    todas as ~22 telas do painel usam pra atualização em tempo real). O
    `AuthMiddlewareStack` consulta o banco pra autenticar (`scope['user']`),
    abrindo uma conexão Postgres nessa thread. Sem fechar aqui, ela nunca
    passa pelo ciclo normal de request/response que o Django usa pra saber
    quando devolver a conexão — fica presa até a thread ser reciclada pelo
    processo, o que pode não acontecer nunca com o socket vivo. Mesmo
    cuidado que já existia em `dashboard/jobs.py` e `agenda/scheduler.py`,
    só que faltando aqui — o ponto que mais importava, por ficar aberto mais
    tempo que qualquer outra coisa no sistema.

    `close_old_connections()` no connect() só fecha o que JÁ passou do
    CONN_MAX_AGE (60s) — não a conexão que acabou de abrir pra autenticar.
    Por isso o disconnect() usa `connection.close()` (fecha na marra,
    incondicional): sem outra query nessa thread depois do connect, a
    conexão nunca envelheceria sozinha o bastante pra `close_old_connections`
    pegá-la — ficaria presa até o socket cair, então é ali que tem que
    fechar de vez. Funciona porque o Channels fixa as chamadas síncronas de
    um consumer numa única thread (thread_sensitive) — é a MESMA conexão do
    connect()."""
    async def connect(self):
        await sync_to_async(close_old_connections)()
        if not self.scope['user'].is_authenticated:
            await self.close()
            return
        await self.channel_layer.group_add(GROUP, self.channel_name)
        await self.accept()

    async def disconnect(self, code):
        await self.channel_layer.group_discard(GROUP, self.channel_name)
        await sync_to_async(connection.close)()

    # Mensagem enviada pelo group_send com type='dashboard.refresh'
    async def dashboard_refresh(self, event):
        await self.send(text_data=json.dumps({
            'type': 'refresh',
            'scope': event.get('scope', 'all'),
        }))

    # Mensagem enviada pelo group_send com type='dashboard.job' (dashboard/jobs.py)
    async def dashboard_job(self, event):
        data = {k: v for k, v in event.items() if k != 'type'}
        data['type'] = 'job'
        await self.send(text_data=json.dumps(data))
