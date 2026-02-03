import os
import sys
import django

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.append(BASE_DIR)
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'settings')
django.setup()

from accounts.tasks import sync_dingtalk_data

if __name__ == "__main__":
    print("🚀 开始执行钉钉同步任务")
    # 注意这里用 .run()，而不是直接 sync_dingtalk_data()
    result = sync_dingtalk_data.run(tenant_id=1)
    print("✅ 同步任务结束:", result)
