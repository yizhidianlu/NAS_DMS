# NAS v0.1.25 / 网站v0.1.4 免手工配对验收

## 行为
登记后即可导出待填表单，NAS及网站不需要手动配置任何配对值。NAS首次导出自动建立portal_identity并保存在数据库，网站forms表新增私有transfer列；页面API与回传文件不包含逐例凭据原文。新协议为entti-forms/2；网站科室登录、CSRF/Origin与旧entti-forms/1签名校验保留。

待填文件的checksum用于损坏检查，首次来源由科室登录用户选择并核对；它不再经过原手工共享密钥认证。回传仍逐例HMAC绑定NAS、病例、原基线和表单版本。持有待填文件的人具有对应病例的回传能力，按原科室文件交接方式保管。

## 验证结果
- 最终Linux完整后端400项通过，0失败/错误/跳过；前端15项通过，独立网站和NAS前端构建成功。
- 无配对值的NAS实际导出、无配对值的独立网站实际导入/保存/回传、NAS导入及重复识别均通过。合成住院号的大小写和空格保留，声门下肿物仍为中度，网站与NAS评分一致。
- 自行修改回传并重新计算checksum仍被逐例签名拒绝；跨病例回传凭据不能互换，身份/版本/原登记校验继续生效，原登记删除或修改后不覆盖。
- 并发首次导出只生成一份NAS身份。重复登记批次只生成一个交接关联；旧草稿升级不丢修改，重新保存相同答案后，导入NAS当前内容也能正确清除待回传状态。
- .24→.25隔离升级前后既有业务及媒体指纹一致。离线镜像平台、层、gzip CRC和SHA256SUMS均通过；实际重导入镜像、重建容器后SQLite完整性、UID1069/GID100、自动身份与原病例保持。
- 旧NAS v0.1.24及网站v0.1.3交付ZIP均保持原SHA256，不覆盖。

本轮全部使用纯合成病例和测试专用账户。私密生产密码、配对值、NAS自动身份和患者数据均不包含在发布包中。交接样本位于开发QA目录，不随包发布。浏览器界面自动化未作为本轮验收依据；功能由实际HTTP接口、Vue构建及回归验证。

## 部署
NAS需在医院内网人工升级两个镜像到0.1.25，保留原.env和数据/媒体卷，不需新增环境变量。网站v0.1.4在专属运行目录校验后由现有SYSTEM任务切换；激活前作一致性备份，失败回退。正式公网切换状态见本QA目录的activation.json及public-validation.json，不以构建完成替代上线验证。

证据目录docs/automatic-handoff-validation/：backend-tests.xml、live-results.json、assignment.entti.json、filled.entti.json、before/after-upgrade.json、before/after-reload.json、identity-before/after-reload.json（仅密钥指纹）、runtime-user.txt、runtime-env.json、archives.json、release.json、portal-release.json。
