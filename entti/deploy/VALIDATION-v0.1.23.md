# ENT-TI v0.1.23 统计面板验收

## 结果

- 最终 Linux API 镜像后端 369 项通过，0 失败、0 错误、0 跳过；包含新增的19项统计专项。测试报告：backend-tests.xml。
- 最终前端构建成功，既有登记选择及池留存测试15项全部通过。无新增运行依赖。
- 实际完成 v0.1.22 → v0.1.23 隔离升级。原有6例病例、9条登记、5个日期池、顺序表、12条门户映射、4个媒体文件的升级前后指纹完全一致。
- 通过实际发布包重新 docker load 两个 linux/amd64 镜像，重建并再次核对数据及媒体指纹一致，SQLite integrity_check=ok，API以UID1069/GID100运行。
- 镜像gzip CRC、Docker manifest、平台、层与构建镜像一致，SHA256SUMS逐项通过。旧v0.1.22 ZIP校验保持不变。

## 统计与明细

全部使用现场生成的纯合成病例、合成视频和图片。未使用真实患者数据。

实际HTTP验证：近30天32例已建档、37台已登记、6例齐全、5台未建档、7条待登记；24例缺视频、5例缺住院号、24例表单待补，齐全率18.8%。选入4例未来病例后，缺项数与齐全率不增加。病例范围内8段视频、6张图片独立计数。所有已知工具、分级、手术间、医生总参与/二线/一线统计均与检索API条数相等；缺项API同口径一致。合成图片和视频HTTP下载内容SHA256匹配。

单元测试还覆盖：零分母显示空值、空日期补零、等长前期边界、闰年366天范围、非法/极小日期、未知性别和年龄、同人兼任两角色去重、空白池行排除及待更新单列、病例手术日期与媒体入库日期分开、完整周目标判断及90天周汇总守恒。视频质检仍处于关闭状态。

## 浏览器

Chrome实际操作验证工具明细、缺视频明细、医生二线明细、待登记日期跳转、90天按周趋势、自选空日期和超366天提示。1440、768、390像素宽度检查均无整页横向溢出；窄屏侧栏收为图标，表格保留内部横向滚动。桌面滚动至页面底部后侧栏操作人仍处于可视区。两个图表实际渲染。

浏览器未捕获应用脚本错误。另有浏览器第三方扩展的Selection错误，来源为chrome-extension，与本应用无关。内置浏览器截图/输入接口异常，因此视觉和交互验收使用Chrome完成。

证据：browser-checks.json、browser-console.json、dashboard-overview.png、dashboard-desktop.png、dashboard-tablet.png、dashboard-mobile.png、live-results.json、dashboard-response.json、before/after-upgrade.json、before/after-reload.json、runtime-user.txt、archives.json、release.json。

## 部署边界

医院实体NAS不在本机可达网络，未部署生产。用户需按包内DEPLOY.md在NAS离线导入并更新两个镜像。外网填写网站v0.1.2、Cloudflare Tunnel、科室密码、配对密钥均未改动。无需迁移v0.1.22数据库结构。旧版所有原文住院号、待登记默认不选、未选行留存、退回顺序、图片上传及手动表单交接功能保留。
