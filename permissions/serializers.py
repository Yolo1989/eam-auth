from rest_framework import serializers
from .models import Knowledge, DepartmentPermission, Agent, DepartmentAgentPermission, Permission, Role, RolePermission, UserRole
from accounts.models import Organization, User, UserOrganization


class PermissionSerializer(serializers.ModelSerializer):
    """权限序列化器"""
    class Meta:
        model = Permission
        fields = ['id', 'name', 'code', 'description', 'resource', 'method', 'status', 'created_at']


class RoleSerializer(serializers.ModelSerializer):
    """角色序列化器"""
    class Meta:
        model = Role
        fields = ['id', 'tenant', 'name', 'description', 'is_system', 'status', 'created_at']
        read_only_fields = ['tenant', 'created_at', 'is_system']


class RoleWithPermissionsSerializer(serializers.ModelSerializer):
    """角色序列化器（带权限绑定）"""
    permissions = PermissionSerializer(many=True, read_only=True)
    permission_ids = serializers.PrimaryKeyRelatedField(
        many=True,
        queryset=Permission.objects.all(),
        write_only=True,
        source='permissions',
        required=False,
    )

    def validate_name(self, value):
        tenant = self.context['request'].user.tenant
        if Role.objects.filter(tenant=tenant, name=value).exists():
            raise serializers.ValidationError("该租户下已存在同名角色")
        return value

    class Meta:
        model = Role
        fields = ['id', 'tenant', 'name', 'description', 'is_system', 'status', 'created_at', 'permissions', 'permission_ids']
        read_only_fields = ['tenant', 'created_at', 'is_system']


class RolePermissionSerializer(serializers.ModelSerializer):
        """角色权限序列化器"""
        role_name = serializers.CharField(source='role.name', read_only=True)
        permission_name = serializers.CharField(source='permission.name', read_only=True)

        class Meta:
            model = RolePermission
            fields = ['id', 'tenant', 'role', 'role_name', 'permission', 'permission_name', 'created_at']


class UserRoleSerializer(serializers.ModelSerializer):
    """用户角色序列化器"""
    role_name = serializers.CharField(source='role.name', read_only=True)

    class Meta:
        model = UserRole
        fields = ['id', 'user', 'role', 'role_name', 'created_at']


class UserRolesAndPermissionsSerializer(serializers.Serializer):
    """用户角色和权限序列化器"""
    roles = serializers.ListField(child=serializers.CharField())
    permissions = serializers.ListField(child=serializers.CharField())


class OrganizationSerializer(serializers.ModelSerializer):
    """组织序列化器"""
    parent_name = serializers.CharField(source='parent.name', read_only=True)
    children_count = serializers.SerializerMethodField()
    users_count = serializers.SerializerMethodField()
    role_id = serializers.SerializerMethodField()
    role_name = serializers.SerializerMethodField()

    class Meta:
        model = Organization
        fields = [
            'id', 'name', 'org_code', 'parent', 'parent_name',
            'short_name', 'type_code', 'type_name', 'order',
            'status', 'is_leaf', 'tenant', 'parent_code',
            'children_count', 'users_count', 'created_at', 'updated_at',
            'role_id', 'role_name'
        ]
        extra_kwargs = {
            'org_code': {'required': True},
            'name': {'required': True},
            'tenant': {'required': False, 'write_only': True}
        }

    def get_role_id(self, obj):
        """获取组织绑定的角色ID"""
        if hasattr(obj, 'roles'):
            return obj.roles.role_id
        return None

    def get_role_name(self, obj):
        """获取组织绑定的角色名称"""
        if hasattr(obj, 'roles'):
            return obj.roles.role.name
        return None

    def get_children_count(self, obj):
        """获取子组织数量"""
        return obj.children.count()

    def get_users_count(self, obj):
        """获取组织下的用户数量（包括子组织）"""
        from django.db.models import Count

        # 获取直接隶属于此组织的用户数量
        direct_count = obj.users.count()

        # 获取所有子组织ID（使用优化过的方法）
        child_ids = obj.get_all_children_ids()

        # 如果没有子组织，直接返回直接用户数量
        if not child_ids:
            return direct_count

        # 获取子组织用户数量
        from accounts.models import UserOrganization
        child_count = UserOrganization.objects.filter(
            organization_id__in=child_ids
        ).values('user_id').distinct().count()

        # 获取总用户数（注意可能有重复，需要去重）
        total_users = UserOrganization.objects.filter(
            organization_id__in=[obj.id] + child_ids
        ).values('user_id').distinct().count()

        return total_users

    def create(self, validated_data):
        """创建组织时自动设置叶子节点属性"""
        # 新创建的组织默认为叶子节点
        validated_data['is_leaf'] = True
        return super().create(validated_data)


