import os

from django.http import JsonResponse, HttpResponse
from django.views.decorators.csrf import csrf_exempt
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
import requests
import json
from dotenv import load_dotenv

load_dotenv()

# 配置目标API地址
TARGET_API_URL = os.getenv('TARGET_API_URL')  # 替换为实际的API地址


# 通用代理请求处理函数
def proxy_request(request, endpoint):
    """
    通用代理请求处理函数
    """
    # 构建目标URL，添加api/v1/前缀
    target_url = f"{TARGET_API_URL}/api/v1/{endpoint}"
    print(f"Proxy request to: {target_url}, method: {request.method}")  # 调试日志

    # 获取请求头
    headers = {}
    for key, value in request.headers.items():
        if key.lower() not in ['host', 'content-length']:
            headers[key] = value

    # 直接使用原始请求体，不做任何处理
    data = request.body if request.body else None
    files = None

    # 对于文件上传请求，需要特殊处理
    if request.method == 'POST' and 'multipart/form-data' in request.headers.get('Content-Type', ''):
        # 文件上传
        files = {}
        for file_key in request.FILES:
            files[file_key] = request.FILES[file_key]

        # 使用原始POST数据
        data = request.POST

    # 发送请求到目标API
    try:
        response = requests.request(
            method=request.method,
            url=target_url,
            headers=headers,
            data=data,
            files=files,
            stream=True  # 用于大文件下载
        )

        # 处理响应
        if 'knowledge/file/download' in endpoint:
            # 处理文件下载响应
            content_type = response.headers.get('Content-Type', 'application/octet-stream')
            content_disposition = response.headers.get('Content-Disposition', '')

            django_response = HttpResponse(
                response.content,
                content_type=content_type
            )

            if content_disposition:
                django_response['Content-Disposition'] = content_disposition

            return django_response
        else:
            # 处理JSON响应
            content_type = response.headers.get('Content-Type', '')
            if 'application/json' in content_type:
                return JsonResponse(response.json(), status=response.status_code)
            else:
                return HttpResponse(
                    response.content,
                    status=response.status_code,
                    content_type=content_type
                )

    except requests.RequestException as e:
        return JsonResponse({"error": str(e)}, status=500)


# 知识库相关的API视图函数
@api_view(['POST'])
@permission_classes([AllowAny])
def list_knowledge(request):
    """获取知识库列表"""
    print("list_knowledge function called")  # 调试日志
    return proxy_request(request, 'knowledge/list')


@api_view(['POST'])
@permission_classes([AllowAny])
def create_knowledge(request):
    """创建知识库"""
    print("create_knowledge function called")  # 调试日志
    return proxy_request(request, 'knowledge/create')


@api_view(['POST'])
@permission_classes([AllowAny])
def delete_knowledge(request):
    """删除知识库"""
    print("delete_knowledge function called")  # 调试日志
    return proxy_request(request, 'knowledge/delete')


# 知识库文件相关的API视图函数
@csrf_exempt
@api_view(['POST'])
@permission_classes([AllowAny])
def knowledge_file_upload(request):
    """上传知识库文件"""
    print("knowledge_file_upload function called")  # 调试日志
    return proxy_request(request, 'knowledge/file/upload')


@csrf_exempt
@api_view(['GET', 'POST'])
@permission_classes([AllowAny])
def knowledge_file_download(request):
    """下载知识库文件"""
    print("knowledge_file_download function called")  # 调试日志
    return proxy_request(request, 'knowledge/file/download')


@csrf_exempt
@api_view(['POST'])
@permission_classes([AllowAny])
def knowledge_file_delete(request):
    """删除知识库文件"""
    print("knowledge_file_delete function called")  # 调试日志
    return proxy_request(request, 'knowledge/file/delete')


@csrf_exempt
@api_view(['POST'])
@permission_classes([AllowAny])
def knowledge_image_upload(request):
    """上传知识库图片"""
    print("knowledge_image_upload function called")  # 调试日志
    return proxy_request(request, 'knowledge/file/uploadImage')
