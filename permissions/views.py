from django.db.migrations import serializer
from rest_framework import viewsets, serializers, permissions
from rest_framework.views import APIView
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from common.common_response import APIResponse
from django.db import transaction, models
from django.conf import settings
from django.core.cache import cache
from functools import wraps
import jwt
import re
import json
from accounts.models import User, UserOrganization, Organization
from .models import Knowledge, DepartmentPermission, Role, Permission, RolePermission, UserRole, OrganizationRole
from .serializers import (
    RoleSerializer, PermissionSerializer,
    KnowledgeSerializer, KnowledgeDetailSerializer,
    KnowledgeCallbackSerializer, DepartmentPermissionSerializer, RoleWithPermissionsSerializer,
    DepartmentPermissionDataSerializer, OrganizationSerializer, UserSerializer, UserOrganizationSerializer,
    UserRolesAndPermissionsSerializer, RolePermissionSerializer
)
from .permissions import check_knowledge_permission
from django.shortcuts import get_object_or_404


def get_all_user_ids_by_org_id(org_id: int, include_children=True):
    """
    根据组织ID获取该组织及其子组织的所有用户id的列表
    """
    try:
        org = Organization.objects.get(id=org_id)
    except Organization.DoesNotExist:
        return User.objects.none()

    # 获取该组织及所有子组织ID
    org_ids = [org.id]
    if include_children:
        print(f"子组织的ids信息：{org.get_all_children_ids()}")
        org_ids += org.get_all_children_ids()

    user_ids = (
        UserOrganization.objects
        .filter(organization_id__in=org_ids)
        .values_list('user_id', flat=True)
        .distinct()
    )
    print(f"用户的ids信息：{user_ids}")
    return user_ids


def cache_response(timeout=300):
    """缓存装饰器"""

    def decorator(func):
        @wraps(func)
        def wrapper(view_instance, request, *args, **kwargs):
            # 生成缓存key
            cache_key = f"{request.user.id}:{request.path}:{request.method}"

            # 尝试从缓存获取数据
            cached_data = cache.get(cache_key)
            if cached_data:
                return APIResponse(**json.loads(cached_data))

            # 执行原始视图函数
            response = func(view_instance, request, *args, **kwargs)

            # 缓存响应数据
            if response.status_code == 200:
                cache_data = {
                    'code': response.data.get('code'),
                    'msg': response.data.get('msg'),
                    'data': response.data.get('data')
                }
                cache.set(cache_key, json.dumps(cache_data), timeout)

            return response

        return wrapper

    return decorator


def clear_knowledge_cache(user_id, knowledge_id=None):
    """清除知识库相关缓存"""
    if knowledge_id:
        # 清除特定知识库的缓存
        pattern = f"{user_id}:*/knowledge*/{knowledge_id}*"
    else:
        # 清除用户所有知识库相关的缓存
        pattern = f"{user_id}:*/knowledge*"

    keys = cache.keys(pattern)
    if keys:
        cache.delete_many(keys)


def clear_organization_cache(org_id=None, tenant_id=None):
    """清除组织相关缓存
    
    Args:
        org_id: 组织ID。如果指定，则只清除该组织相关缓存
        tenant_id: 租户ID。如果指定，则清除该租户下所有组织缓存
    """
    patterns = []

    # 清除特定组织的缓存
    if org_id:
        # 清除该组织的直接用户数缓存
        direct_count_key = f"org_direct_users:{org_id}"
        cache.delete(direct_count_key)

        # 清除该组织的总用户数缓存
        total_count_key = f"org_total_users:{org_id}"
        cache.delete(total_count_key)

        # 清除该组织的用户列表缓存
        patterns.append(f"org_users:{org_id}:*")

        # 清除该组织的子组织ID缓存
        patterns.append(f"org_{org_id}_children_ids")
        patterns.append(f"org_{org_id}_parent_ids")

        # 清除包含该组织的用户ID缓存
        patterns.append(f"org_user_ids:{org_id}:*")

        # 可能受影响的父组织
        # 注意：理想情况下应该找到这个组织的所有父级组织并清除它们的缓存
        # 这里简化处理，通过清除与该租户相关的组织列表缓存来实现
        if tenant_id:
            patterns.append(f"org_list:{tenant_id}:*")

    # 清除租户下所有组织缓存
    elif tenant_id:
        # 确保清除所有可能的pid值对应的缓存 
        patterns.append(f"org_list:{tenant_id}:*")
        patterns.append("org_direct_users:*")
        patterns.append("org_total_users:*")
        patterns.append("org_users:*")
        patterns.append("org_*_children_ids")
        patterns.append("org_*_parent_ids")
        patterns.append("org_user_ids:*")

    # 执行清除
    for pattern in patterns:
        keys = cache.keys(pattern)
        if keys:
            cache.delete_many(keys)


class IsAdminOrSuperUser(permissions.BasePermission):
    """
    只允许管理员或超级用户执行操作
    """

    def has_permission(self, request, view):
        # 判断用户是否为管理员或超级用户
        return request.user and (request.user.is_staff or request.user.is_superuser)


