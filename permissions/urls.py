from os.path import basename

from django.urls import path, include
from rest_framework.routers import DefaultRouter

from .knowledge_views import KnowledgePermissionSubmitView, KnowledgePermissionDetailView
from .agent_views import AgentPermissionSubmitView, AgentPermissionDetailView, AgentAuthView, UserAgentPermissionView, UserSessionListView,AgentPermissionSubmitViewAll
from .views import (KnowledgeAuthView, RoleViewSet, PermissionViewSet, RolePermissionView, UserRoleView, BatchUserRoleView, UserRolesAndPermissionsView,
                    UserKnowledgePermissionView, OrganizationViewSet, UserOrganizationViewSet
                    )

router = DefaultRouter()
router.register(r'organizations', OrganizationViewSet, basename='organization')
router.register(r'user-organizations', UserOrganizationViewSet, basename='user-organization')

# 角色管理
router.register(r'roles', RoleViewSet, basename='role')
# 权限管理
router.register(r'permissions', PermissionViewSet, basename='permission')

urlpatterns = [
    path('', include(router.urls)),
    # 用户角色绑定
    path('user-roles/', UserRoleView.as_view(), name='user-roles'),
    # 批量给用户分配角色
    path('batch-user-roles/', BatchUserRoleView.as_view(), name='batch-user-roles'),
    # 角色权限绑定
    path('role-permissions/', RolePermissionView.as_view(), name='role-permissions'),
    # 查询用户角色权限
    path('user/roles-permissions/', UserRolesAndPermissionsView.as_view(), name='user-roles-permissions'),
    path('auth/', KnowledgeAuthView.as_view(), name='knowledge-auth'),
    path('permission/knowledge/submit', KnowledgePermissionSubmitView.as_view(), name='knowledge-permission-submit'),
    path('permission/knowledge/query', KnowledgePermissionDetailView.as_view(), name='knowledge-permission-query'),
    path('user-permissions/', UserKnowledgePermissionView.as_view(), name='user-knowledge-permissions'),
    
    # Agent相关路由
    path('agent/auth/', AgentAuthView.as_view(), name='agent-auth'),
    path('permission/agent/submit', AgentPermissionSubmitView.as_view(), name='agent-permission-submit'),
    path('permission/agent/submit_all', AgentPermissionSubmitViewAll.as_view(), name='agent-permission-submit-all'),
    path('permission/agent/query', AgentPermissionDetailView.as_view(), name='agent-permission-query'),
    path('user-agent-permissions/', UserAgentPermissionView.as_view(), name='user-agent-permissions'),
    # 会话相关路由
    path('user-sessions/', UserSessionListView.as_view(), name='user-sessions'),
]
