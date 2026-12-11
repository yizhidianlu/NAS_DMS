# ENT-TI 自动发布通道（坚果云 → 部署机）

开发机打包签名 → 坚果云同步目录 → 部署机接收器校验 → 维护窗口内自动升级。
取代原先「人工带盘 + 通知 DeepSeek Harness」的离线交接方式；`../OFFLINE-HANDOFF.md` 仅保留给完全无网的环境。

## 链路

```
开发机                                    部署机（DESKTOP-QGL91PR）
──────                                    ─────────────────────────
build-windows-release.ps1                 ENTTI_Release_Receiver（每 5 分钟）
  └ entti-win-v0.1.41.zip                   └ Receive-Release.ps1
Publish-Release.ps1                            ├ 验签（HMAC-SHA256）+ 校验 SHA-256
  └ 坚果云 ...\ENTTI-Release\releases\<id>\    ├ 等同步完成 / 等维护窗口 / 等前置版本
       ├ 包（大文件先写）                       ├ 暂存到 Inbox\<id>，写请求与说明
       ├ release.json                           └ 在 02:00–05:00 调用 Invoke-Harness.ps1
       ├ release.json.sig                            ├ Upgrade-App.ps1    （Docker 应用）
       └ READY（最后写）                             └ Upgrade-Portal.ps1 （外网填写站）
                                                 每轮把结果写回同步目录 _status\<id>.json
```

一个发布编号可以同时携带应用与外网填写站两个包；外网填写站的清单里写了
`requires.app = <应用版本>`，接收器只有在应用健康接口报出该版本后才会提交外网升级。

## 一次性准备

### 1. 开发机：生成签名密钥

```powershell
powershell -ExecutionPolicy Bypass -File build-windows-release.ps1 -Version 0.1.41
powershell -ExecutionPolicy Bypass -File Publish-Release.ps1 -InitKey
```

`-InitKey` 会生成 `%USERPROFILE%\.entti-release\signing.key` 并把 64 位密钥打印一次。
**密钥只在本机与部署机的本地文件里，绝不放坚果云、仓库或即时通讯。**

### 2. 部署机：安装接收器（管理员 PowerShell）

```powershell
powershell -ExecutionPolicy Bypass -File Install-Receiver.ps1 `
  -SyncRoot "C:\Users\<账户>\Nutstore\我的坚果云\ENTTI-Release" `
  -KeyHex <上一步打印的密钥>
```

默认安装到 `D:\ENTTI_Handoff`：脚本在 `ops\`，密钥在 `keys\`（ACL 收紧到本机管理员与 SYSTEM），
状态在 `state\`，暂存在 `Inbox\`，日志在 `logs\receiver.log`。
注册计划任务 `ENTTI_Release_Receiver`，每 5 分钟运行一次，最高权限，`IgnoreNew`。

- 默认以当前账户 S4U 运行（无密码）。若该账户访问不到 Docker，改用 `-RunAsSystem` 重装；
  `Upgrade-Portal.ps1` 还需要管理员权限，`Install-Receiver.ps1` 必须用管理员身份执行。
- 只下载、不自动执行（仍由 Harness 轮询 Inbox）时加 `-QueueMode`。
- 重新安装会更新 `ops\` 下的脚本，已存在的密钥与配置默认保留；`-Force` 才会重建配置。

## 日常发布

```powershell
# 1. 打包（复用 build_release.ps1 已导出的镜像）
powershell -ExecutionPolicy Bypass -File build-windows-release.ps1 -Version 0.1.41

# 2. 外网填写站：把验收过的旧包补成发布包（补 release.json、ops\ 与 SHA256SUMS.txt）
powershell -ExecutionPolicy Bypass -File build-portal-release.ps1 `
  -Version 0.1.13 -Source "..\release\entti-forms-v0.1.13.zip" -Notes "十六、人为因素"

# 3. 写入坚果云同步目录（可只发其中一个包）
powershell -ExecutionPolicy Bypass -File Publish-Release.ps1 `
  -SyncRoot "C:\Users\jielu\Nutstore\2\我的坚果云\ENTTI-Release" `
  -AppPackage "..\release\entti-win-v0.1.41.zip" `
  -PortalPackage "..\release\entti-forms-win-v0.1.13.zip" `
  -Notes "十六、人为因素"
```

`build-portal-release.ps1` 输出的外网填写站包名带 `-win-`（`entti-forms-win-v0.1.13.zip`），
与应用的 `entti-win-vX.Y.Z.zip` 对齐；包内顶层目录、`SHA256SUMS.txt` 与 `ops\Upgrade-Portal.ps1`
已按升级脚本的要求生成，可直接交给 `Publish-Release.ps1`。

发布脚本按「大文件 → 清单 → 签名 → READY」顺序写入，接收器只处理带 `READY` 的目录，
并按清单里的 SHA-256 判断包是否同步完整；未完整且文件较新时保持 `syncing`，下一轮再看。
默认维护窗口 02:00–05:00（`-WindowStart/-WindowEnd` 可改）。

发布后无需再通知任何人：接收器在窗口内自动执行，并把状态写到
`<同步目录>\_status\<编号>.json`，在开发机的坚果云里就能看到。

