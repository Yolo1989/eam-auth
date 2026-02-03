# accounts/views.py
from rest_framework import status, viewsets, permissions, filters
from rest_framework.views import APIView
from rest_framework.decorators import action
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework.response import Response
from common.common_response import APIResponse
from .models import Tenant, User, AccessToken, UserOrganization, LoginRecord, Organization
from permissions.models import UserRole, RolePermission
from .serializers import (
    UserLoginSerializer,
    TenantSerializer,
    UserSerializer,
    TenantAdminSerializer,
    UserRegisterSerializer
)
from django.contrib.auth.hashers import make_password
import uuid
import datetime
from django.utils import timezone
from rest_framework.permissions import AllowAny, IsAuthenticated, IsAdminUser, BasePermission
from django.db.models import Q
from django_filters.rest_framework import DjangoFilterBackend
import os
import json
import requests
import base64
import time
import hmac
import hashlib
from urllib.parse import quote_plus
import urllib.parse
from django.http import JsonResponse, HttpResponseRedirect
import traceback


# 新增自定义权限类，检查is_superuser
class IsSuperUser(BasePermission):
    """
    只允许超级管理员访问的权限类
    """

    def has_permission(self, request, view):
        return bool(request.user and request.user.is_authenticated and request.user.is_superuser)


# 新增一个自定义权限类，允许超级管理员或租户管理员访问
class IsSuperUserOrTenantAdmin(BasePermission):
    """
    允许超级管理员或租户管理员访问的权限类
    """

    def has_permission(self, request, view):
        return bool(
            request.user and
            request.user.is_authenticated and
            (request.user.is_superuser or request.user.is_tenant_admin)
        )


class UserLoginView(APIView):
    """
    用户登录API - 支持多种登录方式：
    1. ID登录（无需密码）
    2. 用户名/邮箱 + 密码登录（优先匹配用户名，未匹配到时尝试邮箱）
    3. 手机号 + 密码登录
    """
    permission_classes = [AllowAny]

    def post(self, request):
        # 获取请求数据
        user_id = request.data.get('id')
        username = request.data.get('username')
        phone = request.data.get('phone')
        password = request.data.get('password')

        # 判断登录方式
        if user_id:
            # ID登录方式
            try:
                # 判断id是不是number,不是则拋一个异常
                user_id = int(user_id)
                user = User.objects.get(id=user_id)
                # ID登录不需要验证密码
            except Exception:
                try:
                    uo = UserOrganization.objects.filter(employee_id=user_id).first()
                    user = User.objects.get(id=uo.user_id)
                except (UserOrganization.DoesNotExist, User.DoesNotExist, AttributeError):
                    return APIResponse(code=400, msg='用户不存在')

        elif password:  # 有密码的登录方式需要验证密码
            try:
                # 根据不同凭据查找用户
                if username:
                    # 优先尝试用户名登录
                    try:
                        user = User.objects.get(username=username)
                    except User.DoesNotExist:
                        # 如果用户名不存在，尝试邮箱登录
                        try:
                            user = User.objects.get(email=username)
                        except User.DoesNotExist:
                            return APIResponse(code=400, msg='用户不存在')
                elif phone:
                    # 手机号登录
                    user = User.objects.get(phone=phone)
                else:
                    return APIResponse(code=400, msg='参数错误，需要提供用户名或手机号')

                # 验证密码
                if not user.check_password(password):
                    return APIResponse(code=400, msg='密码错误')
            except User.DoesNotExist:
                return APIResponse(code=400, msg='用户不存在')
        else:
            return APIResponse(code=400, msg='参数错误，需要提供用户ID或（用户名/手机号 + 密码）')

        try:
            # 用户存在，签发token
            refresh = RefreshToken.for_user(user)

            # 更新用户最后登录时间
            user.last_login_at = timezone.now()
            user.save()

            # 创建或更新访问令牌记录
            expires_at = timezone.now() + datetime.timedelta(minutes=60 * 24)

            access_token, _ = AccessToken.objects.update_or_create(
                user=user,
                tenant=user.tenant,
                defaults={
                    'token': str(refresh.access_token),
                    'refresh_token': str(refresh),
                    'expires_at': expires_at
                }
            )

            # 记录登录记录
            LoginRecord.objects.create(
                user=user,
                tenant=user.tenant,
                ip=self.get_client_ip(request),
                user_agent=request.META.get('HTTP_USER_AGENT', ''),
                login_time=timezone.now(),
                status=True
            )

            roles = UserRole.objects.filter(user=user).select_related('role')
            pms = RolePermission.objects.filter(role__users__user=user).select_related('permission').distinct()

            return APIResponse(
                code=200,
                msg='登录成功',
                data={
                    'user_id': user.id,
                    'username': user.username,
                    'name': user.name,
                    'tenant_id': user.tenant.id,
                    'tenant_name': user.tenant.name,
                    'is_tenant_admin': user.is_tenant_admin,
                    'is_superuser': user.is_superuser,
                    'access_token': str(refresh.access_token),
                    'expires_at': (expires_at - timezone.now()).seconds,
                    'refresh_token': str(refresh),
                    # 新增
                    'email': user.email, # 邮箱 可为空
                    'phone': user.phone, # 手机号 可为空
                    'roles': [{'id': r.role.id, 'name': r.role.name, 'description': r.role.description } for r in roles],
                    'permissions': [p.permission.code for p in pms],
                }
            )

        except Exception as e:
            return APIResponse(code=500, msg=f'内部错误: {str(e)}')

    def generate_token_for_user(self, user):
        """
        为用户生成JWT令牌，但不保存到数据库
        """
        try:
            # 生成JWT令牌
            refresh = RefreshToken.for_user(user)

            # 更新用户最后登录时间
            user.last_login_at = timezone.now()
            user.save()

            return {
                'user_id': user.id,
                'username': user.username,
                'name': user.name,
                'tenant_id': user.tenant.id if user.tenant else None,
                'tenant_name': user.tenant.name if user.tenant else None,
                'is_tenant_admin': user.is_tenant_admin,
                'is_superuser': user.is_superuser,
                'access': str(refresh.access_token),
                'refresh': str(refresh),
            }
        except Exception as e:
            raise Exception(f'生成令牌失败: {str(e)}')

    def save_token_to_database(self, user, access_token, refresh_token):
        """
        将生成的令牌保存到数据库
        """
        try:
            # 创建或更新访问令牌记录
            expires_at = timezone.now() + datetime.timedelta(minutes=60 * 24)
            access_token_obj, _ = AccessToken.objects.update_or_create(
                user=user,
                tenant=user.tenant,
                defaults={
                    'token': access_token,
                    'refresh_token': refresh_token,
                    'expires_at': expires_at
                }
            )
            return access_token_obj
        except Exception as e:
            print(f"保存令牌到数据库失败: {str(e)}")
            print(f"详细错误: {traceback.format_exc()}")

    def get_client_ip(self, request):
        """获取客户端IP地址"""
        x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
        if x_forwarded_for:
            ip = x_forwarded_for.split(',')[0]
        else:
            ip = request.META.get('REMOTE_ADDR', '')
        return ip


class PasswordChangeView(APIView):
    """
    修改密码API - 只有当前登录用户或超级管理员可以修改密码
    """
    permission_classes = [IsAuthenticated]

    def post(self, request):
        # 获取请求数据
        user_id = request.data.get('id')
        new_password = request.data.get('new_password')
        confirmPassword = request.data.get('confirm_password')
        old_password = request.data.get('old_password')

        # 参数验证
        if confirmPassword != new_password:
            return APIResponse(code=400,msg='两次输入密码不一致，请确保一致')

        if not user_id or not new_password:
            return APIResponse(code=400, msg='参数错误，需要提供用户ID和新密码')

        # 验证密码强度
        if len(new_password) < 5:
            return APIResponse(code=400, msg='密码长度不能少于5个字符')

        try:
            # 查找用户
            user = User.objects.get(id=user_id)

            # 权限检查：只有用户本人或超级管理员可以修改密码
            if int(user_id) != request.user.id and not request.user.is_superuser:
                return APIResponse(code=403, msg='权限不足，只有用户本人或超级管理员可以修改密码')

            # 如果是用户本人修改密码，需要验证旧密码（超级管理员不需要）
            if int(user_id) == request.user.id and not request.user.is_superuser:
                if not old_password:
                    return APIResponse(code=400, msg='修改自己的密码需要提供旧密码')

                if not user.check_password(old_password):
                    return APIResponse(code=400, msg='旧密码不正确')

                # 验证新旧密码不能相同
                if user.check_password(new_password):
                    return APIResponse(code=400, msg='新密码不能与旧密码相同')

            # 更新密码
            user.password = make_password(new_password)
            user.save()

            # 密码修改后可以选择性地使该用户所有现有令牌失效
            # AccessToken.objects.filter(user=user).delete()

            return APIResponse(code=200, msg='密码修改成功')

        except User.DoesNotExist:
            return APIResponse(code=400, msg='用户不存在')
        except Exception as e:
            return APIResponse(code=500, msg=f'内部错误: {str(e)}')


