import logging
import jwt
import json
from django.http import JsonResponse
from django.utils.deprecation import MiddlewareMixin
from django.views.decorators.csrf import csrf_exempt
from django.utils.decorators import method_decorator
from flowy import settings
from proxybackend.knowledge_permission import KnowledgePermission

# 配置日志
logger = logging.getLogger(__name__)


class JsonBodyParseMiddleware(MiddlewareMixin):
    """
    JSON请求体解析中间件
    用于提前解析JSON请求体，避免多次读取request.body的问题
    """

    def process_request(self, request):
        """
        处理请求，解析JSON请求体内容
        """
        if request.method in ('POST', 'PUT', 'PATCH') and request.content_type == 'application/json':
            try:
                body = request.body.decode('utf-8')
                request.json_data = json.loads(body)
                logger.debug("JSON请求体已解析")
            except Exception as e:
                logger.error(f"解析JSON请求体时出错: {str(e)}")
        return None


class KnowledgeAuthMiddleware(MiddlewareMixin):
    """
    知识库鉴权中间件
    用于对所有与知识库相关的请求进行权限验证
    """

    def __init__(self, get_response=None):
        super().__init__(get_response)
        self._csrf_exempt_dispatch = csrf_exempt(self._dispatch)

    def _dispatch(self, request):
        """
        处理请求，进行知识库鉴权
        """
        # 检查是否是知识库相关的路径
        if not self._is_knowledge_path(request.path):
            return self.get_response(request)

        logger.debug(f"知识库中间件处理请求: {request.path}")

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

            # 将用户ID存储到请求中，供后续处理使用
            request.user_id = user_id

            # 判断是否为创建知识库的请求
            if request.path == '/api/v1/knowledge/create':
                # 创建知识库请求不需要验证知识库ID权限
                request.is_create_knowledge = True
                return self.get_response(request)

            # 判断是否为知识库列表请求
            if request.path == '/api/v1/knowledge/list':
                print("知识库列表请求")
                # 只标记，不过滤，过滤在响应中处理
                request.is_knowledge_list = True
                return self.get_response(request)

            # 如果是知识库相关的API，进行权限验证
            auth_result = KnowledgePermission.do_auth(request)
            if auth_result is not None:
                return auth_result

            return self.get_response(request)

        except jwt.ExpiredSignatureError:
            return JsonResponse({'msg': '令牌已过期', 'code': 401})
        except jwt.InvalidTokenError:
            return JsonResponse({'msg': '令牌无效', 'code': 401})
        except Exception as e:
            logger.error(f"中间件处理请求时出错: {str(e)}")
            return JsonResponse({'msg': f'服务器内部错误: {str(e)}', 'code': 500})

    def process_request(self, request):
        """
        处理请求，与CSRF豁免兼容
        """
        return self._csrf_exempt_dispatch(request)

    def _is_knowledge_path(self, path):
        """
        判断请求路径是否与知识库相关
        """
        knowledge_paths = [
            '/api/v1/knowledge/',
            '/api/knowledge/'
        ]

        return any(path.startswith(prefix) for prefix in knowledge_paths)
