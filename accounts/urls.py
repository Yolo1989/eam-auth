# accounts/urls.py
from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .views import (
    UserLoginView,
    TokenRefreshView,
    TenantViewSet,
    PasswordChangeView,
    TenantAdminViewSet,
    UserViewSet,
    UserRegisterView,
    DingTalkLoginView,
    DingTalkCallbackView,
    DingTalkTokenView,
    DingTalkTestAuthView,
    DepartmentLeadersView
)

# 创建路由器并注册视图集
router = DefaultRouter()
router.register(r'tenants', TenantViewSet)
router.register(r'tenant-admins', TenantAdminViewSet)
router.register(r'users', UserViewSet, basename='users-list-api')

urlpatterns = [
    # 认证相关URL
    path('login', UserLoginView.as_view(), name='user-login'),
    path('refresh_token', TokenRefreshView.as_view(), name='token-refresh'),
    # 用户密码修改
    path('change', PasswordChangeView.as_view(), name='change'),
    # 用户注册
    path('register', UserRegisterView.as_view(), name='user-register'),
    # 钉钉登录相关URL
    path('dingtalk/login', DingTalkLoginView.as_view(), name='dingtalk-login'),
    path('dingtalk/callback', DingTalkCallbackView.as_view(), name='dingtalk-callback'),
    path('dingtalk/token', DingTalkTokenView.as_view(), name='dingtalk-token'),
    path('dingtalk/test-auth', DingTalkTestAuthView.as_view(), name='dingtalk-test-auth'),
    # 查询部门领导
    path('department/leaders', DepartmentLeadersView.as_view(), name='department-leaders'),

    # 租户管理API
    path('', include(router.urls)),
]
