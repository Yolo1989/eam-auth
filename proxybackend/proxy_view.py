import io
import os
import json
import logging
from urllib.parse import urljoin
from django.http import HttpResponse, JsonResponse, StreamingHttpResponse
from django.views.decorators.csrf import csrf_exempt
from django.utils.decorators import method_decorator
from dotenv import load_dotenv
from revproxy.views import ProxyView
import requests

from permissions.serializers import DepartmentPermissionSerializer
from proxybackend.knowledge_permission import KnowledgePermission, AgentPermission, TenantPermission
from proxybackend.financial_permission import FinancialPermission
from permissions.models import Knowledge, DepartmentPermission, Agent, DepartmentAgentPermission
from accounts.models import User

# 配置日志
logger = logging.getLogger(__name__)

# 加载环境变量
load_dotenv()

# 配置目标API地址
TARGET_API_URL = os.getenv('TARGET_API_URL')
FINANCIAL_API_URL = os.getenv('FINANCIAL_API_URL')


def get_django_response_content(response):
    """
    从 Django HttpResponse 对象中获取内容
    """
    try:
        if hasattr(response, 'content'):
            if isinstance(response.content, bytes):
                return response.content.decode('utf-8', errors='replace')
            return str(response.content)
        return None
    except Exception as e:
        print(f"获取 Django 响应内容时出错: {str(e)}")
        return None


def get_text(response):
    content = ""

    if isinstance(response, StreamingHttpResponse):
        b = io.BytesIO()
        for chunk in response.streaming_content:
            b.write(chunk)
        content = b.getvalue().decode("utf-8", errors="replace")
    else:
        # 处理 Django HttpResponse 对象
        if hasattr(response, 'content') and isinstance(response.content, bytes):
            try:
                content = response.content.decode("utf-8", errors="replace")
            except Exception as e:
                print(f"解析 HttpResponse 内容时出错: {str(e)}")
                content = str(response.content)
        # 处理 requests Response 对象
        elif hasattr(response, 'text'):
            content = response.text
        elif hasattr(response, "content"):
            try:
                if isinstance(response.content, bytes):
                    content = response.content.decode("utf-8", errors="replace")
                else:
                    content = response.content
            except Exception as e:
                print(f"解析响应内容时出错: {str(e)}")
                content = str(response.content)
        elif hasattr(response, "streaming_content"):
            content = response.streaming_content

        if isinstance(content, dict) or isinstance(content, map) or isinstance(content, list):
            try:
                content = json.dumps(content)
            except Exception as e:
                print(f"将内容转换为JSON时出错: {str(e)}")
                content = str(content)
    return content


def get_json(response):
    if hasattr(response, "json"):
        return response.json()

    content = get_text(response)
    try:
        return json.loads(content)
    except Exception as e:
        print(e)
        return {}