class TokenRefreshView(APIView):
    """
    刷新访问令牌API
    """
    permission_classes = []

    def post(self, request):
        refresh_token = request.data.get('refresh_token')

        if not refresh_token:
            return APIResponse(code=400, msg='缺少刷新令牌')

        # 查找对应的访问令牌记录
        try:
            access_token = AccessToken.objects.get(refresh_token=refresh_token)

            # 检查令牌是否过期
            if access_token.expires_at < timezone.now():
                # 令牌已过期，尝试刷新
                try:
                    token = RefreshToken(refresh_token)

                    # 更新令牌信息
                    expires_at = timezone.now() + datetime.timedelta(minutes=60 * 24)
                    access_token.token = str(token.access_token)
                    access_token.refresh_token = str(token)
                    access_token.expires_at = expires_at
                    access_token.save()

                    return APIResponse(code=200, msg='刷新成功', data={
                        'access_token': access_token.token,
                        'refresh_token': access_token.refresh_token,
                        'expires_at': access_token.expires_at.timestamp()
                    })

                except Exception as e:
                    # 刷新失败，可能是令牌无效或已过期
                    return APIResponse(code=400, msg='刷新失败')
            else:
                # 令牌未过期，直接返回现有令牌
                return APIResponse(code=200, msg='令牌未过期', data={
                    'access_token': access_token.token,
                    'refresh_token': access_token.refresh_token,
                    'expires_at': (access_token.expires_at - timezone.now()).seconds
                })

        except AccessToken.DoesNotExist:
            return APIResponse(code=400, msg='访问令牌无效')
        except Exception as e:
            return APIResponse(code=500, msg='刷新令牌失败')


class TenantViewSet(viewsets.ModelViewSet):
    """
    租户管理API - 提供创建、修改、删除和列表功能
    """
    queryset = Tenant.objects.all()
    serializer_class = TenantSerializer
    permission_classes = []
    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    filterset_fields = ['status']
    search_fields = ['name', 'code']
    ordering_fields = ['created_at', 'updated_at', 'name']
    ordering = ['-created_at']

    def get_permissions(self):
        """
        根据不同的操作设置不同的权限要求
        """
        if self.action in ['create', 'update', 'partial_update', 'destroy']:
            # 超级管理员才能创建、修改和删除租户
            return [IsSuperUser()]
        return [IsAuthenticated()]

    def list(self, request, *args, **kwargs):
        """
        获取租户列表
        """
        queryset = self.filter_queryset(self.get_queryset())

        # 如果不是超级管理员，只能看到自己所属的租户
        if not request.user.is_superuser:
            queryset = queryset.filter(id=request.user.tenant_id)

        page = self.paginate_queryset(queryset)
        if page is not None:
            serializer = self.get_serializer(page, many=True)
            return self.get_paginated_response(serializer.data)

        serializer = self.get_serializer(queryset, many=True)
        return APIResponse(code=200, msg='获取成功', data=serializer.data)

    def create(self, request, *args, **kwargs):
        """
        创建租户
        """
        # 注释掉这段检查，因为已经通过get_permissions进行检查了
        # if not request.user.is_superuser:
        #     return APIResponse(code=403, msg='只有超级管理员才能创建租户')

        # 生成唯一的租户代码
        if not request.data.get('code'):
            request.data['code'] = f"TN_{uuid.uuid4().hex[:8]}"

        # 设置创建者
        if request.user.is_authenticated and hasattr(request.user, 'id'):
            request.data['created_by'] = request.user.id

        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        self.perform_create(serializer)

        headers = self.get_success_headers(serializer.data)
        return APIResponse(code=201, msg='创建成功', data=serializer.data, headers=headers)

    def update(self, request, *args, **kwargs):
        """
        更新租户
        """
        # 注释掉这段检查，因为已经通过get_permissions进行检查了
        # if not request.user.is_superuser:
        #     return APIResponse(code=403, msg='只有超级管理员才能修改租户')

        partial = kwargs.pop('partial', False)
        instance = self.get_object()
        serializer = self.get_serializer(instance, data=request.data, partial=partial)
        serializer.is_valid(raise_exception=True)
        self.perform_update(serializer)

        return APIResponse(code=200, msg='更新成功', data=serializer.data)

    def destroy(self, request, *args, **kwargs):
        """
        删除租户
        """
        # 注释掉这段检查，因为已经通过get_permissions进行检查了
        # if not request.user.is_superuser:
        #     return APIResponse(code=403, msg='只有超级管理员才能删除租户')

        instance = self.get_object()

        # 检查是否有用户关联到此租户
        if instance.users.exists():
            return APIResponse(code=400, msg='该租户下存在用户，无法删除')

        self.perform_destroy(instance)
        return APIResponse(code=204, msg='删除成功')

    @action(detail=True, methods=['get'])
    def users(self, request, pk=None):
        """
        获取指定租户下的所有用户
        """
        tenant = self.get_object()

        # 检查权限：只有超级管理员或该租户的管理员才能查看
        if not request.user.is_superuser and (request.user.tenant_id != tenant.id or not request.user.is_tenant_admin):
            return APIResponse(code=403, msg='无权限查看此租户的用户')

        # 支持过滤和搜索
        users = tenant.users.all()

        # 按状态过滤
        status = request.query_params.get('status')
        if status is not None:
            users = users.filter(status=(status == 'true'))

        # 按管理员过滤
        is_admin = request.query_params.get('is_admin')
        if is_admin is not None:
            users = users.filter(is_tenant_admin=(is_admin == 'true'))

        # 关键字搜索
        search = request.query_params.get('search')
        if search:
            users = users.filter(
                Q(username__icontains=search) |
                Q(name__icontains=search) |
                Q(phone__icontains=search) |
                Q(email__icontains=search)
            )

        serializer = UserSerializer(users, many=True)
        return APIResponse(code=200, msg='获取成功', data=serializer.data)


class TenantAdminViewSet(viewsets.ModelViewSet):
    """
    租户管理员API - 只有超级管理员可以创建租户管理员
    用户ID由系统自动分配递增值
    """
    queryset = User.objects.filter(is_tenant_admin=True)
    serializer_class = TenantAdminSerializer
    permission_classes = [IsSuperUser]

    def get_queryset(self):
        """
        根据用户权限过滤查询集
        """
        queryset = self.queryset

        # 如果是超级管理员，可以看到所有租户管理员
        if self.request.user.is_superuser:
            return queryset

        # 如果是租户管理员，只能看到自己所属租户的管理员
        if self.request.user.is_tenant_admin:
            return queryset.filter(tenant=self.request.user.tenant)

        # 其他用户不能查看任何租户管理员
        return queryset.none()

    def list(self, request, *args, **kwargs):
        """
        获取租户管理员列表
        """
        queryset = self.filter_queryset(self.get_queryset())

        # 支持按租户过滤
        tenant_id = request.query_params.get('tenant_id')
        if tenant_id and request.user.is_superuser:
            queryset = queryset.filter(tenant_id=tenant_id)

        page = self.paginate_queryset(queryset)
        if page is not None:
            serializer = self.get_serializer(page, many=True)
            return self.get_paginated_response(serializer.data)

        serializer = self.get_serializer(queryset, many=True)
        return APIResponse(code=200, msg='获取成功', data=serializer.data)

    def create(self, request, *args, **kwargs):
        """
        创建租户管理员
        """
        # 注释掉这段检查，因为已经通过permission_classes进行检查了
        # if not request.user.is_superuser:
        #     return APIResponse(code=403, msg='只有超级管理员才能创建租户管理员')

        serializer = self.get_serializer(data=request.data, context={'request': request})
        serializer.is_valid(raise_exception=True)
        self.perform_create(serializer)

        headers = self.get_success_headers(serializer.data)
        return APIResponse(code=201, msg='创建成功', data=serializer.data, headers=headers)

    def update(self, request, *args, **kwargs):
        """
        更新租户管理员
        """
        # 注释掉这段检查，因为已经通过permission_classes进行检查了
        # if not request.user.is_superuser:
        #     return APIResponse(code=403, msg='只有超级管理员才能修改租户管理员')

        partial = kwargs.pop('partial', False)
        instance = self.get_object()
        if 'password' in request.data and len(request.data['password']) > 0:
            request.data['password'] = make_password(request.data['password'])
        serializer = self.get_serializer(instance, data=request.data, partial=partial, context={'request': request})
        serializer.is_valid(raise_exception=True)
        self.perform_update(serializer)

        return APIResponse(code=200, msg='更新成功', data=serializer.data)

    def destroy(self, request, *args, **kwargs):
        """
        删除租户管理员
        """
        # 注释掉这段检查，因为已经通过permission_classes进行检查了
        # if not request.user.is_superuser:
        #     return APIResponse(code=403, msg='只有超级管理员才能删除租户管理员')

        instance = self.get_object()
        self.perform_destroy(instance)
        return APIResponse(code=204, msg='删除成功')


