from rest_framework import viewsets, filters
from rest_framework.decorators import action
from rest_framework.response import Response

from core.pagination import StandardResultsPagination
from core.search import AccentInsensitiveSearchFilter
from core.soft_delete import SoftDeleteViewSetMixin
from users_api.permissions import RequirePermission

from .models import Training
from .serializers import TrainingSerializer

VIEW_PERMS = ['trainings_view', 'trainings_edit', 'trainings_create']


class TrainingViewSet(SoftDeleteViewSetMixin, viewsets.ModelViewSet):
    """CRUD de treinamentos. Mesmo padrão de fornecedores: soft-delete via
    mixin, paginação padrão, busca acento-insensível."""
    queryset = Training.objects.all()
    serializer_class = TrainingSerializer
    pagination_class = StandardResultsPagination
    filter_backends = [AccentInsensitiveSearchFilter, filters.OrderingFilter]
    search_fields = ['title', 'category', 'speaker']
    ordering_fields = ['title', 'category', 'date', 'order', 'created_at']
    ordering = ['order', '-date']

    def get_permissions(self):
        a = self.action
        if a == 'create':
            return [RequirePermission('trainings_create', 'trainings_edit')()]
        if a in ('update', 'partial_update'):
            return [RequirePermission('trainings_edit')()]
        if a == 'destroy':
            return [RequirePermission('trainings_delete')()]
        if a == 'restore':
            return [RequirePermission('trainings_delete')()]
        if a in ('publish', 'unpublish'):
            return [RequirePermission('trainings_publish', 'trainings_edit')()]
        if a in ('list', 'retrieve'):
            return [RequirePermission(*VIEW_PERMS)()]
        return super().get_permissions()

    def get_queryset(self):
        qs = super().get_queryset().select_related('created_by')
        p = self.request.query_params
        if p.get('category'):
            qs = qs.filter(category__iexact=p['category'].strip())
        if p.get('published') in ('1', 'true', 'True'):
            qs = qs.filter(is_published=True)
        return qs

    def perform_create(self, serializer):
        serializer.save(created_by=self.request.user)

    @action(detail=True, methods=['post'])
    def publish(self, request, pk=None):
        obj = self.get_object()
        obj.is_published = True
        obj.save(update_fields=['is_published', 'updated_at'])
        return Response(TrainingSerializer(obj, context={'request': request}).data)

    @action(detail=True, methods=['post'])
    def unpublish(self, request, pk=None):
        obj = self.get_object()
        obj.is_published = False
        obj.save(update_fields=['is_published', 'updated_at'])
        return Response(TrainingSerializer(obj, context={'request': request}).data)
