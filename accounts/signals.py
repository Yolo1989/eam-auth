from django.db.models.signals import post_save, post_delete, pre_save
from django.dispatch import receiver
from .models import UserOrganization, Organization, User
from .views import clear_department_leaders_cache

@receiver([post_save, post_delete], sender=UserOrganization)
def handle_user_organization_change(sender, instance, **kwargs):
    """
    当用户与组织的关系发生变化时，清除相关缓存
    """
    # 获取租户ID并清除缓存
    tenant_id = instance.organization.tenant_id
    clear_department_leaders_cache(tenant_id)

@receiver([post_save, post_delete], sender=Organization)
def handle_organization_change(sender, instance, **kwargs):
    """
    当组织信息发生变化时，清除相关缓存
    """
    # 获取租户ID并清除缓存
    tenant_id = instance.tenant_id
    clear_department_leaders_cache(tenant_id)

@receiver(post_save, sender=User)
def handle_user_change(sender, instance, **kwargs):
    """
    当用户信息发生变化时，清除相关缓存
    """
    # 获取租户ID并清除缓存
    tenant_id = instance.tenant_id
    clear_department_leaders_cache(tenant_id) 