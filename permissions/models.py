from django.db import models
from accounts.models import Tenant, User, Organization


#TODO 将用户 权限增删改查给到admin或者有权限的人员  能手动分配 员工 -> 部门 部门 -> 智能体 知识库权限
class Role(models.Model):
    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE, related_name='roles')
    name = models.CharField(max_length=50)
    description = models.CharField(max_length=200, blank=True, null=True)
    is_system = models.BooleanField(default=False)
    status = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.name} ({self.tenant.name})"

    class Meta:
        db_table = 'roles'
        unique_together = ('tenant', 'name')


class UserRole(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='roles')
    role = models.ForeignKey(Role, on_delete=models.CASCADE, related_name='users')
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.user.username} - {self.role.name}"

    class Meta:
        db_table = 'user_roles'
        unique_together = ('user', 'role')


class OrganizationRole(models.Model):
    organization = models.OneToOneField(Organization, on_delete=models.CASCADE, related_name='roles')
    role = models.ForeignKey(Role, on_delete=models.CASCADE, related_name='organizations')
    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.organization.name} - {self.role.name}"

    class Meta:
        db_table = 'organization_roles'


class Permission(models.Model):
    METHOD_CHOICES = [
        ('GET', 'GET'),
        ('POST', 'POST'),
        ('PUT', 'PUT'),
        ('DELETE', 'DELETE'),
        ('PATCH', 'PATCH'),
        ('ALL', 'ALL'),
    ]

    code = models.CharField(max_length=100, unique=True)
    name = models.CharField(max_length=100)
    description = models.CharField(max_length=200, blank=True, null=True)
    resource = models.CharField(max_length=200)
    method = models.CharField(max_length=10, choices=METHOD_CHOICES)
    status = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    dashboard = models.ForeignKey(
        'Dashboard',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        db_column='resource_id',
        related_name='permissions'
    )

    def __str__(self):
        return f"{self.name} ({self.resource}:{self.method})"

    class Meta:
        db_table = 'permissions'


class RolePermission(models.Model):
    role = models.ForeignKey(Role, on_delete=models.CASCADE, related_name='permissions')
    permission = models.ForeignKey(Permission, on_delete=models.CASCADE, related_name='roles')
    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE)  # 冗余字段，提高查询效率
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.role.name} - {self.permission.name}"

    class Meta:
        db_table = 'role_permissions'
        unique_together = ('role', 'permission')


class Knowledge(models.Model):
    """知识库基本信息模型"""

    knowledge_id = models.CharField(max_length=100, unique=True, verbose_name="知识库ID")
    creator = models.ForeignKey(User, on_delete=models.CASCADE, related_name='created_knowledges',
                                verbose_name="创建者")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="创建时间")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="更新时间")

    def __str__(self):
        return f"知识库 {self.knowledge_id}"

    class Meta:
        db_table = 'knowledge'
        verbose_name = "知识库"
        verbose_name_plural = "知识库"



class Dashboard(models.Model):
    # 你的库里 id 是 bigint(255)，用 BigAutoField/BigIntegerField 都行
    id = models.BigAutoField(primary_key=True)

    name = models.CharField(max_length=255)
    code = models.CharField(max_length=255)
    route = models.CharField(max_length=255, null=True, blank=True)
    sort = models.BigIntegerField(default=0)
    status = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)
    # 你表里叫 update_at（注意不是 updated_at）
    updated_at = models.DateTimeField(auto_now=True, db_column='update_at')
    deleted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'dashboards'

    def __str__(self):
        return f"{self.name}({self.code})"

class DepartmentPermission(models.Model):
    """部门权限模型 - 用于设置特定部门对知识库的权限"""
    knowledge = models.ForeignKey(Knowledge, on_delete=models.CASCADE, related_name='department_permissions',
                                  verbose_name="知识库")
    department = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='knowledge_permissions',
                                   verbose_name="部门")

    # 权限设置
    can_view = models.BooleanField(default=True, verbose_name="查看权限")
    can_edit = models.BooleanField(default=False, verbose_name="编辑权限")
    can_delete = models.BooleanField(default=False, verbose_name="删除权限")
    can_upload = models.BooleanField(default=False, verbose_name="上传权限")

    created_at = models.DateTimeField(auto_now_add=True, verbose_name="创建时间")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="更新时间")

    class Meta:
        db_table = 'department_permissions'
        unique_together = ('knowledge', 'department')
        verbose_name = "部门权限"
        verbose_name_plural = "部门权限"

    def save(self, *args, **kwargs):
        """重写保存方法，确保权限设置合理"""
        # 如果没有查看权限，则不应该有其他权限
        if not self.can_view:
            self.can_edit = False
            self.can_delete = False
            self.can_upload = False

        super().save(*args, **kwargs)

#TODO不止 创建 应为最近编辑
class Agent(models.Model):
    """Agent基本信息模型"""

    agent_id = models.CharField(max_length=100, unique=True, verbose_name="AgentID")
    creator = models.ForeignKey(User, on_delete=models.CASCADE, related_name='created_agents',
                                verbose_name="创建者")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="创建时间")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="更新时间")

    def __str__(self):
        return f"Agent {self.agent_id}"

    class Meta:
        db_table = 'agent'
        verbose_name = "Agent"
        verbose_name_plural = "Agent"


