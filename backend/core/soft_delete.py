"""Soft-delete reutilizável: nenhum registro de áreas com este mixin é
removido do banco. "Excluir" só marca is_deleted/deleted_at — o item vai
pra aba "Excluídos" da área, de onde só um superusuário pode restaurar ou
remover de vez (purge)."""
from collections import Counter

import time

from django.conf import settings
from django.db import OperationalError, transaction
from django.db.models import ProtectedError
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework import status

from dashboard.jobs import run_job


class SoftDeleteViewSetMixin:
    def get_queryset(self):
        qs = super().get_queryset()
        show_deleted = self.request.query_params.get('deleted') in ('1', 'true', 'True')
        return qs.filter(is_deleted=show_deleted)

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        instance.is_deleted = True
        instance.deleted_at = timezone.now()
        instance.save(update_fields=['is_deleted', 'deleted_at'])
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=True, methods=['post'])
    def restore(self, request, pk=None):
        if not request.user.is_superuser:
            return Response({'error': 'Apenas superusuário pode restaurar.'}, status=403)
        model = self.queryset.model
        # Só faz sentido restaurar algo que está na lixeira.
        instance = get_object_or_404(model, pk=pk, is_deleted=True)
        instance.is_deleted = False
        instance.deleted_at = None
        instance.save(update_fields=['is_deleted', 'deleted_at'])
        return Response(self.get_serializer(instance).data)

    @action(detail=True, methods=['delete'], url_path='purge')
    def purge(self, request, pk=None):
        if not request.user.is_superuser:
            return Response({'error': 'Apenas superusuário pode excluir definitivamente.'}, status=403)
        # Exclusão definitiva é destrutiva e irreversível — só liberada quando
        # explicitamente habilitada no .env (ALLOW_HARD_DELETE), ex.: fase de teste.
        if not getattr(settings, 'ALLOW_HARD_DELETE', False):
            return Response({'error': 'Exclusão definitiva está desabilitada (ALLOW_HARD_DELETE).'}, status=403)
        model = self.queryset.model
        # Purge é o passo final da lixeira: exige que o item já esteja excluído.
        instance = get_object_or_404(model, pk=pk, is_deleted=True)
        try:
            instance.delete()
        except ProtectedError as e:
            # Está amarrado a outros registros (on_delete=PROTECT) — ex.: agência
            # ainda usada em contratos. Mensagem amigável em vez de erro 500.
            by_model = Counter(type(obj) for obj in e.protected_objects)
            partes = [
                f'{n} {(m._meta.verbose_name if n == 1 else m._meta.verbose_name_plural)}'
                for m, n in by_model.items()
            ]
            return Response(
                {'error': 'Não é possível excluir definitivamente: ainda está em uso em '
                          + ', '.join(partes) + '. Remova ou ajuste esses registros antes.'},
                status=status.HTTP_409_CONFLICT)
        return Response(status=status.HTTP_204_NO_CONTENT)

    # ── Ações em massa ────────────────────────────────────────────────────────
    # Excluir/restaurar/apagar centenas de registros demora. Isso rodava no
    # NAVEGADOR, uma chamada por registro: recarregar a página, perder o Wi-Fi
    # ou fechar a aba parava tudo pela metade, e a barra de progresso sumia sem
    # dizer o que havia acontecido. Aqui o trabalho é do servidor: a tela só
    # dispara e acompanha — e, se ela sumir, o trabalho segue.

    # Seção que as telas abertas devem recarregar quando este recurso muda.
    # Bate com o `scope` que a página escuta no WebSocket. Sem isto, o padrão é
    # o rótulo do app (agencies → 'agencies'), que já serve para a maioria.
    ws_scope = None

    ACOES_EM_MASSA = {
        # ação   → (verbo no gerúndio, permissão equivalente para checagem)
        'delete':  ('Excluindo', 'destroy'),
        'purge':   ('Apagando definitivamente', 'purge'),
        'restore': ('Restaurando', 'restore'),
    }

    def _checar_como(self, request, acao_equivalente):
        """Aplica as permissões da ação equivalente (destroy/purge/restore).

        Cada tela define as suas em `get_permissions` por nome de ação; sem
        isto, uma ação nova como `bulk` escaparia dessas regras — e excluir mil
        de uma vez ficaria mais frouxo do que excluir um."""
        original = self.action
        self.action = acao_equivalente
        try:
            for permissao in self.get_permissions():
                if not permissao.has_permission(request, self):
                    self.permission_denied(
                        request, message=getattr(permissao, 'message', None))
        finally:
            self.action = original

    @action(detail=False, methods=['post'], url_path='bulk')
    def bulk(self, request):
        """Dispara a ação em massa como JOB no servidor. Devolve o job_id."""
        acao = (request.data.get('action') or '').strip()
        if acao not in self.ACOES_EM_MASSA:
            return Response({'error': 'Ação inválida.'}, status=400)
        ids = request.data.get('ids')
        if not isinstance(ids, list) or not ids:
            return Response({'error': 'Nenhum registro selecionado.'}, status=400)

        verbo, equivalente = self.ACOES_EM_MASSA[acao]
        self._checar_como(request, equivalente)
        if acao == 'purge' and not getattr(settings, 'ALLOW_HARD_DELETE', False):
            return Response(
                {'error': 'Exclusão definitiva está desabilitada (ALLOW_HARD_DELETE).'},
                status=403)
        if acao in ('purge', 'restore') and not request.user.is_superuser:
            return Response({'error': 'Apenas superusuário pode fazer isso.'}, status=403)

        model = self.queryset.model
        nome = model._meta.verbose_name_plural if len(ids) != 1 else model._meta.verbose_name
        label = f'{verbo} {len(ids)} {nome}'
        usuario = request.user

        def tarefa(progress):
            return self._executar_em_massa(acao, ids, usuario, progress)

        scope = self.ws_scope or model._meta.app_label
        job_id = run_job(f'bulk_{acao}', label, tarefa, scope=scope)
        return Response({'job_id': job_id, 'total': len(ids)}, status=202)

    def _executar_em_massa(self, acao, ids, usuario, progress):
        """Roda a ação item a item, contando quem foi e quem não foi.

        Item a item de propósito: uma falha (um registro em uso, por exemplo)
        não pode derrubar os outros novecentos — e é assim que dá para dizer no
        fim quantos foram e por que os outros não."""
        model = self.queryset.model
        total = len(ids)
        ok = falha = 0
        motivo = ''
        progress(0, total)
        for i, pk in enumerate(ids, start=1):
            try:
                self._com_repique(lambda: self._aplicar_em_um(acao, pk, usuario))
                ok += 1
            except Exception as e:
                falha += 1
                if not motivo:
                    motivo = str(e)
            if i % 10 == 0 or i == total:
                progress(i, total)
        return {'ok': ok, 'fail': falha, 'motivo': motivo}

    @staticmethod
    def _com_repique(fn, tentativas=3, espera=0.25):
        """Repete quando o banco estava ocupado no instante da gravação.

        Não é teimosia: com centenas de gravações seguidas, cada uma disparando
        auditoria e aviso em tempo real, o SQLite às vezes devolve "database is
        locked" por um instante. Sem repetir, o registro entrava na conta dos
        que "não puderam ser excluídos" sem nada de errado com ele — foi o que
        aconteceu com 2 de 400 no teste. Erro de verdade (registro em uso, por
        exemplo) não é repetido: sobe na primeira."""
        for tentativa in range(tentativas):
            try:
                with transaction.atomic():
                    return fn()
            except OperationalError as e:
                passageiro = 'locked' in str(e).lower() or 'deadlock' in str(e).lower()
                if not passageiro or tentativa == tentativas - 1:
                    raise
                time.sleep(espera * (tentativa + 1))

    def _aplicar_em_um(self, acao, pk, usuario):
        model = self.queryset.model
        if acao == 'restore':
            obj = model.objects.filter(pk=pk, is_deleted=True).first()
            if not obj:
                raise ValueError('Registro não está na lixeira.')
            obj.is_deleted = False
            obj.deleted_at = None
            obj.save(update_fields=['is_deleted', 'deleted_at'])
            return
        if acao == 'purge':
            obj = model.objects.filter(pk=pk, is_deleted=True).first()
            if not obj:
                raise ValueError('Registro não está na lixeira.')
            try:
                obj.delete()
            except ProtectedError as e:
                by_model = Counter(type(o) for o in e.protected_objects)
                partes = [
                    f'{n} {(m._meta.verbose_name if n == 1 else m._meta.verbose_name_plural)}'
                    for m, n in by_model.items()
                ]
                raise ValueError(
                    'Não é possível excluir definitivamente: ainda está em uso em '
                    + ', '.join(partes) + '. Remova ou ajuste esses registros antes.')
            return
        # 'delete' → lixeira
        obj = model.objects.filter(pk=pk, is_deleted=False).first()
        if not obj:
            raise ValueError('Registro não encontrado.')
        obj.is_deleted = True
        obj.deleted_at = timezone.now()
        obj.save(update_fields=['is_deleted', 'deleted_at'])