class RoleViewSet(viewsets.ModelViewSet):
    """角色视图集 - 支持增删改查"""
    queryset = Role.objects.all() # 所有角色
    # serializer_class = RoleSerializer

    def get_permissions(self):
        """
        根据不同的操作设置不同的权限
        - list 操作：只需要认证
        - 其他操作：需要是管理员或超级用户
        """
        if self.action == 'list':
            permission_classes = [IsAuthenticated]
        else:
            permission_classes = [IsAuthenticated, IsAdminOrSuperUser]
        return [permission() for permission in permission_classes]

    def get_serializer_class(self):
        if self.action in ['create', 'update', 'partial_update']:
            return RoleWithPermissionsSerializer
        return RoleSerializer

    def get_queryset(self):
        """
        限制只能看到当前租户的角色（防止越权）
        """
        # 按租户过滤
        tenant = self.request.user.tenant
        return Role.objects.filter(tenant=tenant)

    def perform_create(self, serializer):
        """
        创建角色时，自动把当前用户的租户写入角色表，防止伪造
        """
        serializer.save(tenant=self.request.user.tenant)

    def create(self, request, *args, **kwargs):
        tenant = request.user.tenant
        name = request.data.get("name")

        if Role.objects.filter(tenant=tenant, name=name).exists():
            return APIResponse(code=400, msg="该租户下已存在同名角色")

        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        self.perform_create(serializer)

        return APIResponse(code=201, msg="角色创建成功", data=serializer.data)

    def update(self, request, *args, **kwargs):
        partial = kwargs.pop('partial', False)
        instance = self.get_object()
        name = request.data.get("name")
        if name and Role.objects.filter(tenant=request.user.tenant, name=name).exclude(id=instance.id).exists():
            return APIResponse(code=400, msg="该租户下已存在同名角色")

        serializer = self.get_serializer(instance, data=request.data, partial=partial)
        serializer.is_valid(raise_exception=True)
        self.perform_update(serializer)
        return APIResponse(code=200, msg="角色更新成功", data=serializer.data)

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        self.perform_destroy(instance)
        return APIResponse(code=200, msg="角色删除成功")

    def retrieve(self, request, *args, **kwargs):
        instance = self.get_object()
        serializer = self.get_serializer(instance)
        return APIResponse(code=200, data=serializer.data)

    def list(self, request, *args, **kwargs):
        queryset = self.filter_queryset(self.get_queryset())
        serializer = self.get_serializer(queryset, many=True)

        return APIResponse(code=200, data=serializer.data, msg="角色列表查询成功")

class PermissionViewSet(viewsets.ModelViewSet):
    """权限视图集 - 支持增删改查"""
    queryset = Permission.objects.all()
    serializer_class = PermissionSerializer

    def get_permissions(self):
        """
        根据不同的操作设置不同的权限
        - list 操作：只需要认证
        - 其他操作：需要是管理员或超级用户
        """
        if self.action == 'list':
            permission_classes = [IsAuthenticated]
        else:
            permission_classes = [IsAuthenticated, IsAdminOrSuperUser]
        return [permission() for permission in permission_classes]