class UserViewSet(viewsets.ModelViewSet):
    """
    用户查询API - 提供用户列表查询和详情查询
    注意: 模糊搜索用户和用户名搜索用户只有超级管理员才可以使用
    """
    queryset = User.objects.all()
    serializer_class = UserSerializer
    permission_classes = [IsSuperUserOrTenantAdmin]
    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['username', 'name', 'phone', 'email']
    filterset_fields = ['status', 'is_tenant_admin', 'tenant']
    ordering_fields = ['created_at', 'updated_at', 'username', 'last_login_at']
    ordering = ['-created_at']

    def get_queryset(self):
        """
        根据用户权限过滤查询集
        """
        queryset = self.queryset
        user = self.request.user

        # 超级管理员可以查看所有用户
        if user.is_superuser:
            return queryset

        # 租户管理员只能查看自己租户的用户
        if user.is_tenant_admin:
            return queryset.filter(tenant=user.tenant)

        # 普通用户只能查看自己
        return queryset.filter(id=user.id)

    def filter_queryset(self, queryset):
        """
        重写filter_queryset方法，仅对超级管理员应用搜索过滤
        """
        # 获取原始查询参数
        params = self.request.query_params.copy()
        search_param = params.get('search')

        # 如果不是超级管理员且存在search参数，暂时移除search参数
        if not self.request.user.is_superuser and search_param:
            params.pop('search')
            self.request._request.GET = params

        # 调用父类方法应用过滤
        filtered_queryset = super().filter_queryset(queryset)

        # 恢复原始查询参数
        if not self.request.user.is_superuser and search_param:
            self.request.query_params = self.request._request.GET = self.request.GET

        return filtered_queryset

    def list(self, request, *args, **kwargs):
        """
        获取用户列表
        注意: 模糊搜索用户和用户名搜索用户只有超级管理员才可以使用
        """
        # 检查是否有搜索参数
        username = request.query_params.get('username')
        search = request.query_params.get('search')
        has_search_params = username or search

        # 如果有搜索参数但不是超级管理员，则返回权限错误
        if has_search_params and not request.user.is_superuser:
            return APIResponse(code=403, msg='只有超级管理员才能使用搜索功能')

        queryset = self.get_queryset()

        # 用户名精确匹配（仅超级管理员可用）
        if username and request.user.is_superuser:
            queryset = queryset.filter(username=username)

        # 应用过滤条件
        queryset = self.filter_queryset(queryset)

        # 根据租户ID过滤
        tenant_id = request.query_params.get('tenant_id')
        if tenant_id and (request.user.is_superuser or
                          (request.user.is_tenant_admin and int(tenant_id) == request.user.tenant_id)):
            queryset = queryset.filter(tenant_id=tenant_id)

        page = self.paginate_queryset(queryset)
        if page is not None:
            serializer = self.get_serializer(page, many=True)
            return self.get_paginated_response(serializer.data)

        serializer = self.get_serializer(queryset, many=True)
        return APIResponse(code=200, msg='获取成功', data=serializer.data)

    def retrieve(self, request, *args, **kwargs):
        """
        获取用户详情
        """
        instance = self.get_object()
        serializer = self.get_serializer(instance)
        return APIResponse(code=200, msg='获取成功', data=serializer.data)

    def create(self, request, *args, **kwargs):
        """
        创建用户
        """

        request.data["tenant"] = request.user.tenant_id
        serializer = self.get_serializer(data=request.data, context={'request': request})
        serializer.is_valid(raise_exception=True)
        self.perform_create(serializer)

        headers = self.get_success_headers(serializer.data)
        return APIResponse(code=201, msg='创建成功', data=serializer.data, headers=headers)

    def update(self, request, *args, **kwargs):
        """
        更新用户
        """

        partial = kwargs.pop('partial', False)
        instance = self.get_object()
        request.data["tenant"] = instance.tenant_id
        if 'password' in request.data and len(request.data['password']) > 0:
            request.data['password'] = make_password(request.data['password'])

        serializer = self.get_serializer(instance, data=request.data, partial=partial, context={'request': request})
        serializer.is_valid(raise_exception=True)
        self.perform_update(serializer)

        return APIResponse(code=200, msg='更新成功', data=serializer.data)

    def destroy(self, request, *args, **kwargs):
        """
        删除用户
        """
        # 注释掉这段检查，因为已经通过permission_classes进行检查了
        # if not request.user.is_superuser:
        #     return APIResponse(code=403, msg='只有超级管理员才能删除租户管理员')

        instance = self.get_object()
        self.perform_destroy(instance)
        return APIResponse(code=204, msg='删除成功')


class UserRegisterView(APIView):
    """
    用户注册API - 系统自动分配递增的用户ID
    """
    permission_classes = [AllowAny]  # 允许任何人注册用户

    def post(self, request):
        """
        用户注册 - ID由系统自动生成
        """
        # 创建用户
        serializer = UserRegisterSerializer(data=request.data)

        if serializer.is_valid():
            user = serializer.save()
            from accounts.models import UserOrganization
            user_org_data = {
                'user_id': user.id,
                'organization_id': 663,
                'is_main': 0,
                'position': " ",
                'employee_id': " ",
                'join_date': None
            }
            UserOrganization.objects.create(**user_org_data)
            # 如果成功创建用户，返回用户信息（不包含密码）
            return APIResponse(
                code=201,
                msg='用户注册成功',
                data={
                    'id': user.id,  # 自动生成的ID
                    'username': user.username,
                    'name': user.name,
                    'tenant': user.tenant_id,
                    'tenant_name': user.tenant.name if user.tenant else None,
                    'email': user.email,
                    'phone': user.phone,
                    'is_tenant_admin': user.is_tenant_admin,
                    'status': user.status,
                    'created_at': user.created_at
                }
            )

        # 序列化验证失败，返回错误信息
        return APIResponse(code=400, msg='注册失败', data=serializer.errors)


