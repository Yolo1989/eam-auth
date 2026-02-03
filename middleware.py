import os
import json
import requests
from django.http import JsonResponse, HttpResponse
from dotenv import load_dotenv

load_dotenv()

class KnowledgeProxyMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response
        self.target_api_url = os.getenv('TARGET_API_URL')

    def __call__(self, request):
        if request.path.startswith('/knowledge/'):
            return self.handle_proxy(request)
        return self.get_response(request)

    def handle_proxy(self, request):
        # 构建目标URL
        endpoint = request.path.lstrip('/')
        target_url = f"{self.target_api_url}/{endpoint}"

        # 获取请求头
        headers = {}
        for key, value in request.headers.items():
            if key.lower() not in ['host', 'content-length']:
                headers[key] = value

        # 处理请求体数据
        data = None
        files = None

        if request.method == 'POST':
            content_type = request.headers.get('Content-Type', '')
            if 'application/json' in content_type:
                try:
                    data = json.loads(request.body)
                except json.JSONDecodeError:
                    return JsonResponse({"error": "Invalid JSON"}, status=400)
            elif 'multipart/form-data' in content_type:
                files = request.FILES
                data = request.POST.dict()

        try:
            response = requests.request(
                method=request.method,
                url=target_url,
                headers=headers,
                data=data,
                files=files,
                stream=True
            )

            if 'knowledge/file/download' in endpoint:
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