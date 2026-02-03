#!/usr/bin/env python
# -*- coding: utf-8 -*-
# 钉钉部门和用户同步任务（含文件同步：SPEC 基线 + SPEC_UPDATE 增量 + OTHERFILE 日更）

import os
import django
import requests
import re
import logging
import json
import time
import random
import hashlib
import shutil
from datetime import datetime

from django.db import transaction
from celery import shared_task
from django.utils import timezone
import dingtalk.api
from django.db import IntegrityError
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "settings")  # 改成你项目的 settings 模块路径
django.setup()
from accounts.models import Tenant, Organization, User, UserOrganization
from permissions.models import DepartmentAgentPermission, Agent

# # 指定 Django settings
# os.environ.setdefault("DJANGO_SETTINGS_MODULE", "settings")  # 改成你项目的 settings 模块路径
# django.setup()

# ============================ logging ============================

logger = logging.getLogger("dingtalk_sync")

# ============================ 钉钉API配置 ============================

APP_KEY = "dingszlqyrnckro1fhvl"
APP_SECRET = "s6RSdS85yoI_Bqe9eWifto4IOOMUM6eHD4cxa1o1J0WNv87nQ4e-HHnpkLS4P8T2"
API_DOMAIN = "https://oapi.dingtalk.com"
API_APITALK = "https://api.dingtalk.com"
UNION_ID =  "jET2eINqCe84Kfa38RN33giEiE"
#SAVE_DIR = "E:\Files\download_test"
SAVE_DIR = os.getenv("DINGTALK_SAVE_DIR", "/mnt/AI/DingtalkFiles")
#获取钉钉空间文件

# ============================ 文件同步配置 ============================

ALLOWED_EXTENSIONS = {
    ".xlsx", ".xls", ".pptx", ".ppt", ".docx", ".doc",
    ".pdf", ".txt", ".mp4", ".jpg", ".jpeg", ".png"
}

SPEC_KEY = "2-Spec"
LOCAL_SPEC_BASELINE = "SPEC"          # SAVE_DIR/SPEC/...
LOCAL_SPEC_UPDATE = "SPEC_UPDATE"     # SAVE_DIR/SPEC_UPDATE/update_YYYY-MM-DD/...
LOCAL_OTHERFILE = "OTHERFILE"         # SAVE_DIR/OTHERFILE/update_YYYY-MM-DD/...

# ============================ helper ============================

class DingTalkRateLimitError(Exception):
    pass


def safe_call_dingtalk_api(func, *args, **kwargs):
    """
    统一调用钉钉 API 的包装器 —— 遇到限流错误自动抛 DingTalkRateLimitError
    """
    result = func(*args, **kwargs)
    if not result:
        raise DingTalkRateLimitError("空响应")

    errcode = result.get("errcode", 0)
    errmsg = str(result.get("errmsg", "")).lower()
    if errcode in [88, 90002] or "limit" in errmsg or "busy" in errmsg:
        raise DingTalkRateLimitError(f"钉钉限流: {errcode}, {errmsg}")
    return result


def today_update_folder(prefix="update_"):
    return prefix + datetime.now().strftime("%Y-%m-%d")


def request_with_retry(method, url, *, session=None, max_retries=5, base_sleep=1.0,
                       timeout=(10, 60), retry_on_status=(429, 500, 502, 503, 504),
                       **kwargs):
    """
    统一 requests 调用：超时 + 重试 + 指数退避 + 抖动
    timeout: (connect_timeout, read_timeout)
    """
    s = session or requests
    last_exc = None

    for attempt in range(1, max_retries + 1):
        try:
            resp = s.request(method, url, timeout=timeout, **kwargs)

            if resp.status_code in retry_on_status:
                sleep_s = base_sleep * (2 ** (attempt - 1)) + random.uniform(0, 0.5)
                logger.warning(
                    "HTTP %s %s retryable_status=%s attempt=%s/%s sleep=%.2fs body_snippet=%s",
                    method, url, resp.status_code, attempt, max_retries, sleep_s,
                    (resp.text[:300] if resp.text else "")
                )
                time.sleep(sleep_s)
                continue

            return resp

        except Exception as e:
            last_exc = e
            sleep_s = base_sleep * (2 ** (attempt - 1)) + random.uniform(0, 0.5)
            logger.warning(
                "HTTP %s %s exception=%r attempt=%s/%s sleep=%.2fs",
                method, url, e, attempt, max_retries, sleep_s
            )
            time.sleep(sleep_s)

    raise last_exc if last_exc else RuntimeError("request_with_retry failed without exception")