class DingTalkLoginView(APIView):
    """
    钉钉OAuth2.0登录URL生成器

    参考文档: https://open.dingtalk.com/document/orgapp/obtain-identity-credentials
    """
    permission_classes = [AllowAny]

    def get(self, request):
        """生成钉钉OAuth2.0授权URL"""
        request_id = str(uuid.uuid4())[:8]
        print(f"[{request_id}] ===== 开始生成钉钉登录URL =====")

        try:
            # 获取钉钉配置信息 (使用环境变量或默认值)
            client_id = os.environ.get('DINGTALK_APP_KEY')
            client_secret = os.environ.get('DINGTALK_APP_SECRET')

            # 获取动态回调地址，根据当前请求的主机名构建
            host = request.get_host()

            # 如果回调URL不是通过环境变量指定的，则根据请求动态构建
            redirect_uri = os.environ.get('DINGTALK_CALLBACK_URL')

            # 确保配置信息完整
            if not all([client_id, client_secret, redirect_uri]):
                error_msg = "钉钉配置不完整"
                print(
                    f"[{request_id}] {error_msg}: APP_KEY={client_id}, APP_SECRET={'*' * 8 if client_secret else None}, REDIRECT_URI={redirect_uri}")
                return APIResponse(code=400, msg=error_msg)

            print(f"[{request_id}] 钉钉配置: APP_KEY={client_id}, REDIRECT_URI={redirect_uri}")

            # 获取前端回调地址参数（用于授权后重定向回前端）
            frontend_callback = request.GET.get('callback', request.GET.get('redirect_uri', ''))

            # 获取可选参数
            state = request.GET.get('state', '')
            if frontend_callback and not state:
                # 如果有前端回调但没有state，使用前端地址的哈希值作为state，用于校验
                state = hashlib.md5(frontend_callback.encode()).hexdigest()[:8]

            prompt = request.GET.get('prompt', 'consent')

            # URL编码重定向URI
            redirect_uri_encoded = urllib.parse.quote(redirect_uri, safe='')
            print(f"[{request_id}] 编码后的回调URL: {redirect_uri_encoded}")

            # 构建OAuth2.0认证URL
            auth_url = f"https://login.dingtalk.com/oauth2/auth"
            auth_params = [
                f"client_id={client_id}",
                f"response_type=code",
                f"scope=openid",
                f"redirect_uri={redirect_uri_encoded}",
                f"prompt={prompt}"
            ]

            # 添加可选参数
            if state:
                auth_params.append(f"state={state}")
                print(f"[{request_id}] 添加state参数: {state}")

            oauth_url = f"{auth_url}?{'&'.join(auth_params)}"
            print(f"[{request_id}] 生成的OAuth2.0 URL: {oauth_url}")

            # 计算当前时间戳，与老版本兼容
            timestamp = str(int(time.time() * 1000))

            # 生成临时签名，确保与老版本兼容
            signature_str = client_secret + timestamp + client_secret
            signature = hashlib.sha256(signature_str.encode()).hexdigest()

            # 构建响应数据
            response_data = {
                # OAuth2.0标准参数
                "oauth_url": oauth_url,
                "client_id": client_id,
                "redirect_uri": redirect_uri,

                # 兼容旧版前端的参数
                "appId": client_id,
                "timestamp": timestamp,
                "signature": signature
            }

            # 如果有前端回调URL，也添加到响应中
            if frontend_callback:
                response_data["frontend_callback"] = frontend_callback
                print(f"[{request_id}] 前端回调URL: {frontend_callback}")

                # 在生成的OAuth URL中附加前端回调信息到state参数
                if state and frontend_callback:
                    state_with_callback = f"{state}_{urllib.parse.quote(frontend_callback)}"
                    oauth_url_with_callback = oauth_url.replace(f"state={state}", f"state={state_with_callback}")
                    response_data["oauth_url_with_callback"] = oauth_url_with_callback
                    print(f"[{request_id}] 生成带前端回调的OAuth URL: {oauth_url_with_callback}")

            print(f"[{request_id}] ===== 完成生成钉钉登录URL =====")
            return APIResponse(code=200, msg="成功生成钉钉登录URL", data=response_data)

        except Exception as e:
            error_msg = str(e)
            print(f"[{request_id}] 生成钉钉登录URL异常: {error_msg}")
            print(f"[{request_id}] 详细错误: {traceback.format_exc()}")
            return APIResponse(code=500, msg=f"生成钉钉登录URL失败: {error_msg}")


def create_request_session():
    """创建带重试功能的请求会话"""
    session = requests.Session()
    retry = requests.adapters.Retry(
        total=3,
        backoff_factor=0.5,
        status_forcelist=[500, 502, 503, 504]
    )
    adapter = requests.adapters.HTTPAdapter(max_retries=retry)
    session.mount('http://', adapter)
    session.mount('https://', adapter)
    return session


