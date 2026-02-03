# flowy/celery.py
import os
from celery import Celery
from celery.schedules import crontab

# 设置默认Django设置模块
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'flowy.settings')

app = Celery('flowy')

# 使用字符串以便Celery worker不需要序列化配置对象
app.config_from_object('django.conf:settings', namespace='CELERY')

# 自动发现任务
app.autodiscover_tasks()

# 配置定时任务
app.conf.beat_schedule = {
    # 每天15:00执行部门用户更新
    'sync-zzd-data-daily': {
        'task': 'sync_dingtalk_data',
        'schedule': crontab(hour=18, minute=30), #每天下午六点半
        'args': (),
        #'options': {'expires': 60 * 60 * 3},
    },

    # 每天23:00执行上传钉钉文件
    'upload-dingtalk-file-daily': {
        'task': 'upload_dingtalk_file_task',
        'schedule': crontab(hour=0, minute=0),  #每晚12点
        'args': (),
        #'options': {'expires': 60 * 60 * 3},  # 1小时内有效
    },


}

# 配置Celery
app.conf.update(
    # 如果任务执行时间超过180分钟，则终止任务
    task_time_limit=180 * 60,
    # 任务软时间限制，超过160分钟会发出警告
    task_soft_time_limit=160 * 60,
    # 默认队列名称
    task_default_queue='default',
    # 如果Worker意外关闭，确保任务被重新执行
    task_acks_late=True,
    # 任务结果过期时间，设置为1天
    result_expires=24 * 60 * 60,
    # 最多重试3次
    task_default_max_retries=3,
    # 设置任务的序列化方式
    task_serializer='json',
    # 设置任务结果的序列化方式
    result_serializer='json',
    # 设置接受的内容类型
    accept_content=['json'],
)

@app.task(bind=True)
def debug_task(self):
    print(f'Request: {self.request!r}')

