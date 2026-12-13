import uuid

from django.db import models
from django.contrib.auth.models import User


# O NOME DO ARQUIVO NO DISCO É SORTEADO, e só a extensão vem de fora (regra em
# `core/nomesDeDownload.py`). Era um `upload_to` de TEXTO, e com texto o Django
# grava o arquivo com o nome que recebeu — aqui, o nome do avatar de origem, que
# por sua vez podia ser o nome do arquivo que a pessoa subiu. Nome de arquivo de
# fora não vira caminho no disco nem linha no banco.
def audit_avatar_path(instance, filename):
    ext = (filename.rsplit('.', 1)[-1].lower() if '.' in filename else 'webp')[:8]
    return f'audit_avatars/{uuid.uuid4().hex}.{ext}'


class AuditActorAvatar(models.Model):
    """Cópia CONGELADA da foto do autor no momento do log. Assim, se a pessoa
    trocar (ou remover) a foto depois, os logs ANTIGOS continuam mostrando a foto
    que ela tinha na época. É COMPARTILHADA por todos os logs feitos com aquela
    mesma foto (dedupe por `source_name` = caminho do arquivo original), então a
    imagem é copiada uma única vez por foto. É removida do banco (com o arquivo)
    quando o ÚLTIMO log que a referencia é apagado — ver audit/retention.py."""
    source_name = models.CharField('Arquivo de origem', max_length=500, unique=True, db_index=True)
    image       = models.ImageField('Foto congelada', upload_to=audit_avatar_path)
    created_at  = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f'AuditActorAvatar<{self.source_name}>'