# ============================ 钉钉 Drive API：spaces / dentries（分页） ============================

def get_space_list(access_token):
    url = f"{API_APITALK}/v1.0/drive/spaces"
    params = {"unionId": UNION_ID, "spaceType": "org", "maxResults": 50}
    headers = {"Content-Type": "application/json", "x-acs-dingtalk-access-token": access_token}

    resp = request_with_retry("GET", url, headers=headers, params=params, timeout=(10, 60))
    if resp.status_code != 200:
        raise RuntimeError(f"get_space_list failed status={resp.status_code}, text={resp.text[:500]}")
    return resp.json()



def get_space_dentries_page(access_token, space_id, union_id, parent_id="0",
                            next_token=None, max_results=50, order_by="MODIFIED_TIME", order="DESC"):
    url = f"{API_APITALK}/v1.0/storage/spaces/{space_id}/dentries"
    params = {
        "parentId": str(parent_id),
        "unionId": union_id,
        "maxResults": max_results,
        "orderBy": order_by,
        "order": order,
    }
    if next_token:
        params["nextToken"] = next_token

    headers = {"Content-Type": "application/json", "x-acs-dingtalk-access-token": access_token}

    resp = request_with_retry("GET", url, headers=headers, params=params, timeout=(10, 60))
    if resp.status_code != 200:
        logger.warning("get_space_dentries_page failed space=%s parent=%s status=%s text=%s",
                       space_id, parent_id, resp.status_code, resp.text[:500])
        return None
    return resp.json()


def get_space_dentries_all(access_token, space_id, union_id, parent_id="0"):
    dentries = []
    next_token = None
    while True:
        data = get_space_dentries_page(
            access_token, space_id, union_id,
            parent_id=parent_id, next_token=next_token,
            max_results=50
        )
        if not data:
            break
        dentries.extend(data.get("dentries") or [])
        next_token = data.get("nextToken")
        if not next_token:
            break
    return dentries


# ============================ 下载信息 ============================

def get_download_dingtalk_file_info(access_token, space_id, dentry_id, union_id, file_name=None):
    url = f"{API_APITALK}/v1.0/storage/spaces/{space_id}/dentries/{dentry_id}/downloadInfos/query"
    params = {"unionId": union_id}
    headers = {"Content-Type": "application/json", "x-acs-dingtalk-access-token": access_token}

    try:
        resp = request_with_retry(
            "POST", url,
            headers=headers, params=params, json={},
            max_retries=5, base_sleep=1.0,
            timeout=(10, 60),
            retry_on_status=(429, 500, 502, 503, 504),
        )
    except Exception as e:
        logger.exception("downloadInfos/query request_failed file=%s space=%s dentry=%s err=%r",
                         file_name, space_id, dentry_id, e)
        return None

    if resp.status_code != 200:
        logger.warning("downloadInfos/query http_fail file=%s status=%s text=%s",
                       file_name, resp.status_code, resp.text[:500])
        return None

    try:
        return resp.json()
    except Exception:
        logger.warning("downloadInfos/query invalid_json file=%s text=%s", file_name, resp.text[:500])
        return None


# ============================ 下载实现（通用保存 OTHERFILE 用） ============================

