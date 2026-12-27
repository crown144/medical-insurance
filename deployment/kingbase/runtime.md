# 医保前后端离线升级

用于已启用知识库、审核反馈及分解住院的金仓 Docker 环境。升级前确认原服务运行正常，并避开正在执行的审核、导入任务。部署会短暂停服。请在应用挂载目录之外建立独立目录，放入压缩包和配套脚本。在该目录运行 `bash deploy-yibao.sh`。

- 主机需要 Bash、Docker、带 lzma 的 Python 3.8+、sha256sum 及容器和挂载目录的管理权限。沿用已配置 KB_NAME、KB_PASSWORD 的 yibao:kingbase-test 镜像。后端与 Celery 共用 /app，前端挂载 /usr/share/nginx/html。
- 默认容器为 yibao-backend-1012、yibao-celery-1012、yibao_front_0830。可设置 BACKEND_CONTAINER、CELERY_CONTAINER、FRONTEND_CONTAINER。YIBAO_HEALTH_URL 默认为 http://127.0.0.1:8018/api/menu/all，应返回 200。
- 分机部署时分别复制两个文件到对应主机，先运行 `bash deploy-yibao.sh --deploy backend`，再在前端运行 `bash deploy-yibao.sh --deploy frontend`。单机默认同时升级。
- 自动校验、解压、检查现有表、备份、切换文件、启动和核验。保留 .env、deploy_settings.py、上传目录及容器配置。无数据库迁移，不重新执行旧任务。看到 DEPLOYMENT_COMPLETED 后刷新 /yibao/，确认病例问题导出和任务详情。网关应将 /yibao-api 转发至后端。
- 保留解压目录和打印的备份目录。同目录重复运行仅核验。可执行 `bash deploy-yibao.sh --check`，分机时追加 backend 或 frontend。切换失败会尝试恢复旧文件。需要手动回滚时在原目录执行 `bash deploy-yibao.sh --rollback`，恢复这台机器上本次更新的全部组件。回滚后重新部署请换空目录。
