import base64
import json
import logging
import os
from urllib.parse import urljoin

import jwt
import requests
from django.http import JsonResponse, HttpRequest

from accounts.models import User, Organization, UserOrganization
from flowy import settings
from permissions.models import Agent, DepartmentAgentPermission
from permissions.models import Knowledge, DepartmentPermission
from permissions.permissions import get_all_user_departments, \
    get_agent_permission, get_knowledge_permission

# 配置日志
logger = logging.getLogger(__name__)

# 配置目标API地址
TARGET_API_URL = os.getenv('TARGET_API_URL')


def extract_resource_id(request: HttpRequest):
    # 特殊处理 /api/v1/agent/session/create 接口
    if '/api/v1/agent/session/create' in request.get_full_path():
        print("\n" + "=" * 80)
        print(f"extract_resource_id - 处理 /api/v1/agent/session/create 请求")
        print(f"请求路径: {request.get_full_path()}")
        
        # 打印请求体
        try:
            if hasattr(request, 'json_data'):
                print(f"请求体内容 (json_data): {json.dumps(request.json_data, ensure_ascii=False)}")
            else:
                body = request.body.decode('utf-8')
                print(f"请求体内容 (raw): {body}")
                # 尝试解析JSON
                try:
                    json_data = json.loads(body)
                    print(f"JSON解析结果: {json.dumps(json_data, ensure_ascii=False)}")
                except:
                    pass
        except Exception as e:
            print(f"请求体解析失败: {str(e)}")
        
        print("=" * 80 + "\n")
    
    # 获取请求头
    headers = {}
    for key, value in request.headers.items():
        if key.lower() not in ['host', 'content-length']:
            headers[key] = value
    headers["RESOURCE-ID"] = "GET"

    if hasattr(request, "tenant_id"):
        headers["RESOURCE-TENANT"] = str(request.tenant_id)
        logger.info(f"Request Tenant-ID={request.tenant_id}")
    else:
        logger.error("No Tenant ID")
    # 直接使用原始请求体，不做任何处理
    data = request.body if request.body else None

    # 对于文件上传请求，需要特殊处理
    if 'multipart/form-data' in request.headers.get('Content-Type', ''):
        # 使用原始POST数据
        data = request.POST

    url = urljoin(TARGET_API_URL, request.get_full_path())

    # 发送请求到目标API
    try:
        response = requests.request(
            method=request.method,
            url=url,
            headers=headers,
            data=data,
            stream=False  # 用于大文件下载
        )

        if response.status_code == 200:
            if "RESOURCE-ID" in response.headers:
                return response.headers['RESOURCE-ID']
        return None
    except Exception as e:
        print(e)
        return None


class TenantPermission:
    """
    知识库鉴权接口 - 判断用户是否有权限访问知识库
    """
    permission_classes = []  # 鉴权接口，不需要身份验证

    @classmethod
    def do_auth(cls, request):
        """
                Agent权限验证主入口
                """
        # 获取授权头
        auth_header = request.headers.get('Authorization', '')

        if not auth_header.startswith('Bearer '):
            return JsonResponse({'msg': '无效的授权头', 'code': 400})
        token = auth_header.split(' ')[1]

        try:
            # 解析JWT令牌
            payload = jwt.decode(token, settings.SECRET_KEY, algorithms=['HS256'])
            user_id = payload.get('user_id')

            if not user_id:
                return JsonResponse({'msg': '无效的授权头', 'code': 400})
            # 获取用户对象
            try:
                user = User.objects.get(id=user_id)

                def safe_header(value):
                    return base64.b64encode(str(value).encode()).decode()

                # 此处绑定用户信息到请求对象，方便后续处理
                request.META['HTTP_RESOURCE-TENANT'] = user.tenant_id
                # 转发到Go服务需要的用户信息头 方便Go通过上下文获取用户信息
                request.META["HTTP_X_USER_ID"] = str(user.id)
                request.META["HTTP_X_TENANT_ID"] = str(user.tenant_id)
                request.META["HTTP_X_USER_NAME"] = user.username
                request.META["HTTP_X_NAME"] = safe_header(user.name)
                print(f"用户直接部门: {user.get_direct_departments()}")
                # 部门name需要中文需要编码
                department_list = [{"id": department["id"], "name": safe_header(department["name"])} for department in user.get_direct_departments()]
                print(f"部门列表: {department_list}")
                print(f"字符串形式: {json.dumps(department_list)}")
                request.META["HTTP_X_DEPARTMENT"] = json.dumps(department_list)

                request.tenant_id = user.tenant_id
                # 设置用户ID，方便后续处理
                request.user_id = user_id
                request.tenant_id = user.tenant_id  # 租户ID
                request.username = user.username  # 用户名
                request.name = safe_header(user.name)  # 用户姓名
                return None

            except User.DoesNotExist:
                logger.error(f"用户不存在: {user_id}")
                return JsonResponse({'msg': '用户不存在', 'code': 400})

        except Exception:
            return JsonResponse({'msg': '无效的授权头', 'code': 400})


