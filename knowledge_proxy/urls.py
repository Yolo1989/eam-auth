from django.urls import path
from . import views

urlpatterns = [
    # 知识库基本操作
    path('knowledge-proxy/list', views.list_knowledge, name='list_knowledge'),
    path('knowledge-proxy/create', views.create_knowledge, name='create_knowledge'),
    path('knowledge-proxy/delete', views.delete_knowledge, name='delete_knowledge'),

    # 知识库文件操作
    path('knowledge-proxy/file/upload', views.knowledge_file_upload, name='knowledge_file_upload'),
    path('knowledge-proxy/file/download', views.knowledge_file_download, name='knowledge_file_download'),
    path('knowledge-proxy/file/delete', views.knowledge_file_delete, name='knowledge_file_delete'),
    path('knowledge-proxy/file/uploadImage', views.knowledge_image_upload, name='knowledge_image_upload'),
]
