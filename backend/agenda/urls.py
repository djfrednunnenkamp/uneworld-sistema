from django.urls import path

from .views import (CalendarPreferenceView, UserCalendarPreferenceView,
                    CalendarEventCreateView, CalendarEventDetailView,
                    calendar_events, send_now, emails_do_sistema,
                    EmailLogListView, EmailLogDetailView, email_preview_enabled,
                    email_resend_action, resend_webhook_view)

urlpatterns = [
    path('events/',                         calendar_events,                      name='calendar-events'),
    path('custom-events/',                  CalendarEventCreateView.as_view(),    name='calendar-custom-events'),
    path('custom-events/<int:pk>/',         CalendarEventDetailView.as_view(),    name='calendar-custom-event'),
    path('preferences/',                    CalendarPreferenceView.as_view(),     name='calendar-preferences'),
    path('preferences/<int:user_id>/',      UserCalendarPreferenceView.as_view(), name='calendar-preferences-user'),
    path('emails/',                         emails_do_sistema,                    name='emails-do-sistema'),
    path('send-now/',                       send_now,                             name='calendar-send-now'),
    path('email-log/',                      EmailLogListView.as_view(),           name='email-log-list'),
    path('email-log/<int:pk>/',             EmailLogDetailView.as_view(),         name='email-log-detail'),
    path('email-log/<int:pk>/resend/',      email_resend_action,                  name='email-log-resend'),
    path('email-log/settings/',             email_preview_enabled,                name='email-log-settings'),
    path('resend-webhook/',                 resend_webhook_view,                  name='resend-webhook'),
]