class DingTalkCallbackView(APIView):
    """
    钉钉OAuth2.0回调处理视图

    处理钉钉授权登录后的回调，获取用户信息并完成登录
    参考文档: https://open.dingtalk.com/document/isvapp/tutorial-enabling-login-to-third-party-websites
    """
    permission_classes = [AllowAny]

    def get(self, request):
        """处理钉钉OAuth2.0授权回调，用授权码换取用户信息并完成登录"""
        request_id = uuid.uuid4().hex[:8]
        print(f"[{request_id}] ===== 开始处理钉钉OAuth2.0回调 =====")

        # 获取授权码和状态参数
        code = request.GET.get('code')
        state = request.GET.get('state', '')

        print(f"[{request_id}] 收到钉钉授权回调:")
        print(f"[{request_id}] 授权码: {code[:4]}...{code[-4:] if code else 'None'}")
        print(f"[{request_id}] State: {state}")

        # 从state参数中提取前端回调URL（如果有）
        frontend_callback = ''
        if state and '_' in state:
            # 状态格式: <original_state>_<encoded_frontend_url>
            try:
                parts = state.split('_', 1)
                if len(parts) == 2:
                    state = parts[0]
                    frontend_callback = urllib.parse.unquote(parts[1])
                    print(f"[{request_id}] 从state提取前端回调URL: {frontend_callback}")
            except Exception as e:
                print(f"[{request_id}] 解析state参数异常: {str(e)}")

        # 如果没有从state中提取到前端回调，则查找请求参数
        if not frontend_callback:
            frontend_callback = request.GET.get('redirect_uri', '')

        print(f"[{request_id}] 前端重定向URI: {frontend_callback}")

        # 校验授权码
        if not code:
            error_msg = "缺少授权码(code)参数"
            print(f"[{request_id}] {error_msg}")

            if frontend_callback:
                # 重定向到前端并带上错误信息
                error_redirect = f"{frontend_callback}?error=missing_code&error_msg={urllib.parse.quote(error_msg)}&state={state}"
                return HttpResponseRedirect(error_redirect)

            return APIResponse(code=400, msg=error_msg)

        try:
            # 获取钉钉应用参数
            client_id = os.environ.get('DINGTALK_APP_KEY', 'dingurc2u9l1m2czwbgo')
            client_secret = os.environ.get('DINGTALK_APP_SECRET',
                                           'N1hVdbC5XqLiqe5D1yN7CYbKLGPj4tvnWGuZxm5sfu-xE4u2XU6x6XnsOMKPD7FP')

            print(f"[{request_id}] 钉钉应用信息: AppKey={client_id[:4]}...{client_id[-4:] if client_id else 'None'}")

            # 步骤1: 使用授权码换取访问令牌
            print(f"[{request_id}] 步骤1: 使用授权码换取访问令牌")
            session = create_request_session()

            # 构造访问令牌请求
            token_url = "https://api.dingtalk.com/v1.0/oauth2/userAccessToken"
            token_data = {
                "clientId": client_id,
                "clientSecret": client_secret,
                "code": code,
                "grantType": "authorization_code"
            }

            print(f"[{request_id}] 发送授权码请求: {token_data}")

            # 发送请求获取访问令牌
            token_response = session.post(
                token_url,
                json=token_data,
                headers={"Content-Type": "application/json"}
            )

            print(f"[{request_id}] 授权码请求响应状态: {token_response.status_code}")

            if token_response.status_code != 200:
                error_msg = f"获取访问令牌失败，状态码: {token_response.status_code}"
                print(f"[{request_id}] {error_msg}")
                print(f"[{request_id}] 响应内容: {token_response.text}")

                if frontend_callback:
                    error_redirect = f"{frontend_callback}?error=token_error&error_msg={urllib.parse.quote(error_msg)}&state={state}"
                    return HttpResponseRedirect(error_redirect)

                return APIResponse(code=401, msg='授权码无效或已过期，请重新扫码登录')

            # 解析访问令牌响应
            token_result = token_response.json()
            print(f"[{request_id}] 获取访问令牌响应: {json.dumps(token_result, ensure_ascii=False)}")

            access_token = token_result.get('accessToken')
            refresh_token = token_result.get('refreshToken')
            expires_in = token_result.get('expireIn')

            print(
                f"[{request_id}] 获取访问令牌成功: accessToken={access_token[:4]}...{access_token[-4:] if access_token else 'None'}")

            if not access_token:
                error_msg = "获取访问令牌失败，响应中缺少accessToken"
                print(f"[{request_id}] {error_msg}")
                print(f"[{request_id}] 响应内容: {token_result}")

                if frontend_callback:
                    error_redirect = f"{frontend_callback}?error=missing_token&error_msg={urllib.parse.quote(error_msg)}&state={state}"
                    return HttpResponseRedirect(error_redirect)

                return APIResponse(code=401, msg='获取访问令牌失败，请重新登录')

            # 获取用户唯一标识 //YOLO
            union_id = token_result.get('unionId')
            if not union_id:
                print(f"[{request_id}] 警告: 访问令牌响应中缺少unionId，将从用户信息中获取")

            # 步骤2: 使用访问令牌获取用户基本信息
            print(f"[{request_id}] 步骤2: 使用访问令牌获取用户信息")
            user_info_url = "https://api.dingtalk.com/v1.0/contact/users/me"
            user_info_headers = {
                "x-acs-dingtalk-access-token": access_token
            }

            # 发送请求获取用户信息
            user_response = session.get(user_info_url, headers=user_info_headers)

            if user_response.status_code != 200:
                error_msg = f"获取用户信息失败，状态码: {user_response.status_code}"
                print(f"[{request_id}] {error_msg}")
                print(f"[{request_id}] 响应内容: {user_response.text}")

                if frontend_callback:
                    error_redirect = f"{frontend_callback}?error=user_info_error&error_msg={urllib.parse.quote(error_msg)}&state={state}"
                    return HttpResponseRedirect(error_redirect)

                return APIResponse(code=401, msg='获取用户信息失败，请稍后重试')

            # 解析用户信息响应
            user_info = user_response.json()
            print(f"[{request_id}] 获取到用户信息: {json.dumps(user_info, ensure_ascii=False)}")

            # 保存原始钉钉用户信息
            original_dingtalk_info = user_info.copy()

            # 提取关键用户信息
            if not union_id:
                union_id = user_info.get('unionId')

            user_id = user_info.get('id', '')
            name = user_info.get('name', user_info.get('nick', ''))
            mobile = user_info.get('mobile', '')
            email = user_info.get('email', '')

            # 如果user_id为空，尝试通过unionId获取userId
            if not user_id and union_id:
                print(f"[{request_id}] 尝试通过unionId获取userId")
                user_id = get_userid_by_unionid(session, union_id, request_id)

                if user_id:
                    print(f"[{request_id}] 成功通过unionId获取到userId: {user_id}")
                    # 将获取到的userId添加到原始用户信息中
                    original_dingtalk_info['userid'] = user_id
                else:
                    print(f"[{request_id}] 通过unionId获取userId失败")

            if not union_id:
                error_msg = "无法获取用户唯一标识(unionId)"
                print(f"[{request_id}] {error_msg}")

                if frontend_callback:
                    error_redirect = f"{frontend_callback}?error=missing_union_id&error_msg={urllib.parse.quote(error_msg)}&state={state}"
                    return HttpResponseRedirect(error_redirect)

                return APIResponse(code=401, msg='获取用户身份失败，请重新授权')

            # 步骤3: 在系统中查找或创建用户
            print(f"[{request_id}] 步骤3: 查找或创建用户")
            from .models import User, Tenant

            # 尝试通过钉钉unionId、userId和手机号查找用户
            user = find_user_by_dingtalk_info(unionid=union_id, userid=user_id, mobile=mobile)

            if user:
                print(f"[{request_id}] 找到现有用户: id={user.id}, username={user.username}")

                # 更新用户信息
                if name and user.name != name:
                    user.name = name
                    print(f"[{request_id}] 更新用户名称: {name}")

                # 更新其他可能变更的信息
                if mobile and not user.phone:
                    user.phone = mobile
                if email and not user.email:
                    user.email = email

                user.save(update_fields=['name', 'phone', 'email'])
            else:
                print(f"[{request_id}] 用户不存在，将创建新用户: {union_id}")
                # 创建一个默认租户或使用现有租户
                tenant = Tenant.objects.first()
                if not tenant:
                    print(f"[{request_id}] 找不到默认租户，创建新租户")
                    tenant = Tenant.objects.create(
                        name="默认租户",
                        code=f"default_{uuid.uuid4().hex[:6]}"
                    )

                # 始终使用自增ID作为用户ID
                max_id = User.objects.all().order_by('-id').first()
                new_id = 1
                if max_id and hasattr(max_id, 'id'):
                    new_id = max_id.id + 1
                print(f"[{request_id}] 使用自增ID作为用户ID: {new_id}")

                # 判断用户名是否存在，如果存在则使用其他标识符
                username = mobile
                if not username or User.objects.filter(username=username).exists():
                    # 如果手机号为空或已存在，使用unionId作为用户名
                    username = union_id

                    # 如果unionId也已存在，添加随机后缀
                    if User.objects.filter(username=username).exists():
                        username = f"{union_id}_{uuid.uuid4().hex[:6]}"

                    print(f"[{request_id}] 用户名 {mobile} 无效或已存在，使用新用户名: {username}")

                # 设置默认密码为Dd加手机号后6位，如果手机号为空则使用unionId前6位
                password = f"Dd{mobile[-6:]}" if mobile and len(mobile) >= 6 else f"Dd{union_id[:6]}"
                print(f"[{request_id}] 设置初始密码，格式: Dd+手机号后6位")

                # 创建新用户
                user = User.objects.create(
                    id=new_id,
                    username=username,
                    name=name or f"钉钉用户_{union_id[:8]}",
                    tenant=tenant,
                    phone=mobile,
                    email=email,
                    userid=user_id,  # 保存钉钉的userid字段
                    password=make_password(password)
                )
                print(f"[{request_id}] 创建新用户: id={user.id}, username={user.username}, userid={user_id}")

            # 步骤4: 生成JWT令牌
            print(f"[{request_id}] 步骤4: 生成JWT令牌")
            from .views import UserLoginView
            login_view = UserLoginView()
            token_data = login_view.generate_token_for_user(user)

            # 更新用户最后登录时间
            user.last_login_at = timezone.now()
            user.save(update_fields=['last_login_at'])

            # 准备用户数据
            user_data = {
                'id': user.id,
                'username': user.username,
                'name': user.name,
                'tenant_id': user.tenant.id if user.tenant else None,
                'tenant_name': user.tenant.name if user.tenant else None,
                'is_tenant_admin': user.is_tenant_admin,
                'is_superuser': user.is_superuser,
                'status': user.status,
                'token': {
                    'access': token_data.get('access'),
                    'refresh': token_data.get('refresh'),
                },
                'dingtalk_info': {
                    'unionid': union_id,
                    'userid': user_id,
                    'access_token': access_token,
                    'refresh_token': refresh_token,
                    'expires_in': expires_in
                },
                'original_dingtalk_info': original_dingtalk_info  # 添加原始钉钉信息
            }

            # 保存token到数据库
            login_view.save_token_to_database(
                user,
                token_data.get('access'),
                token_data.get('refresh')
            )

            print(f"[{request_id}] ===== 完成处理钉钉OAuth2.0回调 =====")
            return APIResponse(code=200, msg='登录成功', data=user_data)

        except Exception as e:
            error_msg = str(e)
            print(f"[{request_id}] 处理钉钉回调异常: {error_msg}")
            print(f"[{request_id}] 详细错误: {traceback.format_exc()}")

            if frontend_callback:
                error_redirect = f"{frontend_callback}?error=server_error&error_msg={urllib.parse.quote(error_msg)}&state={state}"
                return HttpResponseRedirect(error_redirect)

            return APIResponse(code=500, msg=f"处理钉钉回调失败: {error_msg}")


