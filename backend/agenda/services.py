"""Coleta de eventos do calendário e envio dos e-mails de resumo/lembrete."""
from datetime import date, timedelta

from django.db.models import Q

from passengers.models import Passenger
from trips.models import ListEnrollment, PassengerList, ListTask
from users_api.permissions import has_any_perm, agency_scope_ids

from . import email_service


def collect_events(start: date, end: date, user=None, list_id=None):
    """Retorna a lista de eventos (viagens, prazos, pendências e aniversários) entre start e end (inclusive).

    Se `list_id` for informado, retorna apenas eventos relacionados a essa lista.
    Se `user` for informado, aplica as permissões de calendário: usuários sem
    'calendar_view_birthdays' não veem aniversários, e usuários sem
    'calendar_view_all_deadlines' (e que não são superusuário) só veem os
    prazos de confirmação que eles mesmos definiram.
    """
    events = []
    # Usuário de agência só vê eventos ligados à(s) agência(s) dele. scope=None →
    # interno, vê tudo. (ver project_agency_users_scope)
    scope = agency_scope_ids(user)

    # ── Viagens (período de cada Lista de Passageiros) ──
    lists_qs = PassengerList.objects.filter(
        start_date__isnull=False, end_date__isnull=False,
        start_date__lte=end, end_date__gte=start, is_deleted=False,
    )
    if scope is not None:
        lists_qs = lists_qs.filter(list_enrollments__agency_id__in=scope).distinct()
    if list_id:
        lists_qs = lists_qs.filter(pk=list_id)
    for pl in lists_qs:
        events.append({
            'id':      f'trip-{pl.id}',
            'type':    'trip',
            'title':   pl.name,
            'start':   pl.start_date.isoformat(),
            'end':     pl.end_date.isoformat(),
            'status':  pl.status,
            'url':     f'/viagens/{pl.id}',
            'list_id': pl.id,
        })

    # ── Prazos de confirmação (ListEnrollment.pending_until) ──
    enrollments = (
        ListEnrollment.objects
        .exclude(enrollment_status='confirmado')
        .exclude(passenger__is_deleted=True)  # passageiros na lixeira não geram prazos
        .filter(pending_until__isnull=False, pending_until__gte=start, pending_until__lte=end,
                passenger_list__is_deleted=False)
        .select_related('passenger', 'passenger_list', 'pending_until_created_by')
    )
    if scope is not None:
        enrollments = enrollments.filter(agency_id__in=scope)
    if list_id:
        enrollments = enrollments.filter(passenger_list_id=list_id)
    if user is not None and not has_any_perm(user, 'calendar_view_all_deadlines'):
        enrollments = enrollments.filter(pending_until_created_by=user)
    for en in enrollments:
        who = en.passenger.full_name if en.passenger else (en.block_agency or 'Bloqueio')
        creator = en.pending_until_created_by
        creator_name = (creator.get_full_name() or creator.username) if creator else 'desconhecido'
        events.append({
            'id':            f'deadline-{en.id}',
            'type':          'deadline',
            'title':         f'Prazo: {who}',
            'subtitle':      f'{en.passenger_list.name} · Definido por {creator_name}',
            'start':         en.pending_until.isoformat(),
            'end':           en.pending_until.isoformat(),
            'url':           f'/viagens/{en.passenger_list_id}',
            'list_id':       en.passenger_list_id,
            'created_by_id': creator.id if creator else None,
        })

    # ── Tarefas / Pendências da lista ──
    tasks_qs = ListTask.objects.filter(
        done=False,
        due_date__isnull=False,
        due_date__gte=start,
        due_date__lte=end,
        passenger_list__is_deleted=False,
    ).select_related('passenger_list')
    if scope is not None:
        tasks_qs = tasks_qs.filter(passenger_list__list_enrollments__agency_id__in=scope).distinct()
    if list_id:
        tasks_qs = tasks_qs.filter(passenger_list_id=list_id)
    for task in tasks_qs:
        events.append({
            'id':      f'task-{task.id}',
            'type':    'pendency',
            'title':   task.title,
            'subtitle': task.passenger_list.name,
            'start':   task.due_date.isoformat(),
            'end':     task.due_date.isoformat(),
            'url':     f'/viagens/{task.passenger_list_id}',
            'list_id': task.passenger_list_id,
        })

    # ── Aniversários dos passageiros (não filtrado por lista) ──
    if not list_id and (user is None or has_any_perm(user, 'calendar_view_birthdays')):
        passengers = (Passenger.objects
                      .filter(is_deleted=False)
                      .exclude(birth_date__isnull=True)
                      .only('id', 'full_name', 'birth_date'))
        if scope is not None:
            passengers = passengers.filter(agencies__in=scope).distinct()
        days = (end - start).days + 1
        for i in range(days):
            d = start + timedelta(days=i)
            for p in passengers:
                if p.birth_date.month == d.month and p.birth_date.day == d.day:
                    events.append({
                        'id':    f'birthday-{p.id}-{d.year}',
                        'type':  'birthday',
                        'title': f'🎂 {p.full_name}',
                        'start': d.isoformat(),
                        'end':   d.isoformat(),
                        'url':   f'/passageiros/{p.id}',
                    })

    # ── Aniversários da EQUIPE (funcionários da operadora) ──
    # Fonte pedida pelo Fred (07/10/2026). "Equipe" é quem não é conta de
    # agência: staff, superusuário ou usuário interno sem vínculo de agência —
    # o mesmo recorte do agency_scope_ids, pelo avesso. Só aparece para quem é
    # de dentro (scope None): a agência não tem por que ver o aniversário do
    # financeiro da operadora.
    # A data de aniversário mora no UserPermissions (o perfil do usuário, ver
    # users_api.models) — por isso a consulta parte dele, não do User.
    if not list_id and scope is None:
        from users_api.models import UserPermissions
        colegas = (UserPermissions.objects
                   .filter(user__is_active=True, birth_date__isnull=False)
                   .filter(Q(user__is_staff=True) | Q(user__is_superuser=True)
                           | Q(user__agency_memberships__isnull=True))
                   .select_related('user')
                   .distinct())
        days = (end - start).days + 1
        for i in range(days):
            d = start + timedelta(days=i)
            for c in colegas:
                if c.birth_date.month == d.month and c.birth_date.day == d.day:
                    u = c.user
                    events.append({
                        'id':    f'staff-birthday-{u.id}-{d.year}',
                        'type':  'staff_birthday',
                        'title': f'🎉 {u.get_full_name() or u.username}',
                        'start': d.isoformat(),
                        'end':   d.isoformat(),
                    })

    # ── Eventos criados à mão (CalendarEvent) ──
    # Entram na MESMA lista: o calendário desenha uma coleção só. O privado é
    # de quem criou; o 'todos' é da operadora inteira — e só dela (conta de
    # agência não vê a agenda interna, pelo mesmo recorte do resto). O filtro
    # por lista zera a fonte: evento à mão não pertence a lista nenhuma.
    if user is not None and not list_id:
        from .models import CalendarEvent
        proprios = Q(created_by=user)
        custom_qs = CalendarEvent.objects.filter(date__lte=end).filter(
            Q(end_date__isnull=True, date__gte=start) | Q(end_date__gte=start)
        ).select_related('created_by')
        if scope is None:
            custom_qs = custom_qs.filter(proprios | Q(visibility='todos'))
        else:
            custom_qs = custom_qs.filter(proprios)
        for ev in custom_qs:
            criador = ev.created_by
            events.append({
                'id':              f'custom-{ev.id}',
                'type':            'custom',
                'kind':            ev.kind,
                'title':           ev.title,
                'start':           ev.date.isoformat(),
                'end':             (ev.end_date or ev.date).isoformat(),
                'start_time':      ev.start_time.strftime('%H:%M') if ev.start_time else None,
                'end_time':        ev.end_time.strftime('%H:%M') if ev.end_time else None,
                'location':        ev.location,
                'description':     ev.description,
                'visibility':      ev.visibility,
                'created_by_id':   criador.id if criador else None,
                'created_by_name': (criador.get_full_name() or criador.username) if criador else '',
                'editable':        bool(user.is_superuser or (criador and criador.id == user.id)),
                'event_id':        ev.id,
            })

    return events


