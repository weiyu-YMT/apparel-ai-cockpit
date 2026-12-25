-- ============================================================================
-- PostgreSQL 16 扩展初始化脚本（docker-entrypoint-initdb.d 优先执行）
-- 说明：保持 migrations/sql/05_schema_ddl_init.sql 权威建表基线不变，在此预装 pgvector 扩展
-- ============================================================================
CREATE EXTENSION IF NOT EXISTS vector;