@method_decorator(csrf_exempt, name='dispatch')
class FlowyProxyView(ProxyView):
    """
    Flowy API 代理视图
    实现对知识库和Agent相关API的鉴权和代理转发
    不依赖django-revproxy，避免request.body读取冲突
    使用csrf_exempt装饰器豁免CSRF保护
    """
    upstream = TARGET_API_URL

    def dispatch(self, request, *args, **kwargs):

        """
        处理所有类型的请求并转发到目标服务
        """
        logger.debug(f"收到请求: {request.path} - 方法: {request.method}")

        # 在转发请求之前对请求进行处理
        modified_request_or_response = self._process_request(request)

        # 如果 _process_request 返回了一个 HttpResponse 对象，则直接返回该响应
        if isinstance(modified_request_or_response, HttpResponse):
            return modified_request_or_response

        # 构建转发的目标URL
        base_url = TARGET_API_URL
        if request.path.startswith('/api/v1/financial/'):
             if FINANCIAL_API_URL:
                 base_url = FINANCIAL_API_URL
             else:
                 logger.warning("未配置 FINANCIAL_API_URL，使用默认 TARGET_API_URL")

        target_url = urljoin(base_url, request.path)
        logger.debug(f"转发请求到: {target_url}")

        # 准备请求头
        headers = {key: value for key, value in request.headers.items()
                   if key.lower() not in ['host', 'content-length']}

        # 转发请求到目标服务
        try:
            # 调用父类的 dispatch 方法处理请求
            response = super().dispatch(request, *args, **kwargs)

            # 检查响应是否有内容
            if hasattr(response, 'content') and not response.content:
                # 如果响应没有内容，可能是因为 django-revproxy 没有正确处理
                # 尝试直接使用 requests 发送请求
                print(f"警告: 响应没有内容，尝试直接使用 requests 发送请求")

                # 准备请求数据
                data = None
                if request.method in ['POST', 'PUT', 'PATCH']:
                    if hasattr(request, 'json_data'):
                        data = json.dumps(request.json_data)
                    else:
                        data = request.body

                # 发送请求
                direct_response = requests.request(
                    method=request.method,
                    url=target_url,
                    headers=headers,
                    data=data,
                    stream=False
                )

                # 创建 Django 响应
                content_type = direct_response.headers.get('Content-Type', 'application/json')
                django_response = HttpResponse(
                    content=direct_response.content,
                    status=direct_response.status_code,
                    content_type=content_type
                )

                # 处理从目标服务返回的响应
                processed_response = self._process_response(modified_request_or_response, django_response)
                return processed_response

            # 处理从目标服务返回的响应
            processed_response = self._process_response(modified_request_or_response, response)
            return processed_response

        except Exception as e:
            logger.error(f"转发请求时出错: {str(e)}")
            return JsonResponse({'msg': f'服务器内部错误: {str(e)}', 'code': 500})

    def _process_request(self, request):
        """
        对请求进行自定义处理:
        1. 进行身份验证
        2. 对知识库和Agent相关接口进行权限验证
        3. 对特殊接口执行数据存储操作
        """
        logger.debug(f"处理请求: {request.path}")

        # 获取授权头
        auth_header = request.headers.get('Authorization', '')
        if not auth_header.startswith('Bearer '):
            return JsonResponse({'msg': '无效的授权头', 'code': 400})

        # 添加租户信息
        auth_result = TenantPermission.do_auth(request)
        if auth_result is not None:
            return auth_result

        # 如果是JSON请求，预先解析并缓存JSON数据
        if request.content_type == 'application/json' and request.method in ['POST', 'PUT']:
            try:
                body = request.body.decode('utf-8')
                request.json_data = json.loads(body)
            except Exception as e:
                logger.error(f"预解析JSON数据时出错: {str(e)}")

        # 特殊处理 /api/v1/agent/session/create 接口
        if '/api/v1/agent/session/create' in request.path:
            try:
                user_id = request.user_id if hasattr(request, 'user_id') else "未知"
                print(f"========== 收到 /api/v1/agent/session/create 请求 - 用户ID: {user_id} ==========")

                # 打印请求体
                if hasattr(request, 'json_data'):
                    print(f"请求体内容: {json.dumps(request.json_data, ensure_ascii=False)}")
                else:
                    try:
                        body = request.body.decode('utf-8')
                        print(f"请求体内容: {body}")
                    except:
                        print("请求体解析失败")

                # 尝试获取更多用户信息
                try:
                    from accounts.models import User
                    user = User.objects.get(id=user_id)
                    print(f"用户信息: ID={user_id}, 用户名={user.username}, 租户ID={user.tenant_id}")
                except Exception as e:
                    print(f"获取用户详细信息失败: {str(e)}")

                print("=" * 80)
            except Exception as e:
                print(f"处理 agent/session/create 请求时出错: {str(e)}")
                print("=" * 80)

        # 特殊处理 /api/v1/agent/session/list 接口
        elif '/api/v1/agent/session/list' in request.path:
            try:
                user_id = request.user_id if hasattr(request, 'user_id') else "未知"
                print(f"\n{'=' * 80}\n收到 /api/v1/agent/session/list 请求 - 用户ID: {user_id}")

                # 打印请求体
                if hasattr(request, 'json_data'):
                    print(f"请求体内容: {json.dumps(request.json_data, ensure_ascii=False)}")
                else:
                    try:
                        body = request.body.decode('utf-8')
                        print(f"请求体内容: {body}")
                    except:
                        print("请求体解析失败")

                # 尝试获取更多用户信息
                try:
                    from accounts.models import User
                    user = User.objects.get(id=user_id)
                    print(f"用户信息: ID={user_id}, 用户名={user.username}, 租户ID={user.tenant_id}")
                except Exception as e:
                    print(f"获取用户详细信息失败: {str(e)}")

                print("=" * 80)
            except Exception as e:
                print(f"处理 agent/session/list 请求时出错: {str(e)}")
                print("=" * 80)

        # 特殊处理 /api/v1/agent/session/record/list 接口
        elif '/api/v1/agent/session/record/list' in request.path:
            try:
                user_id = request.user_id if hasattr(request, 'user_id') else "未知"
                print(f"\n{'=' * 80}\n收到 /api/v1/agent/session/record/list 请求 - 用户ID: {user_id}")

                # 权限控制：检查用户是否有权限访问该会话
                session_id = None
                json_data = None

                # 从请求中获取会话ID
                if hasattr(request, 'json_data'):
                    print(f"请求体内容: {json.dumps(request.json_data, ensure_ascii=False)}")
                    json_data = request.json_data
                else:
                    try:
                        body = request.body.decode('utf-8')
                        print(f"请求体内容: {body}")
                        json_data = json.loads(body)
                    except:
                        print("请求体解析失败")

                # 从JSON数据中提取会话ID
                if json_data:
                    if 'sessionId' in json_data:
                        session_id = json_data.get('sessionId')
                    elif 'id' in json_data:
                        session_id = json_data.get('id')

                # 检查权限
                if session_id and user_id != "未知":
                    try:
                        from permissions.models import UserSessionMapping

                        # 检查该会话是否属于当前用户
                        session_exists = UserSessionMapping.objects.filter(
                            user_id=user_id,
                            session_id=session_id
                        ).exists()

                        if not session_exists:
                            return JsonResponse({
                                'status': 1,
                                'message': '您无权访问该会话',
                                'data': None,
                                'code': 403,
                                'success': False
                            }, status=403)
                    except Exception as e:
                        print(f"会话权限检查时出错: {str(e)}")

                # 尝试获取更多用户信息
                try:
                    from accounts.models import User
                    user = User.objects.get(id=user_id)
                    print(f"用户信息: ID={user_id}, 用户名={user.username}, 租户ID={user.tenant_id}")
                except Exception as e:
                    print(f"获取用户详细信息失败: {str(e)}")

                print("=" * 80)
            except Exception as e:
                print(f"处理 agent/session/record/list 请求时出错: {str(e)}")
                print("=" * 80)

        # 检查是否是知识库相关接口
        splited = request.path.split("/")
        if len(splited) > 3 and splited[3] == "knowledge":
            # 执行知识库权限验证
            auth_result = KnowledgePermission.do_auth(request)
            if auth_result is not None:
                return auth_result

            # 对于创建知识库的接口，需要标记以便在响应中处理
            if 'knowledge/create' in request.path or 'knowledge/update' in request.path:
                request.is_create_knowledge = True
                return self._prepare_create_knowledge(request)
            if 'knowledge/list' in request.path or 'knowledge/listByPage' in request.path:
                request.is_knowledge_list = True
            # 对于删除知识库的接口，需要处理数据删除
            elif 'knowledge/delete' in request.path:
                return self._handle_delete_knowledge(request)

        # 检查是否是Agent相关接口
        if len(splited) > 3 and splited[3] == "agent":
            # 执行Agent权限验证
            auth_result = AgentPermission.do_auth(request)
            if auth_result is not None:
                return auth_result

            # 处理Agent创建请求
            if 'agent/create' in request.path or 'agent/update' in request.path:
                request.is_create_agent = True
                return self._prepare_create_agent(request)
            # 处理Agent列表请求
            if 'agent/list' in request.path:
                request.is_agent_list = True
                # request.accessible_agent_ids = AgentPermission.get_accessible_agent_ids(request.user_id)
            # 处理Agent删除请求
            elif 'agent/delete' in request.path:
                return self._handle_delete_agent(request)

        # 检查是否是财务看板相关接口
        if '/api/v1/financial/' in request.path:
            # 执行财务看板权限验证
            auth_result = FinancialPermission.do_auth(request)
            if auth_result is not None:
                return auth_result

        return request

    def _process_response(self, request, response):
        """
        处理从目标服务返回的响应
        特别处理知识库列表和Agent列表响应，确保只返回用户有权限的内容
        """
        logger.debug(f"处理响应: {request.path} - 状态码: {response.status_code}")

        # 准备响应头
        headers = {
            key: value for key, value in response.headers.items()
            if key.lower() not in ['content-encoding', 'content-length', 'transfer-encoding', 'connection']
        }

        # 特殊处理 /api/v1/agent/session/create 接口的响应
        if '/api/v1/agent/session/create' in request.path:
            try:
                print("\n" + "=" * 80)
                print(f"_process_response - /api/v1/agent/session/create 响应 - 状态码: {response.status_code}")

                # 先尝试获取文本内容
                content = get_text(response)
                print(f"响应体原始内容: {content}")

                # 尝试解析为JSON
                try:
                    if content:
                        json_data = json.loads(content)
                        print(f"响应体JSON内容: {json.dumps(json_data, ensure_ascii=False, indent=2)}")

                        # 保存用户和会话ID的关联关系
                        if json_data.get('code') == 200 and json_data.get('data'):
                            try:
                                from permissions.models import UserSessionMapping
                                from accounts.models import User

                                session_data = json_data.get('data')
                                session_id = session_data.get('id')
                                agent_id = session_data.get('agentId')
                                setting_id = session_data.get('settingId')
                                title = session_data.get('title', '')

                                if hasattr(request, 'user_id') and session_id:
                                    user_id = request.user_id

                                    # 获取用户对象
                                    try:
                                        user = User.objects.get(id=user_id)

                                        # 创建或更新映射
                                        mapping, created = UserSessionMapping.objects.update_or_create(
                                            user=user,
                                            session_id=session_id,
                                            defaults={
                                                'agent_id': agent_id,
                                                'setting_id': setting_id,
                                                'title': title
                                            }
                                        )

                                        print(f"{'创建' if created else '更新'}用户会话映射: 用户ID={user_id}, 会话ID={session_id}, Agent ID={agent_id}")
                                    except User.DoesNotExist:
                                        print(f"用户不存在: {user_id}")
                                    except Exception as e:
                                        print(f"创建用户会话映射时出错: {str(e)}")
                            except Exception as e:
                                print(f"处理会话数据时出错: {str(e)}")
                except Exception as e:
                    print(f"响应体不是有效的JSON: {str(e)}")

                print("=" * 80 + "\n")
            except Exception as e:
                print(f"处理 /api/v1/agent/session/create 响应时出错: {str(e)}")
                print("=" * 80)

            # 返回原始响应
            return response

        # 特殊处理 /api/v1/agent/session/list 接口的响应
        elif '/api/v1/agent/session/list' in request.path:
            try:
                print("\n" + "=" * 80)
                print(f"_process_response - /api/v1/agent/session/list 响应 - 状态码: {response.status_code}")

                # 先尝试获取文本内容
                content = get_text(response)
                print(f"响应体原始内容: {content}")

                # 尝试解析为JSON
                try:
                    if content:
                        json_data = json.loads(content)
                        print(f"响应体JSON内容: {json.dumps(json_data, ensure_ascii=False, indent=2)}")

                        # 权限控制：只返回用户自己创建的会话
                        if json_data.get('code') == 200 and json_data.get('data') and hasattr(request, 'user_id'):
                            user_id = request.user_id

                            # 从数据库获取用户创建的会话ID列表
                            try:
                                from permissions.models import UserSessionMapping
                                user_session_ids = list(UserSessionMapping.objects.filter(
                                    user_id=user_id
                                ).values_list('session_id', flat=True))

                                # 过滤会话列表，只保留用户自己的会话
                                filtered_sessions = []
                                for session in json_data['data']:
                                    session_id = session.get('id')
                                    if session_id in user_session_ids:
                                        filtered_sessions.append(session)

                                # 更新响应数据
                                json_data['data'] = filtered_sessions

                                # 创建新的响应
                                return JsonResponse(json_data, safe=False)
                            except Exception as e:
                                print(f"过滤会话列表时出错: {str(e)}")
                except Exception as e:
                    print(f"响应体不是有效的JSON: {str(e)}")

                print("=" * 80 + "\n")

                # 确保响应内容被正确返回
                django_content = get_django_response_content(response)
                if django_content:
                    try:
                        # 如果是有效的JSON，创建一个新的JsonResponse
                        json_data = json.loads(django_content)
                        return JsonResponse(json_data, safe=False)
                    except:
                        # 如果不是有效的JSON，直接返回原始响应
                        pass
            except Exception as e:
                print(f"处理 /api/v1/agent/session/list 响应时出错: {str(e)}")
                print("=" * 80)

            # 返回原始响应
            return response

        # 特殊处理 /api/v1/agent/session/record/list 接口的响应
        elif '/api/v1/agent/session/record/list' in request.path:
            try:
                print("\n" + "=" * 80)
                print(f"_process_response - /api/v1/agent/session/record/list 响应 - 状态码: {response.status_code}")

                # 先尝试获取文本内容
                content = get_text(response)
                print(f"响应体原始内容: {content}")

                # 尝试解析为JSON
                try:
                    if content:
                        json_data = json.loads(content)
                        print(f"响应体JSON内容: {json.dumps(json_data, ensure_ascii=False, indent=2)}")

                        # 如果响应成功，可以在这里添加处理逻辑
                        if json_data.get('code') == 200 and json_data.get('data'):
                            # 这里可以添加处理会话记录列表的逻辑
                            pass
                except Exception as e:
                    print(f"响应体不是有效的JSON: {str(e)}")

                print("=" * 80 + "\n")

                # 确保响应内容被正确返回
                django_content = get_django_response_content(response)
                if django_content:
                    try:
                        # 如果是有效的JSON，创建一个新的JsonResponse
                        json_data = json.loads(django_content)
                        return JsonResponse(json_data, safe=False)
                    except:
                        # 如果不是有效的JSON，直接返回原始响应
                        pass
            except Exception as e:
                print(f"处理 /api/v1/agent/session/record/list 响应时出错: {str(e)}")
                print("=" * 80)

            # 返回原始响应
            return response

        try:

            # 处理创建知识库的响应
            if hasattr(request, 'is_create_knowledge') and request.is_create_knowledge and response.status_code == 200:
                try:
                    response_data = get_json(response)
                    logger.debug(f"创建知识库响应数据: {response_data}")

                    # 检查响应数据是否为字典类型
                    if not isinstance(response_data, dict):
                        logger.warning(f"创建知识库响应数据不是字典类型: {type(response_data)}")
                        return response

                    # 检查响应数据是否包含 data 字段
                    if 'data' not in response_data:
                        logger.warning("创建知识库响应数据中没有 data 字段")
                        return response

                    # 获取知识库 ID
                    knowledge_id = response_data['data']
                    if not knowledge_id:
                        logger.warning("创建知识库响应中没有知识库 ID")
                        return response

                    # 处理创建知识库响应
                    self._handle_create_knowledge_response(request, knowledge_id)

                    # 处理部门权限
                    if hasattr(request, 'json_data') and 'department_permissions' in request.json_data:
                        from permissions.permissions import add_knowledge_permissions
                        department_permissions = request.json_data.get('department_permissions', [])
                        add_knowledge_permissions(knowledge_id, department_permissions)

                    return response

                except Exception as e:
                    logger.error(f"处理创建知识库响应时出错: {str(e)}")
                    return response
                # 对于知识库列表接口的特殊处理
            if hasattr(request, 'is_knowledge_list') and request.is_knowledge_list and response.status_code == 200:
                try:
                    response_data = get_json(response)
                    logger.debug(f"Knowledge列表响应数据: {response_data}")

                    # 检查响应数据是否为字典类型
                    if not isinstance(response_data, dict):
                        logger.warning(f"Knowledge列表响应数据不是字典类型: {type(response_data)}")
                        return response

                    # 检查响应数据是否包含 data 字段
                    if 'data' not in response_data:
                        logger.warning("Knowledge列表响应数据中没有 data 字段")
                        return response

                    # 检查 data 字段是否为列表类型
                    if not isinstance(response_data['data'], list):
                        logger.warning(
                            f"Knowledge列表响应数据的 data 字段不是列表类型: {type(response_data['data'])}")
                        return response

                    # 过滤Knowledge列表
                    records = response_data['data']

                    # 优化：批量查询所有knowledge_id对应的Knowledge和权限，避免N+1查询问题
                    knowledge_ids = [item['id'] for item in records]
                    
                    # 批量获取Knowledge对象，建立knowledge_id到Knowledge的映射
                    knowledges = Knowledge.objects.filter(knowledge_id__in=knowledge_ids).in_bulk(field_name='knowledge_id')
                    
                    # 批量获取所有相关的部门权限，使用select_related优化
                    permissions = DepartmentPermission.objects.filter(
                        knowledge__knowledge_id__in=knowledge_ids
                    ).select_related('knowledge', 'department')
                    
                    # 构建knowledge_id到权限列表的映射
                    permissions_map = {}
                    for perm in permissions:
                        knowledge_id = perm.knowledge.knowledge_id
                        if knowledge_id not in permissions_map:
                            permissions_map[knowledge_id] = []
                        permissions_map[knowledge_id].append(perm)
                    
                    # 为每个knowledge添加department_permissions
                    for item in records:
                        knowledge_id = item['id']
                        if knowledge_id in permissions_map:
                            data = DepartmentPermissionSerializer(permissions_map[knowledge_id], many=True)
                            item["department_permissions"] = data.data
                        else:
                            item["department_permissions"] = []
                    
                    # 更新响应数据
                    response_data['data'] = records

                    return JsonResponse(response_data)

                except Exception as e:
                    logger.error(f"处理Knowledge列表响应时出错: {str(e)}")
                    return response
            # 处理创建Agent的响应
            if hasattr(request, 'is_create_agent') and request.is_create_agent and response.status_code == 200:
                try:
                    response_data = get_json(response)
                    logger.debug(f"创建Agent响应数据: {response_data}")

                    # 检查响应数据是否为字典类型
                    if not isinstance(response_data, dict):
                        logger.warning(f"创建Agent响应数据不是字典类型: {type(response_data)}")
                        return response

                    # 检查响应数据是否包含 data 字段
                    if 'data' not in response_data:
                        logger.warning("创建Agent响应数据中没有 data 字段")
                        return response

                    # 获取Agent ID
                    agent_id = response_data['data']
                    if not agent_id:
                        logger.warning("创建Agent响应中没有Agent ID")
                        return response

                    # 处理创建Agent响应
                    self._handle_create_agent_response(request, agent_id)

                    return response

                except Exception as e:
                    logger.error(f"处理创建Agent响应时出错: {str(e)}")
                    return response
            # 对于Agent列表接口的特殊处理
            if hasattr(request, 'is_agent_list') and request.is_agent_list and response.status_code == 200:
                try:
                    response_data = get_json(response)
                    logger.debug(f"Agent列表响应数据: {response_data}")

                    # 检查响应数据是否为字典类型
                    if not isinstance(response_data, dict):
                        logger.warning(f"Agent列表响应数据不是字典类型: {type(response_data)}")
                        return response

                    # 检查响应数据是否包含 data 字段
                    if 'data' not in response_data:
                        logger.warning("Agent列表响应数据中没有 data 字段")
                        return response

                    # 检查 data 字段是否为字典类型且包含 records 字段
                    if not isinstance(response_data['data'], dict) or 'records' not in response_data['data']:
                        logger.warning(
                            f"Agent列表响应数据的 data 字段不是字典类型或不包含 records 字段: {type(response_data['data'])}")
                        return response

                    # 过滤Agent列表
                    records = response_data['data']['records']

                    # 优化：批量查询所有agent_id对应的Agent和权限，避免N+1查询问题
                    agent_ids = [item['id'] for item in records]
                    
                    # 批量获取Agent对象，建立agent_id到Agent的映射
                    agents = Agent.objects.filter(agent_id__in=agent_ids).in_bulk(field_name='agent_id')
                    
                    # 批量获取所有相关的部门权限，使用select_related优化
                    permissions = DepartmentAgentPermission.objects.filter(
                        agent__agent_id__in=agent_ids
                    ).select_related('agent', 'department')
                    
                    # 构建agent_id到权限列表的映射
                    permissions_map = {}
                    for perm in permissions:
                        agent_id = perm.agent.agent_id
                        if agent_id not in permissions_map:
                            permissions_map[agent_id] = []
                        permissions_map[agent_id].append(perm)
                    
                    # 为每个agent添加department_permissions
                    for item in records:
                        agent_id = item['id']
                        if agent_id in permissions_map:
                            data = DepartmentPermissionSerializer(permissions_map[agent_id], many=True)
                            item["department_permissions"] = data.data
                        else:
                            item["department_permissions"] = []
                    
                    # 更新响应数据
                    response_data['data']['records'] = records

                    return JsonResponse(response_data)

                except Exception as e:
                    logger.error(f"处理Agent列表响应时出错: {str(e)}")
                    return response

            # 对于其他响应，直接返回
            return response

        except Exception as e:
            logger.error(f"处理响应时出错: {str(e)}")
            return response

    def _prepare_create_knowledge(self, request):
        """
        准备创建知识库请求
        只是标记请求，具体存储在响应中处理
        """
        logger.debug("准备创建知识库请求")
        # 检查用户ID是否存在
        if not hasattr(request, 'user_id') or not request.user_id:
            return JsonResponse({'msg': '无效的用户ID', 'code': 400})

        # 返回修改后的请求对象，继续处理
        return request

    def _prepare_create_agent(self, request):
        """
        准备创建Agent请求
        只是标记请求，具体存储在响应中处理
        """
        logger.debug("准备创建Agent请求")
        # 检查用户ID是否存在
        if not hasattr(request, 'user_id') or not request.user_id:
            return JsonResponse({'msg': '无效的用户ID', 'code': 400})

        # 返回修改后的请求对象，继续处理
        return request

    def _handle_create_knowledge_response(self, request, knowledge_id):
        """
        处理创建知识库的响应
        使用从响应中获取的知识库ID在本地存储知识库信息
        """
        logger.debug(f"处理创建知识库响应，知识库ID: {knowledge_id}")
        try:
            # 提取用户ID
            user_id = request.user_id

            # 获取用户对象
            try:
                user = User.objects.get(id=user_id)
            except User.DoesNotExist:
                logger.error(f"用户不存在: {user_id}")
                return

            # 创建或更新知识库记录
            knowledge, created = Knowledge.objects.update_or_create(
                knowledge_id=knowledge_id,
                defaults={
                    'creator': user
                }
            )

            logger.info(f"{'创建' if created else '更新'}知识库: {knowledge_id} - 用户: {user_id}")

        except Exception as e:
            logger.error(f"处理创建知识库响应时出错: {str(e)}")

    def _handle_create_agent_response(self, request, agent_id):
        """
        处理创建Agent的响应
        使用从响应中获取的Agent ID在本地存储Agent信息
        """
        logger.debug(f"处理创建Agent响应，Agent ID: {agent_id}")
        try:
            # 提取用户ID
            user_id = request.user_id

            # 获取用户对象
            try:
                user = User.objects.get(id=user_id)
            except User.DoesNotExist:
                logger.error(f"用户不存在: {user_id}")
                return

            # 创建或更新Agent记录
            agent, created = Agent.objects.update_or_create(
                agent_id=agent_id,
                defaults={
                    'creator': user
                }
            )

            logger.info(f"{'创建' if created else '更新'}Agent: {agent_id} - 用户: {user_id}")

            # 处理部门权限
            if hasattr(request, 'json_data') and 'department_permissions' in request.json_data:
                from permissions.permissions import add_agent_permissions
                department_permissions = request.json_data.get('department_permissions', [])
                add_agent_permissions(agent_id, department_permissions)

        except Exception as e:
            logger.error(f"处理创建Agent响应时出错: {str(e)}")

    def _handle_delete_knowledge(self, request):
        """
        处理删除知识库的请求
        从请求中提取数据，并在本地删除知识库信息
        """
        logger.debug("处理删除知识库请求")
        try:
            # 提取用户ID和知识库ID
            user_id = request.user_id if hasattr(request, 'user_id') else None
            knowledge_id = request.knowledge_id if hasattr(request, 'knowledge_id') else None
            print(knowledge_id)

            if not user_id or not knowledge_id:
                # 从请求中尝试提取知识库ID
                if request.content_type == 'application/json' and hasattr(request, 'json_data'):
                    knowledge_id = request.json_data.get('knowledgeId')

            if not knowledge_id:
                # 请求可以继续，但不进行本地删除
                logger.warning("未找到知识库ID，跳过本地删除")
                return request

            # 删除知识库记录
            try:
                knowledge = Knowledge.objects.get(knowledge_id=knowledge_id)
                # 删除关联的部门权限
                DepartmentPermission.objects.filter(knowledge=knowledge).delete()
                # 删除知识库
                knowledge.delete()
                logger.info(f"删除知识库: {knowledge_id}")
            except Knowledge.DoesNotExist:
                logger.warning(f"知识库不存在: {knowledge_id}")

            # 标记请求已处理，以便在response处理中使用
            request.processed_for_knowledge = True

            return request

        except Exception as e:
            logger.error(f"处理删除知识库请求时出错: {str(e)}")
            return JsonResponse({'msg': f'服务器内部错误: {str(e)}', 'code': 500})

    def _handle_delete_agent(self, request):
        """
        处理删除Agent的请求
        从请求中提取数据，并在本地删除Agent信息
        """
        logger.debug("处理删除Agent请求")
        try:
            # 提取用户ID和Agent ID
            user_id = request.user_id if hasattr(request, 'user_id') else None
            agent_id = None

            # 从请求中尝试提取Agent ID
            if request.content_type == 'application/json' and hasattr(request, 'json_data'):
                agent_id = request.json_data.get('agentId')

            if not agent_id:
                # 请求可以继续，但不进行本地删除
                logger.warning("未找到Agent ID，跳过本地删除")
                return request

            # 删除Agent记录
            try:
                agent = Agent.objects.get(agent_id=agent_id)
                # 删除关联的部门权限
                DepartmentAgentPermission.objects.filter(agent=agent).delete()
                # 删除Agent
                agent.delete()
                logger.info(f"删除Agent: {agent_id}")
            except Agent.DoesNotExist:
                logger.warning(f"Agent不存在: {agent_id}")

            # 标记请求已处理，以便在response处理中使用
            request.processed_for_agent = True

            return request

        except Exception as e:
            logger.error(f"处理删除Agent请求时出错: {str(e)}")
            return JsonResponse({'msg': f'服务器内部错误: {str(e)}', 'code': 500})
