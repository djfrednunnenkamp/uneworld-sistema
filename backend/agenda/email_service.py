"""Envio de e-mails transacionais do calendário via Resend."""
import html as html_lib
import logging
import resend
from datetime import timedelta
from django.conf import settings
from core.testing import em_teste

from ._logo import LOGO_CID, LOGO_B64_CONTENT, get_logo_src
from core.logutils import mask_email

logger = logging.getLogger(__name__)


def _esc(value) -> str:
    return html_lib.escape(str(value)) if value else ''


# ── Helpers de template ───────────────────────────────────────────────────────

def _header() -> str:
    src, _ = get_logo_src()
    return f"""
      <tr>
        <td style="background:#ffffff;padding:24px 32px 20px;text-align:center;border-bottom:3px solid #1a2d4f">
          <img src="{src}" alt="UneWorld Turismo" width="160" height="104"
               style="display:block;margin:0 auto;max-width:160px;height:auto;border:0" />
        </td>
      </tr>"""


def _accent(color: str) -> str:
    return f'<tr><td style="background:{color};height:4px;font-size:0;line-height:0">&nbsp;</td></tr>'


def _section_header(icon: str, title: str, subtitle: str, accent: str) -> str:
    return f"""
      <tr>
        <td style="padding:28px 32px 0">
          <table role="presentation" cellpadding="0" cellspacing="0">
            <tr>
              <td style="width:44px;height:44px;background:{accent}18;border-radius:12px;text-align:center;vertical-align:middle;font-size:22px">
                {icon}
              </td>
              <td style="padding-left:14px;vertical-align:middle">
                <p style="margin:0;font-size:20px;font-weight:700;color:#0f172a;line-height:1.2">{title}</p>
                <p style="margin:3px 0 0;font-size:13px;color:#64748b">{subtitle}</p>
              </td>
            </tr>
          </table>
        </td>
      </tr>"""


def _subsection(icon: str, title: str, color: str) -> str:
    return f"""
      <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin-bottom:6px">
        <tr>
          <td style="padding:10px 0 8px">
            <span style="display:inline-flex;align-items:center;gap:6px;padding:4px 12px;border-radius:999px;background:{color}18;color:{color};font-size:12px;font-weight:700;letter-spacing:.02em">
              {icon}&nbsp;{title}
            </span>
          </td>
        </tr>
      </table>"""


def _footer() -> str:
    return """
      <tr>
        <td style="background:#f8fafc;border-top:1px solid #e2e8f0;padding:14px 32px;text-align:center">
          <p style="margin:0;font-size:11px;color:#94a3b8;letter-spacing:.02em">
            UneWorld Turismo &nbsp;&middot;&nbsp; Sistema de Gestão
          </p>
        </td>
      </tr>"""


def _wrap(rows: str, accent: str = '#2e6db4') -> str:
    return f"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
</head>
<body style="margin:0;padding:0;background:#eef2f7;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Helvetica,Arial,sans-serif">
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#eef2f7">
    <tr><td style="padding:28px">
      <table role="presentation" cellpadding="0" cellspacing="0" style="width:100%;max-width:560px;margin:0 auto;background:#ffffff;border-radius:16px;overflow:hidden;box-shadow:0 1px 4px rgba(0,0,0,.06),0 8px 32px rgba(0,0,0,.06)">
        {_header()}
        {_accent(accent)}
        {rows}
        {_footer()}
      </table>
    </td></tr>
  </table>