class OrganizationViewSet(viewsets.ModelViewSet):
    """组织机构视图集 - 支持增删改查"""
    serializer_class = OrganizationSerializer
    pagination_class = None

    def get_permissions(self):
        """
        根据不同的操作设置不同的权限
        - list/users 操作：只需要认证
        - 其他操作：需要是管理员或超级用户
        """
        if self.action == 'list':
            permission_classes = [IsAuthenticated]
        else:
            permission_classes = [IsAuthenticated, IsAdminOrSuperUser]
        return [permission() for permission in permission_classes]

    def get_queryset(self):
        """获取当前用户所在租户的所有组织"""
        user = self.request.user
        return Organization.objects.filter(tenant=user.tenant)

    def list(self, request, *args, **kwargs):
        # 从请求体中获取 pid 参数
        pid = request.GET.get('pid', None)
        include_user_count = request.GET.get('include_user_count', 'true').lower() == 'true'
        include_children_count = request.GET.get('include_children_count', 'true').lower() == 'true'  # 默认为true
        use_cache = request.GET.get('use_cache', 'true').lower() == 'true'  # 是否使用缓存，默认使用

        # 从缓存获取数据
        if use_cache:
            tenant_id = request.user.tenant_id
            # 确保缓存键包含所有查询参数，并对pid进行标准化处理
            pid_value = str(pid) if pid is not None else "None"
            cache_key = f"org_list:{tenant_id}:pid={pid_value}:user_count={include_user_count}:children={include_children_count}"
            cached_data = cache.get(cache_key)
            if cached_data:
                return APIResponse(code=200, msg="获取组织机构列表成功", data=cached_data)

        # 获取基础查询集
        queryset = self.filter_queryset(self.get_queryset())

        # 根据 pid 的值进行过滤
        if pid is None or pid == "0" or pid == 0:
            # 如果 pid 是 None，则查询 pid 为 0 或 null 的数据
            queryset = queryset.filter(parent_id__isnull=True) | queryset.filter(parent_id=0)
        else:
            # 否则，查询 pid 等于传入值的数据
            queryset = queryset.filter(parent_id=pid)

        # 序列化数据
        serializer = self.get_serializer(queryset, many=True)
        data = serializer.data

        if include_user_count:
            # 高效获取用户数量，优先使用缓存
            org_ids = [org['id'] for org in data]

            # 1. 获取组织直接用户数
            user_counts = {}
            for org_id in org_ids:
                # 尝试从缓存获取
                direct_count_key = f"org_direct_users:{org_id}"
                direct_count = cache.get(direct_count_key)

                if direct_count is None:
                    # 缓存未命中，从数据库获取
                    direct_count = UserOrganization.objects.filter(organization_id=org_id).count()
                    # 缓存结果，不设置过期时间，依靠数据变更时主动清除
                    cache.set(direct_count_key, direct_count, None)

                user_counts[org_id] = direct_count

            # 为每个组织添加用户数量
            for org_data in data:
                org_id = org_data['id']
                org_data['users_count'] = user_counts.get(org_id, 0)

            # 如果需要包括子组织的用户数量
            if include_children_count:
                for org_data in data:
                    org_id = org_data['id']

                    # 尝试从缓存获取总用户数
                    total_count_key = f"org_total_users:{org_id}"
                    total_count = cache.get(total_count_key)

                    if total_count is None:
                        # 缓存未命中，需要计算
                        org = Organization.objects.get(id=org_id)
                        # 允许使用缓存获取子组织ID
                        child_org_ids = org.get_all_children_ids(use_cache=True)

                        # 计算子组织用户数量
                        if child_org_ids:
                            all_org_ids = [org_id] + child_org_ids
                            total_count = UserOrganization.objects.filter(
                                organization_id__in=all_org_ids
                            ).values('user_id').distinct().count()
                        else:
                            total_count = org_data['users_count']

                        # 缓存结果，不设置过期时间，依靠数据变更时主动清除
                        cache.set(total_count_key, total_count, None)

                    org_data['total_users_count'] = total_count

        # 缓存整个响应结果，不设置过期时间，依靠数据变更时主动清除
        if use_cache:
            # 使用前面同样的逻辑构建缓存键，确保一致性
            pid_value = str(pid) if pid is not None else "None"
            cache_key = f"org_list:{tenant_id}:pid={pid_value}:user_count={include_user_count}:children={include_children_count}"
            cache.set(cache_key, data, None)

        # 返回响应
        return APIResponse(code=200, msg="获取组织机构列表成功", data=data)

    def create(self, request, *args, **kwargs):
        """创建组织机构"""
        # 添加当前用户租户信息
        request.data['tenant'] = request.user.tenant_id
        print("租户id", request.user.tenant_id)

        # 检查父组织是否存在
        parent_id = request.data.get('parent')
        if parent_id:
            try:
                parent_org = Organization.objects.get(id=parent_id, tenant=request.user.tenant_id)
                request.data['parent_code'] = parent_org.org_code
            except Organization.DoesNotExist:
                return APIResponse(code=400, msg="父组织不存在")

        serializer = self.get_serializer(data=request.data)
        print("请求体", request.data)
        serializer.is_valid(raise_exception=True)
        self.perform_create(serializer)

        # 如果有父组织，更新父组织的叶子节点状态
        if parent_id:
            parent_org.is_leaf = False
            parent_org.save()

            # 清除父组织缓存
            clear_organization_cache(org_id=parent_id, tenant_id=request.user.tenant_id)

        # 清除组织列表缓存
        clear_organization_cache(tenant_id=request.user.tenant_id)

        return APIResponse(code=201, msg="创建组织机构成功", data=serializer.data)

    def update(self, request, *args, **kwargs):
        """更新组织机构"""
        partial = kwargs.pop('partial', False)
        instance = self.get_object()

        # 检查是否尝试修改租户
        if 'tenant' in request.data and int(request.data['tenant']) != instance.tenant.id:
            return APIResponse(code=400, msg="不允许修改组织所属租户")

        # 检查父组织是否存在
        parent_id = request.data.get('parent')
        if parent_id and parent_id != instance.parent_id:
            try:
                parent_org = Organization.objects.get(id=parent_id, tenant=request.user.tenant)
                request.data['parent_code'] = parent_org.org_code

                # 检查是否形成循环引用
                if instance.id == parent_id or instance.id in [org.id for org in parent_org.get_all_children()]:
                    return APIResponse(code=400, msg="不能将组织的子组织设为其父组织")
            except Organization.DoesNotExist:
                return APIResponse(code=400, msg="父组织不存在")

        old_parent_id = instance.parent_id

        serializer = self.get_serializer(instance, data=request.data, partial=partial)
        serializer.is_valid(raise_exception=True)
        self.perform_update(serializer)

        # 更新叶子节点状态
        if parent_id and parent_id != old_parent_id:
            # 检查原父组织是否还有其他子组织
            if instance.parent and not instance.parent.children.exclude(id=instance.id).exists():
                instance.parent.is_leaf = True
                instance.parent.save()
                # 清除原父组织缓存
                clear_organization_cache(org_id=old_parent_id, tenant_id=request.user.tenant_id)

            # 更新新父组织的叶子节点状态
            parent_org.is_leaf = False
            parent_org.save()
            # 清除新父组织缓存
            clear_organization_cache(org_id=parent_id, tenant_id=request.user.tenant_id)

        # 清除当前组织的缓存
        clear_organization_cache(org_id=instance.id, tenant_id=request.user.tenant_id)
        # 清除组织列表缓存
        clear_organization_cache(tenant_id=request.user.tenant_id)

        return APIResponse(code=200, msg="更新组织机构成功", data=serializer.data)

    def destroy(self, request, *args, **kwargs):
        """删除组织机构"""
        instance = self.get_object()
        tenant_id = instance.tenant_id

        # 检查是否有子组织
        if instance.children.exists():
            return APIResponse(code=400, msg="该组织下有子组织，无法删除")

        # 检查是否有用户
        if UserOrganization.objects.filter(organization=instance).exists():
            return APIResponse(code=400, msg="该组织下有用户，无法删除")

        # 记录父组织，以便更新其叶子节点状态
        parent = instance.parent
        parent_id = parent.id if parent else None

        self.perform_destroy(instance)

        # 如果父组织没有其他子组织，将其标记为叶子节点
        if parent and not parent.children.exists():
            parent.is_leaf = True
            parent.save()
            # 清除父组织缓存
            clear_organization_cache(org_id=parent_id, tenant_id=tenant_id)

        # 清除组织列表缓存
        clear_organization_cache(tenant_id=tenant_id)

        return APIResponse(code=204, msg="删除组织机构成功")

    # @cache_response(timeout=300)
    @action(detail=True, methods=['get'], permission_classes=[IsAuthenticated])
    def users(self, request, pk=None):
        """获取组织下的所有用户（包括子组织的用户）"""
        organization = self.get_object()
        include_children = request.GET.get('include_children', 'true').lower() == 'true'  # 默认为true
        use_cache = request.GET.get('use_cache', 'true').lower() == 'true'  # 是否使用缓存
        page = request.GET.get('page', '1')
        limit = request.GET.get('limit', '100')  # 默认每页100条

        # 尝试从缓存获取
        if use_cache:
            # 标准化布尔值和数字参数，确保缓存键一致
            include_children_str = str(include_children).lower()
            page_str = str(page)
            limit_str = str(limit)
            cache_key = f"org_users:{organization.id}:children={include_children_str}:page={page_str}:limit={limit_str}"
            cached_data = cache.get(cache_key)
            if cached_data:
                return APIResponse(code=200, msg="获取组织下的所有用户成功(缓存)", data=cached_data)

        # 优先使用缓存获取用户ID列表
        user_ids_key = f"org_user_ids:{organization.id}:children={include_children}"
        user_ids = cache.get(user_ids_key)

        if user_ids is None:
            if include_children:
                # 先尝试从缓存获取子组织ID
                child_org_ids = organization.get_all_children_ids(use_cache=True)
                all_org_ids = [organization.id] + child_org_ids

                # 查询所有用户ID
                user_ids = list(UserOrganization.objects.filter(
                    organization_id__in=all_org_ids
                ).values_list('user_id', flat=True).distinct())
            else:
                # 只获取当前组织下的用户ID
                user_ids = list(UserOrganization.objects.filter(
                    organization=organization
                ).values_list('user_id', flat=True))

            # 缓存用户ID列表，不设置过期时间，依靠数据变更时主动清除
            cache.set(user_ids_key, user_ids, None)

        # 计算总数
        total_count = len(user_ids)

        # 实现简单分页
        try:
            page = int(page)
            limit = int(limit)
        except ValueError:
            page = 1
            limit = 100

        # 防止页码越界
        if page < 1:
            page = 1

        # 计算分页
        start = (page - 1) * limit
        end = start + limit
        paginated_user_ids = user_ids[start:end]

        # 只获取当前页的用户数据
        users = User.objects.filter(id__in=paginated_user_ids).select_related('tenant')

        # 序列化
        serializer = UserSerializer(users, many=True)

        # 构建响应数据，包含用户列表和总数量
        response_data = {
            'total_count': total_count,
            'page': page,
            'limit': limit,
            'total_pages': (total_count + limit - 1) // limit,  # 向上取整
            'users': serializer.data
        }

        # 缓存查询结果，不设置过期时间，依靠数据变更时主动清除
        if use_cache:
            # 确保使用与获取缓存时相同的键格式
            include_children_str = str(include_children).lower()
            page_str = str(page)
            limit_str = str(limit)
            cache_key = f"org_users:{organization.id}:children={include_children_str}:page={page_str}:limit={limit_str}"
            cache.set(cache_key, response_data, None)

        return APIResponse(code=200, msg="获取组织下的所有用户成功", data=response_data)

    @action(detail=True, methods=['post'], permission_classes=[IsAuthenticated, IsAdminOrSuperUser])
    def assign_users(self, request, pk=None):
        """分配用户到组织"""
        organization = self.get_object()
        user_ids = request.data.get('user_ids', [])  # pyright: ignore[reportUnreachable]
        is_main = request.data.get('is_main', False)
        position = request.data.get('position')
        position_level = request.data.get('position_level')
        employee_id = request.data.get('employee_id')

        if not user_ids:
            return APIResponse(code=400, msg="请提供用户ID列表")

        with transaction.atomic():
            success_count = 0
            failed_users = []

            for user_id in user_ids:
                try:
                    user = User.objects.get(id=user_id, tenant=request.user.tenant)

                    # 检查用户是否已在此组织
                    if UserOrganization.objects.filter(user=user, organization=organization).exists():
                        failed_users.append({
                            'id': user_id,
                            'reason': '用户已在此组织中'
                        })
                        continue

                    # 如果设置为主要组织，先将其他组织关系设为非主要
                    if is_main:
                        old_main_orgs = UserOrganization.objects.filter(user=user, is_main=True)
                        for old_org in old_main_orgs:
                            # 清除旧主组织的缓存
                            clear_organization_cache(org_id=old_org.organization_id, tenant_id=request.user.tenant_id)
                        old_main_orgs.update(is_main=False)

                    # 创建用户与组织的关联
                    UserOrganization.objects.create(
                        user=user,
                        organization=organization,
                        is_main=is_main,
                        position=position,
                        position_level=position_level,
                        employee_id=employee_id
                    )

                    success_count += 1

                except User.DoesNotExist:
                    failed_users.append({
                        'id': user_id,
                        'reason': '用户不存在或不属于当前租户'
                    })

        # 清除组织缓存
        clear_organization_cache(org_id=organization.id, tenant_id=request.user.tenant_id)

        # 清除这个组织的所有父组织的缓存
        parent_org = organization.parent
        while parent_org:
            clear_organization_cache(org_id=parent_org.id, tenant_id=request.user.tenant_id)
            parent_org = parent_org.parent

        result = {
            'success_count': success_count,
            'failed_count': len(failed_users),
            'failed_users': failed_users
        }

        return APIResponse(code=200, msg="分配用户到组织完成", data=result)

    @action(detail=True, methods=['delete'], permission_classes=[IsAuthenticated, IsAdminOrSuperUser])
    def remove_users(self, request, pk=None):
        """从组织中移除用户"""
        organization = self.get_object()
        user_ids = request.data.get('user_ids', [])

        if not user_ids:
            return APIResponse(code=400, msg="请提供用户ID列表")

        with transaction.atomic():
            success_count = 0
            failed_users = []

            for user_id in user_ids:
                try:
                    user = User.objects.get(id=user_id, tenant=request.user.tenant)
                    user_org = UserOrganization.objects.filter(user=user, organization=organization)

                    if not user_org.exists():
                        failed_users.append({
                            'id': user_id,
                            'reason': '用户不在此组织中'
                        })
                        continue

                    # 删除用户与组织的关联
                    user_org.delete()
                    success_count += 1

                except User.DoesNotExist:
                    failed_users.append({
                        'id': user_id,
                        'reason': '用户不存在或不属于当前租户'
                    })

        # 清除组织缓存
        clear_organization_cache(org_id=organization.id, tenant_id=request.user.tenant_id)

        # 清除这个组织的所有父组织的缓存
        parent_org = organization.parent
        while parent_org:
            clear_organization_cache(org_id=parent_org.id, tenant_id=request.user.tenant_id)
            parent_org = parent_org.parent

        result = {
            'success_count': success_count,
            'failed_count': len(failed_users),
            'failed_users': failed_users
        }

        return APIResponse(code=200, msg="从组织中移除用户完成", data=result)

    @action(detail=True, methods=['put'], permission_classes=[IsAuthenticated, IsAdminOrSuperUser])
    def update_user_info(self, request, pk=None):
        """更新用户在组织中的信息"""
        organization = self.get_object()
        user_id = request.data.get('user_id')

        if not user_id:
            return APIResponse(code=400, msg="请提供用户ID")

        try:
            user = User.objects.get(id=user_id, tenant=request.user.tenant)
            user_org = get_object_or_404(UserOrganization, user=user, organization=organization)

            serializer = UserOrganizationSerializer(user_org, data=request.data, partial=True)
            serializer.is_valid(raise_exception=True)
            serializer.save()

            return APIResponse(code=200, msg="更新用户组织信息成功", data=serializer.data)

        except User.DoesNotExist:
            return APIResponse(code=404, msg="用户不存在或不属于当前租户")

    @action(detail=True, methods=['get'], permission_classes=[IsAuthenticated])
    def role(self, request, pk=None):
        """获取组织的角色"""
        # 使用 get_object_or_404 替代 self.get_object() 以避免 IDE 静态分析误报
        organization = get_object_or_404(self.get_queryset(), pk=pk)
        self.check_object_permissions(request, organization)

        # 获取组织的角色
        try:
            org_role = OrganizationRole.objects.select_related('role').get(organization=organization)
            role = org_role.role
            role_data = {
                'id': role.id,
                'name': role.name,
                'description': role.description,
                'is_system': role.is_system,
                'assigned_at': org_role.created_at
            }
            return APIResponse(code=200, msg="获取组织角色成功", data=role_data)
        except OrganizationRole.DoesNotExist:
            return APIResponse(code=200, msg="该组织未分配角色", data=None)

    @action(detail=True, methods=['post'], permission_classes=[IsAuthenticated, IsAdminOrSuperUser])
    def assign_role(self, request, pk=None):
        """给组织分配角色（一个组织只能分配一个角色）"""
        # 使用 get_object_or_404 替代 self.get_object() 以避免 IDE 静态分析误报
        organization = get_object_or_404(self.get_queryset(), pk=pk)
        self.check_object_permissions(request, organization)

        role_id = request.data.get('role_id')

        if not role_id:
             # 如果没有提供role_id，视为删除角色
            OrganizationRole.objects.filter(organization=organization).delete()
            return APIResponse(code=200, msg="组织角色已移除")

        with transaction.atomic(): 
            # 检查角色是否存在且属于当前租户
            try:
                role = Role.objects.get(id=role_id, tenant=request.user.tenant)
            except Role.DoesNotExist:
                return APIResponse(code=400, msg="角色不存在或不属于当前租户")

            # 更新或创建角色关联
            OrganizationRole.objects.update_or_create(
                organization=organization,
                defaults={
                    'role': role,
                    'tenant': request.user.tenant
                }
            )

        return APIResponse(code=200, msg="组织角色分配成功")