class KnowledgePermission:
    """
    知识库鉴权接口 - 判断用户是否有权限访问知识库
    """
    permission_classes = []  # 鉴权接口，不需要身份验证

    @classmethod
    def do_auth(cls, request):
        """
                Agent权限验证主入口
                """
        # 获取授权头
        auth_header = request.headers.get('Authorization', '')

        if not auth_header.startswith('Bearer '):
            return JsonResponse({'msg': '无效的授权头', 'code': 400})
        token = auth_header.split(' ')[1]

        try:
            # 解析JWT令牌
            payload = jwt.decode(token, settings.SECRET_KEY, algorithms=['HS256'])
            user_id = payload.get('user_id')

            if not user_id:
                return JsonResponse({'msg': '无效的授权头', 'code': 400})

            # 将用户ID添加到请求对象，方便后续处理
            request.user_id = user_id

            # 从请求路径和方法中提取Agent ID和操作类型
            knowledge_id = extract_resource_id(request)
            print(f"获取到当前请求Resource ID: {knowledge_id}")
            if knowledge_id is None:
                # 如果没有Agent ID，则只做身份验证
                return None

            # 检查Agent权限
            # permission = check_agent_permission(user_id, agent_id, permission_type)
            permissions = get_knowledge_permission(user_id, knowledge_id)

            if 'error' in permissions:
                return JsonResponse({'msg': permissions['error'], 'code': 403})

            # 当前请求权限
            request.META["HTTP_RESOURCE-ACTION"] = base64.b64encode(
                json.dumps(permissions['permissions']).encode()).decode()
            # 处理Agent列表接口的特殊情况
            if '/api/v1/knowledge/list' in request.path:
                # 添加用户可访问的AgentID到请求对象
                accessible_knowledge_ids = cls.get_accessible_knowledge_ids(user_id)
                converted_kid_list = [int(x) for x in accessible_knowledge_ids]
                logger.debug(f"用户 {user_id} 可访问的KnowledgeID: {converted_kid_list}")

                # if 'permission_type' in permissions and 'admin' in permissions['permission_type']:
                #     pass
                # else:
                # 如果不是管理员,则添加资源查询限制
                request.META["HTTP_RESOURCE-LIMIT"] = base64.b64encode(
                    json.dumps(converted_kid_list).encode()).decode()

                return None


        except jwt.ExpiredSignatureError:
            return JsonResponse({'msg': '令牌已过期', 'code': 401})
        except jwt.InvalidTokenError:
            return JsonResponse({'msg': '令牌无效', 'code': 401})
        except Exception as e:

            print(e)
            logger.error(f"检查Agent权限时出错: {str(e)}")
            return JsonResponse({'msg': f'服务器内部错误: {str(e)}', 'code': 500})

    @classmethod
    def get_user_permissions(cls, user_id):
        """
        获取用户的所有知识库权限
        返回字典 {knowledge_id: {can_view, can_edit, can_delete, can_upload, reason}}
        基于最低一级组织进行权限筛选
        """
        try:
            # 获取用户对象
            try:
                user = User.objects.get(id=user_id)
            except User.DoesNotExist:
                logger.error(f"用户不存在: {user_id}")
                return {}

            # 1. 用户创建的知识库 - 拥有所有权限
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

            # 2. 获取用户所在的最低一级组织
            lowest_org_ids = set()

            # 使用 UserOrganization 模型获取用户组织关系
            from accounts.models import UserOrganization
            user_orgs = UserOrganization.objects.filter(user=user).select_related('organization')

            for user_org in user_orgs:
                org = user_org.organization
                # 检查该组织是否为最低一级组织（没有子组织）
                if not Organization.objects.filter(parent=org).exists():
                    lowest_org_ids.add(org.id)

            # 如果用户没有最低一级组织，则直接使用所有关联的组织ID
            if not lowest_org_ids:
                logger.warning(f"用户 {user_id} 没有最低一级组织，使用所有相关组织")
                lowest_org_ids = set(
                    UserOrganization.objects.filter(user=user).values_list('organization_id', flat=True))

            # 3. 用户通过最低一级组织权限可访问的知识库
            logger.debug(f"用户 {user_id} 的最低一级组织IDs: {lowest_org_ids}")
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
            # 检查用户是否是租户管理员
            if hasattr(user, 'is_tenant_admin') and user.is_tenant_admin:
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

            # 按知识库ID合并权限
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

            logger.debug(f"用户 {user_id} 可访问的知识库数量: {len(merged_permissions)}")
            return merged_permissions

        except Exception as e:
            logger.error(f"获取用户权限时出错: {str(e)}")
            return {}

    @classmethod
    def get_accessible_knowledge_ids(cls, user_id):
        """
        获取用户可访问的知识库ID列表
        基于最低一级组织进行权限筛选
        """
        try:
            # 获取用户对象
            try:
                user = User.objects.get(id=user_id)
            except User.DoesNotExist:
                logger.error(f"用户不存在: {user_id}")
                return []

            # 1. 获取用户创建的知识库ID列表
            user_created_ids = list(Knowledge.objects.filter(
                creator_id=user_id
            ).values_list('knowledge_id', flat=True))
            logger.debug(f"用户 {user_id} 创建的知识库数量: {len(user_created_ids)}")

            # 用户创建的知识库自动有权限访问
            accessible_ids = set(int(id) for id in user_created_ids)

            # 2. 获取用户所在的最低一级组织
            lowest_org_ids = set()

            # 使用 UserOrganization 模型获取用户组织关系
            from accounts.models import UserOrganization
            user_orgs = UserOrganization.objects.filter(user=user).select_related('organization')

            for user_org in user_orgs:
                org = user_org.organization
                # 检查该组织是否为最低一级组织（没有子组织）
                if not Organization.objects.filter(parent=org).exists():
                    lowest_org_ids.add(org.id)

            # 如果用户没有最低一级组织，则直接使用所有关联的组织ID
            if not lowest_org_ids:
                logger.warning(f"用户 {user_id} 没有最低一级组织，使用所有相关组织")
                lowest_org_ids = set(
                    UserOrganization.objects.filter(user=user).values_list('organization_id', flat=True))

            # 3. 获取用户通过最低一级组织权限可访问的知识库
            if lowest_org_ids:
                dept_knowledge_ids = list(DepartmentPermission.objects.filter(
                    department_id__in=lowest_org_ids,
                    can_view=True  # 只查询有查看权限的知识库
                ).select_related('knowledge').values_list('knowledge__knowledge_id', flat=True))

                accessible_ids.update(int(id) for id in dept_knowledge_ids)
                logger.debug(f"用户 {user_id} 通过部门权限可访问的知识库数量: {len(dept_knowledge_ids)}")

            # 4. 管理员可访问所有
            if hasattr(user, 'is_tenant_admin') and user.is_tenant_admin:
                # 获取用户租户下的所有知识库ID
                tenant_id = user.tenant_id
                # 获取租户下所有用户创建的知识库
                admin_knowledge_ids = list(Knowledge.objects.filter(
                    creator__tenant_id=tenant_id
                ).values_list('knowledge_id', flat=True))

                accessible_ids.update(int(id) for id in admin_knowledge_ids)
                logger.debug(f"管理员 {user_id} 可访问的所有知识库数量: {len(admin_knowledge_ids)}")

            logger.debug(f"用户 {user_id} 可访问的知识库总数: {len(accessible_ids)}")
            return list(accessible_ids)

        except Exception as e:
            logger.error(f"获取用户可访问知识库列表时出错: {str(e)}")
            return []

    @classmethod
    def _get_lowest_level_organizations(cls, user_id):
        """
        获取用户所属的最低一级组织（没有子组织的组织）
        """
        try:
            # 查询用户所属的所有组织
            user_orgs = []
            if hasattr(User, 'organizations'):
                user_orgs = User.objects.get(id=user_id).organizations.all()
            elif hasattr(User, 'organization') and User.organization:
                user_orgs = [User.objects.get(id=user_id).organization]

            # 筛选出没有子组织的最低一级组织
            lowest_level_orgs = []
            for org in user_orgs:
                # 假设 Organization 模型有一个 parent_organization 字段表示父组织
                if not Organization.objects.filter(parent_organization=org).exists():
                    lowest_level_orgs.append(org)

            logger.debug(f"用户 {user_id} 的最低一级组织数量: {len(lowest_level_orgs)}")
            return lowest_level_orgs
        except Exception as e:
            logger.error(f"获取最低一级组织时出错: {str(e)}")
            return []


