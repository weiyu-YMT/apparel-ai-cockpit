# 项目工程宪法：服装多渠道电商 AI 协同执行、管理检查与总经理驾驶舱

本文件为 Google Antigravity 全局常驻工作区规则。每次规划、编写或修改代码前必须严格遵守本文件约束。

## 一、权威规格文件索引（按需定向检索，禁止一次性全量通读无关模块）
1. **总体研发架构、目录规范与 DEV-001~032 任务表**：`docs/specs/07_全栈研发实施方案与工程指南.md`
2. **决策摘要与待确认配置开关(TBD-001~012)**：`docs/specs/00_总目录与决策摘要.md`
3. **有效需求(REQ-001~057)、业务规则(RULE-001~036)、状态机与计算算例**：`docs/specs/01_需求清单与产品业务方案.md`
4. **前端页面(PAGE-001~014)字段/事件表与后端接口契约(API-001~032)**：`docs/specs/02_前端交互与后端接口方案.md`
5. **PostgreSQL 16 数据字典(22张表)与跨层字段映射**：`docs/specs/03_数据库设计与数据字典.md`
6. **权威建表 DDL 与 60 项业务/检查规则种子 SQL**：`migrations/sql/05_schema_ddl_init.sql`
7. **验收测试用例(TC-001~030)与两条端到端沙盘推演数据**：`docs/specs/04_验收用例与上线核对方案.md`

## 二、固定技术栈基线
- **后端**：Python 3.11 + FastAPI + SQLAlchemy 2.0 (Async) + Pydantic v2 + Alembic + Celery 5 + Redis 7.2
- **数据库与存储**：PostgreSQL 16 (`pgvector/pgvector:pg16`) + S3 兼容对象存储 MinIO/OSS（物理隔离 `raw-vault` 只读原图桶与 `biz-assets` 业务素材桶）
- **前端**：Vue 3.4 + TypeScript 5 + Vite 5 + Pinia + Element Plus + ECharts 5 + 企业微信移动端 H5 (JSSDK 扫码与红灯督办)

## 三、五条绝对工程红线（违反任一条均视为构建失败）
1. **采购成本与商务条款物理脱敏（RULE-036）**：非授权角色（仅 `ROLE_PROC_SPEC`、`ROLE_GM` 及商品/采购部门的 `ROLE_DEPT_HEAD` 授权可见）请求任何接口时，后端 DTO 序列化层必须物理剥离 `unit_cost_price`、`total_order_amount`、`hist_price_diff_rate`、`coop_mode_snapshot`、`settlement_terms_json`、`deduction_amount` 键，绝不允许仅靠前端隐藏列。
2. **防职业打假审计与实拍原图不可篡改（REQ-005 / REQ-021 / REQ-030）**：运行时数据库连接必须使用 `app_rw_user`（无物理 `DELETE` 权限，且对 `gov_audit_log`、`prod_sample_loan_log` 无 `UPDATE` 权限）；实拍原图必须先计算 SHA-256 存入 `raw-vault` 只读桶后方可解锁白底图处理，严禁覆盖或删除历史原图。
3. **白底图锁定面料纹理零重绘（RULE-019）**：`REQ-022` 仅允许前景 Alpha 蒙版分割抠图 + `#FFFFFF` 纯白背景合成 + `CIELAB` 空间明度线性微调；严禁对服装主体调用扩散重绘（img2img）改变面料纹理，必须量化计算 `CIELAB ΔE2000` 与主体高频纹理 `SSIM`（`< 0.98` 或非常规工艺标签款一律自动分流人工精修队列）。
4. **写接口幂等、乐观锁与职责分离防自审（RULE-001 ~ RULE-003）**：核心写接口强制支持 `Idempotency-Key`（24h 防重）与 `version` 乐观锁（冲突返回 `HTTP 409 / 40901`）；异常工单复核与采购审批必须拦截提交人本人自审（返回 `HTTP 403 / 40303`）；`CHK-021/011` 必须视觉/运营主管+合规专员双签方可关闭，`CHK-036` 必须标准话术上线+后道仓管签收预警单双完成方可关闭（否则返 `42207`）。
5. **阈值零硬编码与外部系统双通道兜底**：所有预警阈值、库存放大系数 `k`、投放 ROI 目标均从 `cfg_check_rule_dict.threshold_params_json` 读取；所有外部 ERP/WMS/电商平台集成必须同时实现 `ExcelTemplateDriver`（标准模板导入导出，精确到行列级报错）与 `OpenApiDriver` 接口预留；所有 AI 调用必须设 `10s` 超时熔断并平滑降级为人工结构化核对单。

## 四、任务推进约定
- 每次会话仅开发并验收 **1 个 `DEV-xxx` 任务**（优先通过 `/dev-task DEV-xxx` 技能触发）。
- 所有金额与比例计算一律使用 Python `Decimal` 与 PostgreSQL `NUMERIC`，严禁使用 `float` 参与金额运算。
