from rest_framework.views import exception_handler as drf_exception_handler
from rest_framework.response import Response
from rest_framework_simplejwt.exceptions import InvalidToken, AuthenticationFailed
from rest_framework.exceptions import AuthenticationFailed as DRFAuthenticationFailed, NotAuthenticated


def exception_handler(exc, context):
    res = drf_exception_handler(exc, context)
    if isinstance(exc, (InvalidToken, AuthenticationFailed, DRFAuthenticationFailed, NotAuthenticated)):
        return Response({'code': 401, 'msg': '认证失败'})
    if res:
        detail = res.data.get('detail') or res.data or '系统异常，请稍后再试'
        return Response({'code': 400, 'msg': detail})
    else:
        return Response({'code': 400, 'msg': '系统异常，请稍后再试'})
