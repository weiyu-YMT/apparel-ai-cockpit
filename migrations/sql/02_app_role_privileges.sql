-- ============================================================================
-- 应用运行时数据库角色最小权限与审计日志物理防篡改脚本
-- 说明：Docker Compose 初始化完 01_schema_ddl_init.sql 后自动执行本脚本
-- ============================================================================
DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_catalog.pg_roles WHERE rolname = 'app_rw_user') THEN
        CREATE ROLE app_rw_user WITH LOGIN PASSWORD 'app_dev_rw_password';
    END IF;
END
$$;

GRANT CONNECT ON DATABASE apparel_cockpit TO app_rw_user;
GRANT USAGE ON SCHEMA public TO app_rw_user;
GRANT SELECT, INSERT, UPDATE ON ALL TABLES IN SCHEMA public TO app_rw_user;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO app_rw_user;

-- 核心安全红线(REQ-005 / REQ-018 / REQ-030)：禁止任何物理DELETE，且禁止修改审计表与样衣借还流水表
REVOKE DELETE ON ALL TABLES IN SCHEMA public FROM app_rw_user;
REVOKE UPDATE ON TABLE gov_audit_log, prod_sample_loan_log FROM app_rw_user;
