# flowy/urls.py
from django.contrib import admin
from django.urls import path, include
from rest_framework.documentation import include_docs_urls
from proxybackend.proxy_view import FlowyProxyView

urlpatterns = [
    path('admin/', admin.site.urls),

    # API路由
    path('api/v1/', include('accounts.urls')),
    path('api/v1/', include('permissions.urls')),
    path('api/v1/', include('knowledge_proxy.urls')),
    path('api/v1/<path:path>', FlowyProxyView.as_view()),
]