def download_dingtalk_file(download_info, origin_name, save_dir, max_retries=5, overwrite=False):
    if not download_info:
        logger.warning("❌ download_info is None, skip file=%s", origin_name)
        return None

    if isinstance(download_info, dict) and "headerSignatureInfo" in download_info:
        download_info = download_info["headerSignatureInfo"]

    if not isinstance(download_info, dict) or "headers" not in download_info or "resourceUrls" not in download_info:
        logger.warning("❌ download_info 格式不正确 file=%s download_info=%s", origin_name, str(download_info)[:500])
        return None

    headers = download_info["headers"]
    url = download_info["resourceUrls"][0]

    os.makedirs(save_dir, exist_ok=True)
    file_path = os.path.join(save_dir, os.path.basename(origin_name))
    tmp_path = file_path + ".part"

    if (not overwrite) and os.path.exists(file_path):
        logger.info("⚠️ 文件已存在，跳过下载: %s", file_path)
        return file_path

    for attempt in range(1, max_retries + 1):
        try:
            resp = request_with_retry(
                "GET", url,
                headers=headers,
                stream=True,
                max_retries=3,
                base_sleep=1.0,
                timeout=(10, 300),
                retry_on_status=(429, 500, 502, 503, 504),
            )

            if resp.status_code != 200:
                logger.warning(
                    "❌ 下载失败 file=%s status=%s attempt=%s/%s text_snippet=%s",
                    origin_name, resp.status_code, attempt, max_retries,
                    (resp.text[:300] if resp.text else "")
                )
                if resp.status_code in (401, 403):
                    logger.warning("可能 token/签名过期导致 401/403：file=%s url=%s", origin_name, url)

                sleep_s = 1.0 * (2 ** (attempt - 1)) + random.uniform(0, 0.5)
                time.sleep(sleep_s)
                continue

            with open(tmp_path, "wb") as f:
                for chunk in resp.iter_content(chunk_size=1024 * 1024):
                    if chunk:
                        f.write(chunk)

            os.replace(tmp_path, file_path)
            logger.info("✅ 文件下载成功: %s", file_path)
            return file_path

        except Exception as e:
            logger.exception("❌ 下载异常 file=%s attempt=%s/%s err=%r", origin_name, attempt, max_retries, e)
            try:
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)
            except Exception:
                pass
            sleep_s = 1.0 * (2 ** (attempt - 1)) + random.uniform(0, 0.5)
            time.sleep(sleep_s)

    logger.error("❌ 文件最终下载失败（超过最大重试）file=%s", origin_name)
    return None


# ============================ SPEC：hash 对比 + 增量落盘 + 覆盖更新 baseline ============================

def sha256_file(path, chunk_size=1024 * 1024):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(chunk_size)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def download_to_tmp_and_hash(download_info, tmp_path, max_retries=5):
    """
    下载到 tmp_path，并返回 sha256
    """
    if isinstance(download_info, dict) and "headerSignatureInfo" in download_info:
        download_info = download_info["headerSignatureInfo"]

    if not isinstance(download_info, dict) or "headers" not in download_info or "resourceUrls" not in download_info:
        logger.warning("download_info invalid: %s", str(download_info)[:500])
        return None

    headers = download_info["headers"]
    urls = download_info.get("resourceUrls") or []
    if not urls:
        logger.warning("resourceUrls empty")
        return None
    url = urls[0]

    os.makedirs(os.path.dirname(tmp_path), exist_ok=True)

    for attempt in range(1, max_retries + 1):
        try:
            resp = request_with_retry(
                "GET", url,
                headers=headers,
                stream=True,
                max_retries=3,
                base_sleep=1.0,
                timeout=(10, 300),
                retry_on_status=(429, 500, 502, 503, 504),
            )

            if resp.status_code != 200:
                logger.warning("download tmp failed status=%s attempt=%s/%s text=%s",
                               resp.status_code, attempt, max_retries, (resp.text[:300] if resp.text else ""))
                time.sleep(1.0 * (2 ** (attempt - 1)) + random.uniform(0, 0.5))
                continue

            h = hashlib.sha256()
            with open(tmp_path, "wb") as f:
                for chunk in resp.iter_content(chunk_size=1024 * 1024):
                    if chunk:
                        f.write(chunk)
                        h.update(chunk)

            return h.hexdigest()

        except Exception as e:
            logger.exception("download tmp exception attempt=%s/%s err=%r", attempt, max_retries, e)
            try:
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)
            except Exception:
                pass
            time.sleep(1.0 * (2 ** (attempt - 1)) + random.uniform(0, 0.5))

    return None


