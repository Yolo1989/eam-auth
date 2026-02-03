import jwt
from django.conf import settings
from django.db import transaction
from rest_framework.views import APIView
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from accounts.models import User, UserOrganization, Organization
from common.common_response import APIResponse
from .models import Agent, DepartmentAgentPermission, UserSessionMapping
from .permissions import check_agent_permission
from .serializers import (
    DepartmentAgentPermissionSerializer,
    AgentPermissionDetailSerializer,
    AgentPermissionSubmitSerializer
)


#TODO 部门权限不需要打开就能选中 yolo
class AgentPermissionSubmitViewAll(APIView):
    """
    只传 agent_id：
    - 自动取当前用户租户下的所有组织(部门)
    - 统一写入默认权限
    """
    permission_classes = []

    def post(self, request):
        # 1) JWT 取 user_id
        auth_header = request.headers.get('Authorization', '')
        if not auth_header.startswith('Bearer '):
            return APIResponse(code=400, msg='无效的授权头')

        token = auth_header.split(' ')[1]
        try:
            payload = jwt.decode(token, settings.SECRET_KEY, algorithms=['HS256'])
            user_id = payload.get('user_id')
            if not user_id:
                return APIResponse(code=400, msg='无效的授权头')
        except Exception:
            return APIResponse(code=400, msg='无效的授权头')

        # 2) 只要 agent_id
        agent_id = request.data.get('agent_id')
        if not agent_id:
            return APIResponse(code=400, msg='参数错误', data={'agent_id': 'required'})

        try:
            user = User.objects.get(id=user_id)

            with transaction.atomic():
                agent, created = Agent.objects.update_or_create(
                    agent_id=agent_id,
                    defaults={'creator': user}
                )

                # 3) 取租户下组织（如果只要叶子节点，打开 is_leaf=True）
                org_qs = Organization.objects.filter(tenant_id=user.tenant_id)
                # org_qs = org_qs.filter(is_leaf=True)  # ✅ 若你们只认最低级部门就用这行

                dept_ids = list(org_qs.values_list('id', flat=True))

                # 4) 删旧写新（批量）
                DepartmentAgentPermission.objects.filter(agent=agent).delete()

                # 默认权限：全量部门都能看
                default_can_view = True
                default_can_edit = False
                default_can_delete = False
                default_can_upload = False

                objs = [
                    DepartmentAgentPermission(
                        agent=agent,
                        department_id=dept_id,
                        can_view=default_can_view,
                        can_edit=default_can_edit,
                        can_delete=default_can_delete,
                        can_upload=default_can_upload,
                    )
                    for dept_id in dept_ids
                ]
                if objs:
                    DepartmentAgentPermission.objects.bulk_create(objs, batch_size=1000)

                return APIResponse(code=200, msg='已给全量部门授予默认权限', data={
                    'agent_id': agent_id,
                    'user_id': user_id,
                    'created': created,
                    'dept_count': len(objs),
                    'default': {
                        'can_view': default_can_view,
                        'can_edit': default_can_edit,
                        'can_delete': default_can_delete,
                        'can_upload': default_can_upload,
                    }
                })

        except User.DoesNotExist:
            return APIResponse(code=404, msg='找不到用户信息')
        except Exception as e:
            return APIResponse(code=500, msg=f'服务器内部错误: {str(e)}')

class AgentPermissionSubmitView(APIView):
    """
    Agent回调接口(简化版)
    接收：用户ID、AgentID和部门权限信息
    支持：创建、更新Agent权限
    """
    permission_classes = []  # 内部接口，不需要身份验证

    def post(self, request):
        auth_header = request.headers.get('Authorization', '')

        if not auth_header.startswith('Bearer '):
            return APIResponse(msg='无效的授权头', code=400)
        token = auth_header.split(' ')[1]

        try:
            # 解析JWT令牌
            payload = jwt.decode(token, settings.SECRET_KEY, algorithms=['HS256'])
            user_id = payload.get('user_id')

            if not user_id:
                return APIResponse(msg='无效的授权头', code=400)
        except:
            return APIResponse(msg='无效的授权头', code=400)

        serializer = AgentPermissionSubmitSerializer(data=request.data)
        if not serializer.is_valid():
            return APIResponse(code=400, msg="参数错误", data=serializer.errors)

        # 从验证后的数据中获取信息
        agent_id = serializer.validated_data['agent_id']

        # 获取部门权限信息
        department_permissions = serializer.validated_data.get('department_permissions', [])

        try:
            # 查找用户
            user = User.objects.get(id=user_id)

            with transaction.atomic():
                # 创建或更新Agent
                agent, created = Agent.objects.update_or_create(
                    agent_id=agent_id,
                    defaults={
                        'creator': user
                    }
                )

                # 更新部门权限
                if department_permissions:
                    # 先删除已有权限
                    DepartmentAgentPermission.objects.filter(agent=agent).delete()

                    # 添加新权限
                    for perm_data in department_permissions:
                        department_id = perm_data.get('department')
                        can_view = perm_data.get('can_view', True)
                        can_edit = perm_data.get('can_edit', False)
                        can_delete = perm_data.get('can_delete', False)
                        can_upload = perm_data.get('can_upload', False)

                        # 确保权限设置合理
                        if not can_view:
                            can_edit = False
                            can_delete = False
                            can_upload = False

                        DepartmentAgentPermission.objects.update_or_create(
                            agent_id=agent.id,
                            department_id=department_id,
                            defaults={
                                'can_view': can_view,
                                'can_edit': can_edit,
                                'can_delete': can_delete,
                                'can_upload': can_upload
                            }
                        )

                return APIResponse(code=200, msg='Agent权限设置已保存', data={
                    "agent_id": agent_id,
                    "user_id": user_id,
                    "created": created
                })

        except User.DoesNotExist:
            return APIResponse(code=404, msg='找不到用户信息')
        except Exception as e:
            return APIResponse(code=500, msg=f'服务器内部错误: {str(e)}')


