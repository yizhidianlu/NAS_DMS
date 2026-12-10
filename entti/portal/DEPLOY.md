# ENT-TI 在线填写站 v0.1.13：手动文件交接

更新由部署 Agent 接手时，参见 [外网更新交接手册](AGENT-HANDOFF.md)。

主域名 https://eentdms.team。独立 Windows 后台和专属 Cloudflare Tunnel；不复用 PB_System 的环境、凭据、数据库、端口或任务。NAS 不连接外网。

## 独立运行目录

D:\ENTTI_Form_Runtime：python 是独立 Python 3.12，venv 是依赖环境，releases/entti-forms-v0.1.13 是版本代码，shared 是私密配置/数据库，logs 是日志，backups 是备份，ops 是监督脚本。ACL 仅授予当前操作身份、SYSTEM、Administrators。代码包不含数据库、口令或配对密钥。

从版本目录设置 PYTHONPATH 为 backend 和版本根后，运行 python -m portal.setup_private --runtime D:\ENTTI_Form_Runtime --origin https://eentdms.team。只初始化一次，生成shared/portal.json与initial-access-password.txt。NAS无需配对配置；旧实例的历史配对值仅供兼容旧文件，保留即可。

生产只监听 127.0.0.1:18087，无开发热重载、无请求访问日志；静态前端与 API 同源。current.json 的 release 指向已校验的完整版本目录。

## 常驻与备份

将 portal/supervisor.py 放到 ops/supervisor.py。监督脚本文件锁单实例，只管理自己创建的 API/Tunnel 子进程，健康检查和退避重启，每日用 SQLite backup API 生成一致性备份。维护时建立 shared/stop.request，等待退出；恢复前移除此文件。不要按 python/cloudflared 名称批量终止其他项目。

管理员运行 portal/install-task.ps1，注册专属 ENTTI_Forms_Supervisor SYSTEM 任务，开机启动、每 5 分钟补查、IgnoreNew 防重复。脚本拒绝覆盖同名任务。配置成功不等于真实 Windows 重启验收。

更新前停止写入，执行 python -m portal.run --config <配置路径> --backup <唯一备份路径>，验证后切换完整版本。失败回退代码，保留最新数据。不要直接复制运行中的 SQLite/WAL。每日备份不自动删除，由管理员管理容量。

轮换密码：python -m portal.manage create department --name 科室共享入口 --config <配置路径>，交互隐藏输入，撤销现有会话。

## Cloudflare Tunnel

新建 entti-forms 专属 Tunnel，使用 tools/cloudflared.exe，token 保存在 shared/tunnel-token.txt，通过 --token-file 引用，不放命令行或代码包。metrics 仅 127.0.0.1:20242。不要使用会覆盖 PB Cloudflared 服务的通用 service install。

当前主机使用 HTTP/2 传输（--protocol http2）。本机网络的 QUIC 连接超时，切换后 Cloudflare 显示 Healthy；保留证书验证，不修改系统 DNS 或其他项目网络设置。主机必须保持开机和联网，开机任务不能替代稳定网络；不等于云服务器托管。

仅为 eentdms.team 配置回源 http://127.0.0.1:18087，不添加 NAS 私网路由。网站自身共享密码、HttpOnly/Secure/SameSite Cookie、CSRF/Origin 和签名文件校验保护访问；匿名病例接口返回 401。HTML/API 使用 no-store，不设 Cache Everything。公网配置后实际验收证书、登录、匿名拒绝、导入导出。

## 手动工作流

NAS 勾选登记 → 导出待填文件 → 网站登录导入 → 填写并导出已填文件 → 人工带回内网 NAS 导入。共享表单 9.16-r11（兼容旧9.16-r2至r10文件） 和评分代码，NAS 负责归档与重算评分。

电脑双栏，手机单列和底部保存，平板按宽度适配。草稿保存到服务器后可换设备；未保存内容只留当前页面内存，不写患者信息到 localStorage。断网保留页面重试，会话到期重新登录继续；并发冲突保留本页草稿供核对。

JSON 最多 500 例 / 5 MiB，含明文，签名不是加密。重复导入不覆盖草稿；原文住院号不变。NAS 删除登记不会自动撤回网站，但拒绝其回传。导出文件不能自动确认 NAS 导入成功，重新导入 NAS 最新文件可确认回传状态。

上线只用合成病例。模拟尺寸、本机隔离 NAS 不替代真实手机/平板、Windows 重启和院内实体 NAS 人工搬运验收。实际结果见随包 VALIDATION.md。

## v0.1.4 免手工配对
新交接协议entti-forms/2：待填文件有内容校验及逐例回传凭据，首次来源由科室登录用户核对；回传逐例HMAC绑定NAS、病例、登记基线和表单版本。NAS自动生成身份并保存在数据库，网站仅在私有transfer列保存逐例凭据，页面API与回传文件均不返回凭据原文。整体checksum只检测文件损坏，不作为首次来源认证。旧entti-forms/1仍严格验证原签名。无需新增运行依赖。

## v0.1.5 提示栏布局
导入成功与错误提示共用1440px居中容器，左右边距跟随工作区断点，长文字可换行。本版仅修改网页布局，无NAS升级或数据迁移。

## v0.1.6 气管破裂选项
第五部分气道相关疾病增加「气管破裂」，按科室确认计为中度，默认不勾选。新回传文件为9.16-r4，NAS需升级v0.1.26后导入；网站继续接受旧r2/r3待填文件。已有填写不自动改变。

## v0.1.7 插管工具多选
表单9.16-r5支持同时选择多种插管工具，旧r2/r3/r4单选记录和文件仍可读取。新回传文件需要NAS v0.1.31或更高版本；请先升级NAS，再切换网站。无需更换科室访问密码，无数据迁移。

## v0.1.8 喉罩选项
「十四、插管工具（可多选）」新增「喉罩」，可单独勾选或与其他工具同时选择。默认不勾选，原有填写和评分规则不变。回传文件升级为9.16-r6，需要先将NAS升级到v0.1.35，再切换网站。旧r2至r5待填文件仍可读取。

## v0.1.9 喉狭窄选项
第五部分气道相关疾病新增「喉狭窄」，勾选后需选择Ⅰ度、Ⅱ度或Ⅲ度。该程度用于记录，自动评分沿用既有项目。请配套使用网站 v0.1.9 和 NAS v0.1.36。

## v0.1.10 气道相关疾病

第五部分提供「喉狭窄」与「声门术后改变」两个可同时勾选的选项。喉狭窄需记录Ⅰ度、Ⅱ度或Ⅲ度。请配套使用 NAS v0.1.37。

## v0.1.11 声带肿物遮挡程度

五档用于记录声门遮挡程度。建议分级待确认，旧选项按原文与原评分保留。请配套使用 NAS v0.1.38。

## v0.1.12 下咽肿物

气道相关疾病新增「下咽肿物」。配套 NAS 版本为 v0.1.39。

## v0.1.13 人为因素

在「十五、插管过程相关因素」后新增独立栏目「十六、人为因素」，提供「肌松效果不满意中止插管」「管芯形状不满意中止插管」两个多选记录项，默认不勾选、不参与评分与建议分级；原十六、十七栏目序号顺延。回传文件升级为 9.16-r11，请先将 NAS 升级到 v0.1.41，再切换网站；旧 r2 至 r10 待填文件仍可读取。
