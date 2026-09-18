from django.urls import path
from . import views
from . import views_2fa
from drive import arquivos_de_usuario

urlpatterns = [
    path('login/',                views.login_view,      name='login'),
    path('logout/',               views.logout_view,     name='logout'),
    # 2ª etapa do login (público — vale o desafio, não a sessão).
    path('login/2fa/',            views_2fa.twofa_login_verify, name='login-2fa'),
    # Autenticação em duas etapas da própria conta.
    path('2fa/',                  views_2fa.twofa_status,          name='2fa-status'),
    path('2fa/setup/',            views_2fa.twofa_setup,           name='2fa-setup'),
    path('2fa/confirm/',          views_2fa.twofa_confirm,         name='2fa-confirm'),
    path('2fa/recovery-codes/',   views_2fa.twofa_recovery_codes,  name='2fa-recovery-codes'),
    path('2fa/disable/',          views_2fa.twofa_disable,         name='2fa-disable'),
    path('me/',                   views.me_view,         name='me'),
    path('me/avatar/',            views.me_avatar,       name='me-avatar'),
    path('me/change-password/',   views.change_password, name='change-password'),
    path('me/storage/',           views.me_storage,      name='me-storage'),
    path('me/accept-terms/',      views.accept_terms,    name='accept-terms'),
    path('forgot-password/',      views.forgot_password, name='forgot-password'),
    path('reset-password/',       views.reset_password,  name='reset-password'),
    path('reset-password/validate/', views.validate_reset_token, name='validate-reset-token'),
    path('invite/validate/',      views.validate_invite, name='validate-invite'),
    path('invite/accept/',        views.accept_invite,   name='accept-invite'),
    path('',                      views.user_list,       name='user-list'),
    # Seletor de "Responsável" de Leads/Currículos — liberado para quem atende,
    # não só para quem administra usuários (ver a view).
    path('responsaveis/',         views.user_responsaveis, name='user-responsaveis'),
    # Busca paginada e enxuta para os seletores/filtros (ver `user_seletor`).
    path('seletor/',              views.user_seletor,    name='user-seletor'),
    path('lookup-cpf/',           views.user_lookup_cpf, name='user-lookup-cpf'),
    path('create/',               views.user_create,     name='user-create'),
    path('<int:pk>/',             views.user_update,     name='user-update'),
    path('<int:pk>/invite/',       views.send_user_invite, name='send-invite'),
    path('<int:pk>/send-reset/',   views.admin_send_reset, name='admin-send-reset'),
    path('<int:pk>/set-password/', views.admin_set_password, name='admin-set-password'),
    # Reset administrativo: desliga o 2FA de outra pessoa (nunca revela nada).
    path('<int:pk>/2fa/reset/',   views_2fa.twofa_admin_reset, name='2fa-admin-reset'),
    path('<int:pk>/avatar/',       views.user_avatar,      name='user-avatar'),
    path('<int:pk>/storage/',      views.user_storage,     name='user-storage'),
    # Arquivos DE UM USUÁRIO (o Drive dele, aberto pelo painel). Cada rota cobra
    # a sua permissão — ver, compartilhar, excluir — em drive/arquivos_de_usuario.py.
    path('<int:pk>/files/',        arquivos_de_usuario.arquivos_do_usuario,  name='user-files'),
    path('<int:pk>/files/excluir/', arquivos_de_usuario.excluir_arquivos,    name='user-files-delete'),
    path('<int:pk>/files/<int:node_id>/compartilhar/',
         arquivos_de_usuario.compartilhar_arquivo, name='user-files-share'),
    path('<int:pk>/unlink-agencies/', views.user_unlink_agencies, name='user-unlink-agencies'),
    path('<int:pk>/delete/',       views.user_delete,      name='user-delete'),
    path('<int:pk>/restore/',      views.user_restore,     name='user-restore'),
    path('<int:pk>/purge/',        views.user_purge,       name='user-purge'),
]

