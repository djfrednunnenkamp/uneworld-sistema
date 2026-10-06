"""Loop em background que envia os e-mails de resumo/lembrete agendados pelos usuários."""
import logging
import threading
import time
from datetime import timedelta

logger = logging.getLogger(__name__)

CHECK_INTERVAL = 3600  # 1 hora
EXCHANGE_INTERVAL = 60  # 1 minuto — câmbio precisa de precisão de minutos
REAP_INTERVAL = 300  # 5 min — faxina de conexões Postgres órfãs (ver dashboard/consumers.py)
REAP_IDLE_MINUTES = 15  # bem acima do CONN_MAX_AGE (60s): não pega conexão em uso normal

_started = False


def start():
    global _started
    if _started:
        return
    _started = True
    threading.Thread(target=_loop, daemon=True).start()
    threading.Thread(target=_exchange_loop, daemon=True).start()
    threading.Thread(target=_db_reaper_loop, daemon=True).start()


def _loop():
    from django.db import connections
    while True:
        try:
            run_once()
        except Exception as e:
            logger.exception('[AGENDA SCHEDULER] erro no ciclo: %s', e)
        finally:
            # Threads de background não passam pelo ciclo de request do Django,
            # então a conexão fica aberta entre as iterações. Com SQLite isso
            # pode segurar um lock e causar "database is locked" nas requisições.
            connections.close_all()
        time.sleep(CHECK_INTERVAL)


def _exchange_loop():
    """Verifica de minuto em minuto os câmbios com atualização automática, para
    honrar o horário (HH:MM) configurado em cada um.

    Este é o ÚNICO caminho não-superusuário em que scripts customizados de câmbio
    executam (include_scripts=True, padrão). É intencional e seguro: o campo
    `script` só pode ser escrito por superusuário (ExchangeRateSerializer) e roda
    no sandbox (RestrictedPython + subprocesso isolado + anti-SSRF). Ou seja, o
    agendador só executa código previamente aprovado por um superusuário — nunca
    conteúdo injetado por um usuário comum. O disparo MANUAL de scripts continua
    restrito a superusuário (run_now/update_one em config_api/views.py)."""
    from django.db import connections
    while True:
        try:
            from config_api.exchange_service import update_due
            update_due()
        except Exception as e:
            logger.exception('[CÂMBIO SCHEDULER] erro no ciclo: %s', e)
        finally:
            connections.close_all()
        time.sleep(EXCHANGE_INTERVAL)


def _db_reaper_loop():
    """Faxina periódica de conexões Postgres órfãs — rede de segurança contra
    QUALQUER vazamento de conexão, não só o já identificado em
    `dashboard/consumers.py`. Não fica em `agenda` por afinidade de domínio
    (é infraestrutura, não agenda) — fica aqui por reaproveitar a thread de
    background já existente e testada, com o mesmo cuidado de fechar a
    própria conexão a cada ciclo.

    Por que uma faxina e não só fechar direito no código que abre a conexão:
    fechar exige rodar na MESMA thread do SO que abriu, e `sync_to_async`
    (asgiref) sob Daphne puro-ASGI não garante isso entre chamadas — pode
    devolver uma thread diferente a cada vez. `close_old_connections()` (do
    próprio Django, e o que o Channels já chama em volta de todo acesso
    síncrono ao banco) só fecha conexão que já passou do CONN_MAX_AGE, e só
    se rodar de novo NAQUELA thread — que pode nunca mais ser tocada. A
    faxina aqui não depende de threads: mata direto no Postgres, pelo próprio
    `pg_stat_activity`, qualquer conexão do usuário da app ociosa por tempo
    bem maior que qualquer uso normal (CONN_MAX_AGE é 60s; o limiar aqui é
    15 min)."""
    from django.conf import settings
    from django.db import connections
    if settings.DATABASES['default']['ENGINE'] != 'django.db.backends.postgresql':
        return
    while True:
        try:
            reap_idle_connections()
        except Exception as e:
            logger.exception('[FAXINA CONEXÕES] erro no ciclo: %s', e)
        finally:
            connections.close_all()
        time.sleep(REAP_INTERVAL)


def reap_idle_connections():
    from django.db import connection
    with connection.cursor() as cur:
        cur.execute("""
            SELECT pg_terminate_backend(pid)
            FROM pg_stat_activity
            WHERE datname = current_database()
              AND usename = current_user
              AND pid <> pg_backend_pid()
              AND state = 'idle'
              AND state_change < now() - make_interval(mins => %s)
        """, [REAP_IDLE_MINUTES])
        n = cur.rowcount
        if n:
            logger.info('[FAXINA CONEXÕES] %s conexão(ões) Postgres ociosa(s) há mais de %s min encerrada(s).', n, REAP_IDLE_MINUTES)