class AuditLog(models.Model):
    ACTION_CHOICES = [
        ('create', 'Criado'),
        ('update', 'Atualizado'),
        ('delete', 'Apagado'),
        ('restore', 'Restaurado'),
        ('purge', 'Removido definitivamente'),
        ('merge', 'Mesclado'),
        ('download', 'Baixado'),
        # Levar dados PARA FORA do sistema (PDF/CSV/texto de uma lista). É
        # diferente de baixar um arquivo que já existia: aqui o arquivo nasce da
        # exportação, e o que interessa saber depois é quem levou o quê.
        ('export', 'Exportado'),
        ('upload', 'Enviado'),
        ('rename', 'Renomeado'),
        ('share', 'Compartilhado'),
        ('transfer', 'Transferido'),
        ('send', 'Enviado p/ assinatura'),
        ('sign', 'Assinado'),
        ('reopen', 'Voltou p/ edição'),
        ('publish', 'Publicado'),
        ('unpublish', 'Despublicado'),
        ('approve', 'Aprovado'),
        ('invoice', 'Faturado'),
        ('login', 'Login'),
        ('logout', 'Logout'),
        ('view', 'Visitou'),
    ]

    timestamp    = models.DateTimeField('Data/Hora', auto_now_add=True, db_index=True)
    user         = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL,
                                     verbose_name='Usuário', related_name='audit_logs')
    user_display = models.CharField('Usuário', max_length=200, blank=True)
    # Foto do autor CONGELADA no momento do log (não muda se ele trocar a foto depois).
    actor_avatar = models.ForeignKey('AuditActorAvatar', null=True, blank=True,
                                     on_delete=models.SET_NULL, related_name='logs')
    # Origem da ação: 'system' (automática, sem usuário), 'user' (pessoa direto na
    # tela) ou 'csv' (pessoa via importação de planilha). Vazio nos registros
    # antigos — o serializer deriva system/user pela presença de usuário.
    SOURCE_CHOICES = [('system', 'Sistema'), ('user', 'Usuário'), ('csv', 'CSV')]
    source       = models.CharField('Origem', max_length=10, choices=SOURCE_CHOICES, blank=True, default='', db_index=True)
    action       = models.CharField('Ação', max_length=20, choices=ACTION_CHOICES, db_index=True)
    model_name   = models.CharField('Modelo', max_length=100, db_index=True)
    model_label  = models.CharField('Tipo de registro', max_length=100, blank=True)
    object_id    = models.CharField('ID', max_length=50, blank=True)
    object_repr  = models.CharField('Descrição', max_length=500, blank=True)
    changes      = models.JSONField('Alterações', default=dict)
    ip_address   = models.GenericIPAddressField('Endereço IP', null=True, blank=True)

    # Localização do IP (GeoLite2) — preenchida automaticamente ao salvar
    # quando há ip_address. lat/lng do navegador (mais precisos, com
    # consentimento da pessoa) sobrescrevem os do IP quando disponíveis.
    geo_city      = models.CharField('Cidade', max_length=120, blank=True)
    geo_country   = models.CharField('País', max_length=120, blank=True)
    latitude      = models.FloatField('Latitude', null=True, blank=True)
    longitude     = models.FloatField('Longitude', null=True, blank=True)
    geo_precise   = models.BooleanField('Localização precisa (navegador)', default=False)
    geo_address   = models.CharField('Endereço', max_length=500, blank=True)

    class Meta:
        ordering = ['-timestamp']
        verbose_name = 'Log de auditoria'
        indexes = [
            # Histórico por registro (modal "Histórico" do front e drills do log):
            # filtra por model_name + object_id e ordena por -timestamp. object_id
            # não tinha índice nenhum — na maior tabela do sistema, cada consulta
            # varria todas as linhas do model_name.
            models.Index(fields=['model_name', 'object_id', '-timestamp'],
                         name='idx_audit_model_obj_ts'),
        ]

    def __str__(self):
        return f'{self.timestamp:%d/%m/%Y %H:%M} | {self.user_display} | {self.get_action_display()} | {self.model_label}'

    def save(self, *args, **kwargs):
        fill_address = False
        if self.pk is None and self.ip_address and self.latitude is None:
            from .geoip import locate_ip
            geo = locate_ip(self.ip_address)
            if geo:
                self.geo_city = geo['city']
                self.geo_country = geo['country']
                self.latitude = geo['latitude']
                self.longitude = geo['longitude']
                # Nominatim tem limite de 1 req/s — só vale a pena chamar pra
                # login/logout (pontual), nunca pra todo AuditLog criado.
                fill_address = self.action in ('login', 'logout')
        super().save(*args, **kwargs)
        # O endereço legível vem de um serviço EXTERNO (Nominatim, timeout 5 s).
        # Isso não pode segurar o request de login — preenche em segundo plano
        # depois que o log já existe.
        if fill_address:
            self._fill_geo_address_async()

    def _fill_geo_address_async(self):
        """Preenche `geo_address` fora do ciclo da request (thread daemon).

        É um campo COSMÉTICO do log: se a thread morrer num restart, o log
        continua completo (data, usuário, IP, cidade/país e lat/lng vêm do
        GeoLite2 local, já gravados de forma síncrona) — só o endereço legível
        fica vazio. Por isso aqui uma thread basta e não se justifica uma fila
        persistente. O `reverse_geocode` já tem timeout de 5 s, User-Agent
        próprio e engole exceções.
        """
        import threading
        from django.db import transaction
        pk, lat, lng = self.pk, self.latitude, self.longitude

        def _worker():
            from django.db import connection
            try:
                from .geoip import reverse_geocode
                addr = reverse_geocode(lat, lng)
                if addr:
                    AuditLog.objects.filter(pk=pk).update(geo_address=addr)
            except Exception:
                pass  # cosmético: log fica sem endereço legível
            finally:
                # close() e não close_old_connections(): a conexão desta thread
                # é dela e morre com ela. Com CONN_MAX_AGE > 0,
                # close_old_connections() a manteria aberta (ainda "nova") e
                # cada login vazaria uma conexão do Postgres até o GC.
                try:
                    connection.close()
                except Exception:
                    pass

        # on_commit: a thread usa OUTRA conexão. Disparada antes do commit da
        # request, o UPDATE não enxergaria a linha ainda não confirmada e o
        # endereço se perderia em silêncio. (Sem transação aberta, o Django roda
        # o callback na hora.)
        transaction.on_commit(
            lambda: threading.Thread(target=_worker, daemon=True, name='audit-geo').start())
