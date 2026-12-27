# 金仓后端部署：直接复用 yibao:kingbase-test

本版（2026-11-24）修复规则无法删除和任务结果显示“未知项目”：增加独立软删除标记，删除后保留历史任务及审核结果；接口同时提供 drugName / drug_name，现有前端可直接显示名称。

本包按用户确认，backend 和 Celery 均直接使用服务器已有的 `yibao:kingbase-test`。沿用以前的“上传源码包、备份、覆盖源码、重新创建两个服务”方式，不构建新镜像、不联网安装依赖、不执行 docker load。以前的 20261103 构建版部署包由本包替代。

本版包含 sys.timestamp 参数适配修复。若上次失败阶段是“检查新版 ORM 及临时表回滚写入”，当时尚未执行停止服务及复制源码；可将新压缩包和配套 install-kingbase.sh 放到同一目录，重新运行。已补齐的 portal 表不会重复创建。

原服务器为 Linux ARM64；镜像应含 Python 3.11、Django 4.2.23、ksycopg2 2.9.1。前端不用部署。本地 SQL、配置和业务回归已经通过，真实金仓检查需要在服务器完成。开服务前确认迁移后的 MySQL 没有新增写入；若有，先完成最终同步。

## 一键部署（推荐）

把本次 `RELEASE_NAME.tar.gz` 和 `install-kingbase.sh` 放到服务器同一个目录，然后只执行：

```bash
bash install-kingbase.sh
```

脚本会自动校验和解压、识别现有 backend/Celery 的 `/app` 挂载及原 Compose 项目、检查本地 `yibao:kingbase-test`、隐藏输入金仓密码、补齐受限的三张 portal 表（若缺失且源表不存在）、补齐规则软删除字段及索引、检查新版 ORM 和临时表写入、停止两个服务、备份并覆盖代码、在真实网络下再检查，最后重新创建两个服务并检查接口与运行状态。成功时显示 `DEPLOYMENT_COMPLETED`。

切换金仓前请设置 KB_HOST 和 KB_NAME，并按需设置 KB_PORT、KB_USER。已有密码不可从数据库反查；脚本不会读取容器初始化密码来猜测当前密码，也不会重置密码。可事先设置 KB_PASSWORD，否则运行时隐藏输入，不写密码文件。

一键脚本不迁移或同步源业务数据；运行前目标库必须已完成最终同步和必要的业务验收。它使用原服务名 backend/celery；原容器名默认 yibao-backend-1012、yibao-celery-1012，变更时设置 BACKEND_CONTAINER、CELERY_CONTAINER。启动命令硬编码其他 settings 或自动 migrate/flush 时，会在停服务前报错。

首次检查失败不停止原服务。停止服务后任何步骤失败，则保留代码备份及当前现场，两个服务保持停止，不自动切回 MySQL。备份路径会在输出中显示，需根据错误处理后重新执行，或按下文回退。已产生金仓业务写入时不能直接恢复旧 MySQL。

下文保留逐步执行方式，已经运行一键脚本后无需重复。

## 1. 上传并解压

将本次压缩包和同目录 SHA256SUMS 上传 `/root`，逐条执行：

```bash
cd /root
sha256sum -c SHA256SUMS
tar -xzf RELEASE_NAME.tar.gz
cd RELEASE_NAME
sha256sum -c SHA256SUMS
export PKG="$PWD"
bash check-image.sh
```

应显示 `IMAGE_READY` 和预期版本。此命令只检查本地镜像，使用无网络的一次性容器；镜像不存在时停止，不下载、不修改现有容器。

## 2. 设置现场连接

请将示例目录、地址和库名替换为现场值。桥接网络中 KB_HOST 使用服务器可达的内网 IP；不要直接使用容器自己的 127.0.0.1。

```bash
export YIBAO_BACKEND_ROOT=/root/workspace/hainan/yibao/backend/backend-1012/medical-insurance-system-backend
export KB_NAME=your_database
export KB_HOST=db.example.internal
export KB_PORT=55432
export KB_USER=system
read -r -s -p '金仓密码: ' KB_PASSWORD
echo
export KB_PASSWORD
test -n "$KB_PASSWORD"
```

已经运行在金仓的后端可直接按此流程升级应用，不需要重新迁移数据；若本次同时更换了目标数据库，需先保证目标数据正确。

以下步骤均在同一终端、本包目录执行。原 `.env` 的 DB_* / SOURCE_DB_* 保留，病历源 MySQL/OceanBase 连接继续沿用。密码仅由环境传入。原项目名默认 yibao-backend-1012，不同时设置 YIBAO_COMPOSE_PROJECT。

## 3. 检查新版代码

