# ENT-TI v0.1.14 侧栏图标验证

「缺项漏项」由过小的感叹号字符改为圆形警示 SVG；「数据检索」由过小的字符改为标准放大镜 SVG。使用已安装的 @element-plus/icons-vue，没有新增依赖。前三个图标保持原形状。

- 五个导航图标使用统一 16×16 px 占位、固定宽度和居中布局。两个新 SVG 为 14×14 px；浏览器实测图标与各自按钮垂直中心一致。
- 最终前端镜像构建时，既有 7 项检查全部通过，生产构建成功。本次为样式和图标改动，没有新增测试。
- 已在实际浏览器查看五个图标，并保存尺寸、对齐数据及截图，选中与未选中状态均核对。
- 比对 v0.1.13 与 v0.1.14 的后端源码及临床表单，除应用版本号外完全一致；未重复执行无关后端回归。本次不改数据库结构、导入选择规则或媒体命名。
- 两个 tar.gz 的 gzip CRC、传统 Docker manifest.json、单一 linux/amd64 平台、镜像根文件系统层与启动参数匹配检查通过；实际重新导入并重建本机测试项目，UID1069/GID100 正确、SQLite integrity_check=ok、外键检查无错误。
- ZIP 与包内 SHA256SUMS 逐项校验，另附 ZIP SHA256；旧版交付包未覆盖。

本机 Docker Desktop 启动再次在陈旧的 dockerInference 通信文件处失败。确认两个运行目录仅含 socket 且进程退出后，将原目录保留为带时间戳的备份，再创建空运行目录后启动；未做恢复出厂、镜像或卷清理，备份路径保存在同目录 docker-runtime-recovery.json。

本次所有验收病例为合成数据，未部署生产 NAS。安装按 DEPLOY.md，把两个实际项目镜像标签改为 0.1.14；保留 .env、挂载、端口和权限，重建后 Ctrl+F5。

证据：源码 docs/nav-icons-release-validation/ 下 browser-evidence.json、nav-icons.png、backend-scope.json、runtime-integrity.json、archives.json 及镜像 inspect 文件。
