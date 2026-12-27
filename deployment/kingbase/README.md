# 医保系统金仓适配

2026-11-24 修复：金仓部署补齐 rules_rule.is_deleted，并独立启用软删除；规则删除后停用并从列表隐藏，保留历史任务与结果，旧任务重跑不执行已删除规则。RuleSerializer 同时输出 drugName 和 drug_name，修复现有任务结果页的“未知项目”，不重写历史证据、不需要重新打包前端。

当前部署方案按用户确认，直接复用服务器已有的 `yibao:kingbase-test`，不再构建派生镜像。backend、Celery 均通过原 `/app` 源码挂载加载新版业务代码、`yibao_kingbase` 适配器和 `kingbase_settings.py`。

2026-11-25 规则编译排查：修复内部无鉴权模型被空 API Key 阻断、SDK 重试超出前端等待时间、截断代码被清洗成有效片段、编译异常返回通用 500、非法代码可入库，以及前端错误提示/校验和异步选中规则问题。原测试按钮只等待后提示成功，现调用静态代码校验并明确未执行病例。还补齐了生成模板所使用的 startswith 运行工具实现。

2026-11-30 完整包包含海南电子病历审核、两条 SQL 规则、前端 portal 构建和此前规则生成修复。上传完整压缩包与 `deploy-yibao.sh` 到同一目录后执行 `bash deploy-yibao.sh`。脚本识别原容器挂载，准备必要的业务表字段，然后备份文件、重启服务并验证。验证通过后自动将当前金仓库里缺失的两条 SQL 规则导入，保留已有定义、记录和配置。文件恢复命令为 `bash deploy-yibao.sh --rollback`，部署新增的字段和规则保留。

后端或 Celery 的 `/app` 下可保留与本次源码更新路径互不重叠的子挂载。存在重叠时，预检查会指出容器和挂载路径。

海南病历数据库地址由后端和 Celery 的 `HAINAN_EMR_DATABASE_URL` 环境变量提供。也可在两个服务共用的 `/app` 宿主机挂载目录创建 `.env.hainan-emr-url`，文件只写一行连接串，仅允许实际服务账号读取。SQL 分析继续使用已有 ODS 数据源，需可查询 `mdtrt_d`、`fee_list_d` 和 `trns_sell`。

### 海南三医分解住院，回查同一人的历史住院

新版 `yibao-split-history-*.sh` 支持从 12 月 17 日主包、`1787f6bf72`、`dbe0cdc2de` 或 `4aaba12970` 补丁直接升级。构建端保留这四份原安装包在 `outputs`，在项目根目录构建。

```bash
.venv/bin/python -B deployment/kingbase/package_split_fix.py --output outputs --release-date 2026-12-17
```

将生成的单个文件放到后端服务器独立目录。确认没有审核任务在运行，再用 Bash 执行该文件，会备份代码并重启后端及 Celery。安装后可加 `--check` 核验版本。保留安装目录和备份，需要恢复代码时用同一脚本加 `--rollback`。没有数据库迁移，原审核结果不会自动重新计算。应在页面重新执行分解住院任务。

海南三医分解住院以任务中选中的住院为本次，按任务医院和本次入院日期回查 `record_store_medicalrecordexport`。不查 `mdtrt_d`，不连接原始医疗库。历史检索使用 `dscg_tm` 缩小范围，默认覆盖本次入院当天和此前 14 个自然日，同时检查出院时间列为空的记录。用 MySQL 的 JSON_VALID 和 JSON_EXTRACT 从 json_content 获取身份字段，再按匹配的住院号分批提取病历。历史检索不受本次病种、出院月份、500 条上限约束。仅对选中的本次住院生成线索，历史记录不参与其他规则。

同院内优先按可用证件号归并，缺少证件号时用完整患者 ID。一个患者 ID 对应不同证件号时报告冲突。优先使用基本信息和病案首页的时间。病历无法核实或历史查询失败时保留未完成原因和可核实的线索。前次病历只有在命中后才写入独立缓存，详情预览须有本任务对应的分解住院结果。Web 和 Celery 应共用稳定的 DJANGO_SECRET_KEY。

重算后在“任务明细清单”的“模型计算自检”查看历史回查完成数、可核实的去重患者数、任务外前次住院数、同人同院候选对数、时间筛选后的人数和疑似命中人数、对数。多次住院人数以本次实际纳入的记录为限。没有候选时请先检查患者 ID 在同院不同住院之间是否一致，以及三医导出表是否包含前次住院。当前前端创建分解住院任务仍要求至少两个所选住院号，两个住院号可以来自不同患者。

三医内置规则比较出院主诊断名称与 ICD10 编码前三位。两次入院日期相差不足 15 个自然日，后次入院晚于前次出院，保留原疾病排除条件。只在病历明确提供时核对有效标志和入院方式代码。入院途径文字仅作复核依据。结果标注“三医出院主诊断口径”，用于人工复核。旧库任务和独立 SQL 分析保留原逻辑。自定义代码和任务反馈不覆盖，旧版定制规则如仍依赖门诊诊断或必填标志，需要单独核对。

只读核对命令中的 58 可换成其他任务编号。默认检查三医导出病历及任务外历史。加 `--verify-cases` 时仅查看任务内缓存。两种方式均不改缓存、不执行规则。仅运行 `check_split_source` 时检查三医导出表结构。