```bash
bash check.sh
```

检查使用同一个现有镜像，将本包新版代码与现场 deploy_settings.py 放在私有临时目录中，挂到 `/app`，退出时删除临时配置副本。此步骤不覆盖现场源码，不启动 Web 或 Celery。

读检查要求最终出现 `READ_ONLY_ORM_CHECKS_PASSED`。若仅缺交接中那三张 portal 表，先查看计划：

```bash
bash check.sh --prepare-portal
```

核对只涉及 portal_integration_portaluserbinding、portal_integration_portalactionlog、portal_integration_portallogincode 及附属序列、索引、外键，确认后应用并复查：

```bash
bash check.sh --prepare-portal --apply
bash check.sh
```

补表前会重查源业务 MySQL，源表存在时拒绝建空表；不改源数据或 django_migrations。不要执行 migrate、--fake、flush。

规则删除还需要补齐目标库软删除字段（仅新增规则表字段和索引，不删除现有规则）：

```bash
bash check.sh --prepare-rules
bash check.sh --prepare-rules --apply
```

一键脚本会自动执行此步骤；已有兼容字段会保留原值，重复部署不会重置已经删除的标记。新字段使用与已迁移布尔列一致的 0/1 整数表示，限制非空及 0/1 范围。应用通过独立 RULE_SOFT_DELETE_ENABLED 启用软删除，保留 LEGACY_DATABASE_COMPATIBILITY 和门户认证模式。此受控 DDL 不修改 django_migrations；仍不允许直接 migrate 或 --fake。

然后做临时表回滚写入检查：

```bash
bash check.sh --write-test
```

要求出现 `TEMP_TABLE_WRITE_ROLLBACK_CHECKS_PASSED`；报错即停。它不修改业务表或业务序列，真实业务、序列、权限和 Celery 应先在独立副本验收。

## 4. 停止、备份、覆盖源码

原 Compose 必须继续将 `./medical_audit_project` 挂到 `/app`。原 Gunicorn/Celery command 如果显式写死 `--settings=deploy_settings`，需改为 kingbase_settings；其余参数保持现场值。

```bash
bash dc config --quiet
export BACKUP="${YIBAO_BACKEND_ROOT%/*}/code-before-RELEASE_NAME"
test ! -e "$BACKUP"
bash dc stop backend celery
cp -a "$YIBAO_BACKEND_ROOT/medical_audit_project" "$BACKUP"
cp -a "$PKG/medical-insurance-system-backend/medical_audit_project/." "$YIBAO_BACKEND_ROOT/medical_audit_project/"
```

保留已有 `.env`、deploy_settings.py、local_settings.py 和数据。原 Compose 不被覆盖，`dc` 在其上附加金仓配置：两个服务使用同一现有镜像和金仓 settings，跳过自动迁移入口。

适配器在新 `/app/yibao_kingbase` 中，检查脚本通过本包目录只读挂载到 `/opt/yibao-kingbase`。保留本包解压目录，后续重建容器仍需使用。

## 5. 在实际网络中检查并启动

```bash
bash dc run --rm --no-deps -T backend python /opt/yibao-kingbase/smoke_kingbase.py --write-test
bash dc run --rm --no-deps -T celery python /opt/yibao-kingbase/smoke_kingbase.py
```

两个服务的 Database 都应显示正确金仓库及最终成功标记。第二条只运行 Python 检查，不启动 worker。

业务验收、最终同步已完成，两个检查通过后：

```bash
bash dc up -d --no-build --no-deps --force-recreate backend celery
bash dc ps
bash dc logs --tail=80 backend celery
curl -i http://127.0.0.1:8018/api/menu/all
```

后续使用本包目录下的 `bash dc ...`。重新创建容器时要重新提供第 2 步环境变量；普通容器重启无需重新提供。真实队列配置沿用现场，正式启动 Celery 会恢复消费。

## 6. 尚未产生金仓业务写入时回退

仅在源 MySQL 仍为最新可恢复数据、金仓未产生真实业务写入时执行；已写金仓需先处理两库差异。

```bash
bash dc stop backend celery
test -d "$BACKUP"
test ! -e "${BACKUP}-failed"
mv "$YIBAO_BACKEND_ROOT/medical_audit_project" "${BACKUP}-failed"
cp -a "$BACKUP" "$YIBAO_BACKEND_ROOT/medical_audit_project"
bash mysql-dc up -d --no-build --no-deps --force-recreate backend celery
```

mysql-dc 恢复原 Compose 镜像、原数据库环境，只跳过旧自动迁移入口。若改过原 Compose 的显式 settings 参数，回退前同时恢复。保留原镜像、数据库及备份。
