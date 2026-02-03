# accounts/tasks.py
from celery import shared_task
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
import hashlib
import time
import json
import logging
from django.db import transaction
from accounts.models import (
    Tenant, User, Organization, UserOrganization
)

# 配置日志
logger = logging.getLogger('zzd_sync')

# 浙政钉API配置
API_BASE_URL = "https://sc.daishan.gov.cn/prod-api"
ACCESS_KEY = "737838449b7c4e88abf840e4ee673543"
SECRET_KEY = "c08665ad145e4013a5c14000cedae500"
ROOT_ORG_CODE = "GO_caba5ac182e740be949c4f1bec134e99"  # 顶级组织码


# 获取带重试机制的会话
def get_session_with_retry():
    session = requests.Session()
    retries = Retry(
        total=5,  # 总共重试5次
        backoff_factor=0.5,  # 重试间隔指数增长因子
        status_forcelist=[429, 500, 502, 503, 504],  # 这些HTTP状态码才触发重试
        allowed_methods=["GET", "POST"]  # 允许重试的请求方法
    )
    session.mount('http://', HTTPAdapter(max_retries=retries))
    session.mount('https://', HTTPAdapter(max_retries=retries))
    return session


# 获取当前时间戳
def get_timestamp():
    return str(int(time.time() * 1000))


# 计算签名
def calculate_sign(secret_key, timestamp):
    sign_str = secret_key + timestamp
    return hashlib.md5(sign_str.encode()).hexdigest()


# 获取访问令牌
def get_access_token():
    timestamp = get_timestamp()
    sign = calculate_sign(SECRET_KEY, timestamp)

    url = f"{API_BASE_URL}/api-core/auth/getAccessToken"
    params = {
        "accessKey": ACCESS_KEY,
        "timestamp": timestamp,
        "sign": sign
    }

    session = get_session_with_retry()

    try:
        response = session.get(url, params=params, timeout=30)
        response.raise_for_status()
        data = response.json()

        if data['code'] == 200 and data['data']['accessToken']:
            token = data['data']['accessToken']
            logger.info(f"成功获取访问令牌: {token}")
            return token
        else:
            logger.error(f"获取访问令牌失败: {data}")
            return None
    except Exception as e:
        logger.exception(f"获取访问令牌异常: {str(e)}")
        return None


# 获取子组织编码列表
def get_sub_org_codes(access_token, parent_org_code):
    """
    获取某个组织的直接子组织编码列表

    参数:
        access_token: 访问令牌
        parent_org_code: 父组织编码

    返回:
        如果成功,返回子组织编码列表
        如果失败,返回空列表
    """
    url = f"{API_BASE_URL}/api-core/zzd/org/pageSubOrganizationCodes"
    headers = {"Data-Access-Token": access_token}
    params = {"orgCode": parent_org_code}

    session = get_session_with_retry()

    try:
        response = session.get(url, headers=headers, params=params, timeout=30)
        response.raise_for_status()
        data = response.json()

        if data['code'] == 200 and data['data']:
            org_codes = data['data']
            logger.info(f"成功获取组织 {parent_org_code} 的子组织编码,共 {len(org_codes)} 个")
            return org_codes
        else:
            return []
    except Exception as e:
        logger.exception(f"获取组织 {parent_org_code} 的子组织编码异常: {str(e)}")
        return []


# 递归获取所有组织编码
def get_all_org_codes(access_token, root_org_code=ROOT_ORG_CODE, processed_codes=None):
    """
    递归获取所有组织编码,从根组织开始

    参数:
        access_token: 访问令牌
        root_org_code: 根组织编码,默认为ROOT_ORG_CODE
        processed_codes: 已处理过的组织编码集合,用于避免重复处理

    返回:
        所有组织编码列表
    """
    # 初始化已处理编码集合
    if processed_codes is None:
        processed_codes = set()

    # 如果当前组织已处理过,则跳过
    if root_org_code in processed_codes:
        return []

    # 标记当前组织已处理
    processed_codes.add(root_org_code)
    all_org_codes = [root_org_code]  # 包括根组织自身

    # 获取直接子组织
    sub_org_codes = get_sub_org_codes(access_token, root_org_code)

    # 递归获取每个子组织的子组织
    for org_code in sub_org_codes:
        if org_code not in processed_codes:  # 只处理未处理过的组织
            all_org_codes.append(org_code)
            children_codes = get_all_org_codes(access_token, org_code, processed_codes)
            all_org_codes.extend(children_codes)

    return all_org_codes


# 重新加载用户的知识库缓存