## 状态含义

| state | 含义 | 下一步 |
| --- | --- | --- |
| `syncing` | 包还在同步或哈希未对上，文件较新 | 等待 |
| `waiting_window` | 校验通过，未到维护窗口 | 02:00 后自动继续 |
| `waiting_dependency` | 外网填写站等待应用先升级 | 应用生效后自动继续 |
| `submitted` | 已交给执行器，等待健康检查确认 | 看 `Inbox\<id>\result.json` |
| `queued` | 只入队，等 Harness 轮询 | 配置走 `-QueueMode` 时 |
| `applied` | 两个产物都已在目标版本 | 完成 |
| `notify_failed` | 通知/执行失败，下一轮重试（24 小时后停止） | 看 `logs\receiver.log` |
| `rejected` | 签名、哈希或包结构不对 | 重新发布，换一个编号 |
| `failed` | 连续失败达到上限 | 人工排查后删除 `state\<id>.json` 重新开始 |

`_status` 里同时记录每个产物的版本、提交时间、应用时间与失败次数。

## 执行细节

- **Upgrade-App.ps1**：校验包 → `docker compose stop` → 备份 `entti.db`/WAL/`compose.yml`/`.env.nas`/`migration.json`
  → `docker load` → 原子改写 `compose.yml` 镜像标签 → `up -d --pull never` → 等待
  `version` 与 `form_version` 同时达标 → 更新 `migration.json`。任一步失败自动恢复编排并重启旧版本。
- **Upgrade-Portal.ps1**：校验包 → 写 `shared\stop.request` 并等监督进程退出 → 用当前版本
  `python -m portal.run --backup` 做 SQLite 一致性备份 → 解包到 `releases\entti-forms-v<版本>` →
  原子切换 `current.json` → 启动 `ENTTI_Forms_Supervisor` → 本机与公网健康检查。
  失败时回退 `current.json` 并重启监督任务。
- **Invoke-Harness.ps1**：读取 `<kind>.request.json`，核对暂存包 SHA-256、维护窗口与管理员权限，
  以单实例锁执行升级脚本，把 `RESULT/VERSION/FORM_VERSION/BACKUP` 与输出尾部写入 `result.json`。
  同一请求成功后重复调用直接跳过。
- **执行脚本来源**：包内 `ops\*.ps1` 优先（暂存时解出），包内没有时才退回安装时布在
  `D:\ENTTI_Handoff\ops` 的副本，因此升级脚本本身也能随包更新，不必重装接收器。

## 安全边界

- 清单用 HMAC-SHA256 对 `release.json` 原始字节签名；密钥不经过云盘，无法伪造发布。
- 每个包在发布、同步、暂存、执行四个环节都核对 SHA-256 与字节数。
- 解包只接受 `SHA256SUMS.txt` 内的相对路径，越界路径直接拒绝（防 zip-slip）。
- 升级仅在维护窗口内、由本机计划任务发起；不做远程命令执行，接收目录之外的写入仅限
  `D:\ENTTI_Server`、`D:\ENTTI_Form_Runtime` 与备份目录。
- 发布编号是去重键；重复编号默认拒绝覆盖。

## 排查

```powershell
# 看接收器判断（不复制、不通知）
powershell -ExecutionPolicy Bypass -File D:\ENTTI_Handoff\ops\Receive-Release.ps1 `
  -Config D:\ENTTI_Handoff\receiver.json -DryRun -Now "2026-12-11 03:00"

# 手动跑一次计划任务
Start-ScheduledTask -TaskName ENTTI_Release_Receiver

# 看执行结果
Get-Content D:\ENTTI_Handoff\logs\receiver.log -Tail 50
Get-Content D:\ENTTI_Handoff\Inbox\<编号>\app.result.json
```

`rejected` 多数是同步工具写坏了文件或用了错误的密钥；把 `-Id` 换新重新发布即可。
`notify_failed` 连续超过 `max_notify_age_hours`（默认 24 小时）会变成 `failed`，
确认原因后删除 `D:\ENTTI_Handoff\state\<编号>.json` 让接收器重新处理同一编号。

## 关闭自动通道

不再需要自动升级时，在部署机管理员 PowerShell 中执行：

```powershell
# 只关计划任务（脚本、密钥、状态保留，可随时恢复）
powershell -ExecutionPolicy Bypass -File Disable-Receiver.ps1

# 连安装目录一起清掉（签名密钥、状态、暂存包都删除，需要输入 YES 确认）
powershell -ExecutionPolicy Bypass -File Disable-Receiver.ps1 -Purge
```

关闭后计划任务不再执行，坚果云里残留的发布包也不会被处理；恢复只需重新运行
`Install-Receiver.ps1`（已删除密钥时用 `-KeyHex` / `-KeyFile` 重新录入）。

## 测试

```powershell
powershell -ExecutionPolicy Bypass -File tests\Run-Tests.ps1
```

离线运行，不需要 Docker、管理员或网络：覆盖窗口判断、签名与篡改、发布清单、
同步未完成、依赖顺序、队列/通知两种模式、去重与重试、执行器结果回写、脚本语法与守卫。
