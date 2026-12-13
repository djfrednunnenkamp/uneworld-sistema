from rest_framework import viewsets, filters
from rest_framework.response import Response

from core.pagination import StandardResultsPagination
from core.search import AccentInsensitiveSearchFilter
from core.soft_delete import SoftDeleteViewSetMixin
from users_api.permissions import RequirePermission

from .models import ContactDepartment, ContactPerson
from .serializers import ContactDepartmentSerializer, ContactPersonSerializer

VIEW_PERMS = ['contacts_view', 'contacts_edit', 'contacts_create']


class ContactDepartmentViewSet(SoftDeleteViewSetMixin, viewsets.ModelViewSet):
    """Os departamentos da página pública /contato.

    ===== A FONTE MUDOU EM 10/09/2026 =====
    Com `?para=site`, que é como o site pede, a resposta é montada a partir dos
    USUÁRIOS — grupo (`ConfigTeam`), cargo, foto e o "aparece no site" saem do
    cadastro de cada pessoa. Ver `equipe_do_site.py`.

    As tabelas antigas (`ContactDepartment` / `ContactPerson`) continuam aqui e
    intactas: elas guardam o histórico de quem cadastrou o quê, e o CRUD segue
    respondendo para quem tiver a permissão. O que saiu foi a TELA — a
    duplicação da pessoa, que era a queixa. Nada foi apagado.
    """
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

    def list(self, request, *args, **kwargs):
        """`?para=site` devolve a equipe montada dos usuários.

        Sem o parâmetro, a listagem antiga continua — é o que responde a quem
        consulta o histórico do cadastro anterior. Sem paginação no caminho do
        site: a resposta é a página inteira de contato, e o site sempre a leu
        assim (uma lista, não um envelope com `results`).
        """
        if request.query_params.get('para') == 'site':
            from .equipe_do_site import equipe_por_grupo
            return Response(equipe_por_grupo())
        return super().list(request, *args, **kwargs)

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
