import logging
from permissions.models import Knowledge, Agent, DepartmentPermission, DepartmentAgentPermission
from accounts.models import Organization, User

# 配置日志
logger = logging.getLogger(__name__)


def get_all_parent_departments(department_id, all_departments):
    """
    递归获取某个部门的所有上级部门ID，并添加到all_departments中
    """
    try:
        department = Organization.objects.get(id=department_id)
        if department.parent:
            all_departments.append(department.parent.id)
            get_all_parent_departments(department.parent.id, all_departments)
    except Organization.DoesNotExist:
        pass


def get_all_user_departments(user_departments):
    """
    获取用户所有部门及其上级部门的ID
    """
    all_departments = list(user_departments)  # 复制一份原始的部门ID列表
    for department_id in user_departments:
        get_all_parent_departments(department_id, all_departments)
    return list(set(all_departments))  # 去重并返回


def check_knowledge_permission(user_id, knowledge_id, permission_type):
    """
    检查用户是否具有对指定知识库的指定权限

    参数:
    user_id (int): 用户ID
    knowledge_id (str): 知识库ID
    permission_type (str): 权限类型 ('view', 'edit', 'delete', 'upload')

    返回:
    dict: 包含权限检查结果和相关信息的字典
    """
    try:
        # 查询知识库
        try:
            knowledge = Knowledge.objects.get(knowledge_id=knowledge_id)
        except Knowledge.DoesNotExist:
            return {'has_permission': False, 'error': '知识库不存在'}

        # 检查创建者权限 - 创建者拥有所有权限
        if knowledge.creator_id == user_id:
            return {
                'has_permission': True,
                'permission_type': 'creator',
                'permission_level': 'all'
            }

        # 检查租户管理员权限
        from accounts.models import User
        try:
            user = User.objects.get(id=user_id)
            if hasattr(user, 'is_tenant_admin') and user.is_tenant_admin:
                # 获取用户租户下的所有知识库
                tenant_id = user.tenant_id
                creator_ids = User.objects.filter(tenant_id=tenant_id).values_list('id', flat=True)
                if knowledge.creator_id in creator_ids:
                    return {
                        'has_permission': True,
                        'permission_type': 'tenant_admin',
                        'permission_level': 'all'
                    }
        except User.DoesNotExist:
            logger.error(f"用户不存在: {user_id}")
            return {'has_permission': False, 'error': '用户不存在'}

        # 检查部门权限
        user_departments = []
        # 如果用户有departments多对多关系
        if hasattr(user, 'departments'):
            user_departments = user.departments.all().values_list('id', flat=True)
        # 如果用户有department外键关系
        elif hasattr(user, 'department'):
            if user.department:
                user_departments = [user.department.id]
        # 如果有organizations关系
        elif hasattr(user, 'organizations'):
            user_departments = user.organizations.all().values_list('organization_id', flat=True)
        # 如果有organization外键
        elif hasattr(user, 'organization'):
            if user.organization:
                user_departments = [user.organization.id]
        # 向上递归所有部门
        user_departments = get_all_user_departments(user_departments)

        logger.debug(f"用户 {user_id} 所属部门IDs: {user_departments}")

        if user_departments:
            # 检查用户所在部门是否有对应权限
            dept_permissions = DepartmentPermission.objects.filter(
                department_id__in=user_departments,
                knowledge=knowledge
            )

            for dept_permission in dept_permissions:
                # 根据权限类型检查对应的布尔字段
                if permission_type == 'view' and dept_permission.can_view:
                    return {
                        'has_permission': True,
                        'permission_type': 'department',
                        'permission_level': permission_type,
                        'department_id': dept_permission.department_id
                    }
                elif permission_type == 'edit' and dept_permission.can_edit:
                    return {
                        'has_permission': True,
                        'permission_type': 'department',
                        'permission_level': permission_type,
                        'department_id': dept_permission.department_id
                    }
                elif permission_type == 'delete' and dept_permission.can_delete:
                    return {
                        'has_permission': True,
                        'permission_type': 'department',
                        'permission_level': permission_type,
                        'department_id': dept_permission.department_id
                    }
                elif permission_type == 'upload' and dept_permission.can_upload:
                    return {
                        'has_permission': True,
                        'permission_type': 'department',
                        'permission_level': permission_type,
                        'department_id': dept_permission.department_id
                    }

        # 默认没有权限
        return {'has_permission': False, 'error': '无权访问该知识库'}

    except Exception as e:
        logger.error(f"检查知识库权限时出错: {str(e)}")
        return {'has_permission': False, 'error': f'权限检查错误: {str(e)}'}


