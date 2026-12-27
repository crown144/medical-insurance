from rest_framework.routers import SimpleRouter

from .catalog import FIELDS
from .views import KnowledgeViewSet

router = SimpleRouter()
router.register(r'(?P<kind>' + '|'.join(FIELDS) + ')', KnowledgeViewSet, basename='knowledge')
urlpatterns = router.urls
