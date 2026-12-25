---
name: verify-security-and-dod
description: 对当前已编写的模块代码执行安全红线审计，重点核验采购成本物理脱敏(RULE-036)、审计表不可篡改、乐观锁并发冲突(40901)、防自审(40303)及核心公式复算精度。在提交代码或阶段联调时调用。
---
# 安全红线与 DoD 专项审计流程

1. **成本字段脱敏扫描（RULE-036）**：构造 `ROLE_DESIGNER`、`ROLE_CS_SPEC`、`ROLE_OPS_CHANNEL` 模拟请求遍历当前已实现的查询与详情接口，断言序列化后的原始 JSON 字节流中不包含 `unit_cost_price`、`total_order_amount`、`settlement_terms_json`、`deduction_amount`。
2. **审计与原图只读校验**：确认运行时连接串使用 `app_rw_user`，验证对 `gov_audit_log` 执行 `UPDATE/DELETE` 被数据库拒绝。
3. **状态机门禁校验**：验证自审拦截（`40303`）、旧 `version` 并发拦截（`40901`）、红色高风险无截图关单拦截（`42206`）、`CHK-036` 未满足话术+后道签收双条件关单拦截（`42207`）。
4. **算例零误差校验**：对照 `docs/specs/01_需求清单与产品业务方案.md` 第七章第 4 节的虚构算例，运行单元测试确认可售库存三公式（含负数对外截断为 0）、销售缺口、投放 ROI、满减券后价与采购三要素虚高率精确匹配到小数点后 2 位。