class UserRoleView(APIView):
    """
    给用户分配角色
    """
    permission_classes = [IsAuthenticated, IsAdminOrSuperUser]

    def post(self, request):
        user_id = request.data.get('user_id')
        role_ids = request.data.get('role_ids', [])

        try:
            user = User.objects.get(id=user_id, tenant=request.user.tenant)
        except User.DoesNotExist:
            return APIResponse(code=404, msg="用户不存在或不属于当前租户")

        # 清空旧的角色关系
        UserRole.objects.filter(user=user).delete()
        # 分配新角色
        for role_id in role_ids:
            try:
                role = Role.objects.get(id=role_id, tenant=request.user.tenant)
                UserRole.objects.create(user=user, role=role)
            except Role.DoesNotExist:
                continue  # 忽略不存在的角色

        return APIResponse(code=200, msg="角色分配成功")


class BatchUserRoleView(APIView):
    """
    批量给用户分配角色
    """
    permission_classes = [IsAuthenticated, IsAdminOrSuperUser]

    def post(self, request):
        user_ids = request.data.get('user_ids', [])
        role_ids = request.data.get('role_ids', [])

        if not user_ids:
            user_ids = get_all_user_ids_by_org_id(request.data.get('org_id'))
        if not role_ids:
            return APIResponse(code=400, msg="请提供角色ID列表")
        valid_roles = list(Role.objects.filter(id__in=role_ids, tenant=request.user.tenant))
        if not valid_roles:
            return APIResponse(code=400, msg="没有有效的角色")

        updated_users = []
        for uid in user_ids:
            try:
                user = User.objects.get(id=uid, tenant=request.user.tenant)
            except User.DoesNotExist:
                continue

            # 清空旧的角色关系
            UserRole.objects.filter(user=user).delete()
            for role in valid_roles:
                UserRole.objects.create(user=user, role=role)
            updated_users.append(user.id)

        return APIResponse(code=200, msg="角色分配成功", data={'updated_users': updated_users})


