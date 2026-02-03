import jwt
from django.conf import settings
from django.db import transaction
from rest_framework.views import APIView

from accounts.models import User
from common.common_response import APIResponse
from .models import Knowledge, DepartmentPermission
from .serializers import (
    DepartmentPermissionSerializer,
    KnowledgePermissionDetailSerializer,
    KnowledgePermissionSubmitSerializer
)


class KnowledgePermissionSubmitView(APIView):
    """
    知识库回调接口(简化版)
    接收：用户ID、知识库ID和部门权限信息
    支持：创建、更新、删除知识库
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

        serializer = KnowledgePermissionSubmitSerializer(data=request.data)
        if not serializer.is_valid():
            return APIResponse(code=400, msg="参数错误", data=serializer.errors)

        # 从验证后的数据中获取信息
        knowledge_id = serializer.validated_data['knowledge_id']
        # user_id = serializer.validated_data['user_id']
        # action = serializer.validated_data['action']

        # 获取部门权限信息
        department_permissions = serializer.validated_data.get('department_permissions', [])

        try:
            # 查找用户
            user = User.objects.get(id=user_id)

            with transaction.atomic():
                # 创建或更新知识库
                knowledge, created = Knowledge.objects.update_or_create(
                    knowledge_id=knowledge_id,
                    defaults={
                        'creator': user
                    }
                )

                # 更新部门权限
                if department_permissions:
                    # 先删除已有权限
                    DepartmentPermission.objects.filter(knowledge=knowledge).delete()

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

                        DepartmentPermission.objects.update_or_create(
                            knowledge_id=knowledge.id,
                            department_id=department_id,
                            defaults={
                                'can_view': can_view,
                                'can_edit': can_edit,
                                'can_delete': can_delete,
                                'can_upload': can_upload
                            }
                        )

                return APIResponse(code=200, msg='知识库权限设置已保存', data={
                    "knowledge_id": knowledge_id,
                    "user_id": user_id,
                    # "action": action,
                    "created": created
                })

        except User.DoesNotExist:
            return APIResponse(code=404, msg='找不到用户信息')
        except Exception as e:
            return APIResponse(code=500, msg=f'服务器内部错误: {str(e)}')


class KnowledgePermissionDetailView(APIView):
    """
    知识库回调接口(简化版)
    接收：用户ID、知识库ID和部门权限信息
    支持：创建、更新、删除知识库
    """
    permission_classes = []  # 内部接口，不需要身份验证

    def post(self, request):
        serializer = KnowledgePermissionDetailSerializer(data=request.data)
        if not serializer.is_valid():
            return APIResponse(code=400, msg="参数错误", data=serializer.errors)

        # 从验证后的数据中获取信息
        knowledge_id = serializer.validated_data['knowledge_id']

        try:
            k = Knowledge.objects.get(knowledge_id=knowledge_id)
        except Knowledge.DoesNotExist:
            return APIResponse(code=404, msg='找不到知识库信息')

        try:
            query_result = DepartmentPermission.objects.filter(knowledge_id=k.id).all()

            data = DepartmentPermissionSerializer(query_result, many=True)
            return APIResponse(code=200, msg='', data=data.data)
        except User.DoesNotExist:
            return APIResponse(code=404, msg='找不到用户信息')
        except Exception as e:
            return APIResponse(code=500, msg=f'服务器内部错误: {str(e)}')