class DingTalkTestAuthView(APIView):
    """
    测试钉钉授权API
    """
    permission_classes = [AllowAny]  # 允许任何人访问

    def get(self, request):
        """测试钉钉API的临时授权码处理"""
        try:
            # 获取测试用的授权码
            auth_code = request.GET.get('authCode')
            if not auth_code:
                return APIResponse(code=400, msg='请提供测试用的授权码')

            print(f"测试钉钉授权码: {auth_code}")

            # 获取配置信息
            app_id = os.environ.get('DINGTALK_APP_KEY')
            app_secret = os.environ.get('DINGTALK_APP_SECRET')

            # 使用测试授权码重新构建请求
            # 使用本地时间戳，不依赖钉钉服务器时间
            t = time.time()
            timestamp = str(int(round(t * 1000)))
            print(f"使用本地时间戳: {timestamp}")

            # 不同的签名生成方式，用于测试
            # 方式1：标准方式
            signature1 = base64.b64encode(
                hmac.new(
                    app_secret.encode('utf-8'),
                    timestamp.encode('utf-8'),
                    digestmod=hashlib.sha256
                ).digest()
            ).decode('utf-8')

            # 方式2：带换行符的方式
            signature2_str = timestamp + "\n" + app_secret
            signature2 = base64.b64encode(
                hmac.new(
                    app_secret.encode('utf-8'),
                    signature2_str.encode('utf-8'),
                    digestmod=hashlib.sha256
                ).digest()
            ).decode('utf-8')

            # 测试不同的签名方式
            test_results = []

            # 测试方式1
            url = "https://oapi.dingtalk.com/sns/getuserinfo_bycode"
            headers = {'Content-Type': 'application/json'}
            data = {'tmp_auth_code': auth_code}

            params1 = {
                'accessKey': app_id,
                'timestamp': timestamp,
                'signature': signature1
            }

            response1 = requests.post(url, params=params1, headers=headers, json=data)
            result1 = response1.json()
            test_results.append({
                "method": "标准签名",
                "signature": signature1,
                "url": response1.url,
                "status_code": response1.status_code,
                "result": result1
            })

            # 测试方式2
            params2 = {
                'accessKey': app_id,
                'timestamp': timestamp,
                'signature': signature2
            }

            response2 = requests.post(url, params=params2, headers=headers, json=data)
            result2 = response2.json()
            test_results.append({
                "method": "带换行符签名",
                "signature": signature2,
                "url": response2.url,
                "status_code": response2.status_code,
                "result": result2
            })

            # 测试方式3 - URL编码签名
            params3 = {
                'accessKey': app_id,
                'timestamp': timestamp,
                'signature': urllib.parse.quote_plus(signature1)
            }

            response3 = requests.post(url, params=params3, headers=headers, json=data)
            result3 = response3.json()
            test_results.append({
                "method": "URL编码签名",
                "signature": urllib.parse.quote_plus(signature1),
                "url": response3.url,
                "status_code": response3.status_code,
                "result": result3
            })

            return APIResponse(
                code=200,
                msg='测试完成',
                data={
                    'test_results': test_results,
                    'appId': app_id,
                    'timestamp': timestamp
                }
            )

        except Exception as e:
            error_msg = str(e)
            print(f"测试钉钉授权异常: {error_msg}")
            return APIResponse(code=500, msg=f'测试失败: {error_msg}')