# 批量获取组织详情
def get_orgs_details(access_token, org_codes):
    """
    批量获取组织详情

    参数:
        access_token: 访问令牌
        org_codes: 组织编码列表

    返回:
        如果成功,返回组织详情列表
        如果失败,返回空列表
    """
    if not org_codes:
        logger.warning("组织编码列表为空,无法获取详情")
        return []

    url = f"{API_BASE_URL}/api-core/zzd/org/listOrganizationsByCodes"
    headers = {
        "Data-Access-Token": access_token,
        "Content-Type": "application/json"
    }

    session = get_session_with_retry()

    # 将组织编码分批处理,每次最多处理50个
    batch_size = 100
    all_orgs_data = []

    for i in range(0, len(org_codes), batch_size):
        batch_codes = org_codes[i:i + batch_size]
        logger.info(
            f"正在批量获取组织详情,批次 {i // batch_size + 1}/{(len(org_codes) - 1) // batch_size + 1}, 数量: {len(batch_codes)}")

        try:
            response = session.post(url, headers=headers, json=batch_codes, timeout=30)
            response.raise_for_status()
            data = response.json()

            if data['code'] == 200 and data['data']:
                org_data = data['data']
                all_orgs_data.extend(org_data)
                logger.info(f"成功获取批次组织详情,数量: {len(org_data)}")
            else:
                logger.warning(f"获取批次组织详情失败: {data}")
        except Exception as e:
            logger.exception(f"获取批次组织详情异常: {str(e)}")
            continue

    unique_orgs = {}
    for org in all_orgs_data:
        org_code = org.get('organizationCode')
        if org_code and org_code not in unique_orgs:
            unique_orgs[org_code] = org

    unique_orgs_list = list(unique_orgs.values())
    logger.info(f"批量获取组织详情完成,总共获取 {len(all_orgs_data)} 个原始组织,去重后 {len(unique_orgs_list)} 个")
    return unique_orgs_list


# 分页获取组织的员工列表
def get_employees_by_org(access_token, org_code):
    """
    获取某个组织的所有员工

    参数:
        access_token: 访问令牌
        org_code: 组织编码

    返回:
        如果成功,返回员工列表
        如果失败,返回空列表
    """
    url = f"{API_BASE_URL}/api-core/zzd/user/pageEmployeeByOrg"
    headers = {"Data-Access-Token": access_token}

    session = get_session_with_retry()
    all_employees = []
    page_no = 1

    while True:
        params = {
            "pageNo": page_no,
            "orgCode": org_code
        }

        try:
            response = session.get(url, headers=headers, params=params, timeout=30)
            response.raise_for_status()
            data = response.json()

            if data['code'] == 200 and data['data']:
                employees = data['data']
                all_employees.extend(employees)
                logger.info(f"组织 {org_code} 第 {page_no} 页获取到 {len(employees)} 个员工")

                # 如果返回的员工数小于预期的页大小,说明已经到最后一页
                if len(employees) < 10:  # 假设每页10条记录
                    break

                page_no += 1
            else:
                logger.info(f"组织 {org_code} 第 {page_no} 页无员工或已到末页")
                break
        except Exception as e:
            logger.exception(f"获取组织 {org_code} 第 {page_no} 页员工异常: {str(e)}")
            break

    logger.info(f"组织 {org_code} 总共获取到 {len(all_employees)} 个员工")
    return all_employees


# 批量获取员工详情
def get_employee_details(access_token, employee_codes):
    """
    批量获取员工详情

    参数:
        access_token: 访问令牌
        employee_codes: 员工编码列表

    返回:
        如果成功,返回员工详情列表
        如果失败,返回空列表
    """
    if not employee_codes:
        logger.warning("员工编码列表为空,无法获取详情")
        return []

    url = f"{API_BASE_URL}/api-core/zzd/user/listEmployeesByCodes"
    headers = {
        "Data-Access-Token": access_token,
        "Content-Type": "application/json"
    }

    session = get_session_with_retry()

    # 将员工编码分批处理,每次最多处理50个
    batch_size = 100
    all_employee_details = []

    for i in range(0, len(employee_codes), batch_size):
        batch_codes = employee_codes[i:i + batch_size]
        logger.info(
            f"正在批量获取员工详情,批次 {i // batch_size + 1}/{(len(employee_codes) - 1) // batch_size + 1}, 数量: {len(batch_codes)}")

        try:
            response = session.post(url, headers=headers, json=batch_codes, timeout=30)
            response.raise_for_status()
            data = response.json()

            if data['code'] == 200 and data['data']:
                employee_data = data['data']
                all_employee_details.extend(employee_data)
                logger.info(f"成功获取批次员工详情,数量: {len(employee_data)}")
            else:
                logger.warning(f"获取批次员工详情失败: {data}")
        except Exception as e:
            logger.exception(f"获取批次员工详情异常: {str(e)}")
            continue

    logger.info(f"批量获取员工详情完成,总共获取 {len(all_employee_details)} 个员工详情")
    return all_employee_details