class UserOrganizationSerializer(serializers.ModelSerializer):
    """用户组织关系序列化器"""
    username = serializers.CharField(source='user.username', read_only=True)
    user_name = serializers.CharField(source='user.name', read_only=True)
    org_name = serializers.CharField(source='organization.name', read_only=True)

    class Meta:
        model = UserOrganization
        fields = [
            'id', 'user', 'username', 'user_name', 'organization', 'org_name',
            'is_main', 'position', 'position_level', 'employee_id',
            'join_date', 'role_code', 'created_at'
        ]
        extra_kwargs = {
            'user': {'required': False},
            'organization': {'required': False}
        }


class UserSerializer(serializers.ModelSerializer):
    """用户序列化器"""
    tenant_name = serializers.CharField(source='tenant.name', read_only=True)
    organizations = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = [
            'id', 'username', 'name', 'email', 'phone',
            'is_tenant_admin', 'status', 'tenant', 'tenant_name',
            'organizations', 'last_login_at', 'created_at', 'updated_at', 'hired_date'
        ]
        extra_kwargs = {
            'password': {'write_only': True}
        }

    def get_organizations(self, obj):
        """获取用户所属的组织信息"""
        user_orgs = UserOrganization.objects.filter(user=obj)
        return [{
            'org_id': uo.organization.id,
            'org_name': uo.organization.name,
            'org_code': uo.organization.org_code,
            'is_main': uo.is_main,
            'position': uo.position,
            'employee_id': uo.employee_id
        } for uo in user_orgs]


class KnowledgeSerializer(serializers.ModelSerializer):
    creator_name = serializers.CharField(source='creator.name', read_only=True)

    class Meta:
        model = Knowledge
        fields = [
            'knowledge_id', 'creator', 'creator_name', 'created_at', 'updated_at',
        ]
        read_only_fields = ['creator', 'created_at', 'updated_at']