def get_knowledge_permission(user_id, knowledge_id):
    """
    获取用户是否具有对指定知识库的指定权限

    参数:
    user_id (int): 用户ID
    knowledge_id (str): 知识库ID
    permission_type (str): 权限类型 ('view', 'edit', 'delete', 'upload')

    返回:
    dict: 包含权限检查结果和相关信息的字典
    """

    # 检查租户管理员权限

    from accounts.models import User

    try:
        user = User.objects.get(id=user_id)

    except User.DoesNotExist:
        logger.error(f"用户不存在: {user_id}")
        return {
            'error': '用户不存在',
            "permissions": {
                "create": False,
                "edit": False,
                "delete": False,
                "view": False
            }

        }

    if hasattr(user, 'is_tenant_admin') and user.is_tenant_admin:
        # 租户隔离由其他请求头实现,这里只管返回全部数据
        return {
            'permission_type': 'tenant_admin',
            'permissions': {
                "create": True,
                "edit": True,
                "delete": True,
                "view": True
            }

        }

    try:

        if knowledge_id is None or int(knowledge_id) == 0 or knowledge_id == '':
            # 没有agent_id有两种情况 1.create 2.list查询
            return {
                "permissions": {
                    'create': True,  # 暂时允许任何人创建agent
                    'view': True,
                    'edit': False,
                    'delete': False
                }

            }
        # 查询知识库
        try:
            knowledge = Knowledge.objects.get(knowledge_id=knowledge_id)
        except Knowledge.DoesNotExist:
            return {'has_permission': False, 'error': '知识库不存在'}

        # 检查创建者权限 - 创建者拥有所有权限
        if knowledge.creator_id == user_id:
            return {
                'permission_type': 'creator',
                'permissions': {
                    "create": True,
                    "edit": True,
                    "delete": True,
                    "view": True
                }

            }

        # 检查租户管理员权限
        from accounts.models import User
        try:
            user = User.objects.get(id=user_id)
            if hasattr(user, 'is_tenant_admin') and user.is_tenant_admin:
                # 获取用户租户下的所有知识库
                tenant_id = user.tenant_id
                creator_ids = User.objects.filter(tenant_id=tenant_id).values_list('id', flat=True)
                if knowledge.creator_id in creator_ids:
                    return {
                        'permission_type': 'tenant_admin',
                        'permissions': {
                            "create": True,
                            "edit": True,
                            "delete": True,
                            "view": True
                        }

                    }
        except User.DoesNotExist:
            logger.error(f"用户不存在: {user_id}")
            return {
                'error': '用户不存在',
                "permissions": {
                    "create": False,
                    "edit": False,
                    "delete": False,
                    "view": False
                }

            }

        # 检查部门权限
        user_departments = []
        # 如果用户有departments多对多关系
        if hasattr(user, 'departments'):
            user_departments = user.departments.all().values_list('id', flat=True)
        # 如果用户有department外键关系
        elif hasattr(user, 'department'):
            if user.department:
                user_departments = [user.department.id]
        # 如果有organizations关系
        elif hasattr(user, 'organizations'):
            user_departments = user.organizations.all().values_list('organization_id', flat=True)
        # 如果有organization外键
        elif hasattr(user, 'organization'):
            if user.organization:
                user_departments = [user.organization.id]
        # 向上递归所有部门
        user_departments = get_all_user_departments(user_departments)

        logger.debug(f"用户 {user_id} 所属部门IDs: {user_departments}")

        ps = {
            "create": False,
            "edit": False,
            "delete": False,
            "view": False
        }

        if user_departments:
            # 检查用户所在部门是否有对应权限
            dept_permissions = DepartmentPermission.objects.filter(
                department_id__in=user_departments,
                knowledge=knowledge
            )
            for dept_permission in dept_permissions:
                ps['edit'] |= (dept_permission.can_upload | dept_permission.can_edit)
                ps['create'] = True  # 目前所有人都有创建新agent权限
                ps['delete'] |= dept_permission.can_delete
                ps['view'] |= dept_permission.can_view

        return {
            'permission_type': 'department',
            'permissions': ps
        }

    except Exception as e:
        logger.error(f"检查知识库权限时出错: {str(e)}")
        return {
            'error': f'权限检查错误: {str(e)}',
            'permissions': {
                "create": False,
                "edit": False,
                "delete": False,
                "view": False
            }
        }


