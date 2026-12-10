# ENT-TI v0.1.10 发布验证

验证日期：2026-10-16（Asia/Singapore）。NAS 离线升级包已验证，可按 DEPLOY.md 安装；尚未连接或更新生产 NAS。

## 通过的检查

- 最终后端镜像内全量测试：250 项全部通过，0 失败、0 跳过；包含真实合成视频、H.264 与 HEVC 10 bit MOV、图片与 PB 导出契约测试。测试依赖仅安装在一次性测试容器，未写入发布镜像。
- 前端容器生产构建通过；前后端镜像均为 linux/amd64，应用版本 0.1.10，Pillow 12.3.0。
- 从真实 v0.1.9 镜像建立合成病例并归档 H.264 视频，保留四个独立卷后升级至 v0.1.10：旧字段、文件名和视频 SHA256 一致。
- 经最终 nginx 验证视频 Range 返回 206、原视频及缩略图可读，图片上传、预览、归档、缩略图、原图字节一致、重复拒收、损坏拒收、视频/图片分别统计均通过。
- PB 实际下载的合成 xlsx 经 nginx 导入并重复登记，保持两行；前导零和长住院号无损。
- 按 NAS 身份 uid 1069、gid 100 运行；数据库属主正确，SQLite integrity_check=ok。升级演练使用 API 1 GiB、web 128 MiB 限额。
- 两份 tar.gz 完整解压 CRC 通过、包含传统 Docker manifest.json、各为单一 linux/amd64；归档文件系统层及启动参数与已测试镜像一致。
- 实际重新导入两份 tar.gz，再创建容器后，旧视频、图片和术前登记均保留，字节校验通过。
- NAS docker-compose.yml 语法通过，两个 image 标签为 0.1.10，目录挂载与服务身份沿用既有配置。

## 镜像记录

| 文件 | 字节数 | 配置 SHA256 |
|---|---:|---|
| entti-api-0.1.10.tar.gz | 241178239 | b6a85a0187f13bd5726bbca4f0f717e7243a764a6e2a23aa319e90a275cacb53 |
| entti-web-0.1.10.tar.gz | 21495529 | a94f60df4873bf6c926de10d4bba01444909f2d504344ba33458f67472d00d02 |

## Docker 恢复

Docker Desktop 4.73.0 启动先后在 dockerInference 和 Secrets Engine engine.sock 陈旧通信文件处失败。停止已崩溃的 Docker 组件后，将对应运行目录保留为带时间戳的 stale 目录，再创建空运行目录。Docker Engine 29.4.3 恢复，原有镜像和卷保留；未做恢复出厂、清理镜像/卷或注销 WSL。
同类现象的上游记录：[Docker desktop-feedback #554](https://github.com/docker/desktop-feedback/issues/554)。本机处理以实际错误日志与恢复后的运行检查为依据。

## 证据与边界

原始证据位于源码工作区 docs/docker-release-validation/：full-tests.xml、before-upgrade.json、container-smoke.json、archives.json、api-image.json、web-image.json。所有验收数据均为合成数据。
本机验证覆盖最终镜像和升级路径；NAS 上的实际文件权限、现有业务数据及端口由 DEPLOY.md 中的现场验收确认。v0.1.10 不新增数据库结构，图片存在后回退旧版需要恢复一致时点的数据，不能只改回镜像标签。