def _atomic_copy(src, dst):
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    tmp = dst + ".part"
    shutil.copy2(src, tmp)
    os.replace(tmp, dst)

def spec_newfile_then_sync_baseline(download_msg, rel_dir, filename):
    """
    ✅ 2-Spec：只判断“本地 SPEC 基线是否存在同路径同名文件”
    - 不存在 => 视为 NEW：下载到 SPEC_UPDATE/update_YYYY-MM-DD/... 然后复制到 SPEC/...
    - 存在 => 跳过（不写 update，不覆盖 baseline）
    """
    safe_name = os.path.basename(filename)

    baseline_path = os.path.join(SAVE_DIR, LOCAL_SPEC_BASELINE, rel_dir, safe_name)
    update_root = os.path.join(SAVE_DIR, LOCAL_SPEC_UPDATE, today_update_folder("update_"))
    update_path = os.path.join(update_root, rel_dir, safe_name)

    # 关键：只看“是否存在”
    if os.path.exists(baseline_path):
        logger.info("SPEC EXISTS skip (not new): %s", baseline_path)
        return "EXISTS"

    # NEW：先落 update，再同步到 baseline
    os.makedirs(os.path.dirname(update_path), exist_ok=True)

    # 直接下载到 update 目录（overwrite=True 避免重复跑导致失败）
    downloaded = download_dingtalk_file(download_msg, safe_name, save_dir=os.path.dirname(update_path), overwrite=True)
    if not downloaded:
        logger.warning("SPEC NEW download failed: %s", safe_name)
        return None

    # 同步到 SPEC（基线）
    _atomic_copy(downloaded, baseline_path)

    logger.info("SPEC NEW -> update=%s baseline=%s", downloaded, baseline_path)
    return f"NEW -> {downloaded}"


def spec_delta_then_update_baseline(download_msg, rel_dir, filename):
    """
    ✅ 2-Spec 文件：
    1) 以本地 SPEC 基线为对比，NEW/CHANGED 才写入 SPEC_UPDATE/update_YYYY-MM-DD/
    2) NEW/CHANGED 时覆盖更新基线 SPEC（保持镜像为最新）
    3) SAME 则不写 update，也不动基线
    """
    safe_name = os.path.basename(filename)

    baseline_path = os.path.join(SAVE_DIR, LOCAL_SPEC_BASELINE, rel_dir, safe_name)
    update_root = os.path.join(SAVE_DIR, LOCAL_SPEC_UPDATE, today_update_folder("update_"))
    update_path = os.path.join(update_root, rel_dir, safe_name)

    tmp_path = update_path + ".download.part"

    baseline_hash = None
    if os.path.exists(baseline_path):
        try:
            baseline_hash = sha256_file(baseline_path)
        except Exception as e:
            logger.warning("baseline hash failed path=%s err=%r (treat as changed)", baseline_path, e)
            baseline_hash = None

    new_hash = download_to_tmp_and_hash(download_msg, tmp_path, max_retries=5)
    if not new_hash:
        logger.warning("download_to_tmp_and_hash failed: %s", safe_name)
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except Exception:
            pass
        return None

    # SAME：丢弃临时文件
    if baseline_hash and baseline_hash == new_hash:
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except Exception:
            pass
        logger.info("SPEC SAME skip: %s", baseline_path)
        return "SAME"

    # NEW / CHANGED：先落 update，再覆盖 baseline
    os.makedirs(os.path.dirname(update_path), exist_ok=True)
    os.replace(tmp_path, update_path)  # 原子落 update

    _atomic_copy(update_path, baseline_path)  # 覆盖更新 baseline（原子 copy）

    if baseline_hash is None:
        logger.info("SPEC NEW -> %s (baseline updated)", update_path)
        return f"NEW -> {update_path}"
    else:
        logger.info("SPEC CHANGED -> %s (baseline updated)", update_path)
        return f"CHANGED -> {update_path}"