# 将API返回的组织数据转换为数据库模型
def transform_org_data(org_data, tenant_id):
    return {
        'tenant_id': tenant_id,
        'org_code': org_data['organizationCode'],
        'parent_code': org_data['parentCode'],
        'name': org_data['organizationName'],
        'short_name': org_data['shortName'],
        'type_code': org_data['typeCode'],
        'type_name': org_data['typeName'],
        'order': int(org_data.get('displayOrder', 0)),
        'status': org_data['status'],
        'is_leaf': org_data.get('leaf', False),
        'division_code': org_data.get('divisionCode'),
        'ext_properties': {
            'address': org_data.get('address'),
            'contactNumber': org_data.get('contactNumber'),
            'remarks': org_data.get('remarks'),
            'unifiedSocialCreditCode': org_data.get('unifiedSocialCreditCode'),
            'institutionCode': org_data.get('institutionCode'),
            'institutionLevelCode': org_data.get('institutionLevelCode'),
        }
    }


# 将API返回的员工数据转换为数据库模型
def transform_user_data(employee_detail, employee_org_info, tenant_id):
    # 从详情中获取accountId和accountCode
    user_data = {
        'id': employee_detail['accountId'],
        'tenant_id': tenant_id,
        'username': employee_detail['accountCode'],
        'name': employee_org_info.get('employeeName', ''),
        'status': employee_org_info.get('status') == 'A',
        'is_tenant_admin': False,  # 默认非租户管理员
        'email': None,
        'phone': None,
    }

    # 设置默认密码（这里使用用户名的MD5加密，实际应使用更安全的方式）
    user_data['password'] = hashlib.md5(employee_detail['accountCode'].encode()).hexdigest()

    return user_data


# 将API返回的组织-员工关联数据转换为数据库模型
def transform_user_org_data(employee_org_info, employee_detail, org_id, user_id):
    positions = employee_org_info.get('govEmployeePositions', [])

    # 获取主要职位信息
    main_position = None
    for pos in positions:
        if pos.get('mainJob', False):
            main_position = pos
            break

    # 如果没有找到主要职位，则使用第一个职位
    if not main_position and positions:
        main_position = positions[0]

    user_org_data = {
        'user_id': user_id,
        'organization_id': org_id,
        'is_main': main_position.get('mainJob', False) if main_position else True,
        'position': main_position.get('govEmpPosJob', '') if main_position else '',
        'position_level': main_position.get('posJobRankCode', '') if main_position else '',
        'employee_id': employee_detail['employeeCode'],
        'role_code': main_position.get('empPosEmployeeRoleCode', '') if main_position else '',
    }

    return user_org_data


# 确保默认租户存在
def ensure_default_tenant_exists():
    """
    确保默认租户存在，如果不存在则创建
    """
    try:
        tenant = Tenant.objects.get(id=1)
        logger.info(f"默认租户已存在: {tenant.name} (ID: {tenant.id})")
        return tenant
    except Tenant.DoesNotExist:
        logger.info("默认租户不存在，正在创建...")
        tenant = Tenant.objects.create(
            id=1,
            name="默认租户",
            code="default",
            status=True
        )
        logger.info(f"创建默认租户成功: {tenant.name} (ID: {tenant.id})")
        return tenant


