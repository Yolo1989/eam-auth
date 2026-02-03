# 用户、角色、权限分配

## 1. 角色管理
- 创建角色 **POST** `/api/v1/roles/` 管理员或者超级管理员可以创建

请求参数：
name: 角色名称 (必填) admin | member
description: 角色描述 (可选)
permission_ids: 关联的权限ID列表 (可选)
```json
{
  "name": "admin",
  "description": "管理员角色",
  "permission_ids": [1, 2, 3]
}
```
- 查看所有角色 **GET** `/api/v1/roles/`
- 查看某个角色的信息 **GET** `/api/v1/roles/{id}/` 管理员或者超级管理员可以创建
- 更新角色信息 **PUT** `/api/v1/roles/{id}/` 管理员或者超级管理员可以创建
```json
{
  "name": "admin",
  "description": "管理员角色",
  "permission_ids": [1, 2, 3]
}
```
- 删除一个角色 **DELETE** `/api/v1/roles/{id}/` 管理员或者超级管理员可以创建
```json
{
  "name": "admin",
  "description": "管理员角色",
  "permission_ids": [1, 2, 3]
}
```

## 2. 权限管理
- 获取权限 **GET** `/api/v1/permissions/`
- 创建权限 **POST** `/api/v1/permissions/` 管理员或者超级管理员可以创建
- 更新权限 **PUT** `/api/v1/permissions/{id}/` 管理员或者超级管理员可以创建
- 删除权限 **DELETE** `/api/v1/permissions/{id}/` 管理员或者超级管理员可以创建

## 3. 给用户分配角色
> 管理员可以给某个用户分配多个角色（比如 admin 或 member）

- 请求路径：`/api/v1/user-roles/`
- 请求方法：**POST**
- 请求参数：
  - user_id: 用户ID (必填)
  - role_ids: 关联的角色ID列表 (必填)
```json
{
  "user_id": 1,
  "role_ids": [1, 2]
}
```

## 4. 给角色分配权限
> 管理员为某个角色批量绑定权限

- 请求路径：`/api/v1/role-permissions/`
- 请求方法：**POST**
- 请求参数：
  - role_id: 角色ID (必填)
  - permission_ids: 关联的权限ID列表 (必填)
```json
{
  "role_id": 1,
  "permission_ids": [1, 2, 3]
}
```

## 5. 查询用户的角色和权限
> 查询某个用户的所有角色和权限

- 请求路径：`/api/v1/users/roles-permissions/`
- 请求方法：**GET**