def add_knowledge_permissions(knowledge_id, department_permissions):
    """
    为知识库添加部门权限

    参数:
    knowledge_id (str): 知识库ID
    department_permissions (list): 包含部门权限设置的列表，形如:
        [
            {
                "department": 1,
                "can_view": true,
                "can_edit": false,
                "can_delete": false,
                "can_upload": true
            },
            ...
        ]

    返回:
    bool: 操作是否成功
    """
    try:
        # 查询知识库
        try:
            knowledge = Knowledge.objects.get(knowledge_id=knowledge_id)
        except Knowledge.DoesNotExist:
            logger.error(f"知识库不存在: {knowledge_id}")
            return False
        # 删除已有部门权限
        DepartmentPermission.objects.filter(knowledge=knowledge).delete()
        # 添加部门权限
        for permission_data in department_permissions:
            department_id = permission_data.get('department')

            if not department_id:
                logger.warning(f"缺少部门ID，跳过权限设置: {permission_data}")
                continue

            # 创建或更新部门权限
            DepartmentPermission.objects.update_or_create(
                knowledge=knowledge,
                department_id=department_id,
                defaults={
                    'can_view': permission_data.get('can_view', True),
                    'can_edit': permission_data.get('can_edit', False),
                    'can_delete': permission_data.get('can_delete', False),
                    'can_upload': permission_data.get('can_upload', False)
                }
            )

        logger.info(f"已为知识库 {knowledge_id} 添加部门权限")
        return True

    except Exception as e:
        logger.error(f"添加知识库权限时出错: {str(e)}")
        return False