# 同步数据到数据库
@transaction.atomic
def sync_data_to_db(orgs_data, employees_data, employee_details, tenant_id):
    try:
        # 确保默认租户存在
        tenant = ensure_default_tenant_exists()

        # 如果指定的租户不是默认租户，尝试获取指定的租户
        if tenant_id != 1:
            try:
                tenant = Tenant.objects.get(id=tenant_id)
            except Tenant.DoesNotExist:
                logger.warning(f"租户ID {tenant_id} 不存在，将使用默认租户 (ID: {tenant.id})")

        # 1. 同步组织信息
        logger.info("开始同步组织信息...")
        org_code_to_id = {}  # 用于存储组织编码到ID的映射

        # 先获取所有现有组织的编码和ID映射
        existing_orgs = Organization.objects.filter(tenant=tenant).values('id', 'org_code')
        for org in existing_orgs:
            org_code_to_id[org['org_code']] = org['id']

        logger.info(f"数据库中现有组织数量: {len(org_code_to_id)}")
        created_count = 0
        updated_count = 0
        skipped_count = 0

        for org_data in orgs_data:
            try:
                org_code = org_data.get('organizationCode')
                if not org_code:
                    logger.warning(f"组织数据缺少organizationCode字段: {org_data}")
                    skipped_count += 1
                    continue

                org_dict = transform_org_data(org_data, tenant.id)
                org, created = Organization.objects.update_or_create(
                    tenant=tenant,
                    org_code=org_dict['org_code'],
                    defaults=org_dict
                )
                org_code_to_id[org_dict['org_code']] = org.id
                if created:
                    logger.info(f"创建新组织: {org.name}")
                    created_count += 1
                else:
                    logger.info(f"更新组织: {org.name}")
                    updated_count += 1
            except Exception as e:
                logger.error(f"处理组织 {org_data.get('organizationCode', '未知')} 时出错: {str(e)}")
                skipped_count += 1
                # 继续处理下一个组织
                continue

        logger.info(f"组织同步完成: 新建={created_count}, 更新={updated_count}, 跳过={skipped_count}")

        # 2. 更新组织的父级关系
        logger.info("更新组织的父级关系...")
        updated_parent_count = 0
        skipped_parent_count = 0

        for org_data in orgs_data:
            try:
                org_code = org_data.get('organizationCode')
                parent_code = org_data.get('parentCode')

                if not org_code or not parent_code or org_code not in org_code_to_id:
                    logger.warning(f"组织 {org_code} 缺少必要信息或不在映射中,跳过更新父级关系")
                    skipped_parent_count += 1
                    continue

                if parent_code and parent_code in org_code_to_id:
                    try:
                        org = Organization.objects.get(org_code=org_code)
                        parent_id = org_code_to_id[parent_code]
                        if org.parent_id != parent_id:  # 只在父级发生变化时更新
                            org.parent_id = parent_id
                            org.save(update_fields=['parent'])
                            logger.info(f"更新组织 {org.name} 的父级关系")
                            updated_parent_count += 1
                    except Organization.DoesNotExist:
                        logger.warning(f"组织编码 {org_code} 未找到对应的组织，跳过更新父级关系")
                        skipped_parent_count += 1
            except Exception as e:
                logger.error(f"更新组织 {org_data.get('organizationCode', '未知')} 的父级关系时出错: {str(e)}")
                skipped_parent_count += 1
                # 继续处理下一个组织
                continue

        logger.info(f"组织父级关系更新完成: 更新={updated_parent_count}, 跳过={skipped_parent_count}")

        # 3. 同步员工信息
        logger.info("开始同步员工信息...")
        # 准备员工编码到详情的映射
        employee_code_to_detail = {detail['employeeCode']: detail for detail in employee_details}
        processed_count = 0
        success_count = 0
        skipped_count = 0
        failed_count = 0

        for org_code, org_employees in employees_data.items():
            if org_code not in org_code_to_id:
                logger.warning(f"组织编码 {org_code} 未找到对应的组织ID，跳过")
                skipped_count += len(org_employees)
                continue

            org_id = org_code_to_id[org_code]

            for employee in org_employees:
                processed_count += 1
                try:
                    employee_code = employee.get('employeeCode')
                    if not employee_code:
                        logger.warning(f"员工数据缺少employeeCode字段: {employee}")
                        skipped_count += 1
                        continue

                    if employee_code not in employee_code_to_detail:
                        logger.warning(f"员工编码 {employee_code} 未找到对应的详情，跳过")
                        skipped_count += 1
                        continue

                    employee_detail = employee_code_to_detail[employee_code]

                    # 转换用户数据
                    user_dict = transform_user_data(employee_detail, employee, tenant.id)

                    # 创建或更新用户
                    try:
                        user, created = User.objects.update_or_create(
                            id=user_dict['id'],
                            defaults=user_dict
                        )

                        if created:
                            logger.info(f"创建新用户: {user.username}")
                        else:
                            logger.info(f"更新用户: {user.username}")

                        # 转换用户-组织关联数据
                        user_org_dict = transform_user_org_data(employee, employee_detail, org_id, user.id)

                        # 创建或更新用户-组织关联
                        user_org, created = UserOrganization.objects.update_or_create(
                            user=user,
                            organization_id=org_id,
                            defaults=user_org_dict
                        )

                        if created:
                            logger.info(f"创建新用户-组织关联: {user.username} - {org_id}")
                        else:
                            logger.info(f"更新用户-组织关联: {user.username} - {org_id}")

                        success_count += 1
                    except Exception as e:
                        logger.error(f"处理用户 {user_dict.get('id', '未知')} 时出错: {str(e)}")
                        failed_count += 1
                        continue
                except Exception as e:
                    logger.error(f"处理员工信息时出错: {str(e)}")
                    failed_count += 1
                    continue

        logger.info(
            f"员工信息处理统计: 总数={processed_count}, 成功={success_count}, 跳过={skipped_count}, 失败={failed_count}")

        logger.info("数据同步完成!")
        return True
    except Exception as e:
        logger.exception(f"数据同步过程中出现未处理异常: {str(e)}")
        # 由于使用了transaction.atomic装饰器，异常会导致整个事务回滚
        raise