def download_otherfile_to_daily(download_msg, rel_dir, filename):
    """
    ✅ OTHERFILE：每天同步到 OTHERFILE/update_YYYY-MM-DD/ 下，并保持目录结构
    overwrite=True：当天任务重复跑也能刷新
    """
    safe_name = os.path.basename(filename)
    daily_root = os.path.join(SAVE_DIR, LOCAL_OTHERFILE, today_update_folder("update_"))
    save_dir = os.path.join(daily_root, rel_dir)
    return download_dingtalk_file(download_msg, safe_name, save_dir=save_dir, overwrite=True)


# ============================ 遍历空间（递归 + 分页） ============================

def traverse_files(space_id, access_token, union_id, parent_id="0", level=0, current_path="", inside_spec=False):
    dentries = get_space_dentries_all(access_token, space_id, union_id, parent_id=parent_id)
    if not dentries:
        return

    for item in dentries:
        name = item.get("name", "")
        typ = item.get("type", "")
        item_id = item.get("id")
        item_space_id = item.get("spaceId") or space_id

        new_path = os.path.join(current_path, name)
        normalized = new_path.replace("\\", "/")
        next_inside_spec = inside_spec or (SPEC_KEY in normalized)

        if typ == "FOLDER":
            traverse_files(
                item_space_id,
                access_token,
                union_id,
                parent_id=str(item_id),
                level=level + 1,
                current_path=new_path,
                inside_spec=next_inside_spec
            )
            continue

        # 文件后缀过滤
        _, ext = os.path.splitext(name)
        ext = (ext or "").lower()
        if ext not in ALLOWED_EXTENSIONS:
            continue

        # 下载信息（注意用 item_space_id）
        download_msg = get_download_dingtalk_file_info(
            access_token, item_space_id, item_id, union_id, file_name=name
        )
        if not download_msg:
            logger.warning("get download info failed: %s", name)
            continue

        if next_inside_spec:
            local_sub_path = normalized.split(SPEC_KEY, 1)[-1].lstrip("/")
            rel_dir = os.path.dirname(local_sub_path)
            spec_newfile_then_sync_baseline(download_msg, rel_dir, name)
        else:
            rel_dir = os.path.dirname(normalized).lstrip("/")
            download_otherfile_to_daily(download_msg, rel_dir, name)


def upload_dingtalk_file():
    """
    ✅ 文件同步入口：
    - SPEC：baseline + delta update（只存新增/变更）并覆盖更新 baseline
    - OTHERFILE：每天同步到 OTHERFILE/update_YYYY-MM-DD/ 并保持结构
    """
    access_token = get_access_token()
    if not access_token:
        raise RuntimeError("get_access_token failed")

    spaces_msg = get_space_list(access_token)
    spaces = spaces_msg.get("spaces") or []
    if not spaces:
        raise RuntimeError(f"spaces empty: {spaces_msg}")

    for sp in spaces:
        space_id = sp.get("spaceId")
        if not space_id:
            continue
        logger.info("scan space_id=%s (SPEC delta+baseline + OTHERFILE daily)", space_id)
        traverse_files(space_id, access_token, UNION_ID, parent_id="0")


# ============================ Token ============================