def _todo_mundo_que_recebe():
    """Todo usuário ativo com e-mail — e não só quem tinha ligado o resumo.

    A lista mudou de lado: o resumo e o lembrete agora nascem LIGADOS (ver
    `agenda/preferencias_de_email.py`), então perguntar "quem ligou?" ao banco
    deixaria de fora justamente quem nunca abriu a tela de preferências, que é
    quase todo mundo. Quem não quer, desliga — e aí `pode_receber` responde não.
    """
    from django.contrib.auth import get_user_model
    return (get_user_model().objects
            .filter(is_active=True)
            .exclude(email='')
            .exclude(email__isnull=True)
            .select_related('permissions', 'calendar_preference'))


def _marcar(user, campo, dia):
    """Grava "já cuidei disto hoje" — criando o registro de preferências se a
    pessoa nunca teve um."""
    from .models import CalendarPreference
    pref, _ = CalendarPreference.objects.get_or_create(user=user)
    setattr(pref, campo, dia)
    pref.save(update_fields=[campo])


def run_once():
    from django.utils import timezone
    from .models import CalendarPreference
    from .preferencias_de_email import pode_receber
    from .services import send_digest_email, send_reminder_email

    # Usa o fuso configurado (TIME_ZONE/USE_TZ). date.today()/datetime.now() usariam o
    # horário local do processo (normalmente UTC em container), disparando o e-mail na
    # hora errada e podendo virar o dia no momento errado perto da meia-noite.
    now          = timezone.localtime()
    today        = now.date()
    current_hour = now.hour

    # Valores de quem nunca salvou preferência nenhuma: os padrões do próprio
    # modelo, sem criar registro no banco para todo mundo de hora em hora.
    padrao = CalendarPreference()

    for user in _todo_mundo_que_recebe():
        pref = getattr(user, 'calendar_preference', None) or padrao
        if current_hour < pref.digest_send_hour:
            continue

        if pode_receber(user, 'resumo-do-calendario') and pref.last_digest_sent != today:
            if pref.digest_frequency == 'daily' or today.weekday() == 0:
                send_digest_email(user)
                # O dia fica marcado MESMO quando não houve nada para contar.
                # Sem isso, uma agenda vazia faria o sistema recolher os eventos
                # desta pessoa de hora em hora até a meia-noite, todo dia, à
                # procura de um e-mail que já se sabe que não vai sair.
                _marcar(user, 'last_digest_sent', today)

        if pode_receber(user, 'lembrete-de-prazos') and pref.last_reminder_sent != today:
            send_reminder_email(user, pref.reminder_days_before)
            _marcar(user, 'last_reminder_sent', today)

    _send_daily_notifications(today, current_hour)
    _purge_drive_trash()
    _prune_audit_logs()


def _purge_drive_trash():
    """Apaga de vez os documentos que estão na lixeira do Drive há mais de 30 dias.
    Idempotente e barato (query filtrada); roda a cada ciclo (de hora em hora)."""
    try:
        from drive.trash import purge_expired
        n = purge_expired(days=30)
        if n:
            logger.info('[LIXEIRA DRIVE] %s item(ns) expurgado(s) (>30 dias).', n)
    except Exception as e:
        logger.exception('[LIXEIRA DRIVE] erro no expurgo: %s', e)


def _prune_audit_logs():
    """Poda os logs de auditoria além da retenção configurada no .env
    (AUDIT_NAVIGATION_RETENTION_DAYS / AUDIT_CHANGE_RETENTION_DAYS). Vazio =
    infinito. Idempotente e barato; roda a cada ciclo (de hora em hora)."""
    try:
        from audit.retention import prune_audit_logs
        prune_audit_logs()
    except Exception as e:
        logger.exception('[AUDIT RETENÇÃO] erro na poda: %s', e)


# ── Coletores de dados ────────────────────────────────────────────────────────

