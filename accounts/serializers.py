# accounts/serializers.py
from rest_framework import serializers
from .models import Tenant, User, Organization


class UserLoginSerializer(serializers.Serializer):
    """
    用户登录序列化器
    """
    id = serializers.IntegerField(required=False)
    username = serializers.CharField(required=False)
    phone = serializers.CharField(required=False)
    password = serializers.CharField(required=False, style={'input_type': 'password'})
    tenant_code = serializers.CharField(required=False, allow_null=True, allow_blank=True)

    def validate(self, data):
        """
        验证登录方式
        """
        # 检查是否提供了ID
        if 'id' in data and data['id']:
            return data

        # 检查是否提供了用户名/手机号 + 密码
        if ('password' in data and data['password'] and
                ('username' in data and data['username'] or
                 'phone' in data and data['phone'])):
            return data

        # 如果都不满足，抛出验证错误
        raise serializers.ValidationError("请提供有效的登录凭据：ID或者（用户名/手机号 + 密码）")


class TenantSerializer(serializers.ModelSerializer):
    """
    租户序列化器
    """
    expired_at = serializers.DateTimeField(required=False, allow_null=True)
    created_by = serializers.PrimaryKeyRelatedField(
        queryset=User.objects.filter(is_superuser=True),
        required=False,
        allow_null=True,
        write_only=True
    )
    admin_count = serializers.SerializerMethodField(read_only=True)
    user_count = serializers.SerializerMethodField(read_only=True)

    class Meta:
        model = Tenant
        fields = ['id', 'name', 'code', 'status', 'created_by', 'expired_at', 'created_at', 'updated_at', 'admin_count',
                  'user_count']
        read_only_fields = ['created_at', 'updated_at', 'admin_count', 'user_count']

    def validate_code(self, value):
        """
        验证租户代码的唯一性
        """
        instance = self.instance
        if Tenant.objects.filter(code=value).exclude(id=getattr(instance, 'id', None)).exists():
            raise serializers.ValidationError("租户代码已存在")
        return value

    def get_admin_count(self, obj):
        """
        获取租户管理员数量
        """
        return obj.users.filter(is_tenant_admin=True).count()

    def get_user_count(self, obj):
        """
        获取租户用户总数
        """
        return obj.users.count()


class UserSerializer(serializers.ModelSerializer):
    """
    用户序列化器
    """
    tenant_name = serializers.CharField(source='tenant.name', read_only=True)
    organizations = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = [
            'id', 'username', 'name', 'email', 'phone',
            'tenant', 'tenant_name', 'is_tenant_admin',
            'status', 'created_at', 'updated_at',
            'last_login_at', 'organizations', 'password', 'hired_date'
        ]
        read_only_fields = ['created_at', 'updated_at', 'last_login_at']
        extra_kwargs = {
            'tenant': {'required': True},
            'id': {'required': False, 'read_only': True},  # ID不再是必填项，由系统自动生成
            'password': {'write_only': True}
        }

    def get_organizations(self, obj):
        """
        获取用户所属的组织列表
        """
        user_orgs = obj.organizations.all()
        return [
            {
                'id': uo.organization.id,
                'name': uo.organization.name,
                'code': uo.organization.org_code,
                'is_main': uo.is_main,
                'position': uo.position
            }
            for uo in user_orgs
        ]

    def create(self, validated_data):
        """
        创建用户
        """

        # 获取密码并
        password = validated_data.pop('password')

        # 获取数据库中最大的用户ID并加1
        max_id = User.objects.all().order_by('-id').first()
        new_id = 1  # 默认从1开始
        if max_id:
            new_id = max_id.id + 1

        # 设置新用户ID
        validated_data['id'] = new_id

        # 创建用户
        user = User.objects.create(**validated_data)

        # 设置密码
        user.set_password(password)
        user.save()

        return user


class OrganizationSerializer(serializers.ModelSerializer):
    """
    组织序列化器
    """
    parent_name = serializers.CharField(source='parent.name', read_only=True)
    children_count = serializers.SerializerMethodField()
    users_count = serializers.SerializerMethodField()

    class Meta:
        model = Organization
        fields = [
            'id', 'tenant', 'org_code', 'parent', 'parent_name',
            'parent_code', 'name', 'short_name', 'type_code',
            'type_name', 'order', 'status', 'is_leaf',
            'division_code', 'ext_properties', 'created_at',
            'updated_at', 'children_count', 'users_count'
        ]
        read_only_fields = ['created_at', 'updated_at']

    def get_children_count(self, obj):
        """
        获取子组织数量
        """
        return obj.children.count()

    def get_users_count(self, obj):
        """
        获取组织下的用户数量
        """
        return obj.users.count()


class TenantAdminSerializer(serializers.ModelSerializer):
    """
    租户管理员序列化器
    """
    password = serializers.CharField(write_only=True, required=True)

    class Meta:
        model = User
        fields = ['id', 'username', 'name', 'email', 'phone', 'tenant', 'password', 'status']
        extra_kwargs = {
            'tenant': {'required': True},
            'id': {'required': False, 'read_only': True},  # ID不再是必填项，由系统自动生成
        }

    def validate(self, data):
        """
        验证创建者是否为超级管理员
        """
        request = self.context.get('request')
        if not request or not request.user.is_superuser:
            raise serializers.ValidationError("只有超级管理员才能创建租户管理员")

        # 检查用户名是否已存在
        if 'id' in data and data['id'] > 0 and User.objects.filter(username=data['username']).exists():
            raise serializers.ValidationError("用户名已存在")

        return data

    def create(self, validated_data):
        """
        创建租户管理员
        """
        password = validated_data.pop('password')

        # 获取数据库中最大的用户ID并加1
        max_id = User.objects.all().order_by('-id').first()
        new_id = 1  # 默认从1开始
        if max_id:
            new_id = max_id.id + 1

        # 设置新用户ID
        validated_data['id'] = new_id

        # 创建用户并设置为租户管理员
        admin = User.objects.create(
            is_tenant_admin=True,
            **validated_data
        )
        admin.set_password(password)
        admin.save()

        return admin


class UserRegisterSerializer(serializers.ModelSerializer):
    """
    用户注册序列化器
    """
    password = serializers.CharField(write_only=True, required=True, style={'input_type': 'password'})
    confirm_password = serializers.CharField(write_only=True, required=True, style={'input_type': 'password'})

    class Meta:
        model = User
        fields = ['id', 'username', 'name', 'email', 'phone', 'tenant', 'password', 'confirm_password', 'status']
        extra_kwargs = {
            'tenant': {'required': True},
            'id': {'required': False, 'read_only': True},  # ID不再是必填项，由系统自动生成
        }

    def validate(self, data):
        """
        验证密码是否匹配
        """
        if data['password'] != data['confirm_password']:
            raise serializers.ValidationError("两次密码输入不一致")

        # 检查用户名是否已存在
        if User.objects.filter(username=data['username']).exists():
            raise serializers.ValidationError("用户名已存在")

        return data

    def create(self, validated_data):
        """
        创建用户
        """
        # 移除confirm_password字段
        validated_data.pop('confirm_password', None)

        # 获取密码并从validated_data中移除
        password = validated_data.pop('password')

        # 获取数据库中最大的用户ID并加1
        max_id = User.objects.all().order_by('-id').first()
        new_id = 1  # 默认从1开始
        if max_id:
            new_id = max_id.id + 1

        # 设置新用户ID
        validated_data['id'] = new_id

        # 创建用户
        user = User.objects.create(**validated_data)

        # 设置密码
        user.set_password(password)
        user.save()

        return user

# 测试