class DepartmentPermissionSerializer(serializers.ModelSerializer):
    department_name = serializers.CharField(source='department.name', read_only=True)
    department_code = serializers.CharField(source='department.org_code', read_only=True)

    class Meta:
        model = DepartmentPermission
        fields = [
            'id', 'department', 'department_name', 'department_code',
            'can_view', 'can_edit', 'can_delete', 'can_upload',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['created_at', 'updated_at']

    def validate(self, data):
        """确保权限设置合理"""
        if not data.get('can_view', True):
            data['can_edit'] = False
            data['can_delete'] = False
            data['can_upload'] = False
        return data


class KnowledgeDetailSerializer(KnowledgeSerializer):
    """包含权限信息的详细知识库序列化器"""
    department_permissions = DepartmentPermissionSerializer(many=True, source='department_permissions', read_only=True)

    class Meta(KnowledgeSerializer.Meta):
        fields = KnowledgeSerializer.Meta.fields + ['department_permissions']


class DepartmentPermissionDataSerializer(serializers.Serializer):
    """部门权限数据序列化器"""
    department = serializers.IntegerField(required=True)
    can_view = serializers.BooleanField(default=True)
    can_edit = serializers.BooleanField(default=False)
    can_delete = serializers.BooleanField(default=False)
    can_upload = serializers.BooleanField(default=False)


class KnowledgeCallbackSerializer(serializers.Serializer):
    """知识库回调接口的序列化器"""
    knowledge_id = serializers.CharField(required=True)
    user_id = serializers.IntegerField(required=True)
    action = serializers.ChoiceField(choices=['create', 'update', 'delete'], required=True)

    # 部门权限设置
    department_permissions = serializers.ListField(
        child=DepartmentPermissionDataSerializer(),
        required=False,
        default=[]
    )


class KnowledgePermissionSubmitSerializer(serializers.Serializer):
    """知识库回调接口的序列化器"""
    knowledge_id = serializers.CharField(required=True)
    # user_id = serializers.IntegerField(required=True)
    # action = serializers.ChoiceField(choices=['create', 'update', 'delete'], required=True)

    # 部门权限设置
    department_permissions = serializers.ListField(
        child=DepartmentPermissionDataSerializer(),
        required=False,
        default=[]
    )


class KnowledgePermissionDetailSerializer(serializers.Serializer):
    """知识库回调接口的序列化器"""
    knowledge_id = serializers.CharField(required=True)


class KnowledgeAuthResponseSerializer(serializers.Serializer):
    """知识库鉴权响应序列化器"""
    has_permission = serializers.BooleanField()
    knowledge_id = serializers.CharField()
    can_view = serializers.BooleanField()
    can_edit = serializers.BooleanField()
    can_delete = serializers.BooleanField()
    can_upload = serializers.BooleanField()
    reason = serializers.CharField(allow_null=True, allow_blank=True)


# Agent相关序列化器
class AgentSerializer(serializers.ModelSerializer):
    creator_name = serializers.CharField(source='creator.name', read_only=True)

    class Meta:
        model = Agent
        fields = [
            'agent_id', 'creator', 'creator_name', 'created_at', 'updated_at',
        ]
        read_only_fields = ['creator', 'created_at', 'updated_at']


class DepartmentAgentPermissionSerializer(serializers.ModelSerializer):
    department_name = serializers.CharField(source='department.name', read_only=True)
    department_code = serializers.CharField(source='department.org_code', read_only=True)

    class Meta:
        model = DepartmentAgentPermission
        fields = [
            'id', 'department', 'department_name', 'department_code',
            'can_view', 'can_edit', 'can_delete', 'can_upload',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['created_at', 'updated_at']

    def validate(self, data):
        """确保权限设置合理"""
        if not data.get('can_view', True):
            data['can_edit'] = False
            data['can_delete'] = False
            data['can_upload'] = False
        return data


class AgentDetailSerializer(AgentSerializer):
    """包含权限信息的详细Agent序列化器"""
    department_permissions = DepartmentAgentPermissionSerializer(many=True, source='department_permissions',
                                                                 read_only=True)

    class Meta(AgentSerializer.Meta):
        fields = AgentSerializer.Meta.fields + ['department_permissions']


class DepartmentAgentPermissionDataSerializer(serializers.Serializer):
    """部门Agent权限数据序列化器"""
    department = serializers.IntegerField(required=True)
    can_view = serializers.BooleanField(default=True)
    can_edit = serializers.BooleanField(default=False)
    can_delete = serializers.BooleanField(default=False)
    can_upload = serializers.BooleanField(default=False)


class AgentPermissionSubmitSerializer(serializers.Serializer):
    """Agent权限提交序列化器"""
    agent_id = serializers.CharField(required=True)

    # 部门权限设置
    department_permissions = serializers.ListField(
        child=DepartmentAgentPermissionDataSerializer(),
        required=False,
        default=[]
    )


class AgentPermissionDetailSerializer(serializers.Serializer):
    """Agent权限详情序列化器"""
    agent_id = serializers.CharField(required=True)


class AgentAuthResponseSerializer(serializers.Serializer):
    """Agent鉴权响应序列化器"""
    has_permission = serializers.BooleanField()
    agent_id = serializers.CharField()
    can_view = serializers.BooleanField()
    can_edit = serializers.BooleanField()
    can_delete = serializers.BooleanField()
    can_upload = serializers.BooleanField()
    reason = serializers.CharField(allow_null=True, allow_blank=True)
