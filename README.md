# 服装多渠道电商 AI 协同执行、管理检查与总经理驾驶舱 — Google Antigravity 开发启动包

本工程包已按照 Google Antigravity（反重力）最佳实践预置了全局工程宪法 `GEMINI.md`、3 个标准化研发斜杠技能（`.agents/skills/`）、22 张 PostgreSQL 16 建表与 60 项规则种子 SQL、最小权限防篡改角色脚本、Docker 本地一键基础设施，以及全套 8 册产品/接口/数据字典/测试用例/WBS 规格文档。

## 一、3 分钟启动步骤（交给 Antigravity 开跑前）

1. **解压并初始化 Git 仓库**（让 Antigravity 识别工作区根目录并自动挂载 `GEMINI.md` 与 `.agents/skills/`）：
   ```bash
   cd apparel-ai-cockpit
   git init
   cp .env.example .env
   git add .
   git commit -m "chore: bootstrap antigravity workspace with full product & engineering specs"
   ```
2. **（可选，也可交给 Antigravity 在 DEV-001 中执行）一键启动本地数据库与存储容器**：
   ```bash
   docker compose -f docker-compose.dev.yml up -d
   ```
   容器首次启动会自动执行 `migrations/sql/01_schema_ddl_init.sql`（创建全部 22 张表、12 个索引并写入《111.xlsx》全部 60 项业务事项与 30 项检查规则），以及 `02_app_role_privileges.sql`（创建 `app_rw_user` 并物理撤销审计表与样衣流水表的 `UPDATE/DELETE` 权限）。
3. **使用 Google Antigravity 打开 `apparel-ai-cockpit` 文件夹**。

## 二、在 Antigravity 中复制粘贴的第一条指令（启动 Sprint 1）

每次会话只执行 **1 个 `DEV-xxx` 任务**，完成后提交 Git 并新建干净会话（New Conversation）：

- **任务 1（工程脚手架与基础设施连通）**：
  `/dev-task 请执行 DEV-001：初始化 backend (FastAPI + SQLAlchemy 2.0 Async + Pydantic v2 + Celery) 与 frontend (Vue3 + TS + Vite + Pinia + Element Plus) 工程骨架，连接 docker-compose.dev.yml 中的 PG16、Redis7 与 MinIO 双桶，实现 /api/v1/healthz 健康检查接口并通过测试。`
- **任务 2（核验 22 张表 ORM 模型与 Alembic 基线）**：
  `/dev-task 请执行 DEV-002：对照 migrations/sql/05_schema_ddl_init.sql 建立全部 22 张表的 SQLAlchemy 2.0 模型与 Alembic 基线配置，编写 pytest 验证 60 条规则种子查询及 app_rw_user 对 gov_audit_log 无法执行 UPDATE/DELETE。`
- **任务 3（RBAC、行级权限与成本物理脱敏切面）**：
  `/dev-task 请执行 DEV-003：实现 API-001 登录鉴权上下文、13 类角色 RBAC 校验、行级 DataScope 过滤器及 RULE-036 采购成本敏感字段 DTO 物理剥离器，运行 pytest 验证视觉/客服/普通运营账号响应 JSON 零成本字段泄漏。`

## 三、内置的 3 个 Antigravity 斜杠技能

- `/dev-task <DEV-xxx>`：定向检索该任务的 REQ/PAGE/API/表结构规格 → 输出实施计划 → 编码 → 跑通测试与 DoD 自检。
- `/verify-security-and-dod`：在阶段合并前专项审计采购成本物理脱敏、乐观锁 `40901`、防自审 `40303` 与核心算例复算精度。
- `/run-e2e-walkthrough`：在 `DEV-021` 驾驶舱汇合联调时，自动运行《04 分册》中的“天猫吊牌成分红灯当日双签闭环”与“采购虚高 +66.67% 硬拦截”端到端沙盘验收。