def get_access_token():
    """获取钉钉 access_token（企业内部应用 /gettoken）"""
    req = dingtalk.api.OapiGettokenRequest(f"{API_DOMAIN}/gettoken")
    req.appkey = APP_KEY
    req.appsecret = APP_SECRET

    try:
        resp = req.getResponse()
        if resp.get('errcode') == 0:
            logger.info("成功获取钉钉 access_token")
            return resp.get('access_token')
        else:
            logger.error("获取钉钉 access_token 失败: %s", resp)
            return None
    except Exception as e:
        logger.exception("获取钉钉 access_token 异常: %s", str(e))
        return None


# ============================ 部门/用户同步（你原逻辑保留） ============================

def department_agent_update():
    agent = Agent.objects.get(agent_id=706)
    all_departments = Organization.objects.all()

    for department in all_departments:
        exists = DepartmentAgentPermission.objects.filter(agent=agent, department=department).exists()
        if not exists:
            DepartmentAgentPermission.objects.create(
                agent=agent,
                department=department,
                can_view=True,
                can_edit=True,
                can_delete=True,
                can_upload=True
            )
            logger.info("Created permission for department: %s", department.name)


def get_department_info(dept_id, access_token):
    req = dingtalk.api.OapiV2DepartmentGetRequest(f"{API_DOMAIN}/topapi/v2/department/get")
    req.dept_id = dept_id
    try:
        resp = req.getResponse(access_token)
        if resp.get('errcode') == 0:
            return resp.get('result')
        logger.error("获取部门[%s]详情失败: %s", dept_id, resp)
        return None
    except Exception as e:
        logger.exception("获取部门[%s]详情异常: %s", dept_id, str(e))
        return None


def get_department_list(parent_dept_id, access_token):
    req = dingtalk.api.OapiV2DepartmentListsubRequest(f"{API_DOMAIN}/topapi/v2/department/listsub")
    req.dept_id = parent_dept_id
    try:
        resp = req.getResponse(access_token)
        if resp.get('errcode') == 0:
            return resp.get('result', [])
        logger.error("获取部门[%s]下级部门列表失败: %s", parent_dept_id, resp)
        return []
    except Exception as e:
        logger.exception("获取部门[%s]下级部门列表异常: %s", parent_dept_id, str(e))
        return []


def get_department_users(dept_id, access_token, cursor=0, size=100):
    req = dingtalk.api.OapiV2UserListRequest(f"{API_DOMAIN}/topapi/v2/user/list")
    req.dept_id = dept_id
    req.cursor = cursor
    req.size = size
    try:
        resp = req.getResponse(access_token)
        if resp.get('errcode') == 0:
            result = resp.get('result', {})
            users = result.get('list', [])
            has_more = result.get('has_more', False)
            if has_more:
                next_cursor = cursor + size
                users.extend(get_department_users(dept_id, access_token, next_cursor, size))
            return users
        logger.error("获取部门[%s]用户列表失败: %s", dept_id, resp)
        return []
    except Exception as e:
        logger.exception("获取部门[%s]用户列表异常: %s", dept_id, str(e))
        return []


def get_all_departments(access_token, root_dept_id=1, processed_depts=None):
    if processed_depts is None:
        processed_depts = {}

    current_dept = get_department_info(root_dept_id, access_token)
    if not current_dept:
        return processed_depts

    processed_depts[root_dept_id] = current_dept

    sub_depts = get_department_list(root_dept_id, access_token)
    for dept in sub_depts:
        dept_id = dept.get('dept_id')
        if dept_id not in processed_depts:
            get_all_departments(access_token, dept_id, processed_depts)

    return processed_depts


def get_all_department_users(access_token, departments):
    all_users = {}
    for dept_id in departments.keys():
        users = get_department_users(dept_id, access_token)
        for user in users:
            userid = user.get('userid')
            if userid and userid not in all_users:
                all_users[userid] = user
    return all_users