def _collect_deadline_entries(today, days_ahead):
    """Retorna (entries_list, {email: [entries]}).

    O segundo valor é o que cada destinatário de LISTA deve receber — e só isso.
    Antes era um conjunto plano de e-mails e todo mundo levava o digest INTEIRO:
    quem estava cadastrado só na lista A recebia também os prazos das listas B e
    C. Agora o mapa amarra cada e-mail aos avisos das listas dele.

    Destinatários de uma lista = usuários marcados nela + e-mails legados dela +
    os destinatários FIXOS globais, menos quem foi desmarcado naquela lista.
    """
    from trips.models import ListEnrollment

    target_date = today + timedelta(days=days_ahead)
    enrollments = (
        ListEnrollment.objects
        .filter(pending_until=target_date, passenger_list__is_deleted=False)
        .exclude(enrollment_status='confirmado')
        .exclude(passenger__is_deleted=True)  # ignora passageiros na lixeira (mantém bloqueios, sem passageiro)
        .select_related('passenger', 'passenger_list', 'pending_until_created_by')
        .prefetch_related('passenger_list__notification_users',
                          'passenger_list__notification_excluded_users')
    )
    entries    = []
    por_email  = {}
    fixos      = _fixed_list_recipients()      # {email: user_id}
    for en in enrollments:
        creator = en.pending_until_created_by
        entry = {
            'passenger_name': en.passenger.full_name if en.passenger else (en.block_agency or 'Bloqueio'),
            'list_name':      en.passenger_list.name,
            'pending_reason': en.pending_reason or '',
            'created_by':     (creator.get_full_name() or creator.username) if creator else '—',
        }
        entries.append(entry)
        for email in _recipients_of_list(en.passenger_list, fixos):
            por_email.setdefault(email, []).append(entry)
    return entries, por_email


def _fixed_list_recipients():
    """{e-mail: id do usuário} dos destinatários FIXOS (todas as listas)."""
    from config_api.models import SystemSettings
    try:
        users = SystemSettings.get().list_notification_users.all()
    except Exception:
        return {}
    return {u.email: u.id for u in users if u.email and '@' in u.email}


def _recipients_of_list(pl, fixos):
    """E-mails que devem receber os avisos DESTA lista."""
    destinos = set()
    for u in pl.notification_users.all():
        if u.email and '@' in u.email:
            destinos.add(u.email)
    for email in (pl.notification_emails or []):      # legado (e-mail solto)
        if email and '@' in email:
            destinos.add(email)
    # Fixos globais, tirando quem foi desmarcado nesta lista.
    excluidos = {u.id for u in pl.notification_excluded_users.all()}
    for email, uid in fixos.items():
        if uid not in excluidos:
            destinos.add(email)
    return destinos


def _collect_documentos_atrasados(today):
    """Documentos prometidos que passaram da data. Retorna (lista, {email: lista}).

    A marca é da PESSOA (`passengers.DocumentInProgress`), e o aviso é de QUEM
    responde pela viagem — por isso a mesma marca aparece uma vez para cada
    lista viva em que ela está. Não é repetição à toa: quem cuida da Itália em
    maio precisa saber que o passaporte dela não chegou, e quem cuida do Natal
    em Gramado também, e são pessoas diferentes.

    O QUE FICA DE FORA, de propósito:
      · lista na lixeira e viagem que já aconteceu — cobrar documento de viagem
        que acabou é mandar alguém correr atrás do que não serve mais;
      · inscrição cancelada — a pessoa não vai mais;
      · quem está DENTRO do prazo: o combinado é o combinado, e um aviso diário
        desde o primeiro dia ensinaria a ignorar o aviso.
    """
    from passengers.models import DocumentInProgress
    from trips.models import ListEnrollment

    marcas = (DocumentInProgress.objects
              .filter(resolved_at__isnull=True, deadline__lt=today,
                      passenger__is_deleted=False)
              .select_related('passenger', 'created_by'))
    if not marcas:
        return [], {}

    por_passageiro = {}
    for m in marcas:
        por_passageiro.setdefault(m.passenger_id, []).append(m)

    inscricoes = (ListEnrollment.objects
                  .filter(passenger_id__in=por_passageiro, passenger_list__is_deleted=False)
                  .exclude(enrollment_status='cancelado')
                  .exclude(passenger_list__end_date__lt=today)
                  .select_related('passenger', 'passenger_list')
                  .prefetch_related('passenger_list__notification_users',
                                    'passenger_list__notification_excluded_users'))

    rotulos = _rotulos_de_documento()
    entries, por_email = [], {}
    fixos = _fixed_list_recipients()
    for inscricao in inscricoes:
        for m in por_passageiro.get(inscricao.passenger_id, []):
            nome_doc = rotulos.get(m.doc_type, m.doc_type)
            if m.country:
                nome_doc = f'{nome_doc} ({m.country})'
            entry = {
                'passenger_name': inscricao.passenger.full_name,
                'list_name':      inscricao.passenger_list.name,
                'documento':      nome_doc,
                'prazo':          m.deadline.strftime('%d/%m/%Y') if m.deadline else '—',
                'dias':           m.dias_de_atraso(today),
                'marcado_por':    (m.created_by.get_full_name() or m.created_by.username) if m.created_by else '',
            }
            entries.append(entry)
            for email in _recipients_of_list(inscricao.passenger_list, fixos):
                por_email.setdefault(email, []).append(entry)
    return entries, por_email