def check_agent_permission(user_id, agent_id, permission_type):
    """
    检查用户是否具有对指定Agent的指定权限

    参数:
    user_id (int): 用户ID
    agent_id (str): AgentID
    permission_type (str): 权限类型 ('view', 'edit', 'delete', 'use')

    返回:
    dict: 包含权限检查结果和相关信息的字典
    """
    try:
        # 查询Agent
        try:
            agent = Agent.objects.get(agent_id=agent_id)
        except Agent.DoesNotExist:
            return {'has_permission': False, 'error': 'Agent不存在'}

        # 检查创建者权限 - 创建者拥有所有权限
        if agent.creator_id == user_id:
            return {
                'has_permission': True,
                'permission_type': 'creator',
                'permission_level': 'all'
            }

        # 检查租户管理员权限
        from accounts.models import User
        try:
            user = User.objects.get(id=user_id)
            if hasattr(user, 'is_tenant_admin') and user.is_tenant_admin:
                # 获取用户租户下的所有Agent
                tenant_id = user.tenant_id
                creator_ids = User.objects.filter(tenant_id=tenant_id).values_list('id', flat=True)
                if agent.creator_id in creator_ids:
                    return {
                        'has_permission': True,
                        'permission_type': 'tenant_admin',
                        'permission_level': 'all'
                    }
        except User.DoesNotExist:
            logger.error(f"用户不存在: {user_id}")
            return {'has_permission': False, 'error': '用户不存在'}

        # 检查部门权限
        # 从User模型获取用户所在部门
        try:
            user = User.objects.get(id=user_id)
            # 根据实际模型，获取用户所属部门
            # 假设User模型有一个departments字段关联Organization模型
            # 或者有一个department字段表示主部门
            user_departments = []
            # 如果用户有departments多对多关系
            if hasattr(user, 'departments'):
                user_departments = user.departments.all().values_list('id', flat=True)
            # 如果用户有department外键关系
            elif hasattr(user, 'department'):
                if user.department:
                    user_departments = [user.department.id]
            # 如果有organizations关系
            elif hasattr(user, 'organizations'):
                user_departments = user.organizations.all().values_list('organization_id', flat=True)
            # 如果有organization外键
            elif hasattr(user, 'organization'):
                if user.organization:
                    user_departments = [user.organization.id]
            # 向上递归所有部门
            user_departments = get_all_user_departments(user_departments)

            if user_departments:
                # 检查用户所在部门是否有对应权限
                dept_permissions = DepartmentAgentPermission.objects.filter(
                    department_id__in=user_departments,
                    agent=agent
                )

                for dept_permission in dept_permissions:
                    # 根据权限类型检查对应的布尔字段
                    if permission_type == 'view' and dept_permission.can_view:
                        return {
                            'has_permission': True,
                            'permission_type': 'department',
                            'permission_level': permission_type,
                            'department_id': dept_permission.department_id
                        }
                    elif permission_type == 'edit' and dept_permission.can_edit:
                        return {
                            'has_permission': True,
                            'permission_type': 'department',
                            'permission_level': permission_type,
                            'department_id': dept_permission.department_id
                        }
                    elif permission_type == 'delete' and dept_permission.can_delete:
                        return {
                            'has_permission': True,
                            'permission_type': 'department',
                            'permission_level': permission_type,
                            'department_id': dept_permission.department_id
                        }
                    elif permission_type == 'upload' and dept_permission.can_upload:
                        return {
                            'has_permission': True,
                            'permission_type': 'department',
                            'permission_level': permission_type,
                            'department_id': dept_permission.department_id
                        }

        except User.DoesNotExist:
            logger.error(f"用户不存在: {user_id}")
            return {'has_permission': False, 'error': '用户不存在'}

        # 默认没有权限
        return {'has_permission': False, 'error': '无权访问该Agent'}

    except Exception as e:
        logger.error(f"检查Agent权限时出错: {str(e)}")
        return {'has_permission': False, 'error': f'权限检查错误: {str(e)}'}


