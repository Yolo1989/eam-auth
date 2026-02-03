import logging
import jwt
import base64
import json
from django.http import JsonResponse
from flowy import settings
from accounts.models import User

logger = logging.getLogger(__name__)

class FinancialPermission:
    """
    财务看板鉴权接口
    """
    
    @classmethod
    def do_auth(cls, request):
        """
        权限验证主入口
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
                request.user_id = user_id
                
                # 检查财务看板访问权限
                # 这里可以根据具体的业务逻辑扩展，例如检查用户角色、部门等
                # 目前假设只要通过身份验证的用户都有 view 权限，或者可以在这里添加特定用户的白名单
                
                has_permission = cls.check_financial_permission(user)
                
                if not has_permission:
                    return JsonResponse({'msg': '无权访问财务看板', 'code': 403})

                # 注入权限头，告知下游服务该用户只有查看权限
                permissions = {
                    "view": True,
                    "edit": False,
                    "delete": False,
                    "create": False
                }
                
                request.META["HTTP_RESOURCE-ACTION"] = base64.b64encode(
                    json.dumps(permissions).encode()).decode()
                
                # 也可以注入用户信息供下游服务使用
                request.META["HTTP_X_USER_ID"] = str(user.id)
                request.META["HTTP_X_USER_NAME"] = user.username
                
                return None

            except User.DoesNotExist:
                logger.error(f"用户不存在: {user_id}")
                return JsonResponse({'msg': '用户不存在', 'code': 400})

        except jwt.ExpiredSignatureError:
            return JsonResponse({'msg': '令牌已过期', 'code': 401})
        except jwt.InvalidTokenError:
            return JsonResponse({'msg': '令牌无效', 'code': 401})
        except Exception as e:
            logger.error(f"检查财务权限时出错: {str(e)}")
            return JsonResponse({'msg': f'服务器内部错误: {str(e)}', 'code': 500})

    @classmethod
    def check_financial_permission(cls, user):
        """
        检查用户是否具有财务看板访问权限
        目前默认为 True，实际业务中可修改此逻辑
        例如：return user.is_staff or user.department.name == '财务部'
        """
        # 示例：仅允许特定部门或管理员访问
        # if user.is_superuser:
        #     return True
        # user_orgs = user.get_direct_departments()
        # for org in user_orgs:
        #     if "财务" in org.get('name', ''):
        #         return True
        # return False
        
        return True  # 默认允许所有登录用户查看，请根据需求修改