```bash
docker exec -w /app "${CELERY_CONTAINER:-yibao-celery-1012}" python manage.py check_split_source --task-id 58
```

### 12 月 17 日早期反馈补丁（历史版本）

以下为早期反馈补丁的制作与部署记录，仅用于复现旧版本。该版本的海南任务只查询病历库里的 `mdtrt_d`。

在仓库根目录使用原合并包制作独立后端修复脚本。输出文件名附带版本散列，避免混用同日升级包的部署记录。

```bash
.venv/bin/python deployment/kingbase/package_audit_patch.py \
  --baseline outputs/yibao-update-20261217/yibao-audit-feedback-20261217.tar.gz \
  --output outputs --release-date 2026-12-17
```

将生成的 `yibao-audit-fix-*.sh` 放到后端服务器的新目录，在没有审核任务运行时用 Bash 执行。脚本仅替换变更的后端源码并重启后端和 Celery，支持 `--check` 验证版本、`--rollback` 恢复文件。保留自动生成的解压和备份目录。用以下只读命令检查海南库字段或指定任务的匹配数量。第二行的 58 可换为实际任务编号。

```bash
docker exec -w /app "${CELERY_CONTAINER:-yibao-celery-1012}" python manage.py check_split_source --hainan
docker exec -w /app "${CELERY_CONTAINER:-yibao-celery-1012}" python manage.py check_split_source --task-id 58
```

制作完整包前先按原 `build:portal` 流程构建前端，再运行 `python3 deployment/kingbase/package_full_release.py --output <新的输出目录> --release-date 2026-11-30`。`python3 deployment/kingbase/test_full_update.py -v` 覆盖文件切换、配置保留、数据库准备与导入顺序、失败恢复和文件权限，Docker 和健康检查均为模拟。下文的 `package_backend.py` / `install-kingbase.sh` 是后端专用的迁移与部署工具。

模型连接参数仍取现场 RULE_COMPILE_LLM_BASE_URL / MODEL / API_KEY / TIMEOUT，不根据本地审计猜测服务器端口或模型名称。没有访问部署服务器或调用真实模型，不能据此确定线上实际触发了哪种错误。

时间参数修复：驱动默认可能给 datetime 参数附加裸 `::timestamp`，在目标 MySQL 兼容模式中解析成不存在的 sys.timestamp。当前用每个参数自身的 ISQLQuote 适配器生成 `CAST(... AS pg_catalog.timestamp/date/time)`，不替换驱动全局适配器。临时表检查同时覆盖 datetime 和 date，并在失败时输出 WRITE_ERROR 阶段。

部署流程见 [DEPLOY.md](DEPLOY.md)。上传包和 install-kingbase.sh 到服务器同一目录，执行 `bash install-kingbase.sh` 即可。制作可交付包：

```bash
.venv/bin/python deployment/kingbase/package_backend.py --output /tmp/insurance-kingbase-release
```

脚本打包当前工作区，包含尚未提交的适配器；不包含生产配置、密码、数据库、上传文件。交付目录提供 install-kingbase.sh 一键入口，包内提供 deploy.sh、check-image.sh、check.sh、dc、mysql-dc。旧的 20261103 构建版包已被当前方案替代。

## 代码与运行方式

- `medical-insurance-system-backend/medical_audit_project/yibao_kingbase/`：真实 ksycopg2 驱动 backend；隔离派生模块来自 Django 4.2.23，保留许可证。
- 同目录 `kingbase_settings.py`：导入现场 deploy_settings，只覆盖主业务库，保留源医疗库、认证和连接时区。
- `compose-kingbase.yml`：两个服务固定使用 yibao:kingbase-test，设置 DJANGO_SETTINGS_MODULE=kingbase_settings、PYTHONPATH=/app:/opt/yibao-kingbase；额外挂载本包检查工具，保留原 `/app` 和数据挂载。
- `release_check.sh`：使用现有镜像与临时挂载的新代码检查，退出时删除临时配置副本。
- `prepare_portal_tables.py`：默认输出三张受限 portal 表的计划，只有 --apply 才执行；源表存在时拒绝建空表。
- `build_backend.py`：维护时从准确版本 Django 重新生成隔离模块。模块已随源码交付，部署时不必运行。

布尔适配区分查询和写入，支持整数物理列、__in、表达式更新、bulk_update 和可选字段；JSON 查询转 jsonb，时间按原连接时区转换。保留旧库模式下的软删除限制，软删除字段由独立的 prepare_rule_schema.py 受控补齐，不启用门户同步或伪造迁移记录。自动 schema_editor、建库、删库、flush 均禁用。

Linux 镜像需具备 Python 3.11 / Django 4.2.23 / ksycopg2 2.9.1；check-image.sh 只检查本地镜像，不联网。真实读写及业务验收仍需在目标环境进行。

## 本地验证

macOS SQL 测试使用明确标记的 psycopg2 测试替身，并阻止连接；生产始终导入真实 ksycopg2：

```bash
.venv/bin/python deployment/kingbase/test_sql_offline.py
.venv/bin/python deployment/kingbase/test_package_backend.py
```

这不能替代服务器真实驱动、金仓、接口和 Celery 验收。服务器的临时表测试只回滚私有临时数据，业务写入、序列、性能和外部调用需独立测试。