class DingTalkAuthCodeView(APIView):
    """
    钉钉授权码测试视图
    """
    permission_classes = [AllowAny]

    def add_cors_headers(self, response):
        response["Access-Control-Allow-Origin"] = "*"
        response["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
        response["Access-Control-Allow-Headers"] = "Content-Type, Authorization"
        return response

    def options(self, request, *args, **kwargs):
        response = Response()
        return self.add_cors_headers(response)

    def get(self, request, *args, **kwargs):
        """
        处理授权码获取用户基本信息
        """
        auth_code = request.GET.get('code')
        if not auth_code:
            response = JsonResponse({"error": "授权码不能为空"}, status=400)
            return self.add_cors_headers(response)

        try:
            # 获取钉钉用户基本信息
            user_info = get_dingtalk_user_info(auth_code)

            if not user_info:
                response = JsonResponse({"error": "获取用户信息失败"}, status=400)
                return self.add_cors_headers(response)

            # 返回用户基本信息
            response_data = {
                "user_info": user_info,
                "unionid": user_info.get("unionid"),
                "nick": user_info.get("nick"),
                "openid": user_info.get("openid")
            }

            response = JsonResponse(response_data)
            return self.add_cors_headers(response)

        except Exception as e:
            error_msg = str(e)
            print(f"处理授权码异常: {error_msg}")
            print(f"详细错误: {traceback.format_exc()}")
            response = JsonResponse({"error": f"登录失败: {error_msg}"}, status=400)
            return self.add_cors_headers(response)


def get_dingtalk_user_info(auth_code):
    """
    使用临时授权码获取用户访问令牌，并获取基本用户信息

    参数:
        auth_code: 钉钉OAuth2.0临时授权码（每个授权码只能使用一次）

    返回:
        钉钉用户基本信息字典（包含unionid、nick等字段）
    """
    request_id = str(uuid.uuid4())[:8]
    print(f"[{request_id}] ===== 调用已废弃的get_dingtalk_user_info函数 =====")
    print(f"[{request_id}] 请改用DingTalkCallbackView中的逻辑获取用户信息")

    try:
        # 从环境变量获取钉钉应用信息
        client_id = os.environ.get('DINGTALK_APP_KEY', 'dingurc2u9l1m2czwbgo')
        client_secret = os.environ.get('DINGTALK_APP_SECRET',
                                       'N1hVdbC5XqLiqe5D1yN7CYbKLGPj4tvnWGuZxm5sfu-xE4u2XU6x6XnsOMKPD7FP')

        # 步骤1: 使用授权码获取用户访问令牌
        token_url = "https://api.dingtalk.com/v1.0/oauth2/userAccessToken"
        token_payload = {
            "clientId": client_id,
            "clientSecret": client_secret,
            "code": auth_code,
            "grantType": "authorization_code"
        }
        headers = {'Content-Type': 'application/json'}

        token_response = requests.post(token_url, json=token_payload, headers=headers)

        if token_response.status_code != 200:
            raise Exception(f"获取访问令牌失败: HTTP {token_response.status_code}, {token_response.text}")

        token_result = token_response.json()
        access_token = token_result.get('accessToken')
        unionid = token_result.get('unionId')

        if not access_token:
            raise Exception("响应中缺少访问令牌")

        # 步骤2: 使用访问令牌获取用户基本信息
        user_info_url = "https://api.dingtalk.com/v1.0/contact/users/me"
        user_info_headers = {
            'Content-Type': 'application/json',
            'x-acs-dingtalk-access-token': access_token
        }

        user_info_response = requests.get(user_info_url, headers=user_info_headers)

        if user_info_response.status_code != 200:
            # 如果获取用户信息失败但有unionId，构造基本信息返回
            if unionid:
                return {
                    "unionid": unionid,
                    "nick": "钉钉用户",
                    "original_info": None
                }
            raise Exception(f"获取用户信息失败: HTTP {user_info_response.status_code}, {user_info_response.text}")

        user_info = user_info_response.json()

        # 构造返回结果
        result_user_info = {
            "unionid": unionid or user_info.get('unionId'),
            "nick": user_info.get('nick', user_info.get('name', '钉钉用户')),
            "openid": user_info.get('openId'),
            "userId": user_info.get('userId'),
            "original_info": user_info  # 添加原始钉钉用户信息
        }

        return result_user_info

    except Exception as e:
        print(f"获取钉钉用户信息异常: {str(e)}")
        print(f"详细错误: {traceback.format_exc()}")
        raise Exception(f"获取用户信息异常: {str(e)}")


class DingTalkTokenView(APIView):
    """
    钉钉令牌获取视图 - 使用OAuth2.0授权码获取访问令牌并获取用户信息

    参考文档: https://open.dingtalk.com/document/isvapp/tutorial-enabling-login-to-third-party-websites
    注意: 此视图可同时作为直接访问的API端点和OAuth回调处理端点使用
    """
    permission_classes = [AllowAny]

    def get(self, request):
        """GET方法处理钉钉授权码，获取用户信息并生成JWT令牌（与POST方法相同）"""
        # 如果有code参数，表示这是钉钉的OAuth回调
        if 'code' in request.GET:
            print(f"检测到OAuth回调请求，转发到回调处理")
            callback_view = DingTalkCallbackView()
            return callback_view.get(request)

        # 否则视为正常API调用
        return self._process_auth_code(request)

    def post(self, request):
        """POST方法处理钉钉授权码，获取用户信息并生成JWT令牌"""
        return self._process_auth_code(request)

    def _process_auth_code(self, request):
        """处理授权码并返回用户信息和令牌"""
        request_id = uuid.uuid4().hex[:8]
        print(f"[{request_id}] ===== 开始处理钉钉授权码获取令牌 =====")

        # 尝试从不同位置获取授权码 - 优先从GET参数获取（兼容前端直接跳转的情况）
        # 同时支持code和authCode两个参数名
        code = request.GET.get('code') or request.GET.get('authCode')
        if not code and request.method == 'POST':
            # 如果是POST请求，则尝试从请求体获取
            code = request.data.get('code') or request.data.get('authCode')

        print(f"[{request_id}] 收到授权码: {code[:4]}...{code[-4:] if code else 'None'}")
        print(f"[{request_id}] 请求方法: {request.method}")
        print(f"[{request_id}] 请求参数: {request.GET}")
        if request.method == 'POST':
            print(f"[{request_id}] 请求体: {request.data}")

        # 校验授权码
        if not code:
            print(f"[{request_id}] 缺少授权码")
            return APIResponse(code=400, msg='缺少授权码(code)参数')

        # 获取钉钉应用配置
        client_id = os.environ.get('DINGTALK_APP_KEY', 'dingurc2u9l1m2czwbgo')
        client_secret = os.environ.get('DINGTALK_APP_SECRET',
                                       'N1hVdbC5XqLiqe5D1yN7CYbKLGPj4tvnWGuZxm5sfu-xE4u2XU6x6XnsOMKPD7FP')

        print(f"[{request_id}] 应用配置: AppKey={client_id[:4]}...{client_id[-4:]}")

        try:
            # 步骤1: 使用授权码获取用户访问令牌
            print(f"[{request_id}] 步骤1: 使用授权码换取用户访问令牌")
            session = create_request_session()

            # 构造访问令牌请求
            token_url = "https://api.dingtalk.com/v1.0/oauth2/userAccessToken"
            token_data = {
                "clientId": client_id,
                "clientSecret": client_secret,
                "code": code,
                "grantType": "authorization_code"
            }

            print(f"[{request_id}] 发送授权码请求: {token_data}")

            # 发送请求获取访问令牌
            token_response = session.post(
                token_url,
                json=token_data,
                headers={"Content-Type": "application/json"}
            )

            print(f"[{request_id}] 授权码请求响应状态: {token_response.status_code}")

            if token_response.status_code != 200:
                error_msg = f"获取访问令牌失败，状态码: {token_response.status_code}, 内容: {token_response.text}"
                print(f"[{request_id}] {error_msg}")

                # 检查是否为授权码无效的错误
                response_json = token_response.json() if token_response.text else {}
                error_code = response_json.get('code', '')
                error_message = response_json.get('message', '')

                if 'authCode' in error_code or '临时授权码' in error_message:
                    return APIResponse(code=401, msg='授权码无效或已过期，请重新扫码登录')

                return APIResponse(code=401, msg='授权失败，请重新登录')

            # 解析访问令牌响应
            token_result = token_response.json()
            print(f"[{request_id}] 获取访问令牌响应: {json.dumps(token_result, ensure_ascii=False)}")

            access_token = token_result.get('accessToken')
            refresh_token = token_result.get('refreshToken')
            expires_in = token_result.get('expireIn')

            if not access_token:
                error_msg = "获取访问令牌失败，响应中缺少accessToken"
                print(f"[{request_id}] {error_msg}")
                return APIResponse(code=401, msg='系统错误，未能获取访问凭证')

            # 获取用户唯一标识
            union_id = token_result.get('unionId')

            # 步骤2: 使用访问令牌获取用户基本信息
            print(f"[{request_id}] 步骤2: 使用访问令牌获取用户信息")
            user_info_url = "https://api.dingtalk.com/v1.0/contact/users/me"
            user_info_headers = {
                "x-acs-dingtalk-access-token": access_token
            }

            # 发送请求获取用户信息
            user_response = session.get(user_info_url, headers=user_info_headers)

            if user_response.status_code != 200:
                error_msg = f"获取用户信息失败，状态码: {user_response.status_code}"
                print(f"[{request_id}] {error_msg}")
                print(f"[{request_id}] 响应内容: {user_response.text}")

                return APIResponse(code=401, msg='获取用户信息失败，请稍后重试')

            # 解析用户信息响应
            user_info = user_response.json()
            print(f"[{request_id}] 获取到用户信息: {json.dumps(user_info, ensure_ascii=False)}")

            # 保存原始钉钉用户信息
            original_dingtalk_info = user_info.copy()

            # 提取关键用户信息
            if not union_id:
                union_id = user_info.get('unionId')

            user_id = user_info.get('id', '')
            name = user_info.get('name', user_info.get('nick', ''))
            mobile = user_info.get('mobile', '')
            email = user_info.get('email', '')

            # 如果user_id为空，尝试通过unionId获取userId
            if not user_id and union_id:
                print(f"[{request_id}] 尝试通过unionId获取userId")
                user_id = get_userid_by_unionid(session, union_id, request_id)

                if user_id:
                    print(f"[{request_id}] 成功通过unionId获取到userId: {user_id}")
                    # 将获取到的userId添加到原始用户信息中
                    original_dingtalk_info['userid'] = user_id
                else:
                    print(f"[{request_id}] 通过unionId获取userId失败")

            if not union_id:
                error_msg = "无法获取用户唯一标识(unionId)"
                print(f"[{request_id}] {error_msg}")

                if frontend_callback:
                    error_redirect = f"{frontend_callback}?error=missing_union_id&error_msg={urllib.parse.quote(error_msg)}&state={state}"
                    return HttpResponseRedirect(error_redirect)

                return APIResponse(code=401, msg='获取用户身份失败，请重新授权')

            # 步骤3: 在系统中查找或创建用户
            print(f"[{request_id}] 步骤3: 查找或创建用户")
            from .models import User, Tenant

            # 尝试通过钉钉unionId、userId和手机号查找用户
            user = find_user_by_dingtalk_info(unionid=union_id, userid=user_id, mobile=mobile)

            if user:
                print(f"[{request_id}] 找到现有用户: id={user.id}, username={user.username}")

                # 更新用户信息
                if name and user.name != name:
                    user.name = name
                    print(f"[{request_id}] 更新用户名称: {name}")

                # 更新其他可能变更的信息
                if mobile and not user.phone:
                    user.phone = mobile
                if email and not user.email:
                    user.email = email

                user.save(update_fields=['name', 'phone', 'email'])
            else:
                print(f"[{request_id}] 用户不存在，将创建新用户: {union_id}")
                # 创建一个默认租户或使用现有租户
                tenant = Tenant.objects.first()
                if not tenant:
                    print(f"[{request_id}] 找不到默认租户，创建新租户")
                    tenant = Tenant.objects.create(
                        name="默认租户",
                        code=f"default_{uuid.uuid4().hex[:6]}"
                    )

                # 始终使用自增ID作为用户ID
                max_id = User.objects.all().order_by('-id').first()
                new_id = 1
                if max_id and hasattr(max_id, 'id'):
                    new_id = max_id.id + 1
                print(f"[{request_id}] 使用自增ID作为用户ID: {new_id}")

                # 判断用户名是否存在，如果存在则使用其他标识符
                username = mobile
                if not username or User.objects.filter(username=username).exists():
                    # 如果手机号为空或已存在，使用unionId作为用户名
                    username = union_id

                    # 如果unionId也已存在，添加随机后缀
                    if User.objects.filter(username=username).exists():
                        username = f"{union_id}_{uuid.uuid4().hex[:6]}"

                    print(f"[{request_id}] 用户名 {mobile} 无效或已存在，使用新用户名: {username}")

                # 设置默认密码为Dd加手机号后6位，如果手机号为空则使用unionId前6位
                password = f"Dd{mobile[-6:]}" if mobile and len(mobile) >= 6 else f"Dd{union_id[:6]}"
                print(f"[{request_id}] 设置初始密码，格式: Dd+手机号后6位")

                # 创建新用户
                user = User.objects.create(
                    id=new_id,
                    username=username,
                    name=name or f"钉钉用户_{union_id[:8]}",
                    tenant=tenant,
                    phone=mobile,
                    email=email,
                    userid=user_id,  # 保存钉钉的userid字段
                    password=make_password(password)
                )
                print(f"[{request_id}] 创建新用户: id={user.id}, username={user.username}, userid={user_id}")

            # 步骤4: 生成JWT令牌
            print(f"[{request_id}] 步骤4: 生成JWT令牌")
            from .views import UserLoginView
            login_view = UserLoginView()
            token_data = login_view.generate_token_for_user(user)

            # 更新用户最后登录时间
            user.last_login_at = timezone.now()
            user.save(update_fields=['last_login_at'])

            # 准备用户数据
            user_data = {
                'id': user.id,
                'username': user.username,
                'name': user.name,
                'tenant_id': user.tenant.id if user.tenant else None,
                'tenant_name': user.tenant.name if user.tenant else None,
                'is_tenant_admin': user.is_tenant_admin,
                'is_superuser': user.is_superuser,
                'status': user.status,
                'token': {
                    'access': token_data.get('access'),
                    'refresh': token_data.get('refresh'),
                },
                'dingtalk_info': {
                    'unionid': union_id,
                    'userid': user_id,
                    'access_token': access_token,
                    'refresh_token': refresh_token,
                    'expires_in': expires_in
                },
                'original_dingtalk_info': original_dingtalk_info  # 添加原始钉钉信息
            }

            # 保存token到数据库
            login_view.save_token_to_database(
                user,
                token_data.get('access'),
                token_data.get('refresh')
            )

            print(f"[{request_id}] ===== 完成处理钉钉授权码获取令牌 =====")
            return APIResponse(code=200, msg='登录成功', data=user_data)

        except Exception as e:
            error_msg = str(e)
            print(f"[{request_id}] 处理钉钉授权码异常: {error_msg}")
            print(f"[{request_id}] 详细错误: {traceback.format_exc()}")

            # 特殊处理授权码问题
            if any(keyword in error_msg.lower() for keyword in
                   ["不合法的临时授权码", "invalid", "notfound", "不存在", "invalid_code"]):
                return APIResponse(code=401, msg='授权码无效，请重新扫码登录')

            # 特殊处理授权码已被使用
            if any(keyword in error_msg.lower() for keyword in ["已被使用", "been used", "已使用"]):
                return APIResponse(code=401, msg='授权码已被使用，请重新扫码登录')

            return APIResponse(code=500, msg='登录失败，系统异常，请稍后重试')


def get_userid_by_unionid(session, unionid, request_id):
    """
    通过unionId获取userId

    参考文档: https://open.dingtalk.com/document/orgapp/query-a-user-by-the-union-id

    注意：此接口需要使用应用的access_token而非用户的access_token
    """
    if not unionid:
        print(f"[{request_id}] 无法获取userId: unionId为空")
        return ""

    try:
        # 获取应用的access_token
        client_id = os.environ.get('DINGTALK_APP_KEY', 'dingurc2u9l1m2czwbgo')
        client_secret = os.environ.get('DINGTALK_APP_SECRET',
                                       'N1hVdbC5XqLiqe5D1yN7CYbKLGPj4tvnWGuZxm5sfu-xE4u2XU6x6XnsOMKPD7FP')

        # 获取应用的access_token
        app_token_url = "https://oapi.dingtalk.com/gettoken"
        app_token_params = {
            "appkey": client_id,
            "appsecret": client_secret
        }

        print(f"[{request_id}] 获取应用access_token")
        app_token_response = session.get(app_token_url, params=app_token_params)

        if app_token_response.status_code != 200:
            print(f"[{request_id}] 获取应用access_token失败，状态码: {app_token_response.status_code}")
            print(f"[{request_id}] 响应内容: {app_token_response.text}")
            return ""

        app_token_result = app_token_response.json()
        print(f"[{request_id}] 应用access_token响应: {json.dumps(app_token_result, ensure_ascii=False)}")

        if app_token_result.get("errcode") != 0:
            print(f"[{request_id}] 获取应用access_token错误: {app_token_result.get('errmsg', '未知错误')}")
            return ""

        app_access_token = app_token_result.get("access_token", "")

        if not app_access_token:
            print(f"[{request_id}] 无法获取应用access_token")
            return ""

        print(f"[{request_id}] 成功获取应用access_token: {app_access_token[:10]}...")

        # 接口URL
        url = "https://oapi.dingtalk.com/topapi/user/getbyunionid"

        # 请求参数
        params = {
            "access_token": app_access_token
        }

        # 请求体
        data = {
            "unionid": unionid
        }

        # 发送请求
        print(f"[{request_id}] 通过unionId获取userId: {unionid}")
        response = session.post(url, params=params, json=data)

        # 检查响应状态
        if response.status_code != 200:
            print(f"[{request_id}] 获取userId失败，状态码: {response.status_code}")
            print(f"[{request_id}] 响应内容: {response.text}")
            return ""

        # 解析响应
        result = response.json()
        print(f"[{request_id}] 获取userId响应: {json.dumps(result, ensure_ascii=False)}")

        # 检查结果
        if result.get("errcode") != 0:
            print(f"[{request_id}] 获取userId错误: {result.get('errmsg', '未知错误')}")
            return ""

        # 提取userId
        result_data = result.get("result", {})
        userid = result_data.get("userid", "")

        if userid:
            print(f"[{request_id}] 成功获取userId: {userid}")
        else:
            print(f"[{request_id}] 响应中不包含userId")

        return userid

    except Exception as e:
        print(f"[{request_id}] 获取userId异常: {str(e)}")
        print(f"[{request_id}] 详细错误: {traceback.format_exc()}")
        return ""


def find_user_by_dingtalk_info(unionid=None, userid=None, mobile=None):
    """
    通过钉钉unionId、userId或手机号查找用户

    参数:
        unionid: 钉钉unionId
        userid: 钉钉userId
        mobile: 手机号码

    返回:
        找到的用户对象，如果未找到则返回None
    """
    try:
        # 首先通过手机号查找
        if mobile:
            user = User.objects.filter(phone=mobile).first() or User.objects.filter(username=mobile).first()
            if user:
                print(f"通过手机号 {mobile} 找到用户: id={user.id}, username={user.username}")
                return user

        # 尝试通过userid字段查找
        if userid:
            user = User.objects.filter(userid=userid).first()
            if user:
                print(f"通过钉钉userid字段 {userid} 找到用户: id={user.id}, username={user.username}")
                return user

            try:
                # 尝试将userid转换为整数并作为用户id查找
                user_id = int(userid)
                user = User.objects.filter(id=user_id).first()
                if user:
                    print(f"通过userId {userid} 找到用户: id={user.id}, username={user.username}")
                    return user
            except (ValueError, TypeError):
                pass

        if unionid:
            # 尝试通过unionId作为username查找
            user = User.objects.filter(username=unionid).first()
            if user:
                print(f"通过unionId {unionid} 找到用户: id={user.id}, username={user.username}")
                return user

        return None
    except Exception as e:
        print(f"查找钉钉用户异常: {str(e)}")
        print(f"详细错误: {traceback.format_exc()}")
        return None


class DepartmentLeadersView(APIView):
    """
    获取所有部门负责人API

    返回所有部门及其负责人信息，负责人定义为与部门关系中is_main=True的用户
    使用Redis缓存优化查询性能
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        try:
            # 获取当前用户的租户ID
            tenant_id = request.user.tenant_id

            # 定义缓存键
            cache_key = f"department_leaders_{tenant_id}"

            # 尝试从缓存获取数据
            from django.core.cache import cache
            cached_data = cache.get(cache_key)

            if cached_data:
                # 如果缓存存在，直接返回缓存数据
                return APIResponse(
                    code=200,
                    msg="获取部门负责人成功",
                    data=cached_data
                )

            # 缓存不存在，查询数据库
            from .models import Organization
            departments = Organization.objects.filter(tenant_id=tenant_id)

            result = []
            for dept in departments:
                # 查找该部门的负责人（is_main=True的用户）
                leader_relation = UserOrganization.objects.filter(
                    organization_id=dept.id,
                    is_main=True
                ).first()

                leader_info = None
                if leader_relation:
                    user = leader_relation.user
                    leader_info = {
                        "user_id": user.id,
                        "name": user.name,
                        "username": user.username,
                        "phone": user.phone,
                        "email": user.email,
                        "position": leader_relation.position
                    }

                dept_info = {
                    "dept_id": dept.id,
                    "dept_code": dept.org_code,
                    "dept_name": dept.name,
                    "leader": leader_info
                }
                result.append(dept_info)

            # 将结果存入缓存，设置过期时间为1小时
            cache.set(cache_key, result, 60 * 60)

            return APIResponse(
                code=200,
                msg="获取部门负责人成功",
                data=result
            )

        except Exception as e:
            return APIResponse(code=500, msg=f"获取部门负责人失败: {str(e)}")


# 添加缓存清理函数
def clear_department_leaders_cache(tenant_id):
    """
    清除部门负责人缓存
    实现双删策略：先删除缓存，等待数据库操作完成后，再次删除缓存
    """
    from django.core.cache import cache
    import threading
    import time

    cache_key = f"department_leaders_{tenant_id}"

    # 第一次删除缓存
    cache.delete(cache_key)

    # 定义延迟删除函数
    def delayed_delete():
        # 等待一段时间，确保数据库操作完成
        time.sleep(1)
        # 第二次删除缓存
        cache.delete(cache_key)

    # 创建线程执行延迟删除
    thread = threading.Thread(target=delayed_delete)
    thread.daemon = True
    thread.start()