class RolePermissionView(APIView):
    """
    给角色分配权限
    """
    permission_classes = [IsAuthenticated, IsAdminOrSuperUser]

    def get_permissions(self):
        if self.request.method == 'GET':
            permission_classes = [IsAuthenticated]


    def get(self, request):
        """查询角色已有的权限列表"""
        role_id = request.query_params.get("role_id")
        if not role_id:
            return APIResponse(code=400, msg="请提供角色ID")
        role = Role.objects.get(id=role_id, tenant=request.user.tenant)
        role_permissions = RolePermission.objects.filter(role=role).select_related('permission')
        serializer = RolePermissionSerializer(role_permissions, many=True)
        return APIResponse(code=200, data=serializer.data)

    def post(self, request):
        """给角色绑定权限"""
        role_id = request.data.get('role_id')
        permission_ids = request.data.get('permission_ids', [])

        try:
            role = Role.objects.get(id=role_id, tenant=request.user.tenant)
        except Role.DoesNotExist:
            return APIResponse(code=404, msg="角色不存在或不属于当前租户")

        # 清空旧权限再重新分配
        RolePermission.objects.filter(role=role).delete()

        # 分配新权限
        for permission_id in permission_ids:
            try:
                permission = Permission.objects.get(id=permission_id)
                RolePermission.objects.create(role=role, permission=permission, tenant=request.user.tenant)
            except Permission.DoesNotExist:
                continue  # 忽略不存在的权限

        return APIResponse(code=200, msg="权限分配成功")


