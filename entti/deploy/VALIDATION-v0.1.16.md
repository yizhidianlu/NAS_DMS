# 手动交接上线验证：NAS 0.1.16 / 在线填写站 0.1.1

2026-10-16，https://eentdms.team 已配置专属 entti-forms Tunnel，回源 127.0.0.1:18087。Google 和 Cloudflare 公共 DNS 均确认 burt/ryleigh 委派及 A/AAAA 地址。Windows 独立目录 D:\ENTTI_Form_Runtime；未改动 PB 的服务和凭据。

- 完整 Linux 后端 316 项全部通过，无失败、错误或跳过；30 项门户/手动交接专项亦通过。前端现有 7 项检查通过，NAS 及门户生产构建成功。
- 浏览器真实操作：上传纯合成术前工作簿，确认切换到 2031-03-16；三例只勾选两例并登记；NAS 下载待填签名文件；HTTPS 网站登录、上传该文件、切换病例、填写、保存、下载；NAS 数据入库按钮导入，显示成功 2 例。
- 逐字段核对全部答案一致，住院号 ` 00A-12  34 `（含首尾/连续空格）及 `=B-0042` 原样保留。未选第三例未登记、未导出；重复回传跳过 2 例、不增加病例。重新导入 NAS 最新待填文件，网站确认已回传。
- 本次网页填写为部分基本资料；未填完整的病例正确作为草稿并保留缺项。完整表单、评分一致性与冲突等边界由后端回归覆盖，不把草稿验收写成临床全项填写完成。
- 实际公网健康接口 200，匿名病例接口 401；Cookie Secure/HttpOnly/SameSite=Strict；签名、CSRF/Origin、并发冲突、删除登记回传拒绝和重复导入均有回归。
- 手机 390、平板 834、电脑 1440 CSS 像素实测无横向溢出；修正手机导出按钮被挤窄的问题，验证手机病例切换和已保存数据保留。仅模拟尺寸，不替代真实手机/平板硬件验收。
- 实际终止专用 API 子进程后，监督程序恢复 API，Tunnel 未受影响，公网恢复 200。SQLite backup API 备份及恢复到独立验证文件后，完整性正常，两例合成数据和账号仍在。
- 两个 NAS 离线镜像 gzip CRC、传统 Docker manifest、单一 linux/amd64、根层/启动配置、SHA256 清单均校验；实际重新 docker load 并重建隔离项目，UID1069/GID100、SQLite 完整性和外键检查通过。

证据：backend-tests.xml、host-contract.xml、live-roundtrip.json、runtime-integrity.json、archives.json，以及 desktop/tablet/mobile/nas-import.png。Windows SYSTEM 接管结果另见 startup-verification.json；未实际重启 Windows。测试仅使用合成病例，医院实体 NAS 尚需院内人工升级、配对和搬运验收。NAS 不再发起外网连接。

发布包不含数据库、患者文件、科室密码、配对密钥或 Tunnel token。运行电脑需要持续开机联网。每日操作与首次配对见 PORTAL-UPGRADE.md，NAS 升级见 DEPLOY.md。

SYSTEM 开机任务已安装并实际接管，任务 Running；接管后 API/Tunnel ready 和公网 HTTPS 200 均通过。未实际重启 Windows。