def transform_department_data(dept_data, tenant_id, parent_org=None):
    dept_id = dept_data.get('dept_id')
    parent_id = dept_data.get('parent_id')

    org_data = {
        'tenant_id': tenant_id,
        'org_code': f"DD_{dept_id}",
        'parent_code': f"DD_{parent_id}" if parent_id else None,
        'name': dept_data.get('name', ''),
        'order': dept_data.get('order', 0),
        'status': 'A',
        'ext_properties': {
            'dept_id': dept_id,
            'parent_id': parent_id,
            'member_count': dept_data.get('member_count', 0),
            'auto_add_user': dept_data.get('auto_add_user', False),
            'create_dept_group': dept_data.get('create_dept_group', False),
            'outer_dept': dept_data.get('outer_dept', False),
            'source_data': dept_data
        }
    }
    if parent_org:
        org_data['parent'] = parent_org
    return org_data


def transform_user_data(user_data, tenant_id):
    userid = user_data.get('userid')
    mobile = user_data.get('mobile', '')
    timestamp = user_data.get('hired_date')
    if timestamp:
        localtime = time.localtime(timestamp / 1000)
        hired_date = time.strftime('%Y-%m-%d', localtime)
    else:
        hired_date = None

    user_data_dict = {
        'userid': userid,
        'tenant_id': tenant_id,
        'username': mobile,
        'name': user_data.get('name', ''),
        'phone': mobile,
        'email': user_data.get('email', ''),
        'status': user_data.get('active', True),
        'is_active': user_data.get('active', True),
        'is_staff': False,
        'hired_date': hired_date,
        'is_superuser': False,
        'is_tenant_admin': False,
    }

    if not user_data.get('password'):
        if mobile and len(mobile) >= 6:
            user_data_dict['password'] = 'Dd' + mobile[-6:]
        else:
            user_data_dict['password'] = 'Dd123456'

    return user_data_dict


def transform_user_org_data_test(user_data, user_id, org_id):
    dept_id_list = user_data.get('dept_id_list', [])
    hired_date = user_data.get('hired_date')
    is_leader = user_data.get('leader', False)

    return {
        'user_id': user_id,
        'organization_id': org_id,
        'is_main': is_leader,
        'position': user_data.get('title', ''),
        'employee_id': user_data.get('job_number', ''),
        'join_date': timezone.datetime.fromtimestamp(hired_date / 1000).date() if hired_date else None
    }


def ensure_default_tenant_exists():
    if not Tenant.objects.exists():
        default_tenant = Tenant(name="默认租户", code="default", status=True)
        default_tenant.save()
        return default_tenant
    return Tenant.objects.filter(status=True).first() or Tenant.objects.first()