class DepartmentAgentPermission(models.Model):
    """部门权限模型 - 用于设置特定部门对Agent的权限"""
    agent = models.ForeignKey(Agent, on_delete=models.CASCADE, related_name='department_permissions',
                              verbose_name="Agent")
    department = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='agent_permissions',
                                   verbose_name="部门")

    # 权限设置
    can_view = models.BooleanField(default=True, verbose_name="查看权限")
    can_edit = models.BooleanField(default=False, verbose_name="编辑权限")
    can_delete = models.BooleanField(default=False, verbose_name="删除权限")
    can_upload = models.BooleanField(default=False, verbose_name="上传权限")

    created_at = models.DateTimeField(auto_now_add=True, verbose_name="创建时间")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="更新时间")

    def save(self, *args, **kwargs):
        """重写保存方法，确保权限设置合理"""
        # 如果没有查看权限，则不应该有其他权限
        if not self.can_view:
            self.can_edit = False
            self.can_delete = False
            self.can_upload = False

        super().save(*args, **kwargs)

    class Meta:
        db_table = 'department_agent_permissions'
        unique_together = ('agent', 'department')
        verbose_name = "部门Agent权限"
        verbose_name_plural = "部门Agent权限"


class UserSessionMapping(models.Model):
    """用户与会话ID的映射关系"""
    user = models.ForeignKey(User, on_delete=models.CASCADE, verbose_name='用户')
    session_id = models.IntegerField(verbose_name='会话ID')
    agent_id = models.IntegerField(verbose_name='Agent ID')
    setting_id = models.IntegerField(verbose_name='设置ID')
    title = models.CharField(max_length=255, blank=True, default='', verbose_name='会话标题')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='创建时间')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='更新时间')

    class Meta:
        verbose_name = '用户会话映射'
        verbose_name_plural = '用户会话映射'
        ordering = ['-created_at']
        unique_together = ['user', 'session_id']

    def __str__(self):
        return f"{self.user.username} - 会话{self.session_id}"


class OrganizationRole(models.Model):
    organization = models.OneToOneField(Organization, on_delete=models.CASCADE, related_name='roles')
    role = models.ForeignKey(Role, on_delete=models.CASCADE, related_name='organizations')
    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.organization.name} - {self.role.name}"

    class Meta:
        db_table = 'organization_roles'

from django.db import models

class RoleAgentPermission(models.Model):
    """
    角色对 Agent 的权限（role_agent_permissions）
    """
    id = models.BigAutoField(primary_key=True)

    role = models.ForeignKey(
        'Role',
        on_delete=models.CASCADE,
        related_name='agent_permissions',
        db_column='role_id',
    )
    agent = models.ForeignKey(
        'Agent',
        on_delete=models.CASCADE,
        related_name='role_permissions',
        db_column='agent_id',
    )

    can_view = models.BooleanField(default=True)
    can_edit = models.BooleanField(default=False)
    can_delete = models.BooleanField(default=False)
    can_upload = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    deleted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'role_agent_permissions'
        managed = False
        indexes = [
            models.Index(fields=['role']),
            models.Index(fields=['agent']),
            models.Index(fields=['deleted_at']),
        ]
        # 如果你数据库层没有唯一约束，但业务上一定要唯一，建议后面补：
        # constraints = [
        #     models.UniqueConstraint(fields=['role', 'agent'], name='uniq_role_agent'),
        # ]
    def save(self, *args, **kwargs):
        if not self.can_view:
            self.can_edit = False
            self.can_delete = False
            self.can_upload = False
        super().save(*args, **kwargs)

class RoleKnowledgePermission(models.Model):
    """
    角色对 Knowledge 的权限（role_knowledge_permissions）
    """
    id = models.BigAutoField(primary_key=True)

    can_view = models.BooleanField(default=True)
    can_edit = models.BooleanField(default=False)
    can_delete = models.BooleanField(default=False)
    can_upload = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    # FK：knowledge_id -> knowledge.id（bigint）
    knowledge = models.ForeignKey(
        'Knowledge',
        on_delete=models.CASCADE,
        related_name='role_permissions',
        db_column='knowledge_id',
    )

    # FK：role_id -> roles.id（bigint）
    role = models.ForeignKey(
        'Role',
        on_delete=models.CASCADE,
        related_name='knowledge_permissions',
        db_column='role_id',
    )

    # 你的表里 created_at/updated_at 不是 auto_xxx（而是 datetime not null）
    created_at = models.DateTimeField()
    updated_at = models.DateTimeField()
    deleted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'role_knowledge_permissions'
        managed = False
        indexes = [
            models.Index(fields=['role']),
            models.Index(fields=['knowledge']),
            models.Index(fields=['deleted_at']),
        ]
        # 如果你数据库里还没加唯一约束，但业务上应该 1 role + 1 knowledge 唯一，建议后续补：
        # constraints = [
        #     models.UniqueConstraint(fields=['role', 'knowledge'], name='uniq_role_knowledge'),
        # ]

    def save(self, *args, **kwargs):
        # 没有查看就不允许其他权限（和你 DepartmentPermission 的逻辑保持一致）
        if not self.can_view:
            self.can_edit = False
            self.can_delete = False
            self.can_upload = False
        super().save(*args, **kwargs)