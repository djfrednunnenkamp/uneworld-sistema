from django.apps import AppConfig


class AuditConfig(AppConfig):
    name = 'audit'
    verbose_name = 'Auditoria'

    def ready(self):
        import audit.tracking
        # Sinais conectados POR MODELO rastreado (sender=Model) — um receiver
        # global de post_delete desligaria o fast-delete do ORM para o projeto
        # inteiro (toda exclusão em cascata viraria carregar+deletar linha a linha).
        audit.tracking.connect_audit_signals()
        # Detecta (loud) colisões de nome de modelo rastreado entre apps — a whitelist
        # é chaveada pelo nome puro; uma colisão futura seria silenciosa sem isto.
        try:
            audit.tracking.check_tracked_model_collisions()
        except Exception:
            pass