class AgentPermissionDetailView(APIView):
    """
    Agent回调接口(简化版)
    接收：AgentID
    支持：查询Agent权限
    """
    permission_classes = []  # 内部接口，不需要身份验证

    def post(self, request):
        serializer = AgentPermissionDetailSerializer(data=request.data)
        if not serializer.is_valid():
            return APIResponse(code=400, msg="参数错误", data=serializer.errors)

        # 从验证后的数据中获取信息
        agent_id = serializer.validated_data['agent_id']

        try:
            agent = Agent.objects.get(agent_id=agent_id)

            query_result = DepartmentAgentPermission.objects.filter(agent_id=agent.id).all()

            data = DepartmentAgentPermissionSerializer(query_result, many=True)
            return APIResponse(code=200, msg='', data=data.data)
        except Agent.DoesNotExist:
            return APIResponse(code=404, msg='找不到Agent信息')
        except Exception as e:
            return APIResponse(code=500, msg=f'服务器内部错误: {str(e)}')


class AgentAuthView(APIView):
    """
    Agent鉴权接口 - 判断用户是否有权限访问Agent
    """
    permission_classes = []  # 鉴权接口，不需要身份验证

    def post(self, request):
        # 获取授权头
        auth_header = request.headers.get('Authorization', '')

        if not auth_header.startswith('Bearer '):
            return APIResponse(code=400, msg='无效的授权头')

        token = auth_header.split(' ')[1]

        try:
            # 解析JWT令牌
            payload = jwt.decode(token, settings.SECRET_KEY, algorithms=['HS256'])
            user_id = payload.get('user_id')

            if not user_id:
                return APIResponse(code=400, msg='无效的授权头')

            # 从请求路径和方法中提取Agent ID和操作类型
            original_uri = request.headers.get('X-Original-URI', '')

            agent_id = self._extract_agent_id(original_uri)
            permission_type = self._map_method_to_permission(original_uri)

            # 对于特殊API路径，不需要Agent ID进行鉴权，直接基于URL判断权限类型
            if agent_id == "_API_NEEDS_BODY_AUTH_":
                # 在网关层只需要验证用户身份和判断操作类型
                return APIResponse(code=200, msg='已验证身份', data={
                    "user_id": user_id,
                    "permission_type": permission_type
                })

            # 如果没有Agent ID，则只做身份验证
            if not agent_id:
                return APIResponse(code=200, msg='已验证身份', data={"user_id": user_id})

            # 检查Agent权限，使用permissions.py中已有的函数
            permission = check_agent_permission(user_id, agent_id, permission_type)

            if not permission.get('has_permission', False):
                error_msg = permission.get('error', f'无权进行此操作: {permission_type}')
                return APIResponse(code=403, msg=error_msg)

            response = APIResponse(code=200, msg='已验证身份', data={
                "user_id": user_id,
                "agent_id": agent_id,
                "permission_type": permission_type,
                "can_view": permission_type == 'view' and permission.get('has_permission', False),
                "can_edit": permission_type == 'edit' and permission.get('has_permission', False),
                "can_delete": permission_type == 'delete' and permission.get('has_permission', False),
                "can_upload": permission_type == 'upload' and permission.get('has_permission', False),
                "reason": permission.get('permission_type', '')
            })

            # 设置响应头，传递给上游服务
            response['X-User-ID'] = str(user_id)
            response['X-Agent-ID'] = agent_id
            response['X-Permission-Type'] = permission_type
            response['X-Can-View'] = 'true' if permission_type == 'view' and permission.get(
                'has_permission') else 'false'
            response['X-Can-Edit'] = 'true' if permission_type == 'edit' and permission.get(
                'has_permission') else 'false'
            response['X-Can-Delete'] = 'true' if permission_type == 'delete' and permission.get(
                'has_permission') else 'false'
            response['X-Can-Upload'] = 'true' if permission_type == 'upload' and permission.get(
                'has_permission') else 'false'

            return response

        except jwt.ExpiredSignatureError:
            return APIResponse(code=401, msg='令牌已过期')
        except jwt.InvalidTokenError:
            return APIResponse(code=401, msg='令牌无效')
        except Exception as e:
            return APIResponse(code=500, msg=f'服务器内部错误: {str(e)}')

    def _extract_agent_id(self, uri):
        """从URI中提取Agent ID"""
        import re

        # 添加新的API路径模式
        patterns = [
            r'/api/agent/([^/&?]+)',
            r'/api/agents/([^/&?]+)',
            # 支持以参数形式传递Agent ID的通用模式
            r'[?&]agent=([^&]+)',
            r'[?&]agent_id=([^&]+)'
        ]

        for pattern in patterns:
            match = re.search(pattern, uri)
            if match:
                return match.group(1)

        return None

    def _map_method_to_permission(self, uri):
        """根据HTTP方法和URI映射到权限类型"""
        # 按API路径直接映射权限
        if '/api/agent/create' in uri or '/api/agent/update' in uri:
            return 'edit'

        if '/api/agent/delete' in uri:
            return 'delete'

        if '/api/agent/upload' in uri:
            return 'upload'

        # 默认为查看权限
        return 'view'