class UserRolesAndPermissionsView(APIView):
    """
    查询用户角色和权限
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        target_user_id = request.query_params.get('user_id')
        
        if target_user_id:
            # 如果指定了 user_id，检查是否是管理员
            if not (request.user.is_staff or request.user.is_superuser or request.user.is_tenant_admin):
                return APIResponse(code=403, msg="无权查询其他用户的权限")
            try:
                user = User.objects.get(id=target_user_id, tenant=request.user.tenant)
            except User.DoesNotExist:
                return APIResponse(code=404, msg="用户不存在或不属于当前租户")
        else:
            user = request.user

        # 1. 获取用户直接关联的角色
        user_roles = UserRole.objects.filter(user=user).select_related('role')

        # 2. 获取用户所在组织（及其所有父组织）关联的角色
        user_orgs = UserOrganization.objects.filter(user=user).select_related('organization')
        all_org_ids = set()

        for user_org in user_orgs:
            org = user_org.organization
            all_org_ids.add(org.id)
            # 添加所有父组织ID，实现权限继承
            all_org_ids.update(org.get_all_parent_ids())

        # 再找到这些组织（包括父组织）关联的角色
        org_roles = OrganizationRole.objects.filter(organization_id__in=all_org_ids).select_related('role')
        
        # 合并角色列表 (使用字典去重)
        all_roles_map = {}
        
        for ur in user_roles:
            all_roles_map[ur.role.id] = ur.role
            
        for or_role in org_roles:
            all_roles_map[or_role.role.id] = or_role.role
            
        role_list = [{"id": r.id, "name": r.name, "description": r.description} for r in all_roles_map.values()]  

        # 3.查询该用户所有角色（包括组织继承的）的所有权限（去重）
        role_ids = list(all_roles_map.keys())
        role_permissions = RolePermission.objects.filter(role_id__in=role_ids).select_related('permission').distinct()
        permission_list = [
            {
                "id": rp.permission.id,
                "code": rp.permission.code,
                "name": rp.permission.name,
                "resource": rp.permission.resource,
                "method": rp.permission.method
            }
            for rp in role_permissions
        ]
        data = {
            'roles': role_list,
            'permissions': permission_list
        }
        serializer = UserRolesAndPermissionsSerializer(instance=data)
        print('序列化的结果：')
        print(serializer.data)

        return APIResponse(code=200, msg='用户角色和权限查询成功', data=serializer.data)


class KnowledgeAuthView(APIView):
    """
    知识库鉴权接口 - 判断用户是否有权限访问知识库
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

            # 从请求路径和方法中提取知识库ID和操作类型
            original_uri = request.headers.get('X-Original-URI', '')

            knowledge_id = self._extract_knowledge_id(original_uri)
            print(knowledge_id)
            file_id = self._extract_file_id(original_uri)
            permission_type = self._map_method_to_permission(original_uri)

            # 对于特殊API路径，不需要知识库ID进行鉴权，直接基于URL判断权限类型
            if knowledge_id == "_API_NEEDS_BODY_AUTH_":
                # 在网关层只需要验证用户身份和判断操作类型
                # 具体的知识库权限检查将在业务逻辑层处理
                return APIResponse(code=200, msg='已验证身份', data={
                    "user_id": user_id,
                    "permission_type": permission_type
                })

            # 如果没有知识库ID，则只做身份验证
            if not knowledge_id:
                return APIResponse(code=200, msg='已验证身份', data={"user_id": user_id})

            # 检查知识库权限
            permission = check_knowledge_permission(user_id, knowledge_id, permission_type)

            if not permission.get('has_permission', False):
                error_msg = permission.get('error', f'无权进行此操作: {permission_type}')
                return APIResponse(code=403, msg=error_msg)

            response = APIResponse(code=200, msg='已验证身份', data={
                "user_id": user_id,
                "knowledge_id": knowledge_id,
                "file_id": file_id,
                "permission_type": permission_type,
                "can_view": permission_type == 'view' and permission.get('has_permission', False),
                "can_edit": permission_type == 'edit' and permission.get('has_permission', False),
                "can_delete": permission_type == 'delete' and permission.get('has_permission', False),
                "can_upload": permission_type == 'upload' and permission.get('has_permission', False),
                "reason": permission.get('reason', '')
            })

            # 设置响应头，传递给上游服务
            response['X-User-ID'] = str(user_id)
            response['X-Knowledge-ID'] = knowledge_id
            if file_id:
                response['X-File-ID'] = file_id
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

    def _extract_knowledge_id(self, uri):
        """从URI中提取知识库ID"""
        # 添加新的API路径模式
        patterns = [
            r'/api/knowledge/file/upload\?kb=([^&]+)',
            r'/api/knowledge/file/download\?kb=([^&]+)',
            r'/api/knowledge/file/delete\?kb=([^&]+)',
            r'/api/knowledge/file/uploadImage\?kb=([^&]+)',
            r'/api/knowledge/list\?kb=([^&]+)',
            # 支持以参数形式传递知识库ID的通用模式
            r'[?&]kb=([^&]+)'
        ]

        for pattern in patterns:
            match = re.search(pattern, uri)
            if match:
                return match.group(1)

        return None

    def _extract_file_id(self, uri):
        """从URI中提取文件ID"""
        # 修改以匹配新的API路径模式
        patterns = [
            r'/files/([^/]+)',
            r'/documents/([^/]+)',
            r'/document/([^/]+)',
            r'/file/([^/]+)',
            # 新增的接口模式
            r'/api/v1/knowledge/file/upload\?.*file=([^&]+)',
            r'/api/v1/knowledge/file/download\?.*file=([^&]+)',
            r'/api/knowledge/file/delete\?.*file=([^&]+)',
            r'/api/v1/knowledge/file/uploadImage\?.*file=([^&]+)',
            # 支持以参数形式传递文件ID的通用模式
            r'[?&]file=([^&]+)'
        ]

        for pattern in patterns:
            match = re.search(pattern, uri)
            if match:
                return match.group(1)

        return None

    def _map_method_to_permission(self, uri):
        """根据HTTP方法和URI映射到权限类型"""
        # 按API路径直接映射权限，简化逻辑
        if '/api/v1/knowledge/file/upload' in uri or '/api/v1/knowledge/file/uploadImage' in uri:
            return 'upload'

        if '/api/knowledge/file/delete' in uri:
            return 'delete'

        if '/api/v1/knowledge/file/download' in uri:
            return 'view'

        if '/api/v1/knowledge/list' in uri:
            return 'view'

        # 以下是兼容旧API的判断逻辑
        if '/upload' in uri or '/uploadImage' in uri:
            return 'upload'

        if '/delete' in uri:
            return 'delete'

        if '/download' in uri:
            return 'view'


