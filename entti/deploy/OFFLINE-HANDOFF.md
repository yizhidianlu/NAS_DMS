# 完全隔离部署机的升级交接

> **2026-12-10 起**：部署机能访问外网与坚果云时，请改用 `deploy/online/` 的自动发布通道
> （见 `online/README.md`），发布包经签名清单自动送达并在维护窗口内升级，无需人工搬运与通知。
> 本文只保留给完全隔离、只能用离线介质交接的部署机。

开发机在最终验证完成后，为每个 ZIP 生成同名的 `.handoff.json`。每次只需把 ZIP 与该文件成对带入部署机。部署机上的计划任务校验、复制并通过本机 CLI 将任务提交给 DeepSeek Harness。

## 开发机

NAS 和外网表单的最终打包脚本已经接上生成步骤。沿用这些打包脚本制作下个版本时，保留最后的 `release_handoff.py prepare` 调用。自定义发布流程也可在验证完成、写出 ZIP 与 `.zip.sha256` 后执行以下命令。

```powershell
python entti\deploy\release_handoff.py prepare entti\release\entti-v0.1.38.zip
```

一次可带入多份升级包。把 ZIP 和对应的 `ZIP文件名.handoff.json` 放入现有离线媒介的更新目录。`.sha256` 已写入交接单，接收程序只需要 ZIP 和交接单。使用现有批准的中转方式和可信发布来源。SHA-256 检查传输完整性。

## 部署机一次性配置

1. 把 `release_handoff.py` 放在部署机本地，例如 `D:\ENTTI_Handoff\release_handoff.py`。Python 使用部署机已有的 3.9 或更新版本。
2. 选定接收程序的源目录。可以是离线媒介上的固定路径（例如 `E:\ENTTI-更新`），也可以是既有离线导入工具写入的本机目录。固定盘符时使用部署机实际对应的盘符。
3. 把部署机已有的 Harness 命令接到 `--notify` 后。脚本把生成的 UTF-8 任务文件路径作为最后一个参数追加。若 Harness 需要任务正文或其他参数，可用本机适配脚本读取该路径并调用实际 CLI。适配器应在任务已受理时返回 `0`，可用任务正文中的「发布编号」作为去重键。

下面使用 PowerShell 适配脚本作为示例。`Invoke-HarnessHandoff.ps1` 需换成部署机已有的脚本或接入实际 CLI 的适配脚本，并接收最后一个位置参数作为任务文件路径。

```powershell
python D:\ENTTI_Handoff\release_handoff.py receive E:\ENTTI-更新 D:\ENTTI_Handoff\Inbox --notify powershell.exe -NoProfile -File D:\ENTTI_Handoff\Invoke-HarnessHandoff.ps1
```

4. 用测试包验证命令，再把该命令配置到 Windows 任务计划程序。使用可以运行 Harness 的账号，按启动后每分钟重复触发，选择「请勿启动新实例」。程序可以连续扫描同一目录。离线媒介未接入时当次扫描会直接结束。

导入成功后，`Inbox` 内会有已校验的 ZIP、`.request.md` 任务文件和 `.submitted` 提交记录。CLI 返回失败时，下次扫描会重试。`.submitted` 表示本机命令已受理，实际升级结果由协作者另行记录。NAS 包和外网表单包分别标明部署目标，应按现有升级说明安排顺序。

在绑定真实 CLI 前，可以先执行同一命令并省略 `--notify` 及其后的参数。程序会先生成 `.request.md`，便于核对交给协作者的具体内容。
