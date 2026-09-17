from django.apps import AppConfig


class LeadsConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'leads'
    verbose_name = 'Leads'

    def ready(self):
        # A origem do site vale só nas portas públicas (leads e currículos).
        from corsheaders.signals import check_request_enabled
        from core.cors_do_site import liberar_site_nas_portas_publicas
        check_request_enabled.connect(liberar_site_nas_portas_publicas, dispatch_uid='cors_do_site')