class UserKnowledgePermissionView(APIView):
    """用户知识库权限查询接口"""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        """获取当前用户有权限的所有知识库及对应权限"""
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

        # 2. 用户创建的知识库 - 拥有所有权限
        created_knowledge = Knowledge.objects.filter(creator=user)
        created_permissions = [
            {
                'knowledge_id': kb.knowledge_id,
                'can_view': True,
                'can_edit': True,
                'can_delete': True,
                'can_upload': True,
                'reason': 'creator'
            } for kb in created_knowledge
        ]

        # 3. 用户通过最低一级组织权限可访问的知识库
        dept_perms = DepartmentPermission.objects.filter(
            department_id__in=lowest_org_ids,
            can_view=True  # 只查询有查看权限的知识库
        ).select_related('knowledge')

        dept_permissions = []
        for perm in dept_perms:
            dept_permissions.append({
                'knowledge_id': perm.knowledge.knowledge_id,
                'can_view': perm.can_view,
                'can_edit': perm.can_edit,
                'can_delete': perm.can_delete,
                'can_upload': perm.can_upload,
                'reason': f'department_{perm.department_id}'
            })

        # 4. 管理员可访问所有
        admin_permissions = []
        if user.is_tenant_admin:
            # 获取用户租户下的所有知识库（除了自己创建的）
            tenant_id = user.tenant_id
            creator_ids = User.objects.filter(tenant_id=tenant_id).values_list('id', flat=True)
            admin_knowledge = Knowledge.objects.filter(
                creator_id__in=creator_ids
            ).exclude(creator=user)
            admin_permissions = [
                {
                    'knowledge_id': kb.knowledge_id,
                    'can_view': True,
                    'can_edit': True,
                    'can_delete': True,
                    'can_upload': True,
                    'reason': 'tenant_admin'
                } for kb in admin_knowledge
            ]

        # 5. 合并所有权限，同一知识库取最高权限
        all_permissions = created_permissions + dept_permissions + admin_permissions
        merged_permissions = {}
        for perm in all_permissions:
            kb_id = perm['knowledge_id']
            if kb_id not in merged_permissions:
                merged_permissions[kb_id] = perm
            else:
                # 更新权限，取最高权限
                existing = merged_permissions[kb_id]
                existing['can_view'] = existing['can_view'] or perm['can_view']
                existing['can_edit'] = existing['can_edit'] or perm['can_edit']
                existing['can_delete'] = existing['can_delete'] or perm['can_delete']
                existing['can_upload'] = existing['can_upload'] or perm['can_upload']
                # 更新原因
                if existing['reason'] != 'creator' and existing['reason'] != 'tenant_admin':
                    if perm['reason'] == 'creator' or perm['reason'] == 'tenant_admin':
                        existing['reason'] = perm['reason']

        return APIResponse(code=200, msg='获取成功', data=list(merged_permissions.values()))


