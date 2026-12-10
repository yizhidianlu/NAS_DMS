# ENT-TI v0.1.13 发布验证

本次将左侧导航「检索」和对应页面标题统一改为「数据检索」。保留 v0.1.12 的病例复选框、数据入库、图片附件及原文住院号功能。

- 最终前端镜像构建时，既有 7 项前端检查全部通过，生产构建成功。本次仅修改显示名称，没有新增测试或依赖。
- 浏览器实际打开数据检索页，菜单可访问名称与页面标题均为「数据检索」，显示 v0.1.13，并能读取既有纯合成病例及附件数量。
- 比对 v0.1.12 与 v0.1.13 后端镜像中的 25 个源码和表单文件，除应用版本号外完全一致。未重复执行与文字修改无关的后端回归，既有结果见 VALIDATION-v0.1.12.md。
- 两个离线 tar.gz 的完整 gzip CRC、传统 Docker manifest.json、单一 linux/amd64 平台及根文件系统层和启动参数匹配均通过。实际重新导入后重建本机隔离项目，UID1069/GID100 及数据库属主正确，SQLite integrity_check=ok，外键检查无错误。
- ZIP 与 SHA256SUMS 按文件校验，另附 ZIP SHA256。v0.1.12 及更早已交付包未覆盖。

本次无数据库结构变化，未连接或部署生产 NAS。升级步骤见 DEPLOY.md；从 v0.1.12 升级时只需停项目备份、导入两个新镜像、修改实际编排的两个标签到 0.1.13、重建并 Ctrl+F5。保留现有 .env、挂载、端口及权限。

本次证据保存在源码工作区 docs/search-label-release-validation/：browser-evidence.json、data-search.png、backend-scope.json、runtime-integrity.json、archives.json 与镜像 inspect 记录。全部病例均为合成数据。
