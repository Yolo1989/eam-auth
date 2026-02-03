from django.db import models
from django.utils import timezone
from django.contrib.auth.models import AbstractUser
from django.core.cache import cache


class Tenant(models.Model):
    name = models.CharField(max_length=100)
    code = models.CharField(max_length=50, unique=True)
    status = models.BooleanField(default=True)
    created_by = models.ForeignKey('User', on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='created_tenants')
    expired_at = models.DateTimeField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.name

    class Meta:
        db_table = 'tenants'


class TenantSetting(models.Model):
    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE, related_name='settings')
    key = models.CharField(max_length=100)
    value = models.TextField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.tenant.name} - {self.key}"

    class Meta:
        db_table = 'tenant_settings'
        unique_together = ('tenant', 'key')

#用户数据库
class User(AbstractUser):
    id = models.BigAutoField(primary_key=True)  # 改为 BigAutoField，支持自增 ++
    #id = models.BigIntegerField(primary_key=True)
    userid = models.CharField(max_length=64, unique=True, verbose_name="钉钉用户ID", null=True, blank=True)
    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE, related_name='users')
    name = models.CharField(max_length=100, blank=True, null=True)
    phone = models.CharField(max_length=20, blank=True, null=True)
    is_tenant_admin = models.BooleanField(default=False)
    status = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    last_login_at = models.DateTimeField(blank=True, null=True)
    hired_date = models.DateField(blank=True, null=True)  # 入职时间
    email = models.EmailField(blank=True, null=True)  # 允许为空
    first_name = None  # 删除不需要的字段
    last_name = None

    def __str__(self):
        return f"{self.username} ({self.tenant.name})"

    def get_organizations(self):
        """返回该用户的所有部门"""
        return Organization.objects.filter(users__user=self)

    def get_direct_departments(self):
        """获取用户直接部门的 id 和 name"""
        return list(
            Organization.objects.filter(users__user=self)
            .values("id", "name")
        )

    class Meta:
        db_table = 'users'


class LoginRecord(models.Model):
    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE)
    ip = models.CharField(max_length=50)
    user_agent = models.CharField(max_length=255)
    login_time = models.DateTimeField(default=timezone.now)
    status = models.BooleanField()
    failure_reason = models.CharField(max_length=100, blank=True, null=True)

    def __str__(self):
        user_name = self.user.username if self.user else "Unknown"
        return f"{user_name} - {self.login_time}"

    class Meta:
        db_table = 'login_records'


class AccessToken(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='tokens')
    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE)
    token = models.CharField(max_length=255, unique=True)
    refresh_token = models.CharField(max_length=255, unique=True, blank=True, null=True)
    expires_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Token for {self.user.username}"

    class Meta:
        db_table = 'access_tokens'