class UserOrganizationViewSet(viewsets.ModelViewSet):
    """用户组织关系视图集"""
    serializer_class = UserOrganizationSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        """获取当前用户所在租户的所有用户组织关系"""
        user = self.request.user
        return UserOrganization.objects.filter(user__tenant=user.tenant)

    def list(self, request, *args, **kwargs):
        # 支持按用户ID或组织ID筛选
        queryset = self.get_queryset()

        user_id = request.query_params.get('user_id')
        if user_id:
            queryset = queryset.filter(user_id=user_id)

        org_id = request.query_params.get('org_id')
        if org_id:
            queryset = queryset.filter(organization_id=org_id)

        serializer = self.get_serializer(queryset, many=True)
        return APIResponse(code=200, msg="获取用户组织关系列表成功", data=serializer.data)

    def create(self, request, *args, **kwargs):
        """创建用户组织关系"""
        user_id = request.data.get('user')
        org_id = request.data.get('organization')
        is_main = request.data.get('is_main', False)

        # 检查用户和组织是否存在且属于当前租户
        try:
            user = User.objects.get(id=user_id, tenant=request.user.tenant)
        except User.DoesNotExist:
            return APIResponse(code=400, msg="用户不存在或不属于当前租户")

        # 检查是否已存在相同的用户组织关系
        if UserOrganization.objects.filter(user_id=user_id, organization_id=org_id).exists():
            return APIResponse(code=400, msg="该用户已在该组织中")

        # 如果设置为主要组织，则更新用户其他组织关系
        if is_main:
            with transaction.atomic():
                UserOrganization.objects.filter(user_id=user_id, is_main=True).update(is_main=False)
                serializer = self.get_serializer(data=request.data)
                serializer.is_valid(raise_exception=True)
                self.perform_create(serializer)
        else:
            serializer = self.get_serializer(data=request.data)
            serializer.is_valid(raise_exception=True)
            self.perform_create(serializer)

        return APIResponse(code=201, msg="创建用户组织关系成功", data=serializer.data)

    def update(self, request, *args, **kwargs):
        """更新用户组织关系"""
        instance = self.get_object()
        is_main = request.data.get('is_main')

        # 如果设置为主要组织，则更新用户其他组织关系
        if is_main:
            with transaction.atomic():
                UserOrganization.objects.filter(
                    user=instance.user, is_main=True
                ).exclude(id=instance.id).update(is_main=False)
                serializer = self.get_serializer(instance, data=request.data, partial=True)
                serializer.is_valid(raise_exception=True)
                self.perform_update(serializer)
        else:
            serializer = self.get_serializer(instance, data=request.data, partial=True)
            serializer.is_valid(raise_exception=True)
            self.perform_update(serializer)

        return APIResponse(code=200, msg="更新用户组织关系成功", data=serializer.data)

    def destroy(self, request, *args, **kwargs):
        """删除用户组织关系"""
        instance = self.get_object()

        # 检查是否为主要组织关系
        if instance.is_main:
            return APIResponse(code=400, msg="无法删除用户的主要组织关系，请先设置其他组织为主要组织")

        self.perform_destroy(instance)
        return APIResponse(code=204, msg="删除用户组织关系成功")

    @action(detail=False, methods=['post'])
    def batch_create(self, request):
        """批量创建用户组织关系"""
        user_ids = request.data.get('user_ids', [])
        org_id = request.data.get('organization')
        is_main = request.data.get('is_main', False)

        if not user_ids or not org_id:
            return APIResponse(code=400, msg="请提供用户ID列表和组织ID")

        with transaction.atomic():
            success_count = 0
            failed_users = []

            for user_id in user_ids:
                try:
                    user = User.objects.get(id=user_id, tenant=request.user.tenant)

                    # 检查是否已存在
                    if UserOrganization.objects.filter(user=user, organization_id=org_id).exists():
                        failed_users.append({
                            'id': user_id,
                            'reason': '用户已在该组织中'
                        })
                        continue

                    # 如果设为主要组织，更新用户其他组织关系
                    if is_main:
                        UserOrganization.objects.filter(user=user, is_main=True).update(is_main=False)

                    # 创建用户组织关系
                    data = {k: v for k, v in request.data.items() if k != 'user_ids'}
                    data['user'] = user_id

                    serializer = self.get_serializer(data=data)
                    serializer.is_valid(raise_exception=True)
                    serializer.save()

                    success_count += 1

                except User.DoesNotExist:
                    failed_users.append({
                        'id': user_id,
                        'reason': '用户不存在或不属于当前租户'
                    })
                except Exception as e:
                    failed_users.append({
                        'id': user_id,
                        'reason': str(e)
                    })

        result = {
            'success_count': success_count,
            'failed_count': len(failed_users),
            'failed_users': failed_users
        }

        return APIResponse(code=200, msg="批量创建用户组织关系完成", data=result)

    @action(detail=False, methods=['delete'])
    def batch_delete(self, request):
        """批量删除用户组织关系"""
        user_ids = request.data.get('user_ids', [])
        org_id = request.data.get('organization')

        if not user_ids or not org_id:
            return APIResponse(code=400, msg="请提供用户ID列表和组织ID")

        with transaction.atomic():
            success_count = 0
            failed_users = []

            for user_id in user_ids:
                try:
                    # 查找对应的用户组织关系
                    user_org = UserOrganization.objects.filter(
                        user_id=user_id,
                        organization_id=org_id,
                        user__tenant=request.user.tenant
                    )

                    if not user_org.exists():
                        failed_users.append({
                            'id': user_id,
                            'reason': '用户不在该组织中'
                        })
                        continue

                    # 检查是否为主要组织关系
                    if user_org.filter(is_main=True).exists():
                        failed_users.append({
                            'id': user_id,
                            'reason': '无法删除用户的主要组织关系'
                        })
                        continue

                    # 删除用户组织关系
                    user_org.delete()
                    success_count += 1

                except Exception as e:
                    failed_users.append({
                        'id': user_id,
                        'reason': str(e)
                    })

        result = {
            'success_count': success_count,
            'failed_count': len(failed_users),
            'failed_users': failed_users
        }

        return APIResponse(code=200, msg="批量删除用户组织关系完成", data=result)