def _rotulos_de_documento():
    """{chave: nome} dos tipos de documento — inclusive os que a casa criou.

    O e-mail não pode dizer "passport": quem lê não é quem programou. Os tipos
    são configuráveis (Configurações › Tipos de documento), então o catálogo
    fixo do modelo não basta sozinho.
    """
    from passengers.models import PassengerDocument
    rotulos = dict(PassengerDocument.DOC_TYPE_CHOICES)
    try:
        from config_api.models import CustomDocType
        for t in CustomDocType.objects.all():
            rotulos.setdefault(t.key, t.label)
    except Exception:                      # noqa: BLE001 - rótulo bonito não derruba e-mail
        pass
    return rotulos


def _collect_task_entries(today):
    from trips.models import ListTask

    tasks = (
        ListTask.objects
        .filter(due_date=today, done=False, passenger_list__is_deleted=False)
        .select_related('passenger_list', 'created_by')
    )
    return [
        {
            'title':      t.title,
            'list_name':  t.passenger_list.name,
            'created_by': (t.created_by.get_full_name() or t.created_by.username) if t.created_by else '—',
        }
        for t in tasks
    ]


def _collect_birthday_entries(today):
    from passengers.models import Passenger

    passengers = Passenger.objects.filter(
        birth_date__month=today.month,
        birth_date__day=today.day,
        is_deleted=False,
    ).exclude(birth_date__isnull=True)
    return [
        {
            'name':       p.full_name,
            'birth_date': p.birth_date.strftime('%d/%m/%Y'),
            'age':        today.year - p.birth_date.year,
        }
        for p in passengers
    ]


# ── Envio consolidado ─────────────────────────────────────────────────────────

def _send_daily_notifications(today, current_hour):
    """Envia UM único e-mail por destinatário consolidando prazos, pendências e aniversários.
    Respeita o horário configurado e não reenvia se já enviou hoje.

    Cada seção tem o SEU botão (`agenda/preferencias_de_email.py`): o e-mail sai
    com o que a pessoa quer e sem o que ela desligou — e não sai de jeito nenhum
    quando ela desligou tudo, ou quando não pode ver nada daquilo."""
    from .models import CalendarPreference
    from .preferencias_de_email import filtrar_destinatarios, pode_receber
    from .email_service import send_daily_digest

    deadline_today, por_email_today = _collect_deadline_entries(today, days_ahead=0)
    deadline_2d,    por_email_2d    = _collect_deadline_entries(today, days_ahead=2)
    documentos, por_email_docs      = _collect_documentos_atrasados(today)
    tasks     = _collect_task_entries(today)
    birthdays = _collect_birthday_entries(today)

    if not deadline_today and not deadline_2d and not tasks and not birthdays and not documentos:
        return

    padrao = CalendarPreference()
    user_emails = set()
    for user in _todo_mundo_que_recebe():
        if '@' not in (user.email or ''):
            continue
        pref = getattr(user, 'calendar_preference', None) or padrao
        if current_hour < pref.send_hour or pref.last_daily_sent == today:
            # O endereço entra na lista mesmo assim: quem já recebeu hoje (ou
            # ainda não chegou na hora dele) não pode levar um SEGUNDO e-mail
            # pelo caminho dos destinatários de lista, logo abaixo.
            user_emails.add(user.email)
            continue
        user_emails.add(user.email)

        quer_prazo = pode_receber(user, 'prazos')
        d_today = deadline_today if quer_prazo else []
        d_2d    = deadline_2d    if quer_prazo else []
        t       = tasks          if pode_receber(user, 'pendencias')   else []
        b       = birthdays      if pode_receber(user, 'aniversarios') else []
        docs    = documentos     if pode_receber(user, 'documentos-em-atraso') else []

        if (d_today or d_2d or t or b or docs) and send_daily_digest(
                user.email, today, d_today, d_2d, t, b, docs):
            _marcar(user, 'last_daily_sent', today)

    # Destinatários de LISTA (sem controle de horário por usuário). Cada um
    # recebe SÓ os avisos das listas em que está — não o digest inteiro.
    # `filtrar_destinatarios` é chamado à mão aqui porque o resumo do dia é um
    # envelope: ele não tem um tipo só, e o filtro automático do `_send` não
    # saberia que o que vai dentro, neste caminho, é só prazo.
    for email in (set(por_email_today) | set(por_email_2d) | set(por_email_docs)) - user_emails:
        d_today = por_email_today.get(email, [])
        d_2d    = por_email_2d.get(email, [])
        docs    = por_email_docs.get(email, [])
        if (d_today or d_2d) and not filtrar_destinatarios([email], 'deadline'):
            d_today, d_2d = [], []
        if d_today or d_2d or docs:
            send_daily_digest(email, today, d_today, d_2d, [], [], docs)