@transaction.atomic
def sync_dingtalk_data_to_db(departments, users, tenant_id=None):
    try:
        if tenant_id is None:
            tenant = ensure_default_tenant_exists()
            if not tenant:
                logger.error("无法创建或获取默认租户，同步失败")
                return False
            tenant_id = tenant.id
        else:
            tenant = Tenant.objects.get(id=tenant_id)
    except Tenant.DoesNotExist:
        logger.error("租户不存在，ID=%s", tenant_id)
        return False

    root_dept_id = 1
    processed_orgs = {}

    if root_dept_id in departments:
        root_dept = departments[root_dept_id]
        root_org_data = transform_department_data(root_dept, tenant_id)
        root_org, _ = Organization.objects.update_or_create(
            tenant_id=tenant_id,
            org_code=root_org_data['org_code'],
            defaults=root_org_data
        )
        processed_orgs[root_dept_id] = root_org

    for dept_id, dept_data in departments.items():
        if dept_id == root_dept_id:
            continue
        parent_id = dept_data.get('parent_id')
        if parent_id in processed_orgs:
            parent_org = processed_orgs[parent_id]
            org_data = transform_department_data(dept_data, tenant_id, parent_org)
            org, _ = Organization.objects.update_or_create(
                tenant_id=tenant_id,
                org_code=org_data['org_code'],
                defaults=org_data
            )
            processed_orgs[dept_id] = org

    created_users = 0
    updated_users = 0

    for userid_key, user_data in users.items():
        try:
            user_dict = transform_user_data(user_data, tenant_id)
            password = user_dict.pop('password', None)

            user, created = User.objects.update_or_create(
                userid=userid_key,
                tenant_id=tenant_id,
                defaults=user_dict
            )
            if created:
                created_users += 1
                if password:
                    user.set_password(password)
                    user.save()
            else:
                updated_users += 1
        except IntegrityError as e:
            logger.error("用户 %s 导入失败，唯一性冲突: %s", userid_key, str(e))
        except Exception as e:
            logger.exception("处理用户 %s 时出错: %s", userid_key, str(e))

    # 默认给每个部门绑定 agent_id=1 权限
    agent_id = 1
    org_ids = Organization.objects.values_list('id', flat=True)
    for org_id in org_ids:
        if DepartmentAgentPermission.objects.filter(department_id=org_id, agent_id=agent_id).exists():
            continue
        DepartmentAgentPermission.objects.create(
            department_id=org_id,
            agent_id=agent_id,
            can_view=True,
            can_edit=True,
            can_delete=False,
            can_upload=False
        )

    logger.info("钉钉数据同步完成：部门=%s 用户=%s (新建:%s 更新:%s)",
                len(processed_orgs), len(users), created_users, updated_users)
    return True


# ============================ Celery Tasks ============================

@shared_task(name="upload_dingtalk_file_task", bind=True, max_retries=6)
def upload_dingtalk_file_task(self):
    """同步钉钉文件：SPEC 基线 + SPEC_UPDATE 增量 + OTHERFILE 日更"""
    try:
        upload_dingtalk_file()
        return True
    except Exception as e:
        raise self.retry(exc=e, countdown=300)


@shared_task(name="sync_dingtalk_data", bind=True, max_retries=6)
def sync_dingtalk_data(self, tenant_id=None):
    """同步钉钉部门和用户数据的 Celery 任务（你原逻辑保留）"""
    logger.info("开始执行钉钉数据同步任务，租户ID：%s", tenant_id)

    try:
        if tenant_id is None:
            default_tenant = ensure_default_tenant_exists()
            if not default_tenant:
                logger.error("无法创建或获取默认租户，任务终止")
                return False

        access_token = get_access_token()
        if not access_token:
            logger.error("无法获取钉钉访问令牌，同步任务中止")
            return False

        departments = get_all_departments(access_token)
        if not departments:
            logger.error("获取部门列表失败，同步任务中止")
            return False

        users = get_all_department_users(access_token, departments)

        sync_dingtalk_data_to_db(departments, users, tenant_id)

        # 你原来的 UserOrganization 补齐逻辑
        for dept_id in departments.keys():
            dept_users = get_department_users(dept_id, access_token)
            for u in dept_users:
                org = Organization.objects.filter(ext_properties__dept_id=dept_id).first()
                if not org:
                    continue

                username = u.get('name')
                getuser = User.objects.filter(name=username).first()
                if not getuser:
                    continue

                user_org_data = transform_user_org_data_test(u, getuser.id, org.id)
                if not UserOrganization.objects.filter(user_id=getuser.id, organization_id=org.id).exists():
                    UserOrganization.objects.create(**user_org_data)

        logger.info("钉钉数据同步任务完成")
        return True

    except Exception as e:
        logger.exception("钉钉数据同步任务异常: %s", str(e))
        try:
            self.retry(exc=e, countdown=300)
        except Exception as retry_error:
            logger.exception("重试任务失败: %s", str(retry_error))
        return False


if __name__ == "__main__":
    # 本地手动调试（可选）
    # upload_dingtalk_file()
    pass