class UserAgentPermissionView(APIView):
    """用户Agent权限查询接口"""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        """获取当前用户有权限的所有Agent及对应权限"""
        user = request.user

        # 1. 获取用户所在组织及其最低一级组织
        user_orgs = UserOrganization.objects.filter(user=user).select_related('organization')
        lowest_org_ids = set()
        for user_org in user_orgs:
            org = user_org.organization
            # 检查该组织是否为最低一级组织（没有子组织）
            if not Organization.objects.filter(parent=org).exists():
                lowest_org_ids.add(org.id)

        # 如果用户没有最低一级组织，则返回空列表
        if not lowest_org_ids:
            return APIResponse(code=200, msg='获取成功', data=[])

        # 2. 用户创建的Agent - 拥有所有权限
        created_agents = Agent.objects.filter(creator=user)
        created_permissions = [
            {
                'agent_id': agent.agent_id,
                'can_view': True,
                'can_edit': True,
                'can_delete': True,
                'can_upload': True,
                'reason': 'creator'
            } for agent in created_agents
        ]

        # 3. 用户通过最低一级组织权限可访问的Agent
        dept_perms = DepartmentAgentPermission.objects.filter(
            department_id__in=lowest_org_ids,
            can_view=True  # 只查询有查看权限的Agent
        ).select_related('agent')

        dept_permissions = []
        for perm in dept_perms:
            dept_permissions.append({
                'agent_id': perm.agent.agent_id,
                'can_view': perm.can_view,
                'can_edit': perm.can_edit,
                'can_delete': perm.can_delete,
                'can_upload': perm.can_upload,
                'reason': f'department_{perm.department_id}'
            })

        # 4. 管理员可访问所有
        admin_permissions = []
        if user.is_tenant_admin:
            # 获取用户租户下的所有Agent（除了自己创建的）
            tenant_id = user.tenant_id
            creator_ids = User.objects.filter(tenant_id=tenant_id).values_list('id', flat=True)
            admin_agents = Agent.objects.filter(
                creator_id__in=creator_ids
            ).exclude(creator=user)
            admin_permissions = [
                {
                    'agent_id': agent.agent_id,
                    'can_view': True,
                    'can_edit': True,
                    'can_delete': True,
                    'can_upload': True,
                    'reason': 'tenant_admin'
                } for agent in admin_agents
            ]

        # 5. 合并所有权限，同一Agent取最高权限
        all_permissions = created_permissions + dept_permissions + admin_permissions
        merged_permissions = {}
        for perm in all_permissions:
            agent_id = perm['agent_id']
            if agent_id not in merged_permissions:
                merged_permissions[agent_id] = perm
            else:
                # 更新权限，取最高权限
                existing = merged_permissions[agent_id]
                existing['can_view'] = existing['can_view'] or perm['can_view']
                existing['can_edit'] = existing['can_edit'] or perm['can_edit']
                existing['can_delete'] = existing['can_delete'] or perm['can_delete']
                existing['can_upload'] = existing['can_upload'] or perm['can_upload']
                # 更新原因
                if existing['reason'] != 'creator' and existing['reason'] != 'tenant_admin':
                    if perm['reason'] == 'creator' or perm['reason'] == 'tenant_admin':
                        existing['reason'] = perm['reason']

        return APIResponse(code=200, msg='获取成功', data=list(merged_permissions.values()))


class UserSessionListView(APIView):
    """用户会话列表查询接口"""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        """获取当前用户的所有会话"""
        user = request.user

        # 查询用户的所有会话
        user_sessions = UserSessionMapping.objects.filter(user=user).order_by('-created_at')
        
        # 构建响应数据
        sessions_data = []
        for session in user_sessions:
            sessions_data.append({
                'session_id': session.session_id,
                'agent_id': session.agent_id,
                'setting_id': session.setting_id,
                'title': session.title or f"会话 {session.session_id}",
                'created_at': session.created_at.strftime('%Y-%m-%d %H:%M:%S'),
                'updated_at': session.updated_at.strftime('%Y-%m-%d %H:%M:%S')
            })
        
        return APIResponse(code=200, msg='获取成功', data=sessions_data)
