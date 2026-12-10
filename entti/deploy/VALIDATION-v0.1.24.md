# ENT-TI NAS v0.1.24 / 外网填写v0.1.3 新选项验收

## 变更
第五部分气道相关疾病增加「声门下肿物」，按用户2026-10-26确认计为中度。默认不勾选；合并重度异常取最高严重度，取消后不保留该项影响。共享JSON驱动现有表单渲染，无新增前端控件或依赖。

表单9.16-r3明确兼容9.16-r2待填与回传文件；其他版本仍拒绝。新版导出的r3文件需NAS v0.1.24读取。既有病例不自动勾选或改写原答案。

## 验证
- 最终Linux API镜像382项后端测试全部通过，0失败/错误/跳过；前端15项测试通过，NAS及独立网站均构建成功。
- 专项66项通过，包括病理中度、单项合成评分、合并重度优先、取消勾选、门户保存、回传、重复导入及版本兼容。
- 实际旧v0.1.23 NAS导出r2签名文件，在新独立网站v0.1.3导入成功。保存「声门下肿物」后再次读取保留，导出r3文件导入v0.1.24成功；原文住院号空格保留、评分与网站一致，重复导入不增行，NAS取消勾选后病理严重度恢复。
- .23→.24隔离升级前后既有业务表及媒体内容指纹完全一致。所有样本为合成数据，不含真实患者文件。
- 最终两个linux/amd64离线镜像的gzip CRC、平台、Docker manifest、层和SHA256SUMS通过；重新导入镜像并重建后业务/媒体指纹一致，SQLite完整性通过，UID1069/GID100保持。
- 原v0.1.23 NAS ZIP与网站v0.1.2 ZIP保持不变。密码、配对密钥和Tunnel令牌不包含在发布包中。

## 边界
本轮使用实际HTTP接口验证表单定义、保存和往返。浏览器自动化接口连接超时，Windows界面工具的应用授权超时，未取得新版勾选界面截图，不宣称完成浏览器点击验收。表单渲染组件未修改。

医院实体NAS仍需内网人工升级。正式网站通过现有SYSTEM任务单独切换，激活脚本在管理员权限检查成功后才暂停服务，先作一致性数据库备份；失败回退旧代码。正式上线状态及公网校验另记activation/public验证文件，不以本包的构建成功替代上线确认。

证据在docs/subglottic-option-validation/：backend-tests.xml、targeted-tests.xml、legacy-import.json、legacy-assignment.entti.json、filled-subglottic.entti.json、live-results.json、before/after-upgrade.json、before/after-reload.json、runtime-user.txt、archives.json及release.json。所有交接样本使用隔离测试密钥。