def send_digest_email(user, days_ahead=14, a_pedido=False):
    """Envia um resumo dos eventos dos próximos `days_ahead` dias para o e-mail do usuário."""
    if not user.email:
        return False
    today = date.today()
    events = collect_events(today, today + timedelta(days=days_ahead), user)
    # AGENDA VAZIA NÃO VIRA E-MAIL. O resumo passou a nascer ligado para todo
    # mundo (ver `agenda/preferencias_de_email.py`); sem esta linha, metade da
    # casa receberia todo dia um e-mail dizendo "nenhum evento encontrado" — e
    # desligaria o resumo por causa dele, não por causa do resumo.
    if not events:
        return False
    events.sort(key=lambda e: e['start'])
    return email_service.send_calendar_summary(
        email=user.email,
        first_name=user.first_name,
        events=events,
        subject=f'Resumo do calendário — próximos {days_ahead} dias',
        intro=f'Confira o que está agendado para os próximos {days_ahead} dias.',
        a_pedido=a_pedido,
    )


def send_reminder_email(user, days_before):
    """Envia um lembrete apenas dos prazos de confirmação que vencem em até `days_before` dias."""
    if not user.email:
        return False
    today = date.today()
    events = collect_events(today, today + timedelta(days=days_before), user)
    deadlines = [e for e in events if e['type'] == 'deadline']
    if not deadlines:
        return False
    deadlines.sort(key=lambda e: e['start'])
    return email_service.send_calendar_summary(
        email=user.email,
        first_name=user.first_name,
        events=deadlines,
        subject=f'Lembrete: prazos de confirmação nos próximos {days_before} dias',
        intro=f'Você tem prazos de confirmação vencendo nos próximos {days_before} dias.',
        email_type='reminder',
    )
