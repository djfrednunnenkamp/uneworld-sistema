from rest_framework.routers import DefaultRouter

from .views import ContactDepartmentViewSet, ContactPersonViewSet

router = DefaultRouter()
router.register('people', ContactPersonViewSet, basename='contactperson')       # antes do root
router.register('departments', ContactDepartmentViewSet, basename='contactdepartment')

urlpatterns = router.urls