@shared_task(name="sync_zzd_data", bind=True, max_retries=3)
def sync_zzd_data(self, tenant_id=1):
    """
    同步浙政钉数据的Celery任务

    参数:
        tenant_id: 租户ID，默认为1
    """
    logger.info(f"开始同步浙政钉数据，租户ID: {tenant_id}")
    start_time = time.time()

    try:
        # 确保默认租户存在
        ensure_default_tenant_exists()

        # 1. 获取访问令牌
        access_token = get_access_token()
        if not access_token:
            logger.error("获取访问令牌失败，退出程序")
            return False

        # 2. 获取所有组织编码
        logger.info("开始获取所有组织编码...")
        all_org_codes = get_all_org_codes(access_token)
        if not all_org_codes:
            logger.error("获取组织编码失败，获取到0个组织编码，退出程序")
            return False

        logger.info(f"成功获取所有组织编码，共 {len(all_org_codes)} 个")

        # 3. 获取所有组织详情
        logger.info("开始获取所有组织详情...")
        orgs_data = get_orgs_details(access_token, all_org_codes)
        if not orgs_data:
            logger.error("获取组织详情失败，获取到0个组织详情，退出程序")
            return False

        logger.info(f"成功获取所有组织详情，共 {len(orgs_data)} 个")

        # 4. 获取所有组织的员工
        logger.info("开始获取所有组织的员工...")
        employees_data = {}
        employee_codes = set()
        total_orgs = len(all_org_codes)
        processed_orgs = 0
        skipped_orgs = 0
        failed_orgs = 0

        for i, org_code in enumerate(all_org_codes):
            try:
                logger.info(f"正在获取组织 {org_code} 的员工 ({i + 1}/{total_orgs})...")
                org_employees = get_employees_by_org(access_token, org_code)
                if org_employees:
                    employees_data[org_code] = org_employees
                    for emp in org_employees:
                        employee_codes.add(emp['employeeCode'])
                    logger.info(f"获取到组织 {org_code} 的员工，共 {len(org_employees)} 个")
                    processed_orgs += 1
                else:
                    logger.info(f"组织 {org_code} 没有员工或获取失败")
                    skipped_orgs += 1
            except Exception as e:
                logger.error(f"获取组织 {org_code} 的员工信息时出错: {str(e)}")
                failed_orgs += 1
                # 继续处理下一个组织
                continue

        logger.info(f"组织员工获取统计: 成功={processed_orgs}, 无员工={skipped_orgs}, 失败={failed_orgs}")
        logger.info(f"成功获取所有组织的员工，共 {len(employee_codes)} 个唯一员工编码")

        # 5. 获取所有员工详情
        if employee_codes:
            logger.info("开始获取所有员工详情...")
            employee_details = get_employee_details(access_token, list(employee_codes))
            logger.info(f"成功获取所有员工详情，共 {len(employee_details)} 个")

            # 检查是否所有员工编码都获取到了详情
            if len(employee_details) < len(employee_codes):
                missing_count = len(employee_codes) - len(employee_details)
                logger.warning(f"有 {missing_count} 个员工编码未能获取到详情")
        else:
            logger.warning("没有找到任何员工，跳过获取员工详情")
            employee_details = []

        # 6. 同步数据到数据库
        if not orgs_data:
            logger.error("没有获取到有效的组织数据，跳过数据库同步")
            return False

        logger.info("开始同步数据到数据库...")
        result = sync_data_to_db(orgs_data, employees_data, employee_details, tenant_id)

        end_time = time.time()
        duration = end_time - start_time

        if result:
            logger.info(f"数据同步任务完成! 总耗时: {duration:.2f}秒")
            return True
        else:
            logger.error(f"数据同步失败,总耗时: {duration:.2f}秒")
            return False

    except Exception as e:
        logger.exception(f"同步浙政钉数据任务发生异常: {str(e)}")
        # 如果失败，尝试重试任务
        try:
            raise self.retry(exc=e, countdown=60)  # 1分钟后重试
        except Exception as retry_exc:
            logger.error(f"重试任务失败: {str(retry_exc)}")
            return False