class AgentPermission:
    """
    Agent权限控制类，实现与知识库类似的鉴权逻辑
    """
    permission_classes = []  # 鉴权接口，不需要身份验证

    @classmethod
    def do_auth(cls, request):
        """
        Agent权限验证主入口
        """
        # 获取授权头
        auth_header = request.headers.get('Authorization', '')

        if not auth_header.startswith('Bearer '):
            return JsonResponse({'msg': '无效的授权头', 'code': 400})
        token = auth_header.split(' ')[1]

        try:
            # 解析JWT令牌
            payload = jwt.decode(token, settings.SECRET_KEY, algorithms=['HS256'])
            user_id = payload.get('user_id')

            if not user_id:
                return JsonResponse({'msg': '无效的授权头', 'code': 400})

            # 查询数据库获取用户和租户信息
            user = User.objects.get(id=user_id)

            # def safe_header(value):
            #     return base64.b64encode(str(value).encode()).decode()

            # 将用户ID添加到请求对象，方便后续处理
            request.user_id = user_id # 用户ID
            # request.tenant_id = user.tenant_id # 租户ID
            # request.username = user.username # 用户名
            # request.name = safe_header(user.name) # 用户姓名
            
            # 特殊处理 /api/v1/agent/session/create 接口
            if '/api/v1/agent/session/create' in request.path:
                print("\n" + "=" * 80)
                print(f"AgentPermission.do_auth - 收到 /api/v1/agent/session/create 请求 - 用户ID: {user_id}")
                
                # 打印请求体
                try:
                    if hasattr(request, 'json_data'):
                        print(f"请求体内容: {json.dumps(request.json_data, ensure_ascii=False)}")
                    else:
                        body = request.body.decode('utf-8')
                        print(f"请求体内容: {body}")
                        # 尝试解析JSON
                        try:
                            json_data = json.loads(body)
                            print(f"JSON解析结果: {json.dumps(json_data, ensure_ascii=False)}")
                        except:
                            pass
                except Exception as e:
                    print(f"请求体解析失败: {str(e)}")
                
                # 尝试获取更多用户信息
                try:
                    user = User.objects.get(id=user_id)
                    print(f"用户信息: ID={user_id}, 用户名={user.username}, 租户ID={user.tenant_id}")
                except Exception as e:
                    print(f"获取用户详细信息失败: {str(e)}")
                
                print("=" * 80 + "\n")

            # 从请求路径和方法中提取Agent ID和操作类型
            agent_id = extract_resource_id(request)
            print(f"获取到当前请求Resource ID: {agent_id}")
            if agent_id is None:
                # 如果没有Agent ID，则只做身份验证
                return None

            # 检查Agent权限
            # permission = check_agent_permission(user_id, agent_id, permission_type)
            permissions = get_agent_permission(user_id, agent_id)

            if 'error' in permissions:
                return JsonResponse({'msg': permissions['error'], 'code': 403})

            # 绑定到 Header，转发给 Go 时用
            # request.META["HTTP_X_USER_ID"] = str(user.id)
            # request.META["HTTP_X_TENANT_ID"] = str(user.tenant_id)
            # request.META["HTTP_X_USER_NAME"] = user.username
            # request.META["HTTP_X_NAME"] = safe_header(user.name)

            # 当前请求权限
            request.META["HTTP_RESOURCE-ACTION"] = base64.b64encode(
                json.dumps(permissions['permissions']).encode()).decode()
            # 处理Agent列表接口的特殊情况
            if '/api/v1/agent/list' in request.path:
                # 标记请求为Agent列表请求，实际过滤在响应处理中进行
                request.is_agent_list = True
                # 添加用户可访问的AgentID到请求对象
                accessible_agent_ids = cls.get_accessible_agent_ids(user_id)
                converted_agent_list = [int(x) for x in accessible_agent_ids]
                logger.debug(f"用户 {user_id} 可访问的AgentID: {converted_agent_list}")

                # if 'permission_type' in permissions and 'admin' in permissions['permission_type']:
                #     pass
                # else:
                # 如果不是管理员,则添加资源查询限制
                request.META["HTTP_RESOURCE-LIMIT"] = base64.b64encode(
                    json.dumps(converted_agent_list).encode()).decode()

                return None


        except jwt.ExpiredSignatureError:
            return JsonResponse({'msg': '令牌已过期', 'code': 401})
        except jwt.InvalidTokenError:
            return JsonResponse({'msg': '令牌无效', 'code': 401})
        except Exception as e:
            logger.error(f"检查权限时出错: {str(e)}")
            return JsonResponse({'msg': f'服务器内部错误: {str(e)}', 'code': 500})

    @classmethod
    def get_user_permissions(cls, user_id):
        """
        获取用户的所有Agent权限
        返回字典 {agent_id: {can_view, can_edit, can_delete, reason}}
        基于最低一级组织进行权限筛选
        """
        try:
            # 获取用户对象
            try:
                user = User.objects.get(id=user_id)
            except User.DoesNotExist:
                logger.error(f"用户不存在: {user_id}")
                return {}

            # 1. 用户创建的Agent - 拥有所有权限
            created_agents = Agent.objects.filter(creator=user)
            created_permissions = [
                {
                    'agent_id': agent.agent_id,
                    'can_view': True,
                    'can_edit': True,
                    'can_delete': True,
                    'reason': 'creator'
                } for agent in created_agents
            ]

            # 2. 获取用户所在的最低一级组织
            lowest_org_ids = set()

            # 使用 UserOrganization 模型获取用户组织关系
            user_orgs = UserOrganization.objects.filter(user=user).select_related('organization')

            for user_org in user_orgs:
                org = user_org.organization
                # 检查该组织是否为最低一级组织（没有子组织）
                if not Organization.objects.filter(parent=org).exists():
                    lowest_org_ids.add(org.id)

            # 如果用户没有最低一级组织，则直接使用所有关联的组织ID
            if not lowest_org_ids:
                logger.warning(f"用户 {user_id} 没有最低一级组织，使用所有相关组织")
                lowest_org_ids = set(
                    UserOrganization.objects.filter(user=user).values_list('organization_id', flat=True))

            # 3. 用户通过最低一级组织权限可访问的Agent
            logger.debug(f"用户 {user_id} 的最低一级组织IDs: {lowest_org_ids}")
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
                    'reason': f'department_{perm.department_id}'
                })

            # 4. 管理员可访问所有
            admin_permissions = []
            # 检查用户是否是租户管理员
            if hasattr(user, 'is_tenant_admin') and user.is_tenant_admin:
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
                        'reason': 'tenant_admin'
                    } for agent in admin_agents
                ]

            # 5. 合并所有权限，同一Agent取最高权限
            all_permissions = created_permissions + dept_permissions + admin_permissions

            # 按Agent ID合并权限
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

                    # 更新原因
                    if existing['reason'] != 'creator' and existing['reason'] != 'tenant_admin':
                        if perm['reason'] == 'creator' or perm['reason'] == 'tenant_admin':
                            existing['reason'] = perm['reason']

            logger.debug(f"用户 {user_id} 可访问的Agent数量: {len(merged_permissions)}")
            return merged_permissions

        except Exception as e:
            logger.error(f"获取用户Agent权限时出错: {str(e)}")
            return {}

    @classmethod
    def get_accessible_agent_ids(cls, user_id):
        """
        获取用户可访问的Agent ID列表
        基于最低一级组织进行权限筛选
        """
        try:
            # 获取用户对象
            try:
                user = User.objects.get(id=user_id)
            except User.DoesNotExist:
                logger.error(f"用户不存在: {user_id}")
                return []

            # 1. 获取用户创建的Agent ID列表
            user_created_ids = list(Agent.objects.filter(
                creator_id=user_id
            ).values_list('agent_id', flat=True))
            logger.debug(f"用户 {user_id} 创建的Agent数量: {len(user_created_ids)}")

            # 用户创建的Agent自动有权限访问
            accessible_ids = set(int(id) for id in user_created_ids)

            # 2. 获取用户所在的最低一级组织
            lowest_org_ids = set()

            # 使用 UserOrganization 模型获取用户组织关系
            user_orgs = UserOrganization.objects.filter(user=user).select_related('organization')

            for user_org in user_orgs:
                org = user_org.organization
                # 检查该组织是否为最低一级组织（没有子组织）
                if not Organization.objects.filter(parent=org).exists():
                    lowest_org_ids.add(org.id)

            # 如果用户没有最低一级组织，则直接使用所有关联的组织ID
            if not lowest_org_ids:
                logger.warning(f"用户 {user_id} 没有最低一级组织，使用所有相关组织")
                lowest_org_ids = set(
                    UserOrganization.objects.filter(user=user).values_list('organization_id', flat=True))

            # 获取用户有关联的全部组织id
            lowest_org_ids = get_all_user_departments(lowest_org_ids)
            # 3. 获取用户通过最低一级组织权限可访问的Agent
            if lowest_org_ids:
                dept_agent_ids = list(DepartmentAgentPermission.objects.filter(
                    department_id__in=lowest_org_ids,
                    can_view=True  # 只查询有查看权限的Agent
                ).select_related('agent').values_list('agent__agent_id', flat=True))

                accessible_ids.update(dept_agent_ids)
                logger.debug(f"用户 {user_id} 通过部门权限可访问的Agent数量: {len(dept_agent_ids)}")

            # 4. 管理员可访问所有
            if hasattr(user, 'is_tenant_admin') and user.is_tenant_admin:
                # 获取用户租户下的所有Agent ID
                tenant_id = user.tenant_id
                creator_ids = User.objects.filter(tenant_id=tenant_id).values_list('id', flat=True)
                admin_agent_ids = list(Agent.objects.filter(
                    creator_id__in=creator_ids
                ).values_list('agent_id', flat=True))

                accessible_ids.update(int(id) for id in admin_agent_ids)
                logger.debug(f"管理员 {user_id} 可访问的所有Agent数量: {len(admin_agent_ids)}")

            logger.debug(f"用户 {user_id} 可访问的Agent总数: {len(accessible_ids)}")
            return list(accessible_ids)

        except Exception as e:
            logger.error(f"获取用户可访问Agent列表时出错: {str(e)}")
            return []