def get_agent_permission(user_id, agent_id):
    """
    获取用户是否具有对指定知识库的指定权限

    参数:
    user_id (int): 用户ID
    agent_id (str): agentID

    返回:
    dict: 包含权限检查结果和相关信息的字典
    """
    # 检查租户管理员权限

    try:
        user = User.objects.get(id=user_id)

    except User.DoesNotExist:
        logger.error(f"用户不存在: {user_id}")
        return {
            'error': '用户不存在',
            "permissions": {
                "create": False,
                "edit": False,
                "delete": False,
                "view": False
            }

        }

    if hasattr(user, 'is_tenant_admin') and user.is_tenant_admin:
        # 租户隔离由其他请求头实现,这里只管返回全部数据
        return {
            'permission_type': 'tenant_admin',
            'permissions': {
                "create": True,
                "edit": True,
                "delete": True,
                "view": True
            }

        }

    if agent_id is None or int(agent_id) == 0 or agent_id == '':
        # 没有agent_id有两种情况 1.create 2.list查询
        return {
            "permissions": {
                'create': True,  # 暂时允许任何人创建agent
                'view': True,
                'edit': False,
                'delete': False
            }

        }
    try:
        try:
            agent = Agent.objects.get(agent_id=agent_id)
        except Agent.DoesNotExist:
            return {'has_permission': False, 'error': 'Agent不存在'}

            # 检查创建者权限 - 创建者拥有所有权限
        if agent.creator_id == user_id:
            return {
                'permission_type': 'creator',
                "permissions": {
                    "create": True,
                    "edit": True,
                    "delete": True,
                    "view": True
                }

            }

        # 检查部门权限
        user_departments = []
        # 如果用户有departments多对多关系
        if hasattr(user, 'departments'):
            user_departments = user.departments.all().values_list('id', flat=True)
        # 如果用户有department外键关系
        elif hasattr(user, 'department'):
            if user.department:
                user_departments = [user.department.id]
        # 如果有organizations关系
        elif hasattr(user, 'organizations'):
            user_departments = user.organizations.all().values_list('organization_id', flat=True)
        # 如果有organization外键
        elif hasattr(user, 'organization'):
            if user.organization:
                user_departments = [user.organization.id]
        # 向上递归所有部门
        user_departments = get_all_user_departments(user_departments)

        logger.debug(f"用户 {user_id} 所属部门IDs: {user_departments}")

        ps = {
            "create": False,
            "edit": False,
            "delete": False,
            "view": False
        }

        if user_departments:
            # 检查用户所在部门是否有对应权限
            dept_permissions = DepartmentAgentPermission.objects.filter(
                department_id__in=user_departments,
                agent=agent
            )
            for dept_permission in dept_permissions:
                ps['edit'] |= (dept_permission.can_upload | dept_permission.can_edit)
                ps['create'] = True  # 目前所有人都有创建新agent权限
                ps['delete'] |= dept_permission.can_delete
                ps['view'] |= dept_permission.can_view

        return {
            'permission_type': 'department',
            'permissions': ps
        }

    except Exception as e:
        logger.error(f"检查知识库权限时出错: {str(e)}")
        return {
            'error': f'权限检查错误: {str(e)}',
            'permissions': {
                "create": False,
                "edit": False,
                "delete": False,
                "view": False
            }
        }


def add_agent_permissions(agent_id, department_permissions):
    """
    为Agent添加部门权限

    参数:
    agent_id (str): AgentID
    department_permissions (list): 包含部门权限设置的列表，形如:
        [
            {
                "department": 1,
                "can_view": true,
                "can_edit": false,
                "can_delete": false,
                "can_use": true
            },
            ...
        ]

    返回:
    bool: 操作是否成功
    """
    try:
        # 查询Agent
        try:
            agent = Agent.objects.get(agent_id=agent_id)
        except Agent.DoesNotExist:
            logger.error(f"Agent不存在: {agent_id}")
            return False

        # 删除旧的部门权限
        DepartmentAgentPermission.objects.filter(agent=agent).delete()
        # 添加部门权限
        for permission_data in department_permissions:
            department_id = permission_data.get('department')

            if not department_id:
                logger.warning(f"缺少部门ID，跳过权限设置: {permission_data}")
                continue

            # 创建或更新部门权限
            DepartmentAgentPermission.objects.update_or_create(
                agent=agent,
                department_id=department_id,
                defaults={
                    'can_view': permission_data.get('can_view', True),
                    'can_edit': permission_data.get('can_edit', False),
                    'can_delete': permission_data.get('can_delete', False),
                    'can_upload': permission_data.get('can_upload', False)
                }
            )

        logger.info(f"已为Agent {agent_id} 添加部门权限")
        return True

    except Exception as e:
        logger.error(f"添加Agent权限时出错: {str(e)}")
        return False


