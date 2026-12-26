# Tail 页面接入约定 · v4

适用主站 Flask 模板。所有例子均为虚构。**标签会改变实际互访权限。** 每台设备只选 lab 或一位成员。页面不接收用户填写的 Headscale 标签。

## 页面与入口

| GET | 页面变量与用途 |
| --- | --- |
| `/network` | 已实名的有效成员都可看。个人设备放 `nodes`，共用设备另放 `lab_nodes`。有个人待用码时显示撤销操作。仅网络管理员能看到签发按钮，其他人看到 `network_contacts` 中的管理员姓名。 |
| `/manage/network` | 仅网络管理员。全部设备放 `nodes`，共用设备只出现一次。`manager=true`，可改任一设备的归属。 |
| `/manage/network/new` | 管理员签发。与改归属共用选择框，初始无选项。 |
| `/network/new` | 网络管理员跳转到 `/manage/network/new`。其他成员返回 403。 |

沿用 `network_path`、`manager`、`keys`、`csrf`、`server_url` 和原返回参数。个人页即使由管理员打开，也只按个人范围渲染。空态分清「还没有个人设备」和「网络服务暂时不可用」。成员页提示「要添加设备，找网络管理员要接入码」。列表取不到时 HTTP 503，首页 `GET /api/network/summary` 的 `online`、`total` 可以是 null，不能显示成 0。统计仅含本人的未过期、非 lab 设备。

首页、菜单、快捷搜索和账号页的服务列表都按当前身份过滤。实名且启用的成员可见 STARGATE 和 Mission。所有者及站务管理员可见 Emby。所有者及网络管理员可见 Tail。STARGATE 管理员同时拥有网络管理权限。

`/api/me` 的 `apps` 已按身份过滤。`user.network_viewer` 表示可直接访问个人设备页。`user.network_manager` 控制 Tail 入口和管理操作。缺少管理身份但有个人设备的成员，在账号页个人资料下另有「我的设备」链接。只有共用设备或待用码时不显示。

## 归属和字段

1. 有个人编号的设备按该编号归人，即使还有 lab、服务器标签或已批准的路由。编号冲突或找不到唯一启用成员时只对网络管理员显示，不能回退到共用列表。
2. 无个人编号时，有 `tag:lab`、`tag:server`、`tag:device`、`tag:gateway` 中任一标签或有已批准路由的设备归 lab。默认显示不会写入标签。
3. 其余设备在管理列表显示「还没选归属」。单独的 `tag:owner`、原生用户、旧接入码都不能确定个人归属。这些设备仅网络管理员能看到。

- `nodes` 含 `id`、`label`、`ipv4`、`ipv6`、`state`（`on/off/exp`）、`expires`、`seen` 等。编号为字符串，地址可能为空。
- 用 `member_id` 和布尔值 `lab` 预选归属。`ownerName` 只供显示。管理页和签发页的 `label_members` 含稳定身份编号、姓名、用户名及所有者标记。没有归属时不预选。若 `labels_available=false`，暂停修改归属和签发，提示「暂时读不到设备归属，请稍后再试」。
- `keys[].lab` 表示待用码带 lab 权限。历史共用码只允许管理员撤销。
- `lab_nodes` 仅含 `label`、`ipv4`、`ipv6`、`state`，只读，不与个人列表重复。

```json
{
  "label_members": [{"id":"sample-7","name":"示例成员","username":"member7","owner":false}],
  "nodes": [{"id":"701","label":"sample-tablet","ipv4":"192.0.2.7","ipv6":null,"state":"on","member_id":"sample-7","ownerName":"示例成员","lab":false}],
  "keys": [{"id":"81","user":null,"lab":true,"reusable":false,"minutes":32}],
  "lab_nodes": [{"label":"sample-screen","ipv4":"192.0.2.8","ipv6":null,"state":"off"}]
}
```

上面合并列出四种结构。实际个人页不传可选成员名单，管理页的 `lab_nodes` 为空。

## 写请求

使用同站表单 POST，带 `csrf`。只提交一个 `owner`，值为 `lab` 或 `member:<稳定身份编号>`。旧页面提交的 `member_id` 和 `lab` 仅在明确二选一时有效。混用新旧字段、双选或空选均返回 400。

| POST | 表单字段（除 csrf） | 成功 |
| --- | --- | --- |
| `/manage/network/labels` | `id=701&owner=member%3Asample-7`。可选 `next=/manage/members/sample-7` | 302 回管理列表或指定成员页 |
| `/manage/network/key` | `owner=lab&os=unix` | 200，原一次性接入码页 |
| `/network/key` | 不再签发 | 403，添加设备请找网络管理员 |
| `/network/node`、`/manage/network/node` | 保留 `id`、`action=rename/expire/delete`，改名另带 `name` | 302 回原列表 |

403 表示无权或表单过期。收到「结果没确认，请刷新」后回列表核对，不自动重发。

所有者和其他成员一样分配个人编号。改归属只替换 `tag:lab` 和个人编号，保留所有其他标签，包括 `tag:owner`。归属变化并不收回这些标签授予的权限。写前重新读取，写后核对完整标签集，并记录操作。旧导入工具继续依据原计划执行第二步和回退，遇到人工操作跳过。

## 成员详情和角色

在 `/manage/members/<id>` 中，`member.roles['items']` 的 `key == 'network_admin'` 项新增 `source`（继承时为「随 STARGATE 管理员」）、`editable`。继承时显示来源且不渲染独立开关。列表内联详情可直接判断 `portal.get('amax_role') == 'admin'`。沿用 `owner_only` 暂停委派。成员详情的 `member_devices` 仅给网络管理员，`state == 'unavailable'` 时显示「暂时读不到」，不要展示零台。调整角色或旧服务授权不会让设备过期。停用或删除主站账号时，撤销本人待用码和普通个人设备的接入。带技术标签、有路由或原来同时共用的设备改归 lab，保留技术标签，不设过期。

## 本地预览

在后端分支已合入的工作树，按 README 准备虚拟环境后运行下面一行。使用合成账号、模拟 Headscale 和临时数据库，只监听本机。

```sh
.venv/bin/python -B tests/preview_tail.py
```

打开终端打印的本机地址。可切换管理员、有个人设备的成员和只有共用设备的成员。旧模板不会自动显示新增字段。并行开发时，在后端工作树执行同一命令并追加 `--ui ../portal-tail-ui`，会从指定的本地工作树读取模板及静态文件。