</body>
</html>"""


def _html_for_preview(html: str) -> str:
    """Substitui referência CID pelo base64 real para que o preview no browser funcione."""
    return html.replace(
        f'cid:{LOGO_CID}',
        f'data:image/png;base64,{LOGO_B64_CONTENT}',
    )


def _send(to, subject, html, email_type='other', a_pedido=False):
    """Envia por Resend (padrão). Se não houver RESEND_API_KEY mas houver EMAIL_HOST,
    cai no SMTP do Django (ex.: Mailgun). Sem nenhum dos dois, apenas simula/loga."""
    from .models import EmailLog
    from .preferencias_de_email import filtrar_destinatarios
    to_list = to if isinstance(to, list) else [to]

    # QUEM DESLIGOU ESTE E-MAIL SAI DA LISTA AQUI, e não em cada lugar que
    # manda e-mail. É o único ponto por onde todo envio deste serviço passa —
    # o caminho que alguém escrever amanhã, sem ter lido
    # `preferencias_de_email.py`, obedece do mesmo jeito.
    to_list = filtrar_destinatarios(to_list, email_type, a_pedido=a_pedido)
    if not to_list:
        # Ninguém quis: não é falha. Devolver False faria o agendador tentar de
        # novo amanhã, e o amanhã seguinte, para sempre.
        logger.debug('E-mail "%s" não enviado: nenhum destinatário quer recebê-lo.', email_type)
        return True

    to_str  = ', '.join(to_list)
    html_preview = _html_for_preview(html)
    masked = ', '.join(mask_email(t) for t in to_list)

    resend_key = settings.RESEND_API_KEY
    resend_ok  = bool(resend_key) and not resend_key.startswith('re_sua_chave')
    smtp_ok    = bool(getattr(settings, 'EMAIL_HOST', ''))

    # TESTE NUNCA SAI DO PRÉDIO — a mesma trava do outro serviço de e-mail
    # (users_api/email_service.py): o runner do Django não intercepta o Resend,
    # que é chamado por HTTP, então rodar a suíte mandava e-mail de verdade.
    if em_teste():
        logger.debug('E-mail NÃO enviado (suíte de testes): %s → %s', subject, masked)
        EmailLog.objects.create(to=to_str, subject=f'[TESTE, não enviado] {subject}'[:255],
                                email_type=email_type, html_body=html_preview, success=True)
        return True

    if resend_ok:
        return _send_via_resend(to_list, to_str, subject, html, html_preview, email_type, masked)
    if smtp_ok:
        return _send_via_smtp(to_list, to_str, subject, html, html_preview, email_type, masked)

    logger.debug("E-mail simulado (sem Resend/SMTP): %s → %s", subject, masked)
    EmailLog.objects.create(to=to_str, subject=subject, email_type=email_type,
                            html_body=html_preview, success=True)
    return True


def _send_via_resend(to_list, to_str, subject, html, html_preview, email_type, masked):
    # Trava de segurança no PRÓPRIO ponto de saída: quem chamar esta função
    # direto (um teste, um script) não escapa da regra de cima.
    if em_teste():
        raise RuntimeError('Envio de e-mail bloqueado: a suíte de testes não fala com o serviço de verdade.')
    from .models import EmailLog
    resend.api_key = settings.RESEND_API_KEY
    _, use_cid = get_logo_src()
    payload = {
        "from": settings.RESEND_FROM,
        "to": to_list,
        "subject": subject,
        "html": html,
    }
    if use_cid:
        payload["attachments"] = [{
            "filename": "logo.png",
            "content": LOGO_B64_CONTENT,
            "content_id": LOGO_CID,
        }]
    try:
        response = resend.Emails.send(payload)
        EmailLog.objects.create(to=to_str, subject=subject, email_type=email_type,
                                html_body=html_preview, success=True,
                                resend_id=response.get('id'), status='sent')
        return True
    except Exception as e:
        logger.error("Falha ao enviar e-mail via Resend (%s): %s", masked, e)
        EmailLog.objects.create(to=to_str, subject=subject, email_type=email_type,
                                html_body=html_preview, success=False, status='failed')
        return False


def _send_via_smtp(to_list, to_str, subject, html, html_preview, email_type, masked):
    """Fallback SMTP (Django). O rastreamento por webhook do Resend não se aplica —
    o EmailLog fica sem resend_id, mas com success/status. Se o logo usa CID, anexa a
    imagem inline (multipart/related); se usa URL pública (BACKEND_URL), nada a anexar."""
    # Trava de segurança no PRÓPRIO ponto de saída: quem chamar esta função
    # direto (um teste, um script) não escapa da regra de cima.
    if em_teste():
        raise RuntimeError('Envio de e-mail bloqueado: a suíte de testes não fala com o serviço de verdade.')
    import base64
    from email.mime.image import MIMEImage
    from django.core.mail import EmailMultiAlternatives
    from .models import EmailLog

    _, use_cid = get_logo_src()
    from_addr = getattr(settings, 'EMAIL_FROM', '') or settings.EMAIL_HOST_USER
    try:
        msg = EmailMultiAlternatives(
            subject=subject,
            body='Este e-mail requer um cliente com suporte a HTML.',
            from_email=from_addr,
            to=to_list,
        )
        msg.attach_alternative(html, 'text/html')
        if use_cid:
            msg.mixed_subtype = 'related'  # relaciona o HTML com a imagem CID
            img = MIMEImage(base64.b64decode(LOGO_B64_CONTENT))
            img.add_header('Content-ID', f'<{LOGO_CID}>')
            img.add_header('Content-Disposition', 'inline', filename='logo.png')
            msg.attach(img)
        msg.send(fail_silently=False)
        EmailLog.objects.create(to=to_str, subject=subject, email_type=email_type,
                                html_body=html_preview, success=True, status='sent')
        return True
    except Exception as e:
        logger.error("Falha ao enviar e-mail via SMTP (%s): %s", masked, e)
        EmailLog.objects.create(to=to_str, subject=subject, email_type=email_type,
                                html_body=html_preview, success=False, status='failed')
        return False


def _fmt(iso_str) -> str:
    if not iso_str:
        return ''
    parts = str(iso_str).split('-')
    return f'{parts[2]}/{parts[1]}/{parts[0]}' if len(parts) == 3 else str(iso_str)


# ── Card builders (reutilizáveis entre templates individuais e digest) ─────────

def _deadline_cards(entries: list, badge: str, badge_bg: str, badge_fg: str) -> str:
    cards = ''
    for e in entries:
        reason = f'<p style="margin:6px 0 0;font-size:12px;color:#64748b;font-style:italic">{_esc(e["pending_reason"])}</p>' if e.get('pending_reason') else ''
        cards += f"""
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin-bottom:10px;border:1px solid #e2e8f0;border-radius:10px;overflow:hidden">
          <tr>
            <td style="padding:14px 16px">
              <table role="presentation" width="100%" cellpadding="0" cellspacing="0">
                <tr>
                  <td style="vertical-align:top">
                    <p style="margin:0;font-size:14px;font-weight:700;color:#0f172a">{_esc(e['passenger_name'])}</p>
                    <p style="margin:3px 0 0;font-size:12px;color:#64748b">{_esc(e['list_name'])}</p>
                    {reason}
                  </td>
                  <td style="vertical-align:top;text-align:right;padding-left:12px;white-space:nowrap">
                    <span style="display:inline-block;padding:4px 12px;border-radius:999px;background:{badge_bg};color:{badge_fg};font-size:11px;font-weight:700">{badge}</span>
                  </td>
                </tr>
              </table>
              <p style="margin:8px 0 0;font-size:11px;color:#94a3b8">Prazo definido por {_esc(e.get('created_by', '—'))}</p>
            </td>
          </tr>
        </table>"""
    return cards


def _task_cards(entries: list) -> str:
    cards = ''
    for e in entries:
        cards += f"""
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin-bottom:10px;border:1px solid #e2e8f0;border-left:4px solid #059669;border-radius:10px;overflow:hidden">
          <tr>
            <td style="padding:14px 16px">
              <p style="margin:0;font-size:14px;font-weight:700;color:#0f172a">{_esc(e['title'])}</p>
              <p style="margin:4px 0 0;font-size:12px;color:#64748b">
                Lista: <strong>{_esc(e['list_name'])}</strong> &nbsp;&middot;&nbsp; Criado por {_esc(e['created_by'])}
              </p>
            </td>
            <td style="padding:14px 16px;text-align:right;vertical-align:middle;white-space:nowrap">
              <span style="display:inline-block;padding:4px 12px;border-radius:999px;background:#dcfce7;color:#15803d;font-size:11px;font-weight:700">Vence hoje</span>
            </td>
          </tr>
        </table>"""
    return cards


def _birthday_cards(entries: list) -> str:
    cards = ''
    for e in entries:
        age_html = f'<span style="display:inline-block;padding:3px 10px;border-radius:999px;background:#ede9fe;color:#7c3aed;font-size:11px;font-weight:700">{e["age"]} anos</span>' if e.get('age') else ''
        cards += f"""
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin-bottom:10px;border:1px solid #e2e8f0;border-left:4px solid #7c3aed;border-radius:10px;overflow:hidden">
          <tr>
            <td style="padding:14px 16px">
              <p style="margin:0;font-size:14px;font-weight:700;color:#0f172a">{_esc(e['name'])}</p>
              <p style="margin:4px 0 0;font-size:12px;color:#64748b">
                Nascimento: <strong>{_esc(e['birth_date'])}</strong>
              </p>
            </td>
            <td style="padding:14px 16px;text-align:right;vertical-align:middle">{age_html}</td>
          </tr>
        </table>"""
    return cards


def _documento_cards(entries: list) -> str:
    """O DOCUMENTO QUE FOI PROMETIDO E NÃO CHEGOU.

    O cartão diz as três coisas que quem lê precisa para agir sem abrir o
    sistema: de quem é, o que é, e há quanto tempo passou do combinado. O
    "prometido para" é o que dá a conversa de volta — quem cobra liga dizendo
    "você tinha dito dia 20", e não "está faltando um documento".
    """
    cards = ''
    for e in entries:
        dias = e.get('dias', 0)
        atraso = f'{dias} dia' + ('s' if dias != 1 else '') + ' de atraso'
        cards += f"""
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin-bottom:10px;border:1px solid #e2e8f0;border-left:4px solid #dc2626;border-radius:10px;overflow:hidden">
          <tr>
            <td style="padding:14px 16px">
              <table role="presentation" width="100%" cellpadding="0" cellspacing="0">
                <tr>
                  <td style="vertical-align:top">
                    <p style="margin:0;font-size:14px;font-weight:700;color:#0f172a">{_esc(e['passenger_name'])}</p>
                    <p style="margin:4px 0 0;font-size:12px;color:#64748b">
                      {_esc(e['documento'])} &nbsp;&middot;&nbsp; Lista: <strong>{_esc(e['list_name'])}</strong>
                    </p>
                    <p style="margin:4px 0 0;font-size:12px;color:#64748b">
                      Prometido para <strong style="color:#0f172a">{_esc(e['prazo'])}</strong>
                    </p>
                  </td>
                  <td style="vertical-align:top;text-align:right;padding-left:12px;white-space:nowrap">
                    <span style="display:inline-block;padding:4px 12px;border-radius:999px;background:#fee2e2;color:#dc2626;font-size:11px;font-weight:700">{atraso}</span>
                  </td>
                </tr>
              </table>
              {f'<p style="margin:8px 0 0;font-size:11px;color:#94a3b8">Marcado por {_esc(e["marcado_por"])}</p>' if e.get('marcado_por') else ''}
            </td>
          </tr>
        </table>"""
    return cards


# ── Digest diário consolidado ─────────────────────────────────────────────────

def send_daily_digest(
    email: str,
    today,
    deadline_today: list,
    deadline_2d: list,
    tasks: list,
    birthdays: list,
    documentos: list = None,
) -> bool:
    """Um único e-mail por destinatário com todas as notificações do dia.

    `documentos` são os que alguém prometeu entregar e não entregou — cada
    seção tem o SEU botão nas preferências (ver `agenda/preferencias_de_email.py`),
    e o e-mail sai com o que a pessoa quis e sem o que ela desligou.
    """
    documentos = documentos or []
    if not email:
        return False

    date_str = today.strftime('%d/%m/%Y') if hasattr(today, 'strftime') else str(today)
    d2_str   = (today + timedelta(days=2)).strftime('%d/%m/%Y') if hasattr(today, 'strftime') else ''

    total = len(deadline_today) + len(deadline_2d) + len(tasks) + len(birthdays) + len(documentos)
    if total == 0:
        return False

    subject = f'Resumo do dia — {date_str}'

    inner = ''

    if deadline_today:
        inner += _subsection('⏰', f'Prazos que vencem hoje ({date_str})', '#b45309')
        inner += f'<p style="margin:0 0 12px;font-size:13px;color:#64748b">Passageiros com prazo de confirmação em <strong style="color:#0f172a">{date_str}</strong> que ainda não confirmaram.</p>'
        inner += _deadline_cards(deadline_today, 'Vence hoje', '#fef3c7', '#b45309')

    if deadline_2d:
        margin_top = '20px' if deadline_today else '0'
        inner += f'<div style="margin-top:{margin_top}">'
        inner += _subsection('📅', f'Prazos em 2 dias ({d2_str})', '#1d4ed8')
        inner += f'<p style="margin:0 0 12px;font-size:13px;color:#64748b">Passageiros com prazo de confirmação em <strong style="color:#0f172a">{d2_str}</strong> que ainda não confirmaram.</p>'
        inner += _deadline_cards(deadline_2d, 'Em 2 dias', '#dbeafe', '#1d4ed8')
        inner += '</div>'

    if documentos:
        # PRIMEIRO DEPOIS DOS PRAZOS, e não no fim: é o único item da lista em
        # que alguém já prometeu e furou — tem dono, tem data e tem telefone
        # para ligar. Enterrá-lo embaixo dos aniversários o faria rolar para
        # fora da tela no celular.
        margin_top = '20px' if (deadline_today or deadline_2d) else '0'
        inner += f'<div style="margin-top:{margin_top}">'
        inner += _subsection('📄', 'Documentos fora do prazo', '#dc2626')
        inner += '<p style="margin:0 0 12px;font-size:13px;color:#64748b">Passageiros que disseram que entregariam o documento e já passaram da data combinada.</p>'
        inner += _documento_cards(documentos)
        inner += '</div>'

    if tasks:
        margin_top = '20px' if (deadline_today or deadline_2d or documentos) else '0'
        inner += f'<div style="margin-top:{margin_top}">'
        inner += _subsection('✅', f'Pendências que vencem hoje ({date_str})', '#059669')
        inner += f'<p style="margin:0 0 12px;font-size:13px;color:#64748b">Tarefas com prazo em <strong style="color:#0f172a">{date_str}</strong> ainda não concluídas.</p>'
        inner += _task_cards(tasks)
        inner += '</div>'

    if birthdays:
        margin_top = '20px' if (deadline_today or deadline_2d or documentos or tasks) else '0'
        inner += f'<div style="margin-top:{margin_top}">'
        inner += _subsection('🎂', f'Aniversários de hoje ({date_str})', '#7c3aed')
        inner += f'<p style="margin:0 0 12px;font-size:13px;color:#64748b">Passageiros que fazem aniversário hoje, <strong style="color:#0f172a">{date_str}</strong>.</p>'
        inner += _birthday_cards(birthdays)
        inner += '</div>'

    body = f"""
      {_section_header('📋', 'Resumo do dia', date_str, '#2e6db4')}
      <tr><td style="padding:20px 32px 28px">{inner}</td></tr>"""

    return _send(email, f'{subject} — UneWorld Turismo', _wrap(body, '#2e6db4'), 'daily_digest')


# ── Resumo do calendário ──────────────────────────────────────────────────────

_TYPE_CFG = {
    'trip':     ('✈',  'Viagens',               '#1d4ed8', '#dbeafe'),
    'deadline': ('⏰', 'Prazos de confirmação',  '#b45309', '#fef3c7'),
    'birthday': ('🎂', 'Aniversários',           '#7c3aed', '#ede9fe'),
}


def _event_row(ev) -> str:
    if ev['type'] == 'trip' and ev['start'] != ev['end']:
        period = f"{_fmt(ev['start'])} – {_fmt(ev['end'])}"
    else:
        period = _fmt(ev['start'])
    sub = f'<span style="color:#94a3b8;font-size:12px"> &middot; {_esc(ev["subtitle"])}</span>' if ev.get('subtitle') else ''
    return f"""
        <tr>
          <td style="padding:9px 0;border-bottom:1px solid #f1f5f9;color:#1e293b;font-size:13px">
            <span style="font-weight:600;color:#64748b;min-width:80px;display:inline-block">{period}</span>
            {_esc(ev['title'])}{sub}
          </td>
        </tr>"""


def _calendar_sections(events) -> str:
    grouped = {}
    for ev in events:
        grouped.setdefault(ev['type'], []).append(ev)

    out = []
    for key in ('trip', 'deadline', 'birthday'):
        items = grouped.get(key)
        if not items:
            continue
        icon, label, color, bg = _TYPE_CFG[key]
        rows = ''.join(_event_row(e) for e in items)
        out.append(f"""
        <div style="margin:0 0 20px">
          <p style="display:inline-flex;align-items:center;gap:6px;padding:5px 14px;border-radius:999px;background:{bg};color:{color};font-size:12px;font-weight:700;margin:0 0 10px;letter-spacing:.02em">
            {icon} {label}
          </p>
          <table role="presentation" style="width:100%;border-collapse:collapse">{rows}</table>
        </div>""")

    if not out:
        return '<p style="color:#94a3b8;font-size:13px;text-align:center;padding:16px 0">Nenhum evento encontrado para o período.</p>'
    return ''.join(out)


def send_calendar_summary(email: str, first_name: str, events: list, subject: str, intro: str,
                          email_type: str = 'digest', a_pedido: bool = False) -> bool:
    """O mesmo desenho serve a dois e-mails, e eles têm botões SEPARADOS: o
    resumo periódico ('digest') e o lembrete de prazos ('reminder'). Sem dizer
    qual é qual, quem desligasse um perderia o outro junto."""
    first_name = _esc(first_name)
    body = f"""
      <tr><td style="padding:28px 32px">
        <p style="margin:0 0 6px;font-size:17px;font-weight:700;color:#0f172a">
          Olá{f', {first_name}' if first_name else ''}!
        </p>
        <p style="margin:0 0 24px;font-size:14px;color:#64748b;line-height:1.65">{intro}</p>
        {_calendar_sections(events)}
      </td></tr>"""
    return _send(email, f'{subject} — UneWorld Turismo', _wrap(body, '#2e6db4'), email_type,
                 a_pedido=a_pedido)


# ── Templates individuais (mantidos para compatibilidade) ─────────────────────

def send_deadline_reminder(emails: list, deadline_date, entries: list, days_ahead: int = 0) -> bool:
    if not emails:
        return False
    date_str = _fmt(deadline_date)
    if days_ahead == 0:
        subject, title, badge, badge_bg, badge_fg = (
            f'Prazos que vencem hoje ({date_str})', 'Prazos que vencem hoje', 'Vence hoje', '#fef3c7', '#b45309',
        )
    else:
        subject, title, badge, badge_bg, badge_fg = (
            f'Prazos que vencem em {days_ahead} dias ({date_str})', f'Prazos em {days_ahead} dias',
            f'Em {days_ahead} dias', '#dbeafe', '#1d4ed8',
        )
    body = f"""
      {_section_header('⏰', title, f'Data limite: {date_str}', '#b45309')}
      <tr><td style="padding:20px 32px 28px">
        <p style="margin:0 0 18px;font-size:14px;color:#64748b;line-height:1.65">
          Os seguintes passageiros têm prazo de confirmação em <strong style="color:#0f172a">{date_str}</strong> e ainda não confirmaram.
        </p>
        {_deadline_cards(entries, badge, badge_bg, badge_fg)}
      </td></tr>"""
    return _send(emails, f'{subject} — UneWorld Turismo', _wrap(body, '#b45309'), 'deadline')


def send_task_reminder(emails: list, deadline_date, entries: list) -> bool:
    if not emails:
        return False
    date_str = deadline_date.strftime('%d/%m/%Y') if hasattr(deadline_date, 'strftime') else str(deadline_date)
    subject  = f'Pendências que vencem hoje ({date_str})'
    body = f"""
      {_section_header('✅', 'Pendências que vencem hoje', date_str, '#059669')}
      <tr><td style="padding:20px 32px 28px">
        <p style="margin:0 0 18px;font-size:14px;color:#64748b;line-height:1.65">
          As seguintes tarefas têm prazo em <strong style="color:#0f172a">{date_str}</strong> e ainda não foram concluídas.
        </p>
        {_task_cards(entries)}
      </td></tr>"""
    return _send(emails, f'{subject} — UneWorld Turismo', _wrap(body, '#059669'), 'task')


def send_birthday_reminder(emails: list, today_date, entries: list) -> bool:
    if not emails:
        return False
    date_str = today_date.strftime('%d/%m/%Y') if hasattr(today_date, 'strftime') else str(today_date)
    subject  = f'Aniversários de hoje ({date_str})'
    body = f"""
      {_section_header('🎂', 'Aniversários de hoje', date_str, '#7c3aed')}
      <tr><td style="padding:20px 32px 28px">
        <p style="margin:0 0 18px;font-size:14px;color:#64748b;line-height:1.65">
          Os seguintes passageiros fazem aniversário hoje, <strong style="color:#0f172a">{date_str}</strong>.
        </p>
        {_birthday_cards(entries)}
      </td></tr>"""
    return _send(emails, f'{subject} — UneWorld Turismo', _wrap(body, '#7c3aed'), 'birthday')


# ── Reserva de assentos (Listas de Passageiros) ───────────────────────────────
# Disparado quando um responsável recebe passageiros numa lista (pop-up
# "Adicionar acomodação e passageiros"). Um e-mail por responsável, com TODOS os
# assentos daquela reserva — nunca um e-mail por passageiro.

_RES_STATUS_CFG = {
    'reservado':  ('Reservado',  '#dbeafe', '#1d4ed8'),
    'pendente':   ('Pendente',   '#fef3c7', '#b45309'),
    'confirmado': ('Confirmado', '#dcfce7', '#15803d'),
    'cancelado':  ('Cancelado',  '#fee2e2', '#b91c1c'),
}


def _info_row(label: str, value: str) -> str:
    if not value:
        return ''
    return f"""
        <tr>
          <td style="padding:7px 0;font-size:12px;color:#94a3b8;white-space:nowrap;vertical-align:top;width:110px">{_esc(label)}</td>
          <td style="padding:7px 0;font-size:13px;color:#0f172a;font-weight:600">{_esc(value)}</td>
        </tr>"""


def _seats_banner(seats: int, itinerary: str) -> str:
    plural = 'assentos reservados' if seats != 1 else 'assento reservado'
    sub = f'no roteiro <strong style="color:#0f172a">{_esc(itinerary)}</strong>' if itinerary else 'nesta lista'
    return f"""
      <table role="presentation" width="100%" cellpadding="0" cellspacing="0"
             style="border:1px solid #bfdbfe;background:#eff6ff;border-radius:12px;margin:0 0 18px">
        <tr>
          <td style="padding:18px 20px;text-align:center">
            <p style="margin:0;font-size:34px;font-weight:800;color:#1d4ed8;line-height:1">{seats}</p>
            <p style="margin:4px 0 0;font-size:13px;color:#1e40af;font-weight:700;letter-spacing:.02em">{plural}</p>
            <p style="margin:6px 0 0;font-size:13px;color:#475569">{sub}</p>
          </td>
        </tr>
      </table>"""


def _reservation_cards(entries: list) -> str:
    cards = ''
    for e in entries:
        label, bg, fg = _RES_STATUS_CFG.get(e.get('status'), _RES_STATUS_CFG['reservado'])
        meta = []
        if e.get('accommodation'):
            meta.append(f'Acomodação: <strong style="color:#334155">{_esc(e["accommodation"])}</strong>')
        if e.get('prazo'):
            meta.append(f'Prazo: <strong style="color:#334155">{_fmt(e["prazo"])}</strong>')
        meta_html = (f'<p style="margin:4px 0 0;font-size:12px;color:#64748b">{" &middot; ".join(meta)}</p>'
                     if meta else '')
        notes = (f'<p style="margin:6px 0 0;font-size:12px;color:#64748b;font-style:italic">{_esc(e["notes"])}</p>'
                 if e.get('notes') else '')
        cards += f"""
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin-bottom:10px;border:1px solid #e2e8f0;border-left:4px solid {fg};border-radius:10px;overflow:hidden">
          <tr>
            <td style="padding:14px 16px">
              <table role="presentation" width="100%" cellpadding="0" cellspacing="0">
                <tr>
                  <td style="vertical-align:top">
                    <p style="margin:0;font-size:14px;font-weight:700;color:#0f172a">{_esc(e.get('name') or 'Assento sem passageiro')}</p>
                    {meta_html}
                    {notes}
                  </td>
                  <td style="vertical-align:top;text-align:right;padding-left:12px;white-space:nowrap">
                    <span style="display:inline-block;padding:4px 12px;border-radius:999px;background:{bg};color:{fg};font-size:11px;font-weight:700">{label}</span>
                  </td>
                </tr>
              </table>
            </td>
          </tr>
        </table>"""
    return cards


def send_reservation_notice(email: str, entries: list, *, responsible_name: str = '',
                            list_name: str = '', itinerary: str = '', period: str = '',
                            agency: str = '', accommodation: str = '', seats: int = 0,
                            created_by: str = '', para_agencia: bool = False) -> bool:
    """Avisa que assentos foram reservados.

    Vai para o RESPONSÁVEL ("no seu nome") e também para os usuários da AGÊNCIA
    da reserva (`para_agencia=True`), que precisam saber do mesmo fato — para
    esses, o texto diz de quem é a reserva em vez de tratá-los por responsável."""
    if not email or not entries:
        return False

    seats = seats or len(entries)
    first_name = _esc((responsible_name or '').split(' ')[0])
    subject = (f'{seats} assento{"s" if seats != 1 else ""} reservado'
               f'{"s" if seats != 1 else ""} — {itinerary or list_name}')

    # O roteiro já aparece no cabeçalho e no destaque de assentos — não repete aqui.
    info = (
        _info_row('Lista', list_name)
        + _info_row('Período', period)
        + _info_row('Agência', agency)
        + _info_row('Acomodação', accommodation)
    )
    info_html = f"""
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0"
               style="border:1px solid #e2e8f0;border-radius:12px;margin:0 0 18px">
          <tr><td style="padding:6px 18px 10px">
            <table role="presentation" width="100%" cellpadding="0" cellspacing="0">{info}</table>
          </td></tr>
        </table>""" if info else ''

    by = (f'<p style="margin:16px 0 0;font-size:11px;color:#94a3b8;text-align:center">'
          f'Reserva registrada por {_esc(created_by)}.</p>') if created_by else ''

    if para_agencia:
        de_quem = _esc(responsible_name) or _esc(agency)
        abertura = (f'Uma reserva foi registrada'
                    + (f' para <strong style="color:#0f172a">{_esc(agency)}</strong>' if agency else '')
                    + (f', sob a responsabilidade de <strong style="color:#0f172a">{de_quem}</strong>' if de_quem else '')
                    + '.')
    else:
        abertura = (f'Olá{f", {first_name}" if first_name else ""}! Registramos uma reserva com você como '
                    f'<strong style="color:#0f172a">responsável</strong>.')

    body = f"""
      {_section_header('🎫', 'Reserva registrada', itinerary or list_name, '#1d4ed8')}
      <tr><td style="padding:20px 32px 28px">
        <p style="margin:0 0 16px;font-size:14px;color:#64748b;line-height:1.65">
          {abertura}
        </p>
        {_seats_banner(seats, itinerary)}
        {info_html}
        {_subsection('👥', 'Assentos desta reserva', '#1d4ed8')}
        {_reservation_cards(entries)}
        {by}
      </td></tr>"""

    return _send(email, f'{subject} — UneWorld Turismo', _wrap(body, '#1d4ed8'), 'reservation')
