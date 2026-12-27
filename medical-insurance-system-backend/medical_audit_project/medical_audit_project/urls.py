from django.contrib import admin
from django.urls import path, include

from . import sso_views, views
from portal_integration.sso import PortalSsoLoginView

urlpatterns = [
    path('api/sso/login', PortalSsoLoginView.as_view(), name='portal-sso-login'),
    path('admin/', admin.site.urls),
    path('api/user/info', views.user_info, name='user_info'),
    path('api/auth/login', views.auth_login, name='auth_login'),
    path('api/auth/logout', views.auth_logout, name='auth_logout'),
    path('api/sso/exchange', sso_views.sso_exchange, name='sso_exchange'),
    path('api/sso/logout', sso_views.sso_logout, name='sso_logout'),
    path('api/menu/all', views.menu_all, name='menu_all'),
    path('api/auth/codes', views.auth_codes, name='auth_codes'),
    path('api/portal/', include('portal_integration.urls')),
    path('api/audit/', views.audit_detect, name='audit_detect'),
    path('api/knowledge/', include('knowledge.urls')),
    path('api/', include('rules.urls')),
    path('api/', include('tasks.urls')),
    path('api/', include('pricings.urls')),
    path('api/', include('results.urls')),
    path('api/cases/', include('cases.urls')),
    path('api/', include('sql_analysis.urls')),
    path('api/', include('repeat_charging.urls')),
    path('api/', include('feijian.urls')),
    path('api/', include('rule_import.urls')),
]