#组织数据库
class Organization(models.Model):
    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE, related_name='organizations')
    org_code = models.CharField(max_length=100, unique=True)  # 组织编码
    parent = models.ForeignKey('self', on_delete=models.SET_NULL, null=True, blank=True,
                               related_name='children')  # 直接关联父组织
    parent_code = models.CharField(max_length=100, null=True, blank=True)  # 父级组织编码
    name = models.CharField(max_length=200)  # 组织名称
    short_name = models.CharField(max_length=100, null=True, blank=True)  # 简称
    type_code = models.CharField(max_length=50, null=True, blank=True)  # 类型编码
    type_name = models.CharField(max_length=50, null=True, blank=True)  # 类型名称
    order = models.IntegerField(default=0)  # 排序
    status = models.CharField(max_length=10, default='A')  # 状态
    is_leaf = models.BooleanField(default=False)  # 是否叶子节点
    division_code = models.CharField(max_length=50, null=True, blank=True)  # 行政区划编码
    ext_properties = models.JSONField(null=True, blank=True)  # 扩展属性
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.name} ({self.org_code})"

    # 获取所有子组织（包括孙子组织等）
    def get_all_children(self):
        children = list(self.children.all())
        for child in self.children.all():
            children.extend(child.get_all_children())
        return children


    def get_all_parent_ids(self, use_cache=True):
        """获取所有父组织ID，支持缓存"""
        cache_key = f"org_{self.id}_parent_ids"

        # 尝试从缓存获取
        if use_cache:
            cached_ids = cache.get(cache_key)
            if cached_ids is not None:
                return cached_ids

        # 递归查找父组织
        parent_ids = []
        curr = self.parent
        while curr:
            parent_ids.append(curr.id)
            curr = curr.parent

        # 缓存结果
        if use_cache:
            cache.set(cache_key, parent_ids, None)

        return parent_ids
    # 优化版：高效获取所有子组织ID（包括孙子组织等）
    def get_all_children_ids(self, use_cache=True):
        """高效地获取所有子组织ID，支持缓存"""
        cache_key = f"org_{self.id}_children_ids"
        
        # 尝试从缓存获取
        if use_cache:
            cached_ids = cache.get(cache_key)
            if cached_ids is not None:
                return cached_ids
        
        # 递归收集所有子组织ID
        all_ids = []
        to_process = [self.id]
        processed = set()
        
        while to_process:
            current_id = to_process.pop(0)
            if current_id in processed:
                continue
                
            processed.add(current_id)
            # 批量查询当前ID的所有直接子组织
            child_ids = list(Organization.objects.filter(parent_id=current_id).values_list('id', flat=True))
            all_ids.extend(child_ids)
            to_process.extend(child_ids)
        
        # 缓存结果，不设置过期时间，依靠数据变更时主动清除
        if use_cache:
            cache.set(cache_key, all_ids, None)
            
        return all_ids

    # 获取所有父组织ID
    def get_all_parent_ids(self, use_cache=True):
        """获取所有父组织ID，支持缓存"""
        cache_key = f"org_{self.id}_parent_ids"
        
        # 尝试从缓存获取
        if use_cache:
            cached_ids = cache.get(cache_key)
            if cached_ids is not None:
                return cached_ids
        
        # 递归查找父组织
        parent_ids = []
        curr = self.parent
        while curr:
            parent_ids.append(curr.id)
            curr = curr.parent
            
        # 缓存结果
        if use_cache:
            cache.set(cache_key, parent_ids, None)
            
        return parent_ids

    # 获取所有此组织下的用户
    def get_all_users(self, include_children=True):
        user_ids = set(self.users.values_list('user_id', flat=True))

        if include_children:
            for child_org in self.get_all_children():
                user_ids.update(child_org.users.values_list('user_id', flat=True))

        return User.objects.filter(id__in=user_ids)
        
    # 优化版：高效获取所有此组织下的用户
    def get_all_users_optimized(self, include_children=True):
        """高效地获取组织下的所有用户"""
        # 获取当前组织的用户
        user_ids = set(self.users.values_list('user_id', flat=True))
        
        # 如果包含子组织，添加子组织的用户
        if include_children:
            # 获取所有子组织ID
            child_org_ids = self.get_all_children_ids()
            # 批量查询这些组织的用户
            if child_org_ids:
                child_user_ids = UserOrganization.objects.filter(
                    organization_id__in=child_org_ids
                ).values_list('user_id', flat=True)
                user_ids.update(child_user_ids)
        
        # 返回所有用户查询集
        return User.objects.filter(id__in=user_ids)

    class Meta:
        db_table = 'organizations'
        unique_together = ('tenant', 'org_code')


class UserOrganization(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='organizations')
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='users')
    is_main = models.BooleanField(default=False)  # 是否为主要组织
    position = models.CharField(max_length=100, null=True, blank=True)  # 职位
    position_level = models.CharField(max_length=50, null=True, blank=True)  # 职位级别
    employee_id = models.CharField(max_length=50, null=True, blank=True)  # 员工工号
    join_date = models.DateField(null=True, blank=True)  # 入职日期
    role_code = models.CharField(max_length=100, null=True, blank=True)  # 角色编码
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.user.username} - {self.organization.name}"

    class Meta:
        db_table = 'user_organizations'
        unique_together = ('user', 'organization')

