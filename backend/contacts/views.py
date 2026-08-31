from rest_framework import viewsets, filters

from core.pagination import StandardResultsPagination
from core.search import AccentInsensitiveSearchFilter
from core.soft_delete import SoftDeleteViewSetMixin
from users_api.permissions import RequirePermission

from .models import ContactDepartment, ContactPerson
from .serializers import ContactDepartmentSerializer, ContactPersonSerializer

VIEW_PERMS = ['contacts_view', 'contacts_edit', 'contacts_create']


class ContactDepartmentViewSet(SoftDeleteViewSetMixin, viewsets.ModelViewSet):
    """CRUD dos departamentos da página pública /contato. Mesmo padrão de
    Treinamentos: soft-delete via mixin, busca acento-insensível."""
    queryset = ContactDepartment.objects.all()
    serializer_class = ContactDepartmentSerializer
    pagination_class = StandardResultsPagination
    filter_backends = [AccentInsensitiveSearchFilter, filters.OrderingFilter]
    search_fields = ['name']
    ordering_fields = ['name', 'order', 'created_at']
    ordering = ['order', 'name']

    def get_permissions(self):
        a = self.action
        if a == 'create':
            return [RequirePermission('contacts_create', 'contacts_edit')()]
        if a in ('update', 'partial_update'):
            return [RequirePermission('contacts_edit')()]
        if a in ('destroy', 'restore'):
            return [RequirePermission('contacts_delete')()]
        if a in ('list', 'retrieve'):
            return [RequirePermission(*VIEW_PERMS)()]
        return super().get_permissions()

    def perform_create(self, serializer):
        serializer.save(created_by=self.request.user)


class ContactPersonViewSet(SoftDeleteViewSetMixin, viewsets.ModelViewSet):
    """CRUD das pessoas de contato, dentro de um departamento."""
    queryset = ContactPerson.objects.all()
    serializer_class = ContactPersonSerializer
    pagination_class = StandardResultsPagination
    filter_backends = [AccentInsensitiveSearchFilter, filters.OrderingFilter]
    search_fields = ['name', 'role', 'email']
    ordering_fields = ['name', 'order', 'created_at']
    ordering = ['order', 'name']

    def get_permissions(self):
        a = self.action
        if a == 'create':
            return [RequirePermission('contacts_create', 'contacts_edit')()]
        if a in ('update', 'partial_update'):
            return [RequirePermission('contacts_edit')()]
        if a in ('destroy', 'restore'):
            return [RequirePermission('contacts_delete')()]
        if a in ('list', 'retrieve'):
            return [RequirePermission(*VIEW_PERMS)()]
        return super().get_permissions()

    def get_queryset(self):
        qs = super().get_queryset().select_related('department', 'created_by')
        dep = self.request.query_params.get('department')
        if dep:
            qs = qs.filter(department_id=dep)
        return qs

    def perform_create(self, serializer):
        serializer.save(created_by=self.request.user)
