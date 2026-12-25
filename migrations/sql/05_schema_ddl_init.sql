-- ============================================================================
-- 服装多渠道电商 AI 协同执行、管理检查与总经理驾驶舱系统
-- 数据库建表与初始化脚本 (草案 - 未确认现网结构前请勿直接在生产环境执行)
-- 目标数据库方言与版本: PostgreSQL 16.x (字符集 UTF-8, 时区 Asia/Shanghai)
-- 一致性保证: 本 DDL 由数据字典同一元数据模型生成，与《03_数据库设计与数据字典.md》100%一致
-- ============================================================================

BEGIN;
SET TIME ZONE 'Asia/Shanghai';

-- ----------------------------------------------------------------------------
-- 表 01: sys_user (系统用户与跨部门岗位授权表)
-- 粒度: 一行代表一名内部员工或管理人员账号
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS sys_user (
    id BIGSERIAL PRIMARY KEY,
    username VARCHAR(64) NOT NULL UNIQUE,
    real_name VARCHAR(64) NOT NULL,
    mobile_cipher VARCHAR(128) DEFAULT NULL,
    dept_code VARCHAR(32) NOT NULL CHECK (dept_code IN ('PROD','VISUAL','OPS','PROC','CS','WAREHOUSE','COMPLIANCE','GM_OFFICE','IT')),
    tier_level VARCHAR(16) NOT NULL DEFAULT 'EMPLOYEE' CHECK (tier_level IN ('EMPLOYEE','MANAGEMENT','GM','ADMIN')),
    role_codes_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    managed_channels_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    im_webhook_userid VARCHAR(64) DEFAULT NULL,
    account_status VARCHAR(16) NOT NULL DEFAULT 'ACTIVE' CHECK (account_status IN ('ACTIVE','DISABLED')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    created_by BIGINT NOT NULL DEFAULT 0,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_by BIGINT NOT NULL DEFAULT 0,
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    is_deleted BOOLEAN NOT NULL DEFAULT FALSE
);
COMMENT ON TABLE sys_user IS '系统用户与跨部门岗位授权表｜用途：存储三层人员账号、行政归属部门及多岗位角色集合(解耦跨组协办权限)';
COMMENT ON COLUMN sys_user.id IS '物理主键ID：雪花或BIGSERIAL自增唯一行标识（脱敏：无）';
COMMENT ON COLUMN sys_user.username IS '登录账号：企微工号或系统唯一登录名（脱敏：无）';
COMMENT ON COLUMN sys_user.real_name IS '真实姓名：员工姓名(用于工单责任人与审计展示)（脱敏：无）';
COMMENT ON COLUMN sys_user.mobile_cipher IS '手机号密文：用于接收红色高风险短信/企微告警通知（脱敏：AES加密存储，展示掩码138****1234）';
COMMENT ON COLUMN sys_user.dept_code IS '行政归属部门：所属五大业务组或管理风控部门编码（脱敏：无）';
COMMENT ON COLUMN sys_user.tier_level IS '默认工作台层级：决定登录后默认进入三层工作台之一（脱敏：无）';
COMMENT ON COLUMN sys_user.role_codes_json IS '绑定业务岗位角色数组：支持一人多岗及跨组协办(如数据专员/采购协办)（脱敏：无）';
COMMENT ON COLUMN sys_user.managed_channels_json IS '负责电商渠道列表：渠道运营负责的渠道范围行权限过滤条件（脱敏：无）';
COMMENT ON COLUMN sys_user.im_webhook_userid IS '企微/钉钉通知UserID：推送红黄蓝预警卡片的外部IM标识（脱敏：无）';
COMMENT ON COLUMN sys_user.account_status IS '账号状态：在职启用或停用锁定状态（脱敏：无）';
COMMENT ON COLUMN sys_user.created_at IS '创建时间：记录首次写入时间戳(东八区)（脱敏：无）';
COMMENT ON COLUMN sys_user.created_by IS '创建人ID：执行创建操作的用户ID(系统任务记0)（脱敏：无）';
COMMENT ON COLUMN sys_user.updated_at IS '最后更新时间：记录最近一次更新时间戳（脱敏：无）';
COMMENT ON COLUMN sys_user.updated_by IS '最后更新人ID：最近一次修改该记录的用户ID（脱敏：无）';
COMMENT ON COLUMN sys_user.version IS '乐观锁版本号：并发修改控制版本号，每次更新+1（脱敏：无）';
COMMENT ON COLUMN sys_user.is_deleted IS '逻辑删除标记：软删除标识(false=有效, true=已归档删除)（脱敏：无）';

-- ----------------------------------------------------------------------------
-- 表 02: cfg_check_rule_dict (事项盘点与30项检查预警阈值规则配置表)
-- 粒度: 一行代表一条标准业务事项定义(员工执行27+管理检查30+总经理汇总3=60行基线)
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS cfg_check_rule_dict (
    id BIGSERIAL PRIMARY KEY,
    rule_code VARCHAR(32) NOT NULL UNIQUE,
    orig_seq_label VARCHAR(16) NOT NULL,
    item_tier VARCHAR(16) NOT NULL CHECK (item_tier IN ('EMP_EXEC','MGMT_CHECK','GM_SUMMARY')),
    dept_name VARCHAR(32) NOT NULL CHECK (dept_name IN ('商品组','视觉组','运营组','采购组','客服组')),
    group_name VARCHAR(64) NOT NULL DEFAULT '',
    item_title VARCHAR(256) NOT NULL,
    pass_standard TEXT NOT NULL DEFAULT '',
    error_condition TEXT NOT NULL DEFAULT '',
    severity_level VARCHAR(16) NOT NULL DEFAULT 'NONE' CHECK (severity_level IN ('HIGH','MEDIUM','LOW','NONE')),
    resp_role_label VARCHAR(64) NOT NULL DEFAULT '',
    notify_target_label VARCHAR(128) NOT NULL DEFAULT '',
    default_action_desc TEXT NOT NULL DEFAULT '',
    threshold_params_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    sla_hours INTEGER NOT NULL DEFAULT 24 CHECK (sla_hours > 0),
    is_enabled BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    created_by BIGINT NOT NULL DEFAULT 0,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_by BIGINT NOT NULL DEFAULT 0,
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    is_deleted BOOLEAN NOT NULL DEFAULT FALSE
);
COMMENT ON TABLE cfg_check_rule_dict IS '事项盘点与30项检查预警阈值规则配置表｜用途：统一存储60项三层事项主目录及30项管理检查规则的红黄蓝等级、阈值参数、责任岗、提示对象与SLA，支撑驾驶舱自动统计(SRC-008)';
COMMENT ON COLUMN cfg_check_rule_dict.id IS '物理主键ID：雪花或BIGSERIAL自增唯一行标识（脱敏：无）';
COMMENT ON COLUMN cfg_check_rule_dict.rule_code IS '事项/检查唯一编码：稳定规则编码(如EMP-049, CHK-021, SUM-016)（脱敏：无）';
COMMENT ON COLUMN cfg_check_rule_dict.orig_seq_label IS '原始需求序号标签：保留111.xlsx原序号(1~56或''新增'')便于双向追溯（脱敏：无）';
COMMENT ON COLUMN cfg_check_rule_dict.item_tier IS '所属三层分类：区分员工执行项、管理检查项、总经理汇总项（脱敏：无）';
COMMENT ON COLUMN cfg_check_rule_dict.dept_name IS '归属五大部门名称：用于驾驶舱五部门自动统计(商品组/视觉组/运营组/采购组/客服组)（脱敏：无）';
COMMENT ON COLUMN cfg_check_rule_dict.group_name IS '业务分组名称：保留原文分组(如店铺巡店/白底图优化/店铺预警/复核点)（脱敏：无）';
COMMENT ON COLUMN cfg_check_rule_dict.item_title IS '事项/检查项名称：原文事项或检查项标准标题（脱敏：无）';
COMMENT ON COLUMN cfg_check_rule_dict.pass_standard IS '合格判定标准：管理检查合格标准或员工自检要点原文（脱敏：无）';
COMMENT ON COLUMN cfg_check_rule_dict.error_condition IS '出错触发条件描述：什么情况算出错的判定文本说明（脱敏：无）';
COMMENT ON COLUMN cfg_check_rule_dict.severity_level IS '异常风险等级：高(红)/中(黄)/低(蓝)，非检查项记NONE（脱敏：无）';
COMMENT ON COLUMN cfg_check_rule_dict.resp_role_label IS '责任岗位说明：触发异常后的第一整改责任岗位（脱敏：无）';
COMMENT ON COLUMN cfg_check_rule_dict.notify_target_label IS '提示对象名单：触发异常后通知的管理角色(如总经理+合规)（脱敏：无）';
COMMENT ON COLUMN cfg_check_rule_dict.default_action_desc IS '标准处理动作：触发后标准处置与上报要求（脱敏：无）';
COMMENT ON COLUMN cfg_check_rule_dict.threshold_params_json IS '可配置量化阈值参数：存放ROI目标、虚高20%、出入库容差3%、色差ΔE2.5、放大系数3等参数及GM确认标记（脱敏：无）';
COMMENT ON COLUMN cfg_check_rule_dict.sla_hours IS '标准闭环时限(小时)：红灯默认4h(当日闭环)、黄灯24h、蓝灯72h（脱敏：无）';
COMMENT ON COLUMN cfg_check_rule_dict.is_enabled IS '是否启用：控制该检查项是否参与实时统计与自动巡检（脱敏：无）';
COMMENT ON COLUMN cfg_check_rule_dict.created_at IS '创建时间：记录首次写入时间戳(东八区)（脱敏：无）';
COMMENT ON COLUMN cfg_check_rule_dict.created_by IS '创建人ID：执行创建操作的用户ID(系统任务记0)（脱敏：无）';
COMMENT ON COLUMN cfg_check_rule_dict.updated_at IS '最后更新时间：记录最近一次更新时间戳（脱敏：无）';
COMMENT ON COLUMN cfg_check_rule_dict.updated_by IS '最后更新人ID：最近一次修改该记录的用户ID（脱敏：无）';
COMMENT ON COLUMN cfg_check_rule_dict.version IS '乐观锁版本号：并发修改控制版本号，每次更新+1（脱敏：无）';
COMMENT ON COLUMN cfg_check_rule_dict.is_deleted IS '逻辑删除标记：软删除标识(false=有效, true=已归档删除)（脱敏：无）';

-- ----------------------------------------------------------------------------
-- 表 03: sup_supplier_profile (供应商基础档案与产能资质表)
-- 粒度: 一行代表一家外部服装生产/供货供应商主体
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS sup_supplier_profile (
    id BIGSERIAL PRIMARY KEY,
    supplier_code VARCHAR(32) NOT NULL UNIQUE,
    supplier_name VARCHAR(128) NOT NULL,
    supplier_type VARCHAR(16) NOT NULL DEFAULT 'NEW' CHECK (supplier_type IN ('NEW','EXISTING')),
    credit_code VARCHAR(32) DEFAULT NULL UNIQUE,
    license_url JSONB NOT NULL DEFAULT '[]'::jsonb,
    license_expire_date DATE DEFAULT NULL,
    main_category VARCHAR(64) NOT NULL DEFAULT '',
    weekly_capacity_qty INTEGER NOT NULL DEFAULT 0 CHECK (weekly_capacity_qty >= 0),
    standard_lead_days INTEGER NOT NULL DEFAULT 7 CHECK (standard_lead_days >= 1),
    settlement_terms_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    qc_contact_info VARCHAR(128) NOT NULL DEFAULT '',
    completeness_rate INTEGER NOT NULL DEFAULT 0 CHECK (completeness_rate BETWEEN 0 AND 100),
    profile_status VARCHAR(24) NOT NULL DEFAULT 'DRAFT' CHECK (profile_status IN ('DRAFT','INCOMPLETE_WARNING','ACTIVE','PAUSED','ELIMINATED')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    created_by BIGINT NOT NULL DEFAULT 0,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_by BIGINT NOT NULL DEFAULT 0,
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    is_deleted BOOLEAN NOT NULL DEFAULT FALSE
);
COMMENT ON TABLE sup_supplier_profile IS '供应商基础档案与产能资质表｜用途：管理新老供应商准入资料完整性、标准交期、周产能与合作结算条款(REQ-016/048)';
COMMENT ON COLUMN sup_supplier_profile.id IS '物理主键ID：雪花或BIGSERIAL自增唯一行标识（脱敏：无）';
COMMENT ON COLUMN sup_supplier_profile.supplier_code IS '供应商编码：系统唯一供应商业务编号（脱敏：无）';
COMMENT ON COLUMN sup_supplier_profile.supplier_name IS '供应商企业全称：营业执照法定名称（脱敏：对客服岗隐藏）';
COMMENT ON COLUMN sup_supplier_profile.supplier_type IS '新老供应商类型：区分新引入供应商与存量老供应商（脱敏：无）';
COMMENT ON COLUMN sup_supplier_profile.credit_code IS '统一社会信用代码：18位工商信用代码防重入库（脱敏：无）';
COMMENT ON COLUMN sup_supplier_profile.license_url IS '营业执照与质检资质附件：证照扫描件OSS地址JSON数组（脱敏：仅授权供应链岗可查看）';
COMMENT ON COLUMN sup_supplier_profile.license_expire_date IS '证照有效截止日：用于每周自动巡检证照过期预警（脱敏：无）';
COMMENT ON COLUMN sup_supplier_profile.main_category IS '主营服装品类：如双面呢大衣/针织羊绒/真丝连衣裙（脱敏：无）';
COMMENT ON COLUMN sup_supplier_profile.weekly_capacity_qty IS '申报标准周产能(件)：下单前产能负荷核实基准(可由直播表同步更新)（脱敏：无）';
COMMENT ON COLUMN sup_supplier_profile.standard_lead_days IS '标准生产交期(天)：从下单到出货的标准日历天数（脱敏：无）';
COMMENT ON COLUMN sup_supplier_profile.settlement_terms_json IS '结算方式与退换扣款条款：含账期(现结/月结)、允许退换比例、返点及违约扣款标准（脱敏：严格脱敏：仅采购/商品主管/总经理可见(RULE-036)）';
COMMENT ON COLUMN sup_supplier_profile.qc_contact_info IS '工厂跟单与质检联系人：联系人姓名及加密电话（脱敏：手机号掩码展示）';
COMMENT ON COLUMN sup_supplier_profile.completeness_rate IS '资料AI校验完整率(%)：0~100整数，衡量必填项齐全度（脱敏：无）';
COMMENT ON COLUMN sup_supplier_profile.profile_status IS '供应商合作状态：控制是否允许下达正式采购单（脱敏：无）';
COMMENT ON COLUMN sup_supplier_profile.created_at IS '创建时间：记录首次写入时间戳(东八区)（脱敏：无）';
COMMENT ON COLUMN sup_supplier_profile.created_by IS '创建人ID：执行创建操作的用户ID(系统任务记0)（脱敏：无）';
COMMENT ON COLUMN sup_supplier_profile.updated_at IS '最后更新时间：记录最近一次更新时间戳（脱敏：无）';
COMMENT ON COLUMN sup_supplier_profile.updated_by IS '最后更新人ID：最近一次修改该记录的用户ID（脱敏：无）';
COMMENT ON COLUMN sup_supplier_profile.version IS '乐观锁版本号：并发修改控制版本号，每次更新+1（脱敏：无）';
COMMENT ON COLUMN sup_supplier_profile.is_deleted IS '逻辑删除标记：软删除标识(false=有效, true=已归档删除)（脱敏：无）';

-- ----------------------------------------------------------------------------
-- 表 04: sup_fulfillment_incident (供应商履约异常与重大事项双签审批表)
-- 粒度: 一行代表一次供应商履约异常事件或一次重大商务变更双签单
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS sup_fulfillment_incident (
    id BIGSERIAL PRIMARY KEY,
    incident_no VARCHAR(32) NOT NULL UNIQUE,
    supplier_id BIGINT NOT NULL,
    related_spu_code VARCHAR(32) DEFAULT NULL,
    related_po_no VARCHAR(32) DEFAULT NULL,
    incident_type VARCHAR(32) NOT NULL CHECK (incident_type IN ('DELIVERY_DELAY','DOC_ERROR','PRICE_MISMATCH','STOCK_MISMATCH','SHORT_OR_WRONG_SHIP','QUALITY_DEFECT','AFTERSALE_TIMEOUT')),
    incident_desc TEXT NOT NULL,
    rectify_result TEXT DEFAULT NULL,
    major_change_type VARCHAR(24) NOT NULL DEFAULT 'NONE' CHECK (major_change_type IN ('NONE','COOP_STATUS','ELIMINATE','PRICE_CHANGE','DEDUCTION','TERMS_CHANGE')),
    deduction_amount NUMERIC(12,2) NOT NULL DEFAULT 0.00 CHECK (deduction_amount >= 0),
    change_payload_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    dept_head_approver_id BIGINT DEFAULT NULL,
    dept_head_approved_at TIMESTAMPTZ DEFAULT NULL,
    gm_approver_id BIGINT DEFAULT NULL,
    gm_approved_at TIMESTAMPTZ DEFAULT NULL,
    incident_status VARCHAR(24) NOT NULL DEFAULT 'OPEN' CHECK (incident_status IN ('OPEN','RECTIFYING','PENDING_DEPT_HEAD','PENDING_GM','CLOSED_EXECUTED','REJECTED')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    created_by BIGINT NOT NULL DEFAULT 0,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_by BIGINT NOT NULL DEFAULT 0,
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    is_deleted BOOLEAN NOT NULL DEFAULT FALSE,
    CONSTRAINT fk_sup_fulfillment_incident_supplier_id FOREIGN KEY (supplier_id) REFERENCES sup_supplier_profile(id) ON UPDATE RESTRICT ON DELETE RESTRICT
);
COMMENT ON TABLE sup_fulfillment_incident IS '供应商履约异常与重大事项双签审批表｜用途：记录供应商7类履约异常预警整改闭环，并对合作/淘汰/价格/扣款/条款变更执行商品主管+总经理双签(REQ-017)';
COMMENT ON COLUMN sup_fulfillment_incident.id IS '物理主键ID：雪花或BIGSERIAL自增唯一行标识（脱敏：无）';
COMMENT ON COLUMN sup_fulfillment_incident.incident_no IS '履约异常单号：业务唯一单号(如SINC-20261224-001)（脱敏：无）';
COMMENT ON COLUMN sup_fulfillment_incident.supplier_id IS '关联供应商ID：指向供应商主档主键（脱敏：无）';
COMMENT ON COLUMN sup_fulfillment_incident.related_spu_code IS '关联商品货号：涉事款式SPU编码(全局资质类可为空)（脱敏：无）';
COMMENT ON COLUMN sup_fulfillment_incident.related_po_no IS '关联采购单号：涉事采购单号(如有)（脱敏：无）';
COMMENT ON COLUMN sup_fulfillment_incident.incident_type IS '七类履约异常类型：严格覆盖原文7类供应商履约异常（脱敏：无）';
COMMENT ON COLUMN sup_fulfillment_incident.incident_desc IS '异常事实与证据描述：具体违约数量、批次与损失说明（脱敏：无）';
COMMENT ON COLUMN sup_fulfillment_incident.rectify_result IS '供应商整改回写结果：供应商书面回复与实物补发/返修验收结论（脱敏：无）';
COMMENT ON COLUMN sup_fulfillment_incident.major_change_type IS '重大事项变更类别：若涉及5类重大商务变更则强制触发双签（脱敏：无）';
COMMENT ON COLUMN sup_fulfillment_incident.deduction_amount IS '违约扣款金额(元)：涉及财务扣款时的精确含税金额（脱敏：严格脱敏：仅采购/商品主管/总经理可见）';
COMMENT ON COLUMN sup_fulfillment_incident.change_payload_json IS '重大变更前后快照：记录调价前后单价或条款变更前后对照（脱敏：单价脱敏同上）';
COMMENT ON COLUMN sup_fulfillment_incident.dept_head_approver_id IS '商品主管初审人ID：双签第一棒：商品主管用户ID（脱敏：无）';
COMMENT ON COLUMN sup_fulfillment_incident.dept_head_approved_at IS '商品主管初审时间：初审动作完成时间戳（脱敏：无）';
COMMENT ON COLUMN sup_fulfillment_incident.gm_approver_id IS '总经理终审人ID：双签第二棒：总经理用户ID（脱敏：无）';
COMMENT ON COLUMN sup_fulfillment_incident.gm_approved_at IS '总经理终审时间：总经理终审签章时间戳（脱敏：无）';
COMMENT ON COLUMN sup_fulfillment_incident.incident_status IS '闭环与审批状态：标识一般异常闭环或重大事项双签进度（脱敏：无）';
COMMENT ON COLUMN sup_fulfillment_incident.created_at IS '创建时间：记录首次写入时间戳(东八区)（脱敏：无）';
COMMENT ON COLUMN sup_fulfillment_incident.created_by IS '创建人ID：执行创建操作的用户ID(系统任务记0)（脱敏：无）';
COMMENT ON COLUMN sup_fulfillment_incident.updated_at IS '最后更新时间：记录最近一次更新时间戳（脱敏：无）';
COMMENT ON COLUMN sup_fulfillment_incident.updated_by IS '最后更新人ID：最近一次修改该记录的用户ID（脱敏：无）';
COMMENT ON COLUMN sup_fulfillment_incident.version IS '乐观锁版本号：并发修改控制版本号，每次更新+1（脱敏：无）';
COMMENT ON COLUMN sup_fulfillment_incident.is_deleted IS '逻辑删除标记：软删除标识(false=有效, true=已归档删除)（脱敏：无）';

-- ----------------------------------------------------------------------------
-- 表 05: prod_spu_master (标准商品主数据SPU表)
-- 粒度: 一行代表一个独立服装款号(SPU)
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS prod_spu_master (
    id BIGSERIAL PRIMARY KEY,
    spu_code VARCHAR(32) NOT NULL UNIQUE,
    spu_name VARCHAR(128) NOT NULL,
    standard_title VARCHAR(256) NOT NULL DEFAULT '',
    category_path VARCHAR(128) NOT NULL,
    skin_contact_type VARCHAR(24) NOT NULL DEFAULT 'NON_DIRECT' CHECK (skin_contact_type IN ('INFANT','DIRECT_SKIN','NON_DIRECT')),
    origin_type VARCHAR(16) NOT NULL DEFAULT 'DOMESTIC' CHECK (origin_type IN ('DOMESTIC','IMPORTED')),
    craft_complexity_tag VARCHAR(24) NOT NULL DEFAULT 'REGULAR' CHECK (craft_complexity_tag IN ('REGULAR','HOLLOW_LACE','SHEER_MESH','SEQUIN_REFLECT','FUR_COMPLEX')),
    exec_standard VARCHAR(64) NOT NULL DEFAULT '',
    safety_category VARCHAR(8) NOT NULL DEFAULT 'B' CHECK (safety_category IN ('A','B','C')),
    qc_report_url VARCHAR(512) DEFAULT NULL,
    customs_decl_url VARCHAR(512) DEFAULT NULL,
    hangtag_img_url VARCHAR(512) DEFAULT NULL,
    fabric_composition_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    size_table_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    care_and_selling_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    primary_supplier_id BIGINT DEFAULT NULL,
    default_ship_window VARCHAR(16) NOT NULL DEFAULT '48H' CHECK (default_ship_window IN ('24H','48H','3D','7D')),
    erp_spu_code VARCHAR(64) DEFAULT NULL,
    erp_sync_status VARCHAR(20) NOT NULL DEFAULT 'UNSYNCED' CHECK (erp_sync_status IN ('UNSYNCED','PENDING_CONFIRM','SYNCED','DIFF_ABNORMAL')),
    promotion_paused BOOLEAN NOT NULL DEFAULT FALSE,
    master_status VARCHAR(20) NOT NULL DEFAULT 'DRAFT' CHECK (master_status IN ('DRAFT','VALIDATED_ACTIVE','ARCHIVED')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    created_by BIGINT NOT NULL DEFAULT 0,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_by BIGINT NOT NULL DEFAULT 0,
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    is_deleted BOOLEAN NOT NULL DEFAULT FALSE,
    CONSTRAINT fk_prod_spu_master_primary_supplier_id FOREIGN KEY (primary_supplier_id) REFERENCES sup_supplier_profile(id) ON UPDATE RESTRICT ON DELETE RESTRICT
);
COMMENT ON TABLE prod_spu_master IS '标准商品主数据SPU表｜用途：全系统商品款级唯一权威数据源(SSOT)：承载货号规范、执行标准/安全类别、标准标题与吊牌洗唛成分及ERP录入进度(REQ-009/010/011/013)';
COMMENT ON COLUMN prod_spu_master.id IS '物理主键ID：雪花或BIGSERIAL自增唯一行标识（脱敏：无）';
COMMENT ON COLUMN prod_spu_master.spu_code IS '标准商品货号：全公司唯一款号编码(如SPU-2026AW-088)（脱敏：无）';
COMMENT ON COLUMN prod_spu_master.spu_name IS '商品内部款名：内部识别简称（脱敏：无）';
COMMENT ON COLUMN prod_spu_master.standard_title IS '合规标准商品标题：经AI极限词与材质真实性校验后的标准对外标题（脱敏：无）';
COMMENT ON COLUMN prod_spu_master.category_path IS '标准服装类目路径：如女装>毛呢外套>双面呢大衣（脱敏：无）';
COMMENT ON COLUMN prod_spu_master.skin_contact_type IS '穿着接触皮肤属性：决定GB18401安全类别最低要求(婴幼儿/直接接触/非直接接触)（脱敏：无）';
COMMENT ON COLUMN prod_spu_master.origin_type IS '产地属性(国产/进口)：决定整链接12项属性核对是否强制要求进口报关单(REQ-035)（脱敏：无）';
COMMENT ON COLUMN prod_spu_master.craft_complexity_tag IS '视觉款式常规/非常规标签：决定白底图走80%常规AI流水线还是20%非常规人工精修(REQ-022)（脱敏：无）';
COMMENT ON COLUMN prod_spu_master.exec_standard IS '国家/行业执行标准号：如FZ/T 73018-2021或GB/T 2664-2017（脱敏：无）';
COMMENT ON COLUMN prod_spu_master.safety_category IS '安全技术类别：GB 18401 A类/B类/C类（脱敏：无）';
COMMENT ON COLUMN prod_spu_master.qc_report_url IS '第三方质检报告附件URL：整链接12项核对必备凭证之一（脱敏：无）';
COMMENT ON COLUMN prod_spu_master.customs_decl_url IS '进口报关单附件URL：进口款(IMPORTED)必填凭证（脱敏：无）';
COMMENT ON COLUMN prod_spu_master.hangtag_img_url IS '实物吊牌与水洗唛实拍图URL：防职业打假最高权威实物比对基准图（脱敏：无）';
COMMENT ON COLUMN prod_spu_master.fabric_composition_json IS '分部位标准面料成分结构：按部位存储GB/T 29862标准纤维学名与百分比(每部位合计=100%)（脱敏：无）';
COMMENT ON COLUMN prod_spu_master.size_table_json IS '标准实测尺码表与尺码推荐：含各尺码衣长/胸围/肩宽/袖长及身高体重尺码推荐区间，供详情页与客服秒查复用（脱敏：无）';
COMMENT ON COLUMN prod_spu_master.care_and_selling_json IS '洗护保养说明与基础卖点参数：供客服一键调取(REQ-055)及商品协同问答复用（脱敏：无）';
COMMENT ON COLUMN prod_spu_master.primary_supplier_id IS '主供应商ID：关联首单生产供应商（脱敏：客服岗隐藏）';
COMMENT ON COLUMN prod_spu_master.default_ship_window IS '标准发货时效承诺：如24H现货/48H现货/7天预售，供整链接核对（脱敏：无）';
COMMENT ON COLUMN prod_spu_master.erp_spu_code IS 'ERP系统对应款号：同步至外部ERP后的回执商品编码（脱敏：无）';
COMMENT ON COLUMN prod_spu_master.erp_sync_status IS 'ERP录入同步状态：比对已上架新款是否完成ERP一致录入(CHK-055)（脱敏：无）';
COMMENT ON COLUMN prod_spu_master.promotion_paused IS '异常暂停推广/直播标记：当ERP未录或不一致时自动置TRUE，硬拦截排期与投流(SRC-070)（脱敏：无）';
COMMENT ON COLUMN prod_spu_master.master_status IS '主数据生效状态：控制下游是否可引用该主数据（脱敏：无）';
COMMENT ON COLUMN prod_spu_master.created_at IS '创建时间：记录首次写入时间戳(东八区)（脱敏：无）';
COMMENT ON COLUMN prod_spu_master.created_by IS '创建人ID：执行创建操作的用户ID(系统任务记0)（脱敏：无）';
COMMENT ON COLUMN prod_spu_master.updated_at IS '最后更新时间：记录最近一次更新时间戳（脱敏：无）';
COMMENT ON COLUMN prod_spu_master.updated_by IS '最后更新人ID：最近一次修改该记录的用户ID（脱敏：无）';
COMMENT ON COLUMN prod_spu_master.version IS '乐观锁版本号：并发修改控制版本号，每次更新+1（脱敏：无）';
COMMENT ON COLUMN prod_spu_master.is_deleted IS '逻辑删除标记：软删除标识(false=有效, true=已归档删除)（脱敏：无）';

-- ----------------------------------------------------------------------------
-- 表 06: prod_sku_master (标准商品SKU规格与四级价格台账表)
-- 粒度: 一行代表一个具体颜色+尺码的标准SKU
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS prod_sku_master (
    id BIGSERIAL PRIMARY KEY,
    spu_id BIGINT NOT NULL,
    spu_code VARCHAR(32) NOT NULL,
    skc_color_code VARCHAR(40) NOT NULL,
    color_name VARCHAR(32) NOT NULL,
    size_code VARCHAR(16) NOT NULL,
    sku_code VARCHAR(48) NOT NULL UNIQUE,
    stock_stage_type VARCHAR(24) NOT NULL DEFAULT 'PURCHASE_UNARRIVED' CHECK (stock_stage_type IN ('PURCHASE_UNARRIVED','NEW_INBOUND','OLD_RETURN_STOCK')),
    oversell_factor_k NUMERIC(4,2) NOT NULL DEFAULT 3.00 CHECK (oversell_factor_k BETWEEN 0.50 AND 10.00),
    safety_stock_threshold INTEGER NOT NULL DEFAULT 15 CHECK (safety_stock_threshold >= 0),
    is_clearance_no_replenish BOOLEAN NOT NULL DEFAULT FALSE,
    tag_orig_price NUMERIC(10,2) NOT NULL CHECK (tag_orig_price > 0),
    daily_sell_price NUMERIC(10,2) NOT NULL CHECK (daily_sell_price > 0 AND daily_sell_price <= tag_orig_price),
    promo_floor_price NUMERIC(10,2) NOT NULL CHECK (promo_floor_price > 0),
    unit_cost_price NUMERIC(10,2) DEFAULT NULL CHECK (unit_cost_price IS NULL OR unit_cost_price >= 0),
    welfare_registered BOOLEAN NOT NULL DEFAULT FALSE,
    welfare_price NUMERIC(10,2) DEFAULT NULL,
    welfare_valid_until TIMESTAMPTZ DEFAULT NULL,
    price_freeze_flag BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    created_by BIGINT NOT NULL DEFAULT 0,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_by BIGINT NOT NULL DEFAULT 0,
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    is_deleted BOOLEAN NOT NULL DEFAULT FALSE,
    CONSTRAINT uk_prod_spu_color_size UNIQUE (spu_id, skc_color_code, size_code),
    CONSTRAINT fk_prod_sku_master_spu_id FOREIGN KEY (spu_id) REFERENCES prod_spu_master(id) ON UPDATE RESTRICT ON DELETE RESTRICT
);
COMMENT ON TABLE prod_sku_master IS '标准商品SKU规格与四级价格台账表｜用途：管理到颜色×尺码最小售卖颗粒的唯一编码、货品阶段属性、四级基准价格台账、福利款备案与价格异常冻结标记(REQ-009/029/036/039)';
COMMENT ON COLUMN prod_sku_master.id IS '物理主键ID：雪花或BIGSERIAL自增唯一行标识（脱敏：无）';
COMMENT ON COLUMN prod_sku_master.spu_id IS '所属SPU主键ID：关联标准商品主表（脱敏：无）';
COMMENT ON COLUMN prod_sku_master.spu_code IS '冗余标准货号：加速按货号批量查询与索引覆盖（脱敏：无）';
COMMENT ON COLUMN prod_sku_master.skc_color_code IS 'SKC颜色编码：款+色唯一编码(用于匹配视觉规格颜色图REQ-020/024)（脱敏：无）';
COMMENT ON COLUMN prod_sku_master.color_name IS '标准颜色中文名：如驼色/藏青色/米白色(供AI视觉颜色语义核对)（脱敏：无）';
COMMENT ON COLUMN prod_sku_master.size_code IS '标准尺码编码：如S/M/L/XL/均码（脱敏：无）';
COMMENT ON COLUMN prod_sku_master.sku_code IS '全局唯一SKU编码：打通四渠道后台、ERP、WMS仓库的唯一条码/商家编码（脱敏：无）';
COMMENT ON COLUMN prod_sku_master.stock_stage_type IS '库存计算货品阶段：决定匹配原文三套可售库存公式中的哪一套(REQ-036)（脱敏：无）';
COMMENT ON COLUMN prod_sku_master.oversell_factor_k IS '可售库存放大系数k：原文公式乘数3，支持按款精细配置(TBD-001)（脱敏：无）';
COMMENT ON COLUMN prod_sku_master.safety_stock_threshold IS '单渠道安全库存阈值(件)：低于该值触发CHK-006补货预警(REQ-037)（脱敏：无）';
COMMENT ON COLUMN prod_sku_master.is_clearance_no_replenish IS '尾货清仓停补标记：为TRUE时豁免低库存补货预警，避免无效噪音（脱敏：无）';
COMMENT ON COLUMN prod_sku_master.tag_orig_price IS '吊牌原价(元)：价格台账第一级：吊牌法定标价（脱敏：无）';
COMMENT ON COLUMN prod_sku_master.daily_sell_price IS '核准日常售卖价(元)：价格台账第二级：常规期售卖价与活动价基准（脱敏：无）';
COMMENT ON COLUMN prod_sku_master.promo_floor_price IS '大促核准活动底价(元)：价格台账第三级：大促叠加满减券后最低保护底价（脱敏：客服岗隐藏）';
COMMENT ON COLUMN prod_sku_master.unit_cost_price IS '最近核准含税采购成本价(元)：供采购比价与毛利测算，非授权角色接口层严格剥离（脱敏：核心敏感字段：严格按RULE-036脱敏剥离）';
COMMENT ON COLUMN prod_sku_master.welfare_registered IS '是否已登记福利款特批：原第8条：福利款低于原价必须有登记（脱敏：无）';
COMMENT ON COLUMN prod_sku_master.welfare_price IS '福利款备案特批价(元)：福利款有效期内允许的特殊售卖价（脱敏：无）';
COMMENT ON COLUMN prod_sku_master.welfare_valid_until IS '福利款备案到期时间：过期未恢复原价立即触发CHK-008红灯（脱敏：无）';
COMMENT ON COLUMN prod_sku_master.price_freeze_flag IS '异常价冻结标记：触发CHK-008价格异常后置TRUE，冻结新活动提报直至复核解冻（脱敏：无）';
COMMENT ON COLUMN prod_sku_master.created_at IS '创建时间：记录首次写入时间戳(东八区)（脱敏：无）';
COMMENT ON COLUMN prod_sku_master.created_by IS '创建人ID：执行创建操作的用户ID(系统任务记0)（脱敏：无）';
COMMENT ON COLUMN prod_sku_master.updated_at IS '最后更新时间：记录最近一次更新时间戳（脱敏：无）';
COMMENT ON COLUMN prod_sku_master.updated_by IS '最后更新人ID：最近一次修改该记录的用户ID（脱敏：无）';
COMMENT ON COLUMN prod_sku_master.version IS '乐观锁版本号：并发修改控制版本号，每次更新+1（脱敏：无）';
COMMENT ON COLUMN prod_sku_master.is_deleted IS '逻辑删除标记：软删除标识(false=有效, true=已归档删除)（脱敏：无）';

-- ----------------------------------------------------------------------------
-- 表 07: prod_live_schedule_item (直播排期商品资料审核表)
-- 粒度: 一行代表某一具体直播场次中的一个排期上播商品(SPU)
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS prod_live_schedule_item (
    id BIGSERIAL PRIMARY KEY,
    schedule_code VARCHAR(32) NOT NULL,
    channel_code VARCHAR(20) NOT NULL DEFAULT 'DOUYIN',
    live_start_at TIMESTAMPTZ NOT NULL,
    submit_deadline TIMESTAMPTZ NOT NULL,
    spu_id BIGINT NOT NULL,
    live_planned_price NUMERIC(10,2) DEFAULT NULL,
    planned_stock_qty INTEGER DEFAULT NULL,
    handcard_selling_points TEXT DEFAULT NULL,
    supplier_weekly_capacity INTEGER DEFAULT NULL CHECK (supplier_weekly_capacity IS NULL OR supplier_weekly_capacity >= 0),
    field_completion_rate INTEGER NOT NULL DEFAULT 0 CHECK (field_completion_rate BETWEEN 0 AND 100),
    consistency_check_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    audit_status VARCHAR(24) NOT NULL DEFAULT 'FILLING' CHECK (audit_status IN ('FILLING','RETURNED_FIX','APPROVED_FOR_LIVE')),
    post_live_net_sold_qty INTEGER DEFAULT NULL,
    sales_tier_label VARCHAR(24) DEFAULT NULL CHECK (sales_tier_label IS NULL OR sales_tier_label IN ('HOT_EXPLOSIVE','FAST_MOVING','NORMAL','SLOW_MOVING')),
    ops_tier_confirmed BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    created_by BIGINT NOT NULL DEFAULT 0,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_by BIGINT NOT NULL DEFAULT 0,
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    is_deleted BOOLEAN NOT NULL DEFAULT FALSE,
    CONSTRAINT uk_live_sched_spu UNIQUE (schedule_code, spu_id),
    CONSTRAINT fk_prod_live_schedule_item_spu_id FOREIGN KEY (spu_id) REFERENCES prod_spu_master(id) ON UPDATE RESTRICT ON DELETE RESTRICT
);
COMMENT ON TABLE prod_live_schedule_item IS '直播排期商品资料审核表｜用途：管理每场直播拟上播商品资料填写进度、主数据一致性复核、供应商产能同步及播后销售分层(REQ-012/045/048)';
COMMENT ON COLUMN prod_live_schedule_item.id IS '物理主键ID：雪花或BIGSERIAL自增唯一行标识（脱敏：无）';
COMMENT ON COLUMN prod_live_schedule_item.schedule_code IS '直播场次编码：如LIVE-DY-20261225-PM（脱敏：无）';
COMMENT ON COLUMN prod_live_schedule_item.channel_code IS '直播所属渠道：DOUYIN/TMALL/WECHAT_VIDEO/XIAOHONGSHU（脱敏：无）';
COMMENT ON COLUMN prod_live_schedule_item.live_start_at IS '计划开播时间：用于计算资料提交截止倒计时（脱敏：无）';
COMMENT ON COLUMN prod_live_schedule_item.submit_deadline IS '资料提交截止时间：逾时未完成触发CHK-054蓝色异常（脱敏：无）';
COMMENT ON COLUMN prod_live_schedule_item.spu_id IS '上播商品SPU主键：关联标准商品主表（脱敏：无）';
COMMENT ON COLUMN prod_live_schedule_item.live_planned_price IS '直播间申报机制价(元)：须与价格台账核对一致（脱敏：无）';
COMMENT ON COLUMN prod_live_schedule_item.planned_stock_qty IS '计划上播库存数(件)：须≤当前可售库存池（脱敏：无）';
COMMENT ON COLUMN prod_live_schedule_item.handcard_selling_points IS '主播手卡核心卖点与成分口径：AI校验是否与主数据吊牌成分冲突或含直播违禁词（脱敏：无）';
COMMENT ON COLUMN prod_live_schedule_item.supplier_weekly_capacity IS '供应商提供周产能(件)：原40条明确标注：采购产能摘要来源之一（脱敏：无）';
COMMENT ON COLUMN prod_live_schedule_item.field_completion_rate IS '必填资料完成进度(%)：AI按必备字段自动统计0~100（脱敏：无）';
COMMENT ON COLUMN prod_live_schedule_item.consistency_check_json IS '与主数据一致性核对明细：记录价格、库存、成分、执行标准比对差异项（脱敏：无）';
COMMENT ON COLUMN prod_live_schedule_item.audit_status IS '直播排期准入状态：未通过禁止进入正式开播链接单（脱敏：无）';
COMMENT ON COLUMN prod_live_schedule_item.post_live_net_sold_qty IS '播后实际净成交件数：下播后导入用于爆款/热销/滞销自动分层(REQ-045)（脱敏：无）';
COMMENT ON COLUMN prod_live_schedule_item.sales_tier_label IS '播后销售分层标签：HOT_EXPLOSIVE爆款/FAST_MOVING热销/NORMAL平销/SLOW_MOVING滞销（脱敏：无）';
COMMENT ON COLUMN prod_live_schedule_item.ops_tier_confirmed IS '采购与运营分层对账确认标记：原37条自检要求：与运营确认分层一致（脱敏：无）';
COMMENT ON COLUMN prod_live_schedule_item.created_at IS '创建时间：记录首次写入时间戳(东八区)（脱敏：无）';
COMMENT ON COLUMN prod_live_schedule_item.created_by IS '创建人ID：执行创建操作的用户ID(系统任务记0)（脱敏：无）';
COMMENT ON COLUMN prod_live_schedule_item.updated_at IS '最后更新时间：记录最近一次更新时间戳（脱敏：无）';
COMMENT ON COLUMN prod_live_schedule_item.updated_by IS '最后更新人ID：最近一次修改该记录的用户ID（脱敏：无）';
COMMENT ON COLUMN prod_live_schedule_item.version IS '乐观锁版本号：并发修改控制版本号，每次更新+1（脱敏：无）';
COMMENT ON COLUMN prod_live_schedule_item.is_deleted IS '逻辑删除标记：软删除标识(false=有效, true=已归档删除)（脱敏：无）';

-- ----------------------------------------------------------------------------
-- 表 08: prod_sample_garment (样衣数字化台账主表)
-- 粒度: 一行代表一件贴有唯一样衣码的物理样衣实物
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS prod_sample_garment (
    id BIGSERIAL PRIMARY KEY,
    sample_code VARCHAR(32) NOT NULL UNIQUE,
    spu_id BIGINT DEFAULT NULL,
    temp_style_name VARCHAR(128) NOT NULL,
    supplier_id BIGINT DEFAULT NULL,
    storage_zone VARCHAR(32) NOT NULL DEFAULT '默认样衣区',
    sample_status VARCHAR(24) NOT NULL DEFAULT 'IN_LIBRARY' CHECK (sample_status IN ('IN_LIBRARY','PENDING_CONFIRM','PENDING_SHOOTING','BORROWED_LIVE','PENDING_RETURN','RETURNED_SUPPLIER','MISSING_NOT_FOUND','DAMAGED','LOST')),
    current_holder_id BIGINT DEFAULT NULL,
    expected_return_at TIMESTAMPTZ DEFAULT NULL,
    abnormal_detected_at TIMESTAMPTZ DEFAULT NULL,
    abnormal_follow_note VARCHAR(512) DEFAULT NULL,
    escalated_to_head BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    created_by BIGINT NOT NULL DEFAULT 0,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_by BIGINT NOT NULL DEFAULT 0,
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    is_deleted BOOLEAN NOT NULL DEFAULT FALSE,
    CONSTRAINT fk_prod_sample_garment_spu_id FOREIGN KEY (spu_id) REFERENCES prod_spu_master(id) ON UPDATE RESTRICT ON DELETE RESTRICT,
    CONSTRAINT fk_prod_sample_garment_supplier_id FOREIGN KEY (supplier_id) REFERENCES sup_supplier_profile(id) ON UPDATE RESTRICT ON DELETE RESTRICT
);
COMMENT ON TABLE prod_sample_garment IS '样衣数字化台账主表｜用途：管理每件实物样衣的唯一身份、存放位置、当前8种流转状态及异常跟进升级标记(REQ-018/019)';
COMMENT ON COLUMN prod_sample_garment.id IS '物理主键ID：雪花或BIGSERIAL自增唯一行标识（脱敏：无）';
COMMENT ON COLUMN prod_sample_garment.sample_code IS '样衣唯一条码/二维码：物理吊牌贴码(如SMP-202612-0088-1)（脱敏：无）';
COMMENT ON COLUMN prod_sample_garment.spu_id IS '关联标准商品SPU_ID：已立项款关联主数据，海选未立项样衣可暂空（脱敏：无）';
COMMENT ON COLUMN prod_sample_garment.temp_style_name IS '样衣款名与颜色尺码描述：兼容未立项选品样衣识别(如驼色M码初版样)（脱敏：无）';
COMMENT ON COLUMN prod_sample_garment.supplier_id IS '送样供应商ID：用于后续退样结账核对（脱敏：客服隐藏）';
COMMENT ON COLUMN prod_sample_garment.storage_zone IS '样衣区存放库位号：如A区-大衣挂杆03，支撑样衣区整理提醒（脱敏：无）';
COMMENT ON COLUMN prod_sample_garment.sample_status IS '样衣当前生命周期状态：完整覆盖原文全部状态词（脱敏：无）';
COMMENT ON COLUMN prod_sample_garment.current_holder_id IS '当前持有人用户ID：在库时为空，借出时指向当前责任借用人（脱敏：无）';
COMMENT ON COLUMN prod_sample_garment.expected_return_at IS '本次借出预计归还时间：超过该时间未归还自动判定为''长期未归还''（脱敏：无）';
COMMENT ON COLUMN prod_sample_garment.abnormal_detected_at IS '异常状态首次发现时间：用于计算是否超24h无人跟进触发升级商品主管（脱敏：无）';
COMMENT ON COLUMN prod_sample_garment.abnormal_follow_note IS '异常跟进处理记录：商品专员追回或核实原因的最新跟进说明（脱敏：无）';
COMMENT ON COLUMN prod_sample_garment.escalated_to_head IS '是否已逾期升级商品主管：防重复升级标记（脱敏：无）';
COMMENT ON COLUMN prod_sample_garment.created_at IS '创建时间：记录首次写入时间戳(东八区)（脱敏：无）';
COMMENT ON COLUMN prod_sample_garment.created_by IS '创建人ID：执行创建操作的用户ID(系统任务记0)（脱敏：无）';
COMMENT ON COLUMN prod_sample_garment.updated_at IS '最后更新时间：记录最近一次更新时间戳（脱敏：无）';
COMMENT ON COLUMN prod_sample_garment.updated_by IS '最后更新人ID：最近一次修改该记录的用户ID（脱敏：无）';
COMMENT ON COLUMN prod_sample_garment.version IS '乐观锁版本号：并发修改控制版本号，每次更新+1（脱敏：无）';
COMMENT ON COLUMN prod_sample_garment.is_deleted IS '逻辑删除标记：软删除标识(false=有效, true=已归档删除)（脱敏：无）';

-- ----------------------------------------------------------------------------
-- 表 09: prod_sample_loan_log (样衣借出归还与状态流转流水表)
-- 粒度: 一行代表对某件样衣执行的一次状态变更动作记录
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS prod_sample_loan_log (
    id BIGSERIAL PRIMARY KEY,
    sample_id BIGINT NOT NULL,
    action_type VARCHAR(24) NOT NULL CHECK (action_type IN ('INBOUND','BORROW','REMIND','RETURN','REPORT_DAMAGE','FOLLOW','RETURN_SUPPLIER')),
    borrower_user_id BIGINT NOT NULL,
    loan_purpose VARCHAR(24) DEFAULT NULL,
    from_status VARCHAR(24) NOT NULL,
    to_status VARCHAR(24) NOT NULL,
    condition_remark VARCHAR(512) NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    created_by BIGINT NOT NULL DEFAULT 0,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_by BIGINT NOT NULL DEFAULT 0,
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    is_deleted BOOLEAN NOT NULL DEFAULT FALSE,
    CONSTRAINT fk_prod_sample_loan_log_sample_id FOREIGN KEY (sample_id) REFERENCES prod_sample_garment(id) ON UPDATE RESTRICT ON DELETE RESTRICT
);
COMMENT ON TABLE prod_sample_loan_log IS '样衣借出归还与状态流转流水表｜用途：不可篡改地完整记录每一次样衣借出、催还、归还完好核验及报损流水(REQ-018)';
COMMENT ON COLUMN prod_sample_loan_log.id IS '物理主键ID：雪花或BIGSERIAL自增唯一行标识（脱敏：无）';
COMMENT ON COLUMN prod_sample_loan_log.sample_id IS '关联样衣主键ID：指向样衣主表（脱敏：无）';
COMMENT ON COLUMN prod_sample_loan_log.action_type IS '借还流转动作类型：INBOUND入库/BORROW借出/REMIND催还/RETURN归还/REPORT_DAMAGE报损丢失/FOLLOW跟进（脱敏：无）';
COMMENT ON COLUMN prod_sample_loan_log.borrower_user_id IS '借用或交接责任人ID：本次动作涉及的持有人（脱敏：无）';
COMMENT ON COLUMN prod_sample_loan_log.loan_purpose IS '借样用途：SHOOTING视觉拍摄/LIVE直播间展示/SELECTION选品会/FITTING版型核对（脱敏：无）';
COMMENT ON COLUMN prod_sample_loan_log.from_status IS '动作前状态：流转前样衣状态快照（脱敏：无）';
COMMENT ON COLUMN prod_sample_loan_log.to_status IS '动作后状态：流转后样衣状态快照（脱敏：无）';
COMMENT ON COLUMN prod_sample_loan_log.condition_remark IS '实物完好度与交接备注：归还时核验有无粉底污渍、抽丝损坏说明（脱敏：无）';
COMMENT ON COLUMN prod_sample_loan_log.created_at IS '创建时间：记录首次写入时间戳(东八区)（脱敏：无）';
COMMENT ON COLUMN prod_sample_loan_log.created_by IS '创建人ID：执行创建操作的用户ID(系统任务记0)（脱敏：无）';
COMMENT ON COLUMN prod_sample_loan_log.updated_at IS '最后更新时间：记录最近一次更新时间戳（脱敏：无）';
COMMENT ON COLUMN prod_sample_loan_log.updated_by IS '最后更新人ID：最近一次修改该记录的用户ID（脱敏：无）';
COMMENT ON COLUMN prod_sample_loan_log.version IS '乐观锁版本号：并发修改控制版本号，每次更新+1（脱敏：无）';
COMMENT ON COLUMN prod_sample_loan_log.is_deleted IS '逻辑删除标记：软删除标识(false=有效, true=已归档删除)（脱敏：无）';

-- ----------------------------------------------------------------------------
-- 表 10: vis_asset_package (商品视觉素材齐套与AI白底图保真记录表)
-- 粒度: 一行代表一个SPU当前最新版本的视觉素材齐套包及白底图审核档案
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS vis_asset_package (
    id BIGSERIAL PRIMARY KEY,
    spu_id BIGINT NOT NULL,
    spu_code VARCHAR(32) NOT NULL,
    package_version INTEGER NOT NULL DEFAULT 1 CHECK (package_version >= 1),
    is_current BOOLEAN NOT NULL DEFAULT TRUE,
    raw_archive_urls_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    raw_sha256_hash VARCHAR(64) DEFAULT NULL,
    main_1x1_urls_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    main_3x4_urls_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    white_bg_urls_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    skc_color_imgs_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    detail_slices_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    white_bg_route_mode VARCHAR(24) NOT NULL DEFAULT 'PENDING' CHECK (white_bg_route_mode IN ('PENDING','AI_BATCH','MANUAL_DESIGNER')),
    lighting_benchmark_json JSONB NOT NULL DEFAULT '{"max_delta_e":2.5}'::jsonb,
    measured_delta_e NUMERIC(5,2) DEFAULT NULL CHECK (measured_delta_e IS NULL OR measured_delta_e >= 0),
    texture_ssim_score NUMERIC(5,4) DEFAULT NULL CHECK (texture_ssim_score IS NULL OR texture_ssim_score BETWEEN 0 AND 1),
    color_audit_status VARCHAR(24) NOT NULL DEFAULT 'UNAUDITED' CHECK (color_audit_status IN ('UNAUDITED','APPROVED','REJECTED_RED_ALERT')),
    package_complete_status VARCHAR(16) NOT NULL DEFAULT 'INCOMPLETE' CHECK (package_complete_status IN ('INCOMPLETE','COMPLETE')),
    image_feature_embedding JSONB DEFAULT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    created_by BIGINT NOT NULL DEFAULT 0,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_by BIGINT NOT NULL DEFAULT 0,
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    is_deleted BOOLEAN NOT NULL DEFAULT FALSE,
    CONSTRAINT uk_vis_pkg_spu_ver UNIQUE (spu_id, package_version),
    CONSTRAINT fk_vis_asset_package_spu_id FOREIGN KEY (spu_id) REFERENCES prod_spu_master(id) ON UPDATE RESTRICT ON DELETE RESTRICT
);
COMMENT ON TABLE vis_asset_package IS '商品视觉素材齐套与AI白底图保真记录表｜用途：管理单款五槽位视觉素材齐套包、实拍原图只读哈希留档、白底图AI/人工分流及色差ΔE/纹理保真审核(REQ-020~023/054)';
COMMENT ON COLUMN vis_asset_package.id IS '物理主键ID：雪花或BIGSERIAL自增唯一行标识（脱敏：无）';
COMMENT ON COLUMN vis_asset_package.spu_id IS '关联商品SPU主键：指向标准商品主数据（脱敏：无）';
COMMENT ON COLUMN vis_asset_package.spu_code IS '冗余标准货号：对应云端素材目录货号名（脱敏：无）';
COMMENT ON COLUMN vis_asset_package.package_version IS '素材包版本号：从1递增，重拍换图生成新版本保留原图历史（脱敏：无）';
COMMENT ON COLUMN vis_asset_package.is_current IS '是否为当前生效版本：同一SPU仅一行is_current=TRUE（脱敏：无）';
COMMENT ON COLUMN vis_asset_package.raw_archive_urls_json IS '实拍原图保险库URL列表：原28条前提：只读归档原始拍摄底片，严禁覆盖（脱敏：无）';
COMMENT ON COLUMN vis_asset_package.raw_sha256_hash IS '实拍原图文件哈希摘要：校验后续白底图确系基于该原图处理、防篡改（脱敏：无）';
COMMENT ON COLUMN vis_asset_package.main_1x1_urls_json IS '1:1正方形主图列表：天猫/小红书/抖音商品卡通用1:1主图（脱敏：无）';
COMMENT ON COLUMN vis_asset_package.main_3x4_urls_json IS '3:4竖版主图列表：抖音/视频号/天猫竖图规范3:4主图（脱敏：无）';
COMMENT ON COLUMN vis_asset_package.white_bg_urls_json IS '纯白底图多尺寸成品包：含800x800及800x1200纯白底#FFFFFF成品图（脱敏：无）';
COMMENT ON COLUMN vis_asset_package.skc_color_imgs_json IS 'SKC规格颜色图映射字典：键为skc_color_code，值为对应颜色服装图URL（脱敏：无）';
COMMENT ON COLUMN vis_asset_package.detail_slices_json IS '详情页切片有序数组：按展示顺序排列的详情页切片URL与尺码表切片标记（脱敏：无）';
COMMENT ON COLUMN vis_asset_package.white_bg_route_mode IS '白底图处理分流通道：原31条：常规款走AI_BATCH(80%)，非常规款转MANUAL_DESIGNER(20%)（脱敏：无）';
COMMENT ON COLUMN vis_asset_package.lighting_benchmark_json IS '适用光影基准参数快照：记录审核该款时资深设计师设定的色温、明度与最大允许ΔE阈值（脱敏：无）';
COMMENT ON COLUMN vis_asset_package.measured_delta_e IS '实测原图vs成品主体色差ΔE：CIELAB量化色差值，>基准阈值禁止自动放行（脱敏：无）';
COMMENT ON COLUMN vis_asset_package.texture_ssim_score IS '面料纹理结构保真度SSIM：原30条严禁重绘面料纹理：对比高频纹理层相似度0~1（脱敏：无）';
COMMENT ON COLUMN vis_asset_package.color_audit_status IS '设计师色差与纹理保真审核状态：UNAUDITED/APPROVED/REJECTED_RED_ALERT(超基准或重绘触发CHK-032)（脱敏：无）';
COMMENT ON COLUMN vis_asset_package.package_complete_status IS '五槽位素材齐套状态：COMPLETE已齐套/INCOMPLETE缺项不可上架（脱敏：无）';
COMMENT ON COLUMN vis_asset_package.image_feature_embedding IS '主图与细节视觉特征向量JSON：供客服局部图AI以图搜款(REQ-054)快速相似度检索(生产环境可映射pgvector vector(512))（脱敏：无）';
COMMENT ON COLUMN vis_asset_package.created_at IS '创建时间：记录首次写入时间戳(东八区)（脱敏：无）';
COMMENT ON COLUMN vis_asset_package.created_by IS '创建人ID：执行创建操作的用户ID(系统任务记0)（脱敏：无）';
COMMENT ON COLUMN vis_asset_package.updated_at IS '最后更新时间：记录最近一次更新时间戳（脱敏：无）';
COMMENT ON COLUMN vis_asset_package.updated_by IS '最后更新人ID：最近一次修改该记录的用户ID（脱敏：无）';
COMMENT ON COLUMN vis_asset_package.version IS '乐观锁版本号：并发修改控制版本号，每次更新+1（脱敏：无）';
COMMENT ON COLUMN vis_asset_package.is_deleted IS '逻辑删除标记：软删除标识(false=有效, true=已归档删除)（脱敏：无）';

-- ----------------------------------------------------------------------------
-- 表 11: ops_channel_listing (四渠道上架草稿、12项属性核对与前置视觉质检记录表)
-- 粒度: 一行代表某一SPU在某一个具体电商渠道店铺中的上架链接/草稿实例
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS ops_channel_listing (
    id BIGSERIAL PRIMARY KEY,
    spu_id BIGINT NOT NULL,
    spu_code VARCHAR(32) NOT NULL,
    asset_package_id BIGINT NOT NULL,
    channel_code VARCHAR(20) NOT NULL CHECK (channel_code IN ('DOUYIN','TMALL','WECHAT_VIDEO','XIAOHONGSHU')),
    shop_code VARCHAR(32) NOT NULL DEFAULT 'MAIN_FLAGSHIP',
    channel_title VARCHAR(256) NOT NULL,
    pit_mapping_payload_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    attr_12_check_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    attr_check_status VARCHAR(16) NOT NULL DEFAULT 'PENDING' CHECK (attr_check_status IN ('PENDING','PASS','INTERCEPTED')),
    visual_4_precheck_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    visual_precheck_status VARCHAR(16) NOT NULL DEFAULT 'PENDING' CHECK (visual_precheck_status IN ('PENDING','PASS','INTERCEPTED')),
    platform_item_id VARCHAR(64) DEFAULT NULL,
    platform_item_url VARCHAR(512) DEFAULT NULL,
    online_patrol_snapshot_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    listing_status VARCHAR(24) NOT NULL DEFAULT 'DRAFT' CHECK (listing_status IN ('DRAFT','AI_CHECKING','INTERCEPTED','READY_TO_PUBLISH','PUBLISHED','OFFLINE_RECTIFYING')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    created_by BIGINT NOT NULL DEFAULT 0,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_by BIGINT NOT NULL DEFAULT 0,
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    is_deleted BOOLEAN NOT NULL DEFAULT FALSE,
    CONSTRAINT uk_listing_spu_channel UNIQUE (spu_id, channel_code, shop_code),
    CONSTRAINT fk_ops_channel_listing_spu_id FOREIGN KEY (spu_id) REFERENCES prod_spu_master(id) ON UPDATE RESTRICT ON DELETE RESTRICT,
    CONSTRAINT fk_ops_channel_listing_asset_package_id FOREIGN KEY (asset_package_id) REFERENCES vis_asset_package(id) ON UPDATE RESTRICT ON DELETE RESTRICT
);
COMMENT ON TABLE ops_channel_listing IS '四渠道上架草稿、12项属性核对与前置视觉质检记录表｜用途：承载抖音/天猫/视频号/小红书四渠道上架草稿、12项整链接属性核对、4项前置视觉质检、异常硬拦截与坑位回填链接映射(REQ-024/025/027~030/034/035)';
COMMENT ON COLUMN ops_channel_listing.id IS '物理主键ID：雪花或BIGSERIAL自增唯一行标识（脱敏：无）';
COMMENT ON COLUMN ops_channel_listing.spu_id IS '关联商品SPU主键：指向标准商品主表（脱敏：无）';
COMMENT ON COLUMN ops_channel_listing.spu_code IS '冗余标准货号：便于按货号检索四渠道铺货状态（脱敏：无）';
COMMENT ON COLUMN ops_channel_listing.asset_package_id IS '引用视觉素材齐套包ID：锁定上架使用的过审素材包版本（脱敏：无）';
COMMENT ON COLUMN ops_channel_listing.channel_code IS '目标电商平台渠道：严格对应原文四渠道：抖音/天猫/视频号/小红书（脱敏：无）';
COMMENT ON COLUMN ops_channel_listing.shop_code IS '店铺编码：兼容同平台多店铺矩阵扩展(默认主旗舰店)（脱敏：无）';
COMMENT ON COLUMN ops_channel_listing.channel_title IS '渠道发布商品标题：按平台字数规范适配后的商品标题（脱敏：无）';
COMMENT ON COLUMN ops_channel_listing.pit_mapping_payload_json IS '平台坑位回填与类目属性全量草稿：记录类目ID、SKU映射、主图第1~5坑位URL、发货模板ID等完整回填结构（脱敏：无）';
COMMENT ON COLUMN ops_channel_listing.attr_12_check_json IS '整链接12项属性逐项核对结果：记录类目/SKU-SKC/颜色/尺码/编码/价格/成分/尺码推荐/质检报告/报关单/发货时间/发货模板12项通过与缺失明细（脱敏：无）';
COMMENT ON COLUMN ops_channel_listing.attr_check_status IS '整链接属性核对结论：PENDING待核/PASS通过/INTERCEPTED缺失不符拦截(触发CHK-003)（脱敏：无）';
COMMENT ON COLUMN ops_channel_listing.visual_4_precheck_json IS '前置4项AI视觉质检报告：记录色号一致性、页面违禁词、SKU与规格颜色图匹配、尺寸合规裁剪4项检测明细与OCR画框坐标（脱敏：无）';
COMMENT ON COLUMN ops_channel_listing.visual_precheck_status IS '前置视觉质检结论：PENDING待检/PASS四项全过/INTERCEPTED异常拦截(触发CHK-025)（脱敏：无）';
COMMENT ON COLUMN ops_channel_listing.platform_item_id IS '电商平台线上商品链接ID：正式上架后回填的淘宝num_iid/抖音product_id等（脱敏：无）';
COMMENT ON COLUMN ops_channel_listing.platform_item_url IS '线上商品详情页跳转URL：供首页海报链接核对与日常巡店扫描访问（脱敏：无）';
COMMENT ON COLUMN ops_channel_listing.online_patrol_snapshot_json IS '最近一次线上巡店比对快照：记录主图牛皮癣、尺码表、展示价、详情吊牌成分、违规词最近巡检时间与结果（脱敏：无）';
COMMENT ON COLUMN ops_channel_listing.listing_status IS '渠道上架生命周期状态：DRAFT/AI_CHECKING/INTERCEPTED/READY_TO_PUBLISH/PUBLISHED/OFFLINE_RECTIFYING（脱敏：无）';
COMMENT ON COLUMN ops_channel_listing.created_at IS '创建时间：记录首次写入时间戳(东八区)（脱敏：无）';
COMMENT ON COLUMN ops_channel_listing.created_by IS '创建人ID：执行创建操作的用户ID(系统任务记0)（脱敏：无）';
COMMENT ON COLUMN ops_channel_listing.updated_at IS '最后更新时间：记录最近一次更新时间戳（脱敏：无）';
COMMENT ON COLUMN ops_channel_listing.updated_by IS '最后更新人ID：最近一次修改该记录的用户ID（脱敏：无）';
COMMENT ON COLUMN ops_channel_listing.version IS '乐观锁版本号：并发修改控制版本号，每次更新+1（脱敏：无）';
COMMENT ON COLUMN ops_channel_listing.is_deleted IS '逻辑删除标记：软删除标识(false=有效, true=已归档删除)（脱敏：无）';

-- ----------------------------------------------------------------------------
-- 表 12: ops_channel_inventory_snap (多渠道可售库存计算与店铺健康预警快照表)
-- 粒度: 一行代表一个SKU在最新计算批次下的全渠道库存池、各渠道分配及店铺运营风控快照
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS ops_channel_inventory_snap (
    id BIGSERIAL PRIMARY KEY,
    sku_id BIGINT NOT NULL UNIQUE,
    sku_code VARCHAR(48) NOT NULL UNIQUE,
    spu_code VARCHAR(32) NOT NULL,
    po_unarrived_qty INTEGER NOT NULL DEFAULT 0 CHECK (po_unarrived_qty >= 0),
    new_inbound_total_qty INTEGER NOT NULL DEFAULT 0 CHECK (new_inbound_total_qty >= 0),
    shipped_order_qty INTEGER NOT NULL DEFAULT 0 CHECK (shipped_order_qty >= 0),
    unshipped_valid_order_qty INTEGER NOT NULL DEFAULT 0 CHECK (unshipped_valid_order_qty >= 0),
    return_in_transit_qty INTEGER NOT NULL DEFAULT 0 CHECK (return_in_transit_qty >= 0),
    return_in_warehouse_qty INTEGER NOT NULL DEFAULT 0 CHECK (return_in_warehouse_qty >= 0),
    defect_frozen_qty INTEGER NOT NULL DEFAULT 0 CHECK (defect_frozen_qty >= 0),
    applied_formula_desc VARCHAR(256) NOT NULL DEFAULT '',
    raw_sellable_pool_qty INTEGER NOT NULL DEFAULT 0,
    channel_sellable_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    overdue_order_buckets_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    uv_7d_change_pct NUMERIC(7,2) DEFAULT NULL,
    cvr_7d_change_pct NUMERIC(7,2) DEFAULT NULL,
    refund_rate_7d NUMERIC(6,2) DEFAULT NULL CHECK (refund_rate_7d IS NULL OR refund_rate_7d BETWEEN 0 AND 100),
    return_rate_7d NUMERIC(6,2) DEFAULT NULL CHECK (return_rate_7d IS NULL OR return_rate_7d BETWEEN 0 AND 100),
    promo_recalc_snapshot_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    abnormal_stock_report_status VARCHAR(24) NOT NULL DEFAULT 'NORMAL' CHECK (abnormal_stock_report_status IN ('NORMAL','NEED_REPORT','REPORTED','UNREPORTED_ALERT')),
    last_calc_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    created_by BIGINT NOT NULL DEFAULT 0,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_by BIGINT NOT NULL DEFAULT 0,
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    is_deleted BOOLEAN NOT NULL DEFAULT FALSE,
    CONSTRAINT fk_ops_channel_inventory_snap_sku_id FOREIGN KEY (sku_id) REFERENCES prod_sku_master(id) ON UPDATE RESTRICT ON DELETE RESTRICT
);
COMMENT ON TABLE ops_channel_inventory_snap IS '多渠道可售库存计算与店铺健康预警快照表｜用途：存储运营与采购同源共用的三类货态四渠道可售库存计算因子、待发订单四档超时计数、流量波动、退货率、促销券后价复算及异常库存总经理报备状态(REQ-031/036~041/053)';
COMMENT ON COLUMN ops_channel_inventory_snap.id IS '物理主键ID：雪花或BIGSERIAL自增唯一行标识（脱敏：无）';
COMMENT ON COLUMN ops_channel_inventory_snap.sku_id IS '关联SKU主键ID：指向标准SKU表(1:1最新实时态势)（脱敏：无）';
COMMENT ON COLUMN ops_channel_inventory_snap.sku_code IS '冗余SKU编码：高频按SKU编码检索与导入对齐（脱敏：无）';
COMMENT ON COLUMN ops_channel_inventory_snap.spu_code IS '冗余货号SPU编码：支持按款聚合库存、流量与退货率（脱敏：无）';
COMMENT ON COLUMN ops_channel_inventory_snap.po_unarrived_qty IS '采购已审在途数量(件)：公式1因子：已审采购单未入库净量（脱敏：无）';
COMMENT ON COLUMN ops_channel_inventory_snap.new_inbound_total_qty IS '新品累计入库良品数(件)：公式2因子：新品累计仓库入库良品数（脱敏：无）';
COMMENT ON COLUMN ops_channel_inventory_snap.shipped_order_qty IS '累计已发货订单件数(件)：公式2扣减项：已揽收发货件数（脱敏：无）';
COMMENT ON COLUMN ops_channel_inventory_snap.unshipped_valid_order_qty IS '当前未发有效订单件数(件)：三套公式公共扣减项：已支付/有效未取消待发订单量（脱敏：无）';
COMMENT ON COLUMN ops_channel_inventory_snap.return_in_transit_qty IS '老品销退在途件数(件)：公式3因子：买家退货已填单寄出在途量（脱敏：无）';
COMMENT ON COLUMN ops_channel_inventory_snap.return_in_warehouse_qty IS '老品销退在仓良品数(件)：公式3因子：销退已入仓质检合格可二次上架量（脱敏：无）';
COMMENT ON COLUMN ops_channel_inventory_snap.defect_frozen_qty IS '次品仓冻结不可售库存(件)：次品及盘亏待核查冻结量，用于异常库存波动监控（脱敏：无）';
COMMENT ON COLUMN ops_channel_inventory_snap.applied_formula_desc IS '本次命中公式与代入表达式快照：供运营随时点击''抽算几款核对口径''(原4条自检要点)（脱敏：无）';
COMMENT ON COLUMN ops_channel_inventory_snap.raw_sellable_pool_qty IS '公式原始计算账面净可售池(件)：允许为负值以暴露欠货超卖缺口（脱敏：无）';
COMMENT ON COLUMN ops_channel_inventory_snap.channel_sellable_json IS '四渠道对外可售库存分配明细：负值截断为0后的抖音/天猫/视频号/小红书各渠道可售库存（脱敏：无）';
COMMENT ON COLUMN ops_channel_inventory_snap.overdue_order_buckets_json IS '待发订单四档超时临期统计：记录24H/48H/3天/7天四档待发总数与临期预警单数(REQ-038)（脱敏：无）';
COMMENT ON COLUMN ops_channel_inventory_snap.uv_7d_change_pct IS '近7日均访客波动率(%)：用于流量异常涨跌预警CHK-009(REQ-040)（脱敏：无）';
COMMENT ON COLUMN ops_channel_inventory_snap.cvr_7d_change_pct IS '支付转化率相对波动率(%)：用于转化异常预警CHK-009（脱敏：无）';
COMMENT ON COLUMN ops_channel_inventory_snap.refund_rate_7d IS '近7日综合退款率(%)：用于退款退货超阈值预警CHK-010(REQ-041)（脱敏：无）';
COMMENT ON COLUMN ops_channel_inventory_snap.return_rate_7d IS '近7日发货后退货率(%)：超过品类阈值(如55%)触发三方联合复盘与批次核查（脱敏：无）';
COMMENT ON COLUMN ops_channel_inventory_snap.promo_recalc_snapshot_json IS '当前生效促销券后价复算与到期时间：记录满减+券复算价、宣传价及活动end_at(REQ-031)（脱敏：无）';
COMMENT ON COLUMN ops_channel_inventory_snap.abnormal_stock_report_status IS '异常库存总经理报备状态：NORMAL正常/NEED_REPORT待报备/REPORTED已主动报备/UNREPORTED_ALERT未报备已触发CHK-048（脱敏：无）';
COMMENT ON COLUMN ops_channel_inventory_snap.last_calc_at IS '最近一次重算完成时间：前端展示数据新鲜度时间戳（脱敏：无）';
COMMENT ON COLUMN ops_channel_inventory_snap.created_at IS '创建时间：记录首次写入时间戳(东八区)（脱敏：无）';
COMMENT ON COLUMN ops_channel_inventory_snap.created_by IS '创建人ID：执行创建操作的用户ID(系统任务记0)（脱敏：无）';
COMMENT ON COLUMN ops_channel_inventory_snap.updated_at IS '最后更新时间：记录最近一次更新时间戳（脱敏：无）';
COMMENT ON COLUMN ops_channel_inventory_snap.updated_by IS '最后更新人ID：最近一次修改该记录的用户ID（脱敏：无）';
COMMENT ON COLUMN ops_channel_inventory_snap.version IS '乐观锁版本号：并发修改控制版本号，每次更新+1（脱敏：无）';
COMMENT ON COLUMN ops_channel_inventory_snap.is_deleted IS '逻辑删除标记：软删除标识(false=有效, true=已归档删除)（脱敏：无）';

-- ----------------------------------------------------------------------------
-- 表 13: ops_review_competitor_insight (爆款评价买家秀聚类与五大竞品对标洞察表)
-- 粒度: 一行代表某一统计周期内针对单款或全店生成的一份评价聚类/竞品对标结构化洞察记录
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS ops_review_competitor_insight (
    id BIGSERIAL PRIMARY KEY,
    insight_type VARCHAR(32) NOT NULL CHECK (insight_type IN ('SELF_REVIEW_LOOK','COMPETITOR_EVAL_BENCH','COMPETITOR_PERIOD_REPORT')),
    period_code VARCHAR(20) NOT NULL,
    target_key VARCHAR(64) NOT NULL,
    channels_covered_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    selling_points_and_looks_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    benchmark_diff_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    ai_action_advice TEXT NOT NULL DEFAULT '',
    publish_status VARCHAR(16) NOT NULL DEFAULT 'DRAFT' CHECK (publish_status IN ('DRAFT','PUBLISHED')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    created_by BIGINT NOT NULL DEFAULT 0,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_by BIGINT NOT NULL DEFAULT 0,
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    is_deleted BOOLEAN NOT NULL DEFAULT FALSE,
    CONSTRAINT uk_insight_type_period_spu UNIQUE (insight_type, period_code, target_key)
);
COMMENT ON TABLE ops_review_competitor_insight IS '爆款评价买家秀聚类与五大竞品对标洞察表｜用途：存储我方三/四渠道爆款评价卖点与穿搭买家秀提炼结果，以及与5家标杆女装竞品的价格/销量/活动/差评对标报告(REQ-007/032/033)';
COMMENT ON COLUMN ops_review_competitor_insight.id IS '物理主键ID：雪花或BIGSERIAL自增唯一行标识（脱敏：无）';
COMMENT ON COLUMN ops_review_competitor_insight.insight_type IS '洞察报告类型：SELF_REVIEW_LOOK我方爆款评价晒图/COMPETITOR_EVAL_BENCH竞品评价对标/COMPETITOR_PERIOD_REPORT五大竞品周月报（脱敏：无）';
COMMENT ON COLUMN ops_review_competitor_insight.period_code IS '统计周期标识：如2026-12-24、2026-W51或2026-12（脱敏：无）';
COMMENT ON COLUMN ops_review_competitor_insight.target_key IS '分析对象标识：单款填spu_code，全店5大竞品汇总填''FIVE_COMPETITORS''（脱敏：无）';
COMMENT ON COLUMN ops_review_competitor_insight.channels_covered_json IS '覆盖渠道或竞品旗舰店清单：如[''DOUYIN'',''TMALL'',''WECHAT_VIDEO'']或[''JNBY官方旗舰店'',''AP官方旗舰店'',''致知服饰旗舰店'',''麦檬官方旗舰店'',''moco官方旗舰店'']（脱敏：无）';
COMMENT ON COLUMN ops_review_competitor_insight.selling_points_and_looks_json IS '提炼卖点痛点与脱敏穿搭晒图：记录聚类卖点标签、提及频次、原文摘录与打码后的买家秀OSS地址（脱敏：买家昵称首尾掩码、人脸及隐私信息已脱敏）';
COMMENT ON COLUMN ops_review_competitor_insight.benchmark_diff_json IS '竞品价格销量活动与差评对标矩阵：记录各竞品价格带、活动机制及我方独有集中差评主题数据（脱敏：无）';
COMMENT ON COLUMN ops_review_competitor_insight.ai_action_advice IS 'AI生成应对建议与复盘机会点：带''AI生成待复核''标签的运营/选品应对策略文本（脱敏：无）';
COMMENT ON COLUMN ops_review_competitor_insight.publish_status IS '审阅发布状态：DRAFT草稿/PUBLISHED已审核推送驾驶舱（脱敏：无）';
COMMENT ON COLUMN ops_review_competitor_insight.created_at IS '创建时间：记录首次写入时间戳(东八区)（脱敏：无）';
COMMENT ON COLUMN ops_review_competitor_insight.created_by IS '创建人ID：执行创建操作的用户ID(系统任务记0)（脱敏：无）';
COMMENT ON COLUMN ops_review_competitor_insight.updated_at IS '最后更新时间：记录最近一次更新时间戳（脱敏：无）';
COMMENT ON COLUMN ops_review_competitor_insight.updated_by IS '最后更新人ID：最近一次修改该记录的用户ID（脱敏：无）';
COMMENT ON COLUMN ops_review_competitor_insight.version IS '乐观锁版本号：并发修改控制版本号，每次更新+1（脱敏：无）';
COMMENT ON COLUMN ops_review_competitor_insight.is_deleted IS '逻辑删除标记：软删除标识(false=有效, true=已归档删除)（脱敏：无）';

-- ----------------------------------------------------------------------------
-- 表 14: ops_report_and_knowledge (销售与投放经营汇总、工作进度汇报及组内知识中台表)
-- 粒度: 一行代表一份周期经营/工作进度报表或一条可检索复用的组内知识/提示词资产
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS ops_report_and_knowledge (
    id BIGSERIAL PRIMARY KEY,
    record_code VARCHAR(40) NOT NULL UNIQUE,
    record_category VARCHAR(28) NOT NULL CHECK (record_category IN ('SALES_SUMMARY','AD_ROI_REPORT','WORK_PROGRESS','KNOWLEDGE_SOP','WEEKLY_NEW_SELLING_PT','AI_PROMPT_TEMPLATE')),
    period_type VARCHAR(16) NOT NULL DEFAULT 'WEEKLY' CHECK (period_type IN ('DAILY','WEEKLY','MONTHLY','EVERGREEN')),
    period_code VARCHAR(20) NOT NULL DEFAULT '',
    title VARCHAR(256) NOT NULL,
    structured_metrics_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    content_markdown TEXT NOT NULL DEFAULT '',
    tags_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    owner_user_id BIGINT NOT NULL,
    reuse_count INTEGER NOT NULL DEFAULT 0 CHECK (reuse_count >= 0),
    status VARCHAR(24) NOT NULL DEFAULT 'DRAFT' CHECK (status IN ('DRAFT','SUBMITTED','ABNORMAL_UNEXPLAINED','PUBLISHED')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    created_by BIGINT NOT NULL DEFAULT 0,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_by BIGINT NOT NULL DEFAULT 0,
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    is_deleted BOOLEAN NOT NULL DEFAULT FALSE
);
COMMENT ON TABLE ops_report_and_knowledge IS '销售与投放经营汇总、工作进度汇报及组内知识中台表｜用途：统一承载销售日报周月报(REQ-006)、四渠道投放ROI漏斗周报(REQ-008)、组员周月工作进度汇报(REQ-043)及运营组内知识中台条目(REQ-044)';
COMMENT ON COLUMN ops_report_and_knowledge.id IS '物理主键ID：雪花或BIGSERIAL自增唯一行标识（脱敏：无）';
COMMENT ON COLUMN ops_report_and_knowledge.record_code IS '单据或知识条目唯一编号：如REP-SALES-20261224或KNW-SOP-0018（脱敏：无）';
COMMENT ON COLUMN ops_report_and_knowledge.record_category IS '业务类别枚举：区分销售汇总/投放ROI汇总/工作进度汇报/复盘方法论/每周新品卖点/AI提示词模板（脱敏：无）';
COMMENT ON COLUMN ops_report_and_knowledge.period_type IS '统计周期粒度：DAILY日/WEEKLY周/MONTHLY月/EVERGREEN常青知识（脱敏：无）';
COMMENT ON COLUMN ops_report_and_knowledge.period_code IS '周期编码：如2026-12-24、2026-W51、2026-12；知识条目填创建周（脱敏：无）';
COMMENT ON COLUMN ops_report_and_knowledge.title IS '报表或知识条目标题：支持全文检索的清晰标题（脱敏：无）';
COMMENT ON COLUMN ops_report_and_knowledge.structured_metrics_json IS '结构化汇总数据负载：销售报表存各渠道目标/净销/完成度/缺口；投放报表存千川/直通车/引力魔方/视频号消耗/ROI/目标/CTR/CVR；进度汇报存计划项与未完成原因（脱敏：对非授权基层岗按权限过滤全店毛利总额）';
COMMENT ON COLUMN ops_report_and_knowledge.content_markdown IS 'AI分析结论或知识/提示词正文：AI归因建议、复盘SOP步骤或可直接复制的AI提示词正文（脱敏：无）';
COMMENT ON COLUMN ops_report_and_knowledge.tags_json IS '检索分类标签数组：关联问题类型编码(如CHK-009)用于校验高频问题是否已沉淀知识(REQ-044)（脱敏：无）';
COMMENT ON COLUMN ops_report_and_knowledge.owner_user_id IS '汇报责任人或沉淀作者ID：关联组员或运营主管（脱敏：无）';
COMMENT ON COLUMN ops_report_and_knowledge.reuse_count IS '知识/提示词被团队复制复用次数：衡量组内中台沉淀有效性的活跃指标（脱敏：无）';
COMMENT ON COLUMN ops_report_and_knowledge.status IS '单据状态：DRAFT草稿/SUBMITTED已交/ABNORMAL_UNEXPLAINED未完成无说明异常/PUBLISHED已发布（脱敏：无）';
COMMENT ON COLUMN ops_report_and_knowledge.created_at IS '创建时间：记录首次写入时间戳(东八区)（脱敏：无）';
COMMENT ON COLUMN ops_report_and_knowledge.created_by IS '创建人ID：执行创建操作的用户ID(系统任务记0)（脱敏：无）';
COMMENT ON COLUMN ops_report_and_knowledge.updated_at IS '最后更新时间：记录最近一次更新时间戳（脱敏：无）';
COMMENT ON COLUMN ops_report_and_knowledge.updated_by IS '最后更新人ID：最近一次修改该记录的用户ID（脱敏：无）';
COMMENT ON COLUMN ops_report_and_knowledge.version IS '乐观锁版本号：并发修改控制版本号，每次更新+1（脱敏：无）';
COMMENT ON COLUMN ops_report_and_knowledge.is_deleted IS '逻辑删除标记：软删除标识(false=有效, true=已归档删除)（脱敏：无）';

-- ----------------------------------------------------------------------------
-- 表 15: proc_purchase_order (采购三要素测算与采购单风控主表)
-- 粒度: 一行代表一张针对某一SPU向某一家供应商发出的采购订单主单(SKU明细存JSONB及关联出入库明细表)
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS proc_purchase_order (
    id BIGSERIAL PRIMARY KEY,
    po_no VARCHAR(32) NOT NULL UNIQUE,
    order_type VARCHAR(20) NOT NULL DEFAULT 'REORDER_CHASE' CHECK (order_type IN ('FIRST_ORDER','REORDER_CHASE')),
    spu_id BIGINT NOT NULL,
    spu_code VARCHAR(32) NOT NULL,
    supplier_id BIGINT NOT NULL,
    forecast_three_factors_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    sku_order_lines_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    ai_total_suggest_qty INTEGER NOT NULL DEFAULT 0 CHECK (ai_total_suggest_qty >= 0),
    manual_total_order_qty INTEGER NOT NULL DEFAULT 0 CHECK (manual_total_order_qty > 0),
    over_order_rate NUMERIC(8,2) NOT NULL DEFAULT 0.00,
    is_ratio_abnormal BOOLEAN NOT NULL DEFAULT FALSE,
    unit_cost_price NUMERIC(10,2) NOT NULL CHECK (unit_cost_price > 0),
    total_order_amount NUMERIC(14,2) NOT NULL DEFAULT 0.00 CHECK (total_order_amount >= 0),
    hist_price_diff_rate NUMERIC(7,2) NOT NULL DEFAULT 0.00,
    coop_mode_snapshot VARCHAR(256) NOT NULL DEFAULT '',
    capacity_verified_flag BOOLEAN NOT NULL DEFAULT FALSE,
    capacity_verify_note VARCHAR(256) NOT NULL DEFAULT '',
    promised_delivery_date DATE NOT NULL,
    latest_eta_date DATE NOT NULL,
    po_status VARCHAR(24) NOT NULL DEFAULT 'CALC_DRAFT' CHECK (po_status IN ('CALC_DRAFT','PENDING_REVIEW','RISK_INTERCEPTED','APPROVED','ORDERED','PARTIAL_INBOUND','COMPLETED','DIFF_LOCKED','CANCELLED')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    created_by BIGINT NOT NULL DEFAULT 0,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_by BIGINT NOT NULL DEFAULT 0,
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    is_deleted BOOLEAN NOT NULL DEFAULT FALSE,
    CONSTRAINT fk_proc_purchase_order_spu_id FOREIGN KEY (spu_id) REFERENCES prod_spu_master(id) ON UPDATE RESTRICT ON DELETE RESTRICT,
    CONSTRAINT fk_proc_purchase_order_supplier_id FOREIGN KEY (supplier_id) REFERENCES sup_supplier_profile(id) ON UPDATE RESTRICT ON DELETE RESTRICT
);
COMMENT ON TABLE proc_purchase_order IS '采购三要素测算与采购单风控主表｜用途：承载首单/追单的三要素AI下单测算快照、供应商产能核实确认、历史/同类比价议价记录及尺码比例/数量虚高硬拦截审批(REQ-046~050)';
COMMENT ON COLUMN proc_purchase_order.id IS '物理主键ID：雪花或BIGSERIAL自增唯一行标识（脱敏：无）';
COMMENT ON COLUMN proc_purchase_order.po_no IS '采购单号：唯一业务单号(如PO-20261224-008)（脱敏：无）';
COMMENT ON COLUMN proc_purchase_order.order_type IS '采购类型：FIRST_ORDER首单下单款/REORDER_CHASE追单翻单（脱敏：无）';
COMMENT ON COLUMN proc_purchase_order.spu_id IS '采购商品SPU主键：关联标准商品主表（脱敏：无）';
COMMENT ON COLUMN proc_purchase_order.spu_code IS '冗余商品货号：加速货号维度在途与批次追溯（脱敏：无）';
COMMENT ON COLUMN proc_purchase_order.supplier_id IS '承接供应商ID：必须为profile_status=''ACTIVE''的合规供应商（脱敏：客服岗隐藏）';
COMMENT ON COLUMN proc_purchase_order.forecast_three_factors_json IS '三要素测算与销量预估快照：完整冻结首日销量、日常日均出单、预估增长率、交期天数、扣减在仓在途库存等全部复算因子(REQ-046/047)（脱敏：无）';
COMMENT ON COLUMN proc_purchase_order.sku_order_lines_json IS '分SKU建议量与人工下单量配比明细：按每个SKU记录ai_suggest_qty、manual_qty、size_ratio_pct、hist_sales_ratio_pct（脱敏：无）';
COMMENT ON COLUMN proc_purchase_order.ai_total_suggest_qty IS 'AI三要素测算建议总采购量(件)：不可篡改的风控对标基数（脱敏：无）';
COMMENT ON COLUMN proc_purchase_order.manual_total_order_qty IS '采购专员实际填报总下单量(件)：专员提交的拟采购总件数（脱敏：无）';
COMMENT ON COLUMN proc_purchase_order.over_order_rate IS '采购单虚高超量比例(%)：(人工总量-AI建议量)/MAX(AI建议量,1)*100，>阈值(20%)硬拦截(CHK-045)（脱敏：无）';
COMMENT ON COLUMN proc_purchase_order.is_ratio_abnormal IS '尺码/颜色结构比例是否异常：单尺码占比偏离历史实销码比>10个百分点置TRUE(CHK-045)（脱敏：无）';
COMMENT ON COLUMN proc_purchase_order.unit_cost_price IS '本次含税采购单价(元)：用于历史价与同类价差异比对(CHK-044)（脱敏：严格脱敏：非授权角色接口剥离(RULE-036)）';
COMMENT ON COLUMN proc_purchase_order.total_order_amount IS '采购单含税总金额(元)：manual_total_order_qty * unit_cost_price（脱敏：严格脱敏同上）';
COMMENT ON COLUMN proc_purchase_order.hist_price_diff_rate IS '较历史/同类基准价偏差率(%)：正值表示高于基准价，超阈值触发CHK-044议价复核（脱敏：严格脱敏同上）';
COMMENT ON COLUMN proc_purchase_order.coop_mode_snapshot IS '合作与结算方式留痕：原44条要求：现结/月结/退换比例及谈判空间留痕说明（脱敏：严格脱敏同上）';
COMMENT ON COLUMN proc_purchase_order.capacity_verified_flag IS '供应商产能已人工核实确认：原40条强制要求：未勾选TRUE禁止提交采购单（脱敏：无）';
COMMENT ON COLUMN proc_purchase_order.capacity_verify_note IS '供应商产能与排产核实备注：记录工厂当前排期与产能来源核实情况（脱敏：无）';
COMMENT ON COLUMN proc_purchase_order.promised_delivery_date IS '约定大货到仓交期：货期节点提醒与超期预警基准日(REQ-015/051)（脱敏：无）';
COMMENT ON COLUMN proc_purchase_order.latest_eta_date IS '最新跟进预计到仓日：发生延期跟进回写后的最新预计到货日(保留原约定交期对比)（脱敏：无）';
COMMENT ON COLUMN proc_purchase_order.po_status IS '采购单生命周期状态：CALC_DRAFT/PENDING_REVIEW/RISK_INTERCEPTED/APPROVED/ORDERED/PARTIAL_INBOUND/COMPLETED/DIFF_LOCKED/CANCELLED（脱敏：无）';
COMMENT ON COLUMN proc_purchase_order.created_at IS '创建时间：记录首次写入时间戳(东八区)（脱敏：无）';
COMMENT ON COLUMN proc_purchase_order.created_by IS '创建人ID：执行创建操作的用户ID(系统任务记0)（脱敏：无）';
COMMENT ON COLUMN proc_purchase_order.updated_at IS '最后更新时间：记录最近一次更新时间戳（脱敏：无）';
COMMENT ON COLUMN proc_purchase_order.updated_by IS '最后更新人ID：最近一次修改该记录的用户ID（脱敏：无）';
COMMENT ON COLUMN proc_purchase_order.version IS '乐观锁版本号：并发修改控制版本号，每次更新+1（脱敏：无）';
COMMENT ON COLUMN proc_purchase_order.is_deleted IS '逻辑删除标记：软删除标识(false=有效, true=已归档删除)（脱敏：无）';

-- ----------------------------------------------------------------------------
-- 表 16: proc_purchase_inbound_diff (采购交期跟进与仓库出入库容差核对明细表)
-- 粒度: 一行代表一张采购单下某一个SKU的累计出货、入库、采退及容差核对台账
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS proc_purchase_inbound_diff (
    id BIGSERIAL PRIMARY KEY,
    po_id BIGINT NOT NULL,
    po_no VARCHAR(32) NOT NULL,
    sku_code VARCHAR(48) NOT NULL,
    ordered_qty INTEGER NOT NULL CHECK (ordered_qty > 0),
    supplier_shipped_qty INTEGER NOT NULL DEFAULT 0 CHECK (supplier_shipped_qty >= 0),
    logistics_signed_at TIMESTAMPTZ DEFAULT NULL,
    first_inbound_at TIMESTAMPTZ DEFAULT NULL,
    is_inbound_timeout BOOLEAN NOT NULL DEFAULT FALSE,
    warehouse_inbound_good_qty INTEGER NOT NULL DEFAULT 0 CHECK (warehouse_inbound_good_qty >= 0),
    purchase_return_out_qty INTEGER NOT NULL DEFAULT 0 CHECK (purchase_return_out_qty >= 0),
    net_inbound_qty INTEGER NOT NULL DEFAULT 0,
    tolerance_diff_rate NUMERIC(7,2) NOT NULL DEFAULT 0.00,
    applied_tolerance_limit_pct NUMERIC(5,2) NOT NULL DEFAULT 3.00 CHECK (applied_tolerance_limit_pct >= 0),
    reconcile_status VARCHAR(24) NOT NULL DEFAULT 'PENDING' CHECK (reconcile_status IN ('PENDING','MATCHED','SHIP_RECV_DIFF','OVER_TOLERANCE','RESOLVED')),
    follow_and_diff_remark VARCHAR(512) NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    created_by BIGINT NOT NULL DEFAULT 0,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_by BIGINT NOT NULL DEFAULT 0,
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    is_deleted BOOLEAN NOT NULL DEFAULT FALSE,
    CONSTRAINT uk_po_inbound_sku UNIQUE (po_id, sku_code),
    CONSTRAINT fk_proc_purchase_inbound_diff_po_id FOREIGN KEY (po_id) REFERENCES proc_purchase_order(id) ON UPDATE RESTRICT ON DELETE RESTRICT
);
COMMENT ON TABLE proc_purchase_inbound_diff IS '采购交期跟进与仓库出入库容差核对明细表｜用途：按采购单+SKU粒度跟踪供应商出货量偏差、物流签收后24h入库及时性及仓库净入库数与采购单容差比核对(REQ-015/051/052)';
COMMENT ON COLUMN proc_purchase_inbound_diff.id IS '物理主键ID：雪花或BIGSERIAL自增唯一行标识（脱敏：无）';
COMMENT ON COLUMN proc_purchase_inbound_diff.po_id IS '所属采购单主键ID：关联采购单主表（脱敏：无）';
COMMENT ON COLUMN proc_purchase_inbound_diff.po_no IS '冗余采购单号：加速按单号导出超容差明细清单（脱敏：无）';
COMMENT ON COLUMN proc_purchase_inbound_diff.sku_code IS '商品SKU编码：对应收发货具体规格（脱敏：无）';
COMMENT ON COLUMN proc_purchase_inbound_diff.ordered_qty IS '采购单核准下单件数：容差比对基准分母(>0)（脱敏：无）';
COMMENT ON COLUMN proc_purchase_inbound_diff.supplier_shipped_qty IS '供应商申报累计出货件数：用于计算交期出货量偏差(CHK-046)与发收差异(CHK-047)（脱敏：无）';
COMMENT ON COLUMN proc_purchase_inbound_diff.logistics_signed_at IS '仓库物流园签收时间：用于监控签收后超24h未入库的到货及时性(原42条)（脱敏：无）';
COMMENT ON COLUMN proc_purchase_inbound_diff.first_inbound_at IS '仓库完成清点上架入库时间：first_inbound_at - logistics_signed_at > 24h判定为入库超时（脱敏：无）';
COMMENT ON COLUMN proc_purchase_inbound_diff.is_inbound_timeout IS '仓库入库是否超时(>24h)：签收超24h未入库自动标TRUE列入《到货及时性清单》（脱敏：无）';
COMMENT ON COLUMN proc_purchase_inbound_diff.warehouse_inbound_good_qty IS '仓库累计实收良品入库数：WMS采购入库单良品合计（脱敏：无）';
COMMENT ON COLUMN proc_purchase_inbound_diff.purchase_return_out_qty IS '累计采购退货出库数：次品退厂或超发退回供应商出库合计（脱敏：无）';
COMMENT ON COLUMN proc_purchase_inbound_diff.net_inbound_qty IS '采购单入库净数(件)：原42/47条核心口径：warehouse_inbound_good_qty - purchase_return_out_qty（脱敏：无）';
COMMENT ON COLUMN proc_purchase_inbound_diff.tolerance_diff_rate IS '净入库较采购单容差偏差率(%)：(net_inbound_qty - ordered_qty) / ordered_qty * 100（脱敏：无）';
COMMENT ON COLUMN proc_purchase_inbound_diff.applied_tolerance_limit_pct IS '适用容差比上限(%)：事先规定容差比快照(默认3.00%)（脱敏：无）';
COMMENT ON COLUMN proc_purchase_inbound_diff.reconcile_status IS '发收与容差核对状态：PENDING待到货/MATCHED容差内一致/SHIP_RECV_DIFF发收不符/OVER_TOLERANCE超采购单容差(触发CHK-047)/RESOLVED已核查更正（脱敏：无）';
COMMENT ON COLUMN proc_purchase_inbound_diff.follow_and_diff_remark IS '催货品质反馈与差异更正说明：记录催货进展、品质抽检反馈及超容差退回/特批结算结论（脱敏：无）';
COMMENT ON COLUMN proc_purchase_inbound_diff.created_at IS '创建时间：记录首次写入时间戳(东八区)（脱敏：无）';
COMMENT ON COLUMN proc_purchase_inbound_diff.created_by IS '创建人ID：执行创建操作的用户ID(系统任务记0)（脱敏：无）';
COMMENT ON COLUMN proc_purchase_inbound_diff.updated_at IS '最后更新时间：记录最近一次更新时间戳（脱敏：无）';
COMMENT ON COLUMN proc_purchase_inbound_diff.updated_by IS '最后更新人ID：最近一次修改该记录的用户ID（脱敏：无）';
COMMENT ON COLUMN proc_purchase_inbound_diff.version IS '乐观锁版本号：并发修改控制版本号，每次更新+1（脱敏：无）';
COMMENT ON COLUMN proc_purchase_inbound_diff.is_deleted IS '逻辑删除标记：软删除标识(false=有效, true=已归档删除)（脱敏：无）';

-- ----------------------------------------------------------------------------
-- 表 17: cs_script_and_qc_review (客服产品知识话术库与次品高频款月度品控复盘表)
-- 粒度: 一行代表一条标准问答/客诉话术，或某月针对某一高频次品款生成的品控双闭环复盘记录
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS cs_script_and_qc_review (
    id BIGSERIAL PRIMARY KEY,
    entry_code VARCHAR(32) NOT NULL UNIQUE,
    entry_type VARCHAR(24) NOT NULL CHECK (entry_type IN ('PRODUCT_QA','CS_SCRIPT','QC_DEFECT_REVIEW')),
    spu_id BIGINT DEFAULT NULL,
    spu_code VARCHAR(32) DEFAULT NULL,
    issue_theme_tag VARCHAR(64) NOT NULL,
    ai_draft_text TEXT NOT NULL DEFAULT '',
    approved_standard_text TEXT DEFAULT NULL,
    review_month VARCHAR(10) DEFAULT NULL,
    defect_qty INTEGER NOT NULL DEFAULT 0 CHECK (defect_qty >= 0),
    curr_defect_rate_pct NUMERIC(6,2) DEFAULT NULL,
    prev_defect_rate_pct NUMERIC(6,2) DEFAULT NULL,
    linked_standard_script_id BIGINT DEFAULT NULL,
    warehouse_warn_no VARCHAR(32) DEFAULT NULL,
    warehouse_sign_status VARCHAR(24) NOT NULL DEFAULT 'NOT_REQUIRED' CHECK (warehouse_sign_status IN ('NOT_REQUIRED','UNSIGNED','SIGNED_EXECUTING')),
    approval_status VARCHAR(24) NOT NULL DEFAULT 'DRAFT' CHECK (approval_status IN ('DRAFT','APPROVED','REJECTED','DUAL_LOOP_OPEN','DUAL_LOOP_CLOSED')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    created_by BIGINT NOT NULL DEFAULT 0,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_by BIGINT NOT NULL DEFAULT 0,
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    is_deleted BOOLEAN NOT NULL DEFAULT FALSE,
    CONSTRAINT fk_cs_script_and_qc_review_spu_id FOREIGN KEY (spu_id) REFERENCES prod_spu_master(id) ON UPDATE RESTRICT ON DELETE RESTRICT
);
COMMENT ON TABLE cs_script_and_qc_review IS '客服产品知识话术库与次品高频款月度品控复盘表｜用途：承载商品专业问答(REQ-014)、周度AI迭代经审客诉话术(REQ-055/056)，以及次品表高频质量款识别、后道仓管预警单签收与月度次品率改善对比复盘(REQ-057)';
COMMENT ON COLUMN cs_script_and_qc_review.id IS '物理主键ID：雪花或BIGSERIAL自增唯一行标识（脱敏：无）';
COMMENT ON COLUMN cs_script_and_qc_review.entry_code IS '知识话术或品控复盘单号：如SCP-202612-005或QCR-202612-088（脱敏：无）';
COMMENT ON COLUMN cs_script_and_qc_review.entry_type IS '记录业务类型：PRODUCT_QA商品协同专业答复/CS_SCRIPT客诉标准应答话术/QC_DEFECT_REVIEW次品高频款品控双闭环（脱敏：无）';
COMMENT ON COLUMN cs_script_and_qc_review.spu_id IS '关联商品SPU主键：单款专属问答或高频次品款必填；全店通用催发/安抚话术可为空（脱敏：无）';
COMMENT ON COLUMN cs_script_and_qc_review.spu_code IS '冗余商品货号：支持客服按货号秒搜及次品表按货号聚合（脱敏：无）';
COMMENT ON COLUMN cs_script_and_qc_review.issue_theme_tag IS '问题或次品缺陷主题标签：如洗涤缩水/双面呢浮毛/侧缝开线/拉链卡顿/色差安抚（脱敏：无）';
COMMENT ON COLUMN cs_script_and_qc_review.ai_draft_text IS 'AI生成答复/润色话术草稿：保留AI原始生成草稿(已过滤违禁承诺词)（脱敏：导入源聊天已提前脱敏客户手机号地址）';
COMMENT ON COLUMN cs_script_and_qc_review.approved_standard_text IS '主管审核生效的标准应答话术：一线客服检索唯一可见的正式话术正文（脱敏：无）';
COMMENT ON COLUMN cs_script_and_qc_review.review_month IS '品控复盘统计月份：QC_DEFECT_REVIEW专用(如''2026-12'')（脱敏：无）';
COMMENT ON COLUMN cs_script_and_qc_review.defect_qty IS '当月次品检出件数：次品表导入聚合的该款该缺陷件数（脱敏：无）';
COMMENT ON COLUMN cs_script_and_qc_review.curr_defect_rate_pct IS '当月次品率(%)：次品数/当月该款质检总件数*100（脱敏：无）';
COMMENT ON COLUMN cs_script_and_qc_review.prev_defect_rate_pct IS '上月同款次品率(%)：原36条：每月对比复盘验证品控是否改善（脱敏：无）';
COMMENT ON COLUMN cs_script_and_qc_review.linked_standard_script_id IS '双闭环条件①：关联生效标准话术ID：指向本表已APPROVED的对应标准售后话术行ID（脱敏：无）';
COMMENT ON COLUMN cs_script_and_qc_review.warehouse_warn_no IS '双闭环条件②：后道仓管品控预警单号：生成推送给后道仓管执行重点拦检的预警单号(采购同步知会)（脱敏：无）';
COMMENT ON COLUMN cs_script_and_qc_review.warehouse_sign_status IS '后道仓管预警单签收状态：UNSIGNED未签收/SIGNED_EXECUTING已签收执行加严拦检(未签收禁止关闭CHK-036)（脱敏：无）';
COMMENT ON COLUMN cs_script_and_qc_review.approval_status IS '审核与闭环状态：DRAFT待审/APPROVED话术已生效/DUAL_LOOP_OPEN品控待双闭环/DUAL_LOOP_CLOSED品控双闭环完成（脱敏：无）';
COMMENT ON COLUMN cs_script_and_qc_review.created_at IS '创建时间：记录首次写入时间戳(东八区)（脱敏：无）';
COMMENT ON COLUMN cs_script_and_qc_review.created_by IS '创建人ID：执行创建操作的用户ID(系统任务记0)（脱敏：无）';
COMMENT ON COLUMN cs_script_and_qc_review.updated_at IS '最后更新时间：记录最近一次更新时间戳（脱敏：无）';
COMMENT ON COLUMN cs_script_and_qc_review.updated_by IS '最后更新人ID：最近一次修改该记录的用户ID（脱敏：无）';
COMMENT ON COLUMN cs_script_and_qc_review.version IS '乐观锁版本号：并发修改控制版本号，每次更新+1（脱敏：无）';
COMMENT ON COLUMN cs_script_and_qc_review.is_deleted IS '逻辑删除标记：软删除标识(false=有效, true=已归档删除)（脱敏：无）';

-- ----------------------------------------------------------------------------
-- 表 18: gov_alert_ticket (全链路异常触发、总经理错误提示看板与督办闭环工单表)
-- 粒度: 一行代表一个具体业务对象命中某一条管理检查规则后生成的异常督办闭环工单
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS gov_alert_ticket (
    id BIGSERIAL PRIMARY KEY,
    ticket_no VARCHAR(32) NOT NULL UNIQUE,
    rule_code VARCHAR(32) NOT NULL,
    dept_name VARCHAR(32) NOT NULL,
    severity_level VARCHAR(16) NOT NULL CHECK (severity_level IN ('HIGH','MEDIUM','LOW')),
    target_entity_type VARCHAR(24) NOT NULL,
    target_entity_key VARCHAR(64) NOT NULL,
    error_summary VARCHAR(512) NOT NULL,
    ai_evidence_snapshot_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    hit_count INTEGER NOT NULL DEFAULT 1 CHECK (hit_count >= 1),
    assignee_user_id BIGINT NOT NULL,
    notify_roles_snapshot VARCHAR(128) NOT NULL DEFAULT '',
    gm_supervised_flag BOOLEAN NOT NULL DEFAULT FALSE,
    supervise_instruction VARCHAR(512) DEFAULT NULL,
    sla_deadline TIMESTAMPTZ NOT NULL,
    is_overdue BOOLEAN NOT NULL DEFAULT FALSE,
    rectify_summary TEXT DEFAULT NULL,
    rectify_attachments_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    reviewer_user_id BIGINT DEFAULT NULL,
    compliance_reviewer_id BIGINT DEFAULT NULL,
    reject_count INTEGER NOT NULL DEFAULT 0 CHECK (reject_count >= 0),
    closed_at TIMESTAMPTZ DEFAULT NULL,
    ticket_status VARCHAR(28) NOT NULL DEFAULT 'DETECTED' CHECK (ticket_status IN ('DETECTED','DISPATCHED','RECTIFYING','PENDING_REVIEW','REJECTED_REOPEN','CLOSED','FALSE_POSITIVE_ARCHIVED')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    created_by BIGINT NOT NULL DEFAULT 0,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_by BIGINT NOT NULL DEFAULT 0,
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    is_deleted BOOLEAN NOT NULL DEFAULT FALSE,
    CONSTRAINT fk_gov_alert_ticket_rule_code FOREIGN KEY (rule_code) REFERENCES cfg_check_rule_dict(rule_code) ON UPDATE RESTRICT ON DELETE RESTRICT
);
COMMENT ON TABLE gov_alert_ticket IS '全链路异常触发、总经理错误提示看板与督办闭环工单表｜用途：汇聚全部30项管理检查异常触发实例，支撑总经理错误提示看板红/黄/蓝排序、当日督办派单、责任人整改凭证回写与主管/合规复核消警(REQ-002/004及全部30项检查REQ)';
COMMENT ON COLUMN gov_alert_ticket.id IS '物理主键ID：雪花或BIGSERIAL自增唯一行标识（脱敏：无）';
COMMENT ON COLUMN gov_alert_ticket.ticket_no IS '异常督办工单号：全局唯一可视化单号(如TKT-20261224-0019)（脱敏：无）';
COMMENT ON COLUMN gov_alert_ticket.rule_code IS '触发检查项规则编码：对应30项管理检查编码(CHK-003~CHK-056, CHK-NEW1/2)（脱敏：无）';
COMMENT ON COLUMN gov_alert_ticket.dept_name IS '归属责任部门：商品组/视觉组/运营组/采购组/客服组（脱敏：无）';
COMMENT ON COLUMN gov_alert_ticket.severity_level IS '红黄蓝异常等级：HIGH(红-高)/MEDIUM(黄-中)/LOW(蓝-低)（脱敏：无）';
COMMENT ON COLUMN gov_alert_ticket.target_entity_type IS '触发异常业务对象类型：SPU/SKU/LISTING/PO/SUPPLIER/SAMPLE/BANNER/REPORT/QC_DEFECT（脱敏：无）';
COMMENT ON COLUMN gov_alert_ticket.target_entity_key IS '触发异常业务对象唯一标识：如SPU编码、采购单号或渠道链接ID，用于未关闭工单防风暴去重(RULE-003)（脱敏：无）';
COMMENT ON COLUMN gov_alert_ticket.error_summary IS '出错情况摘要：驾驶舱列表直接可读的一句话异常事实说明（脱敏：无）';
COMMENT ON COLUMN gov_alert_ticket.ai_evidence_snapshot_json IS 'AI预检比对原始证据快照：冻结触发时的左右对比值、命中违规词、图片URL与置信度(满足REQ-005双轨留痕)（脱敏：无）';
COMMENT ON COLUMN gov_alert_ticket.hit_count IS '连续巡检命中次数：未闭环期间再次巡检命中时+1而不重复建单（脱敏：无）';
COMMENT ON COLUMN gov_alert_ticket.assignee_user_id IS '当前整改责任人ID：指派执行具体整改回写的岗位员工（脱敏：无）';
COMMENT ON COLUMN gov_alert_ticket.notify_roles_snapshot IS '提示与知会角色快照：如''总经理+合规''或''客服主管+后道仓管(采购知会)''（脱敏：无）';
COMMENT ON COLUMN gov_alert_ticket.gm_supervised_flag IS '总经理是否已亲自督办：总经理点击[立即督办]后置TRUE并在列表高亮督办角标（脱敏：无）';
COMMENT ON COLUMN gov_alert_ticket.supervise_instruction IS '总经理/主管督办指令内容：下发给责任岗的具体督办批示（脱敏：无）';
COMMENT ON COLUMN gov_alert_ticket.sla_deadline IS '规定闭环截止时间：红色项为当日窗口截止时间，逾时未关单即标超期（脱敏：无）';
COMMENT ON COLUMN gov_alert_ticket.is_overdue IS '是否已超期未闭环：定时任务扫描当前时间>sla_deadline且未关单置TRUE（脱敏：无）';
COMMENT ON COLUMN gov_alert_ticket.rectify_summary IS '责任人整改结果回写说明：详细说明已采取的修正、下架、补录或催货结果（脱敏：无）';
COMMENT ON COLUMN gov_alert_ticket.rectify_attachments_json IS '整改前后留痕凭证URL列表：红色高风险项必传截图/照片证据数组（脱敏：无）';
COMMENT ON COLUMN gov_alert_ticket.reviewer_user_id IS '主管复核人ID：执行闭环验收的部门主管(禁止等于assignee_user_id)（脱敏：无）';
COMMENT ON COLUMN gov_alert_ticket.compliance_reviewer_id IS '合规专员复核人ID：CHK-021与CHK-011涉合规红灯项强制要求合规岗双复核签章（脱敏：无）';
COMMENT ON COLUMN gov_alert_ticket.reject_count IS '复核驳回重改次数：记录整改不到位被主管驳回的累计次数（脱敏：无）';
COMMENT ON COLUMN gov_alert_ticket.closed_at IS '正式闭环消警时间：用于核算当日督办达成率与平均闭环耗时MTTR（脱敏：无）';
COMMENT ON COLUMN gov_alert_ticket.ticket_status IS '异常工单生命周期状态：DETECTED已触发/DISPATCHED已督办派单/RECTIFYING整改中/PENDING_REVIEW待复核/REJECTED_REOPEN驳回重改/CLOSED已闭环/FALSE_POSITIVE_ARCHIVED误报归档（脱敏：无）';
COMMENT ON COLUMN gov_alert_ticket.created_at IS '创建时间：记录首次写入时间戳(东八区)（脱敏：无）';
COMMENT ON COLUMN gov_alert_ticket.created_by IS '创建人ID：执行创建操作的用户ID(系统任务记0)（脱敏：无）';
COMMENT ON COLUMN gov_alert_ticket.updated_at IS '最后更新时间：记录最近一次更新时间戳（脱敏：无）';
COMMENT ON COLUMN gov_alert_ticket.updated_by IS '最后更新人ID：最近一次修改该记录的用户ID（脱敏：无）';
COMMENT ON COLUMN gov_alert_ticket.version IS '乐观锁版本号：并发修改控制版本号，每次更新+1（脱敏：无）';
COMMENT ON COLUMN gov_alert_ticket.is_deleted IS '逻辑删除标记：软删除标识(false=有效, true=已归档删除)（脱敏：无）';

-- ----------------------------------------------------------------------------
-- 表 19: gov_audit_log (全局合规防打假与关键操作不可篡改审计日志表)
-- 粒度: 一行代表一次受审计的关键业务写操作或敏感数据导出事件
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS gov_audit_log (
    id BIGSERIAL PRIMARY KEY,
    trace_id VARCHAR(64) NOT NULL,
    module_code VARCHAR(32) NOT NULL,
    action_code VARCHAR(64) NOT NULL,
    entity_type VARCHAR(32) NOT NULL,
    entity_id VARCHAR(64) NOT NULL,
    before_snapshot_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    after_snapshot_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    operator_id BIGINT NOT NULL,
    operator_name_role VARCHAR(128) NOT NULL,
    client_ip VARCHAR(48) NOT NULL DEFAULT '',
    operated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uk_audit_trace_no UNIQUE (trace_id, id)
);
COMMENT ON TABLE gov_audit_log IS '全局合规防打假与关键操作不可篡改审计日志表｜用途：永久只读记录全系统高风险操作(改价、福利款审批、防打假成分修改、AI误报豁免、供应商双签、虚高采购特批、数据导出)前后快照(REQ-001/005/030)';
COMMENT ON COLUMN gov_audit_log.id IS '审计流水主键ID：自增唯一审计序号（脱敏：无）';
COMMENT ON COLUMN gov_audit_log.trace_id IS '全链路请求追踪ID：串联前端请求、API网关与异步任务的Request-ID（脱敏：无）';
COMMENT ON COLUMN gov_audit_log.module_code IS '所属业务模块编码：如M01_COCKPIT/M02_PRODUCT/M03_VISUAL/M04_OPS/M05_PROC/M06_CS（脱敏：无）';
COMMENT ON COLUMN gov_audit_log.action_code IS '审计动作标识：如HANGTAG_FIX_CLOSE/PRICE_LEDGER_UPDATE/PO_OVERORDER_APPROVE/EXPORT_REPORT（脱敏：无）';
COMMENT ON COLUMN gov_audit_log.entity_type IS '目标实体表或对象类型：被操作的核心业务实体名（脱敏：无）';
COMMENT ON COLUMN gov_audit_log.entity_id IS '目标业务单据唯一号：如TKT-20261224-0019或PO-20261224-008（脱敏：无）';
COMMENT ON COLUMN gov_audit_log.before_snapshot_json IS '变更前数据快照：修改前的关键字段JSON(新建为空对象)（脱敏：密码/密钥字段自动剥离）';
COMMENT ON COLUMN gov_audit_log.after_snapshot_json IS '变更后数据及凭证快照：修改后的关键字段与人工确认依据JSON（脱敏：无）';
COMMENT ON COLUMN gov_audit_log.operator_id IS '操作人用户ID：执行操作的真实用户ID(定时任务记0)（脱敏：无）';
COMMENT ON COLUMN gov_audit_log.operator_name_role IS '操作人姓名与当时角色快照：防止后续人员调岗导致历史责任角色失真（脱敏：无）';
COMMENT ON COLUMN gov_audit_log.client_ip IS '客户端来源IP：用于安全溯源与异常导出排查（脱敏：展示给非管理员时末段掩码）';
COMMENT ON COLUMN gov_audit_log.operated_at IS '精确操作发生时间：带时区的不可篡改服务器时间戳（脱敏：无）';

-- ----------------------------------------------------------------------------
-- 表 20: vis_shop_banner_patrol (店铺首页海报跳转链接登记与巡检表)
-- 粒度: 一行代表某一渠道店铺首页当前在挂的一个海报展位配置及其最新巡检状态
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS vis_shop_banner_patrol (
    id BIGSERIAL PRIMARY KEY,
    channel_code VARCHAR(20) NOT NULL CHECK (channel_code IN ('DOUYIN','TMALL','WECHAT_VIDEO','XIAOHONGSHU')),
    shop_code VARCHAR(32) NOT NULL DEFAULT 'MAIN_FLAGSHIP',
    slot_code VARCHAR(32) NOT NULL,
    banner_img_url VARCHAR(512) NOT NULL,
    target_jump_url VARCHAR(512) NOT NULL,
    expected_spu_id BIGINT DEFAULT NULL,
    expected_topic_keyword VARCHAR(128) NOT NULL DEFAULT '',
    is_online BOOLEAN NOT NULL DEFAULT TRUE,
    last_http_status INTEGER NOT NULL DEFAULT 200,
    patrol_result VARCHAR(24) NOT NULL DEFAULT 'OK' CHECK (patrol_result IN ('OK','DEAD_LINK','TARGET_MISMATCH')),
    last_patrol_at TIMESTAMPTZ DEFAULT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    created_by BIGINT NOT NULL DEFAULT 0,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_by BIGINT NOT NULL DEFAULT 0,
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    is_deleted BOOLEAN NOT NULL DEFAULT FALSE,
    CONSTRAINT uk_banner_shop_slot UNIQUE (channel_code, shop_code, slot_code),
    CONSTRAINT fk_vis_shop_banner_patrol_expected_spu_id FOREIGN KEY (expected_spu_id) REFERENCES prod_spu_master(id) ON UPDATE RESTRICT ON DELETE RESTRICT
);
COMMENT ON TABLE vis_shop_banner_patrol IS '店铺首页海报跳转链接登记与巡检表｜用途：管理四渠道店铺首页轮播/活动海报的跳转URL、目标商品/活动映射及每日可达性与匹配度巡检结果(REQ-026)';
COMMENT ON COLUMN vis_shop_banner_patrol.id IS '物理主键ID：雪花或BIGSERIAL自增唯一行标识（脱敏：无）';
COMMENT ON COLUMN vis_shop_banner_patrol.channel_code IS '所属电商渠道：DOUYIN/TMALL/WECHAT_VIDEO/XIAOHONGSHU（脱敏：无）';
COMMENT ON COLUMN vis_shop_banner_patrol.shop_code IS '店铺编码：关联店铺唯一标识（脱敏：无）';
COMMENT ON COLUMN vis_shop_banner_patrol.slot_code IS '首页海报展位编码：如HOME_KV_01、HOME_ZONE_WINTER_02（脱敏：无）';
COMMENT ON COLUMN vis_shop_banner_patrol.banner_img_url IS '海报视觉图片URL：同时接受违禁词与活动过期OCR扫描（脱敏：无）';
COMMENT ON COLUMN vis_shop_banner_patrol.target_jump_url IS '配置的跳转链接URL：消费者点击海报实际跳转的目标地址（脱敏：无）';
COMMENT ON COLUMN vis_shop_banner_patrol.expected_spu_id IS '预期指向商品SPU_ID：单品海报必填，用于校验是否指错款式或指向已下架无货款（脱敏：无）';
COMMENT ON COLUMN vis_shop_banner_patrol.expected_topic_keyword IS '预期活动落地页主题词：专题页海报用于校验落地页标题匹配度（脱敏：无）';
COMMENT ON COLUMN vis_shop_banner_patrol.is_online IS '当前是否在线展示：仅对TRUE的在挂海报执行每日死链巡检（脱敏：无）';
COMMENT ON COLUMN vis_shop_banner_patrol.last_http_status IS '最近探测HTTP/页面状态码：200正常；404/500或平台商品下架记错误码（脱敏：无）';
COMMENT ON COLUMN vis_shop_banner_patrol.patrol_result IS '链接巡检结论：OK正常匹配/DEAD_LINK链接失效/TARGET_MISMATCH指向错误(后两者触发CHK-017)（脱敏：无）';
COMMENT ON COLUMN vis_shop_banner_patrol.last_patrol_at IS '最近巡检时间：记录最新一次探测完成时间（脱敏：无）';
COMMENT ON COLUMN vis_shop_banner_patrol.created_at IS '创建时间：记录首次写入时间戳(东八区)（脱敏：无）';
COMMENT ON COLUMN vis_shop_banner_patrol.created_by IS '创建人ID：执行创建操作的用户ID(系统任务记0)（脱敏：无）';
COMMENT ON COLUMN vis_shop_banner_patrol.updated_at IS '最后更新时间：记录最近一次更新时间戳（脱敏：无）';
COMMENT ON COLUMN vis_shop_banner_patrol.updated_by IS '最后更新人ID：最近一次修改该记录的用户ID（脱敏：无）';
COMMENT ON COLUMN vis_shop_banner_patrol.version IS '乐观锁版本号：并发修改控制版本号，每次更新+1（脱敏：无）';
COMMENT ON COLUMN vis_shop_banner_patrol.is_deleted IS '逻辑删除标记：软删除标识(false=有效, true=已归档删除)（脱敏：无）';

-- ----------------------------------------------------------------------------
-- 表 21: ops_pending_order_aging (各渠道待发货订单四档超时监控表)
-- 粒度: 一行代表一笔来自电商平台尚未完成物流揽收(或刚催发闭环)的待发货订单
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS ops_pending_order_aging (
    id BIGSERIAL PRIMARY KEY,
    channel_code VARCHAR(20) NOT NULL CHECK (channel_code IN ('DOUYIN','TMALL','WECHAT_VIDEO','XIAOHONGSHU')),
    platform_order_no VARCHAR(64) NOT NULL,
    sku_id BIGINT NOT NULL,
    sku_code VARCHAR(48) NOT NULL,
    order_qty INTEGER NOT NULL DEFAULT 1 CHECK (order_qty >= 1),
    paid_at TIMESTAMPTZ NOT NULL,
    promise_latest_ship_at TIMESTAMPTZ NOT NULL,
    sla_bucket VARCHAR(12) NOT NULL DEFAULT '48H' CHECK (sla_bucket IN ('24H','48H','3D','7D')),
    urge_status VARCHAR(24) NOT NULL DEFAULT 'NORMAL' CHECK (urge_status IN ('NORMAL','NEAR_OVERDUE','URGED_SHIPPED','REPORTED_DELAY','OVERDUE')),
    tracking_no_feedback VARCHAR(256) NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    created_by BIGINT NOT NULL DEFAULT 0,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_by BIGINT NOT NULL DEFAULT 0,
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    is_deleted BOOLEAN NOT NULL DEFAULT FALSE,
    CONSTRAINT uk_pending_ord_chan_no UNIQUE (channel_code, platform_order_no),
    CONSTRAINT fk_ops_pending_order_aging_sku_id FOREIGN KEY (sku_id) REFERENCES prod_sku_master(id) ON UPDATE RESTRICT ON DELETE RESTRICT
);
COMMENT ON TABLE ops_pending_order_aging IS '各渠道待发货订单四档超时监控表｜用途：按订单粒度归集四渠道待发货订单，精确划分24H/48H/3天/7天四档时效桶并追踪临期催发回传结果(REQ-038)';
COMMENT ON COLUMN ops_pending_order_aging.id IS '物理主键ID：雪花或BIGSERIAL自增唯一行标识（脱敏：无）';
COMMENT ON COLUMN ops_pending_order_aging.channel_code IS '订单来源渠道：DOUYIN/TMALL/WECHAT_VIDEO/XIAOHONGSHU（脱敏：无）';
COMMENT ON COLUMN ops_pending_order_aging.platform_order_no IS '电商平台原始订单号：平台唯一订单编号（脱敏：无）';
COMMENT ON COLUMN ops_pending_order_aging.sku_id IS '购买商品SKU主键：关联标准SKU表定位缺货采购批次（脱敏：无）';
COMMENT ON COLUMN ops_pending_order_aging.sku_code IS '冗余SKU编码：便于按SKU汇总临期缺货单量（脱敏：无）';
COMMENT ON COLUMN ops_pending_order_aging.order_qty IS '订单购买件数：该笔订单待发件数（脱敏：无）';
COMMENT ON COLUMN ops_pending_order_aging.paid_at IS '买家支付成交时间：计算发货承诺时效起点（脱敏：无）';
COMMENT ON COLUMN ops_pending_order_aging.promise_latest_ship_at IS '平台承诺最晚发货时间：超时判罚红线时间戳（脱敏：无）';
COMMENT ON COLUMN ops_pending_order_aging.sla_bucket IS '发货时效分档桶：严格按原第7条划分为24H/48H/3D(3天)/7D(7天及预售)四档（脱敏：无）';
COMMENT ON COLUMN ops_pending_order_aging.urge_status IS '临期预警与催发状态：NORMAL正常待发/NEAR_OVERDUE临期预警(触发CHK-007)/URGED_SHIPPED催发已揽收/REPORTED_DELAY平台已报备延迟/OVERDUE已超时（脱敏：无）';
COMMENT ON COLUMN ops_pending_order_aging.tracking_no_feedback IS '催发回传物流单号或处理结果：发货岗回传的快递单号或客户协商结果(无买家隐私地址)（脱敏：严禁存入买家明文姓名电话地址）';
COMMENT ON COLUMN ops_pending_order_aging.created_at IS '创建时间：记录首次写入时间戳(东八区)（脱敏：无）';
COMMENT ON COLUMN ops_pending_order_aging.created_by IS '创建人ID：执行创建操作的用户ID(系统任务记0)（脱敏：无）';
COMMENT ON COLUMN ops_pending_order_aging.updated_at IS '最后更新时间：记录最近一次更新时间戳（脱敏：无）';
COMMENT ON COLUMN ops_pending_order_aging.updated_by IS '最后更新人ID：最近一次修改该记录的用户ID（脱敏：无）';
COMMENT ON COLUMN ops_pending_order_aging.version IS '乐观锁版本号：并发修改控制版本号，每次更新+1（脱敏：无）';
COMMENT ON COLUMN ops_pending_order_aging.is_deleted IS '逻辑删除标记：软删除标识(false=有效, true=已归档删除)（脱敏：无）';

-- ----------------------------------------------------------------------------
-- 表 22: ops_channel_metric_daily (各渠道销售与四大投放平台明细底表)
-- 粒度: 一行代表某一日期/周次在某一销售渠道或投放推广渠道上的标准化指标记录
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS ops_channel_metric_daily (
    id BIGSERIAL PRIMARY KEY,
    stat_date DATE NOT NULL,
    metric_domain VARCHAR(20) NOT NULL CHECK (metric_domain IN ('SALES_CHANNEL','AD_PLATFORM')),
    channel_or_platform VARCHAR(32) NOT NULL,
    target_sales_amt NUMERIC(14,2) NOT NULL DEFAULT 0.00 CHECK (target_sales_amt >= 0),
    gross_gmv_amt NUMERIC(14,2) NOT NULL DEFAULT 0.00 CHECK (gross_gmv_amt >= 0),
    refund_amt NUMERIC(14,2) NOT NULL DEFAULT 0.00 CHECK (refund_amt >= 0),
    ad_cost_amt NUMERIC(14,2) NOT NULL DEFAULT 0.00 CHECK (ad_cost_amt >= 0),
    impressions_cnt BIGINT NOT NULL DEFAULT 0 CHECK (impressions_cnt >= 0),
    clicks_cnt BIGINT NOT NULL DEFAULT 0 CHECK (clicks_cnt >= 0),
    paid_orders_cnt INTEGER NOT NULL DEFAULT 0 CHECK (paid_orders_cnt >= 0),
    target_roi_snapshot NUMERIC(8,2) DEFAULT NULL,
    uploaded_by BIGINT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    created_by BIGINT NOT NULL DEFAULT 0,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_by BIGINT NOT NULL DEFAULT 0,
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    is_deleted BOOLEAN NOT NULL DEFAULT FALSE,
    CONSTRAINT uk_metric_date_domain_chan UNIQUE (stat_date, metric_domain, channel_or_platform)
);
COMMENT ON TABLE ops_channel_metric_daily IS '各渠道销售与四大投放平台明细底表｜用途：存储组员按统一模板上传的各渠道日销售明细与千川/直通车/引力魔方/视频号加热投放漏斗底层数据，支撑AI自动汇总与复算验算(REQ-006/008)';
COMMENT ON COLUMN ops_channel_metric_daily.id IS '物理主键ID：雪花或BIGSERIAL自增唯一行标识（脱敏：无）';
COMMENT ON COLUMN ops_channel_metric_daily.stat_date IS '业务统计日期：日报填具体日，周维度汇总填当周周一日期（脱敏：无）';
COMMENT ON COLUMN ops_channel_metric_daily.metric_domain IS '指标业务域：SALES_CHANNEL销售渠道实绩/AD_PLATFORM付费投放平台（脱敏：无）';
COMMENT ON COLUMN ops_channel_metric_daily.channel_or_platform IS '渠道或投放工具编码：销售:DOUYIN/TMALL/WECHAT_VIDEO/XIAOHONGSHU；投放:QIANCHUAN_CARD(千川商品卡)/ZHITONGCHE(直通车)/YINLI_MOFANG(引力魔方)/WECHAT_HEAT(视频号加热)（脱敏：无）';
COMMENT ON COLUMN ops_channel_metric_daily.target_sales_amt IS '当期销售目标额(元)：SALES_CHANNEL域专用：用于核算业绩完成度与缺口（脱敏：无）';
COMMENT ON COLUMN ops_channel_metric_daily.gross_gmv_amt IS '支付成交总额GMV(元)：销售域为渠道支付GMV；投放域为广告引导总成交额（脱敏：无）';
COMMENT ON COLUMN ops_channel_metric_daily.refund_amt IS '当期审结退款金额(元)：销售域用于计算净销售额=gross_gmv_amt - refund_amt（脱敏：无）';
COMMENT ON COLUMN ops_channel_metric_daily.ad_cost_amt IS '广告投放消耗金额(元)：AD_PLATFORM域专用：推广实际花费（脱敏：无）';
COMMENT ON COLUMN ops_channel_metric_daily.impressions_cnt IS '广告展现/曝光量：漏斗第1层：曝光次数（脱敏：无）';
COMMENT ON COLUMN ops_channel_metric_daily.clicks_cnt IS '广告点击量：漏斗第2层：点击次数(用于算CTR)（脱敏：无）';
COMMENT ON COLUMN ops_channel_metric_daily.paid_orders_cnt IS '成交订单笔数：漏斗第3层：支付成交笔数(用于算CVR)（脱敏：无）';
COMMENT ON COLUMN ops_channel_metric_daily.target_roi_snapshot IS '当期对标目标ROI：快照记录计算时采用的ROI目标(如千川35/直通车15)（脱敏：无）';
COMMENT ON COLUMN ops_channel_metric_daily.uploaded_by IS '上传填报组员ID：追溯数据提报责任人（脱敏：无）';
COMMENT ON COLUMN ops_channel_metric_daily.created_at IS '创建时间：记录首次写入时间戳(东八区)（脱敏：无）';
COMMENT ON COLUMN ops_channel_metric_daily.created_by IS '创建人ID：执行创建操作的用户ID(系统任务记0)（脱敏：无）';
COMMENT ON COLUMN ops_channel_metric_daily.updated_at IS '最后更新时间：记录最近一次更新时间戳（脱敏：无）';
COMMENT ON COLUMN ops_channel_metric_daily.updated_by IS '最后更新人ID：最近一次修改该记录的用户ID（脱敏：无）';
COMMENT ON COLUMN ops_channel_metric_daily.version IS '乐观锁版本号：并发修改控制版本号，每次更新+1（脱敏：无）';
COMMENT ON COLUMN ops_channel_metric_daily.is_deleted IS '逻辑删除标记：软删除标识(false=有效, true=已归档删除)（脱敏：无）';

-- ============================================================================
-- 核心业务查询与防重约束索引定义
-- ============================================================================
-- 异常触发防风暴去重查询(RULE-003)
CREATE UNIQUE INDEX IF NOT EXISTS uk_gov_alert_active_dedup ON gov_alert_ticket (rule_code, target_entity_key) WHERE ticket_status NOT IN ('CLOSED','FALSE_POSITIVE_ARCHIVED') AND is_deleted = FALSE;
-- PAGE-001总经理错误提示看板按未闭环+红黄蓝等级+部门+SLA紧急度分页排序(API-003)
CREATE INDEX IF NOT EXISTS idx_gov_alert_cockpit_board ON gov_alert_ticket (ticket_status, severity_level, dept_name, sla_deadline ASC);
-- 员工/主管个人工作台查询[我的待整改/待复核工单]
CREATE INDEX IF NOT EXISTS idx_gov_alert_assignee_status ON gov_alert_ticket (assignee_user_id, ticket_status, updated_at DESC);
-- 每日比对已上架新款与ERP录入状态及直播排期准入过滤(REQ-012/013)
CREATE INDEX IF NOT EXISTS idx_prod_spu_erp_promo ON prod_spu_master (master_status, erp_sync_status, promotion_paused);
-- 按款拉取全部SKU计算三类可售库存及价格冻结巡检(REQ-036/039)
CREATE INDEX IF NOT EXISTS idx_prod_sku_spu_stage ON prod_sku_master (spu_id, stock_stage_type, price_freeze_flag);
-- PAGE-009按渠道过滤异常拦截清单与可发布草稿、每日在售链接巡店(API-021/022/025)
CREATE INDEX IF NOT EXISTS idx_listing_chan_status ON ops_channel_listing (channel_code, listing_status, attr_check_status, visual_precheck_status);
-- 筛查负库存/待总经理报备异常库存及低库存预警(REQ-037/053)
CREATE INDEX IF NOT EXISTS idx_inv_snap_alert ON ops_channel_inventory_snap (abnormal_stock_report_status, raw_sellable_pool_qty);
-- PAGE-011按24H/48H/3D/7D四档筛选临期未发订单按剩余时间升序催发(REQ-038)
CREATE INDEX IF NOT EXISTS idx_pending_order_bucket_ship ON ops_pending_order_aging (sla_bucket, urge_status, promise_latest_ship_at ASC);
-- 采购下单前聚合供应商在途负荷(REQ-048)及每日08:30交期超期扫描(REQ-015/051)
CREATE INDEX IF NOT EXISTS idx_po_supplier_status_eta ON proc_purchase_order (supplier_id, po_status, promised_delivery_date ASC);
-- 筛选仓库入库超24h及净入库超出采购单容差比异常行(REQ-052)
CREATE INDEX IF NOT EXISTS idx_po_inbound_reconcile ON proc_purchase_inbound_diff (reconcile_status, is_inbound_timeout, po_id);
-- PAGE-014客服输入款号秒查已审核生效参数问答与售后话术(REQ-055/056)
CREATE INDEX IF NOT EXISTS idx_cs_script_spu_type_stat ON cs_script_and_qc_review (spu_code, entry_type, approval_status);
-- PAGE-003工单详情时间线与防职业打假历史留痕证据链调取(REQ-005/030)
CREATE INDEX IF NOT EXISTS idx_audit_entity_time ON gov_audit_log (entity_type, entity_id, operated_at DESC);

-- ============================================================================
-- 初始化字典数据：完整预置《111.xlsx》全部 60 项业务事项与 30 项管理检查规则
-- (员工执行 27 项 + 管理检查 30 项 + 总经理汇总 3 项 = 60 项，其中高风险检查项 7 项)
-- ============================================================================
INSERT INTO cfg_check_rule_dict (rule_code, orig_seq_label, item_tier, dept_name, group_name, item_title, pass_standard, error_condition, severity_level, resp_role_label, notify_target_label, default_action_desc, threshold_params_json, sla_hours) VALUES ('SUM-012', '12', 'GM_SUMMARY', '运营组', '汇总报表事项', '日报-周报-月报（各渠道销售分析）', 'AI汇总方式：AI汇总组员报表，重点体现业绩完成度｜输出：各渠道完成度与缺口表｜受众：总经理/管理层｜频率：日/周/月｜备注：组员按模板上传，口径统一', '', 'NONE', '运营组', '总经理/管理层', '按周期AI汇总上报总经理驾驶舱', '{}'::jsonb, 24) ON CONFLICT (rule_code) DO NOTHING;
INSERT INTO cfg_check_rule_dict (rule_code, orig_seq_label, item_tier, dept_name, group_name, item_title, pass_standard, error_condition, severity_level, resp_role_label, notify_target_label, default_action_desc, threshold_params_json, sla_hours) VALUES ('SUM-015', '15', 'GM_SUMMARY', '运营组', '汇总报表事项', '竞品分析周报/月报自动生成', 'AI汇总方式：AI抓取竞品价格/销量/评价/活动生成报告｜输出：竞品动态与应对建议｜受众：总经理/运营管理层｜频率：周/月｜备注：竞品清单：JNBY官方旗舰店/AP官方旗舰店/致知服饰旗舰店/麦檬官方旗舰店/moco官方旗舰店', '', 'NONE', '运营组', '总经理/运营管理层', '按周期AI汇总上报总经理驾驶舱', '{"competitors":["JNBY官方旗舰店","AP官方旗舰店","致知服饰旗舰店","麦檬官方旗舰店","moco官方旗舰店"]}'::jsonb, 24) ON CONFLICT (rule_code) DO NOTHING;
INSERT INTO cfg_check_rule_dict (rule_code, orig_seq_label, item_tier, dept_name, group_name, item_title, pass_standard, error_condition, severity_level, resp_role_label, notify_target_label, default_action_desc, threshold_params_json, sla_hours) VALUES ('SUM-016', '16', 'GM_SUMMARY', '运营组', '汇总报表事项', '投放效果分析与优化建议（各渠道）', 'AI汇总方式：AI整合千川/直通车/引力魔方/视频号加热数据，分析ROI/点击率/转化漏斗｜输出：投放效果与优化方向｜受众：总经理/投放负责人｜频率：周｜备注：ROI目标：千川商品卡35/直通车15/引力魔方15/视频号15（数值为组长填报，待总经理确认）', '', 'NONE', '运营组', '总经理/投放负责人', '按周期AI汇总上报总经理驾驶舱', '{"roi_targets":{"QIANCHUAN_CARD":35,"ZHITONGCHE":15,"YINLI_MOFANG":15,"WECHAT_HEAT":15},"gm_confirmed":false}'::jsonb, 24) ON CONFLICT (rule_code) DO NOTHING;
INSERT INTO cfg_check_rule_dict (rule_code, orig_seq_label, item_tier, dept_name, group_name, item_title, pass_standard, error_condition, severity_level, resp_role_label, notify_target_label, default_action_desc, threshold_params_json, sla_hours) VALUES ('EMP-049', '49', 'EMP_EXEC', '商品组', 'AI协助工作', '执行标准/安全类别标准', 'AI协助：AI按标准清单校验执行标准与安全类别填写｜频率/标准：每款上新｜交付物：标准及完成情况｜自检要点：填写符合规范｜关联检查项：审核直播表完成进度', '', 'NONE', '商品专员', '对应部门主管', '按自检要点完成后进入管理检查清单', '{}'::jsonb, 24) ON CONFLICT (rule_code) DO NOTHING;
INSERT INTO cfg_check_rule_dict (rule_code, orig_seq_label, item_tier, dept_name, group_name, item_title, pass_standard, error_condition, severity_level, resp_role_label, notify_target_label, default_action_desc, threshold_params_json, sla_hours) VALUES ('EMP-050', '50', 'EMP_EXEC', '商品组', 'AI协助工作', '商品名字及标题及洗唛成分标准规范', 'AI协助：AI按命名/成分规则校验并给出规范写法｜频率/标准：每款上新｜交付物：规范标题与成分｜自检要点：与吊牌信息一致｜关联检查项：面料成分与吊牌一致', '', 'NONE', '商品专员', '对应部门主管', '按自检要点完成后进入管理检查清单', '{}'::jsonb, 24) ON CONFLICT (rule_code) DO NOTHING;
INSERT INTO cfg_check_rule_dict (rule_code, orig_seq_label, item_tier, dept_name, group_name, item_title, pass_standard, error_condition, severity_level, resp_role_label, notify_target_label, default_action_desc, threshold_params_json, sla_hours) VALUES ('EMP-051', '51', 'EMP_EXEC', '商品组', 'AI协助工作', 'ERP系统录入', 'AI协助：从商品主数据自动填充ERP字段，人工确认后提交｜频率/标准：每款上新｜交付物：ERP录入记录｜自检要点：字段与主数据一致｜关联检查项：新款ERP录入进度', '', 'NONE', '商品专员', '对应部门主管', '按自检要点完成后进入管理检查清单', '{}'::jsonb, 24) ON CONFLICT (rule_code) DO NOTHING;
INSERT INTO cfg_check_rule_dict (rule_code, orig_seq_label, item_tier, dept_name, group_name, item_title, pass_standard, error_condition, severity_level, resp_role_label, notify_target_label, default_action_desc, threshold_params_json, sla_hours) VALUES ('EMP-052', '52', 'EMP_EXEC', '商品组', 'AI协助工作', '客服问题对接回复', 'AI协助：共用产品知识库，商品侧专业问题AI生成答复草稿｜频率/标准：每次对接｜交付物：答复草稿｜自检要点：口径与客服一致｜关联检查项：话术优化', '', 'NONE', '商品专员', '对应部门主管', '按自检要点完成后进入管理检查清单', '{}'::jsonb, 24) ON CONFLICT (rule_code) DO NOTHING;
INSERT INTO cfg_check_rule_dict (rule_code, orig_seq_label, item_tier, dept_name, group_name, item_title, pass_standard, error_condition, severity_level, resp_role_label, notify_target_label, default_action_desc, threshold_params_json, sla_hours) VALUES ('EMP-053', '53', 'EMP_EXEC', '商品组', 'AI协助工作', '下单及采购款进度跟进提醒', 'AI协助：按节点自动提醒下单款/采购款进度｜频率/标准：每日｜交付物：进度提醒清单｜自检要点：超期项已标出｜关联检查项：货期进度超期预警', '', 'NONE', '采购专员', '对应部门主管', '按自检要点完成后进入管理检查清单', '{}'::jsonb, 24) ON CONFLICT (rule_code) DO NOTHING;
INSERT INTO cfg_check_rule_dict (rule_code, orig_seq_label, item_tier, dept_name, group_name, item_title, pass_standard, error_condition, severity_level, resp_role_label, notify_target_label, default_action_desc, threshold_params_json, sla_hours) VALUES ('EMP-NEW1', '新增', 'EMP_EXEC', '商品组', 'AI协助工作', '供应商资料与履约异常管理', 'AI协助：AI自动校验新供应商资料是否齐全，登记老供应商基础资料；对交期延期、资料错误、价格不一致、库存不符、少发错发、质量问题、售后处理超时等异常自动生成预警｜频率/标准：每周｜交付物：供应商资料登记表、供应商异常预警清单、履约异常跟进表｜自检要点：资料字段完整；异常已标记；责任人已明确；处理结果已回写｜关联检查项：供应商资料管理、供应商履约异常管理、货期进度超期预警', '', 'NONE', '商品专员', '对应部门主管', '按自检要点完成后进入管理检查清单', '{}'::jsonb, 24) ON CONFLICT (rule_code) DO NOTHING;
INSERT INTO cfg_check_rule_dict (rule_code, orig_seq_label, item_tier, dept_name, group_name, item_title, pass_standard, error_condition, severity_level, resp_role_label, notify_target_label, default_action_desc, threshold_params_json, sla_hours) VALUES ('EMP-NEW2', '新增', 'EMP_EXEC', '商品组', 'AI协助工作', '样衣借还与状态管理', 'AI协助：AI自动登记样衣借出/归还记录，跟踪样衣状态；对样衣找不到、损坏、丢失、长期未归还、待确认、待拍摄、待归还、异常等状态自动提醒｜频率/标准：每日｜交付物：样衣借还记录表、样衣状态台账、异常样衣提醒清单｜自检要点：借还记录完整；状态更新及时；异常样衣有人跟进；不影响选品、拍摄或直播｜关联检查项：样衣登记、样衣状态跟踪、样衣区整理提醒、借还记录', '', 'NONE', '商品专员', '对应部门主管', '按自检要点完成后进入管理检查清单', '{}'::jsonb, 24) ON CONFLICT (rule_code) DO NOTHING;
INSERT INTO cfg_check_rule_dict (rule_code, orig_seq_label, item_tier, dept_name, group_name, item_title, pass_standard, error_condition, severity_level, resp_role_label, notify_target_label, default_action_desc, threshold_params_json, sla_hours) VALUES ('EMP-023', '23', 'EMP_EXEC', '视觉组', '素材分发与上架', '数据基础-标准化商品货号与SKU数据结构', 'AI协助：AI校验货号/SKU编码规范与唯一性，输出标准主数据｜频率/标准：上新前｜交付物：标准商品主数据表｜自检要点：编码无重复、字段齐全｜关联检查项：批量上架、视觉质检', '', 'NONE', '数据专员', '对应部门主管', '按自检要点完成后进入管理检查清单', '{}'::jsonb, 24) ON CONFLICT (rule_code) DO NOTHING;
INSERT INTO cfg_check_rule_dict (rule_code, orig_seq_label, item_tier, dept_name, group_name, item_title, pass_standard, error_condition, severity_level, resp_role_label, notify_target_label, default_action_desc, threshold_params_json, sla_hours) VALUES ('EMP-024', '24', 'EMP_EXEC', '视觉组', '素材分发与上架', '素材抓取-自动抓取本地/云端素材库：主图（1:1及3:4）、白底图、颜色SKU图、详情页切片', 'AI协助：按货号自动归集所需尺寸与类型素材到统一目录｜频率/标准：上新批次｜交付物：单款素材齐套包｜自检要点：检查主图两个比例是否齐全｜关联检查项：视觉质检', '', 'NONE', '素材专员', '对应部门主管', '按自检要点完成后进入管理检查清单', '{}'::jsonb, 24) ON CONFLICT (rule_code) DO NOTHING;
INSERT INTO cfg_check_rule_dict (rule_code, orig_seq_label, item_tier, dept_name, group_name, item_title, pass_standard, error_condition, severity_level, resp_role_label, notify_target_label, default_action_desc, threshold_params_json, sla_hours) VALUES ('EMP-026', '26', 'EMP_EXEC', '视觉组', '素材分发与上架', '批量上架-多电商平台后台批量上传、坑位精准回填', 'AI协助：按平台模板批量上传并回填坑位，AI校验字段完整｜频率/标准：上新批次｜交付物：上架完成清单｜自检要点：核对坑位与链接对应｜关联检查项：异常拦截', '', 'NONE', '上架专员', '对应部门主管', '按自检要点完成后进入管理检查清单', '{}'::jsonb, 24) ON CONFLICT (rule_code) DO NOTHING;
INSERT INTO cfg_check_rule_dict (rule_code, orig_seq_label, item_tier, dept_name, group_name, item_title, pass_standard, error_condition, severity_level, resp_role_label, notify_target_label, default_action_desc, threshold_params_json, sla_hours) VALUES ('EMP-028', '28', 'EMP_EXEC', '视觉组', '白底图优化', '前提-实拍原图保真', 'AI协助：AI归档原图并记录版本，确保后续处理基于原图｜频率/标准：每款｜交付物：原图留档记录｜自检要点：原图可追溯｜关联检查项：色差审核', '', 'NONE', '拍摄/设计', '对应部门主管', '按自检要点完成后进入管理检查清单', '{}'::jsonb, 24) ON CONFLICT (rule_code) DO NOTHING;
INSERT INTO cfg_check_rule_dict (rule_code, orig_seq_label, item_tier, dept_name, group_name, item_title, pass_standard, error_condition, severity_level, resp_role_label, notify_target_label, default_action_desc, threshold_params_json, sla_hours) VALUES ('EMP-029', '29', 'EMP_EXEC', '视觉组', '白底图优化', 'AI处理-服装主体分割、瑕疵光影修复、天猫纯白底', 'AI协助：AI做主体分割/基础光影修复/纯白底生成｜频率/标准：每款｜交付物：白底图成品｜自检要点：检查主体边缘是否干净｜关联检查项：色差审核', '', 'NONE', '设计', '对应部门主管', '按自检要点完成后进入管理检查清单', '{}'::jsonb, 24) ON CONFLICT (rule_code) DO NOTHING;
INSERT INTO cfg_check_rule_dict (rule_code, orig_seq_label, item_tier, dept_name, group_name, item_title, pass_standard, error_condition, severity_level, resp_role_label, notify_target_label, default_action_desc, threshold_params_json, sla_hours) VALUES ('EMP-030', '30', 'EMP_EXEC', '视觉组', '白底图优化', '核心原则-实拍原图打底，AI仅用于去背景与基础光影优化，严禁重绘面料纹理或AI套图', 'AI协助：AI处理时锁定纹理区域，仅改背景与光影｜频率/标准：每款｜交付物：合规白底图｜自检要点：比对纹理与原图一致｜关联检查项：色差审核', '', 'NONE', '设计', '对应部门主管', '按自检要点完成后进入管理检查清单', '{}'::jsonb, 24) ON CONFLICT (rule_code) DO NOTHING;
INSERT INTO cfg_check_rule_dict (rule_code, orig_seq_label, item_tier, dept_name, group_name, item_title, pass_standard, error_condition, severity_level, resp_role_label, notify_target_label, default_action_desc, threshold_params_json, sla_hours) VALUES ('EMP-031', '31', 'EMP_EXEC', '视觉组', '白底图优化', 'AI负责-80%常规款：批量抠图、去灰边、白底封装、多尺寸裁切', 'AI协助：常规款走批量流水线，非常规款自动转人工｜频率/标准：每款｜交付物：批量白底图｜自检要点：确认非常规款已转人工｜关联检查项：异常拦截', '', 'NONE', '设计', '对应部门主管', '按自检要点完成后进入管理检查清单', '{}'::jsonb, 24) ON CONFLICT (rule_code) DO NOTHING;
INSERT INTO cfg_check_rule_dict (rule_code, orig_seq_label, item_tier, dept_name, group_name, item_title, pass_standard, error_condition, severity_level, resp_role_label, notify_target_label, default_action_desc, threshold_params_json, sla_hours) VALUES ('EMP-001', '1', 'EMP_EXEC', '运营组', '评价与内容', '各渠道爆款基础评价+穿搭look晒图（抖音-天猫-视频号）', 'AI协助：AI归集三渠道爆款评价与买家秀，聚类提炼卖点与买家关注点｜频率/标准：每日/爆款更新｜交付物：卖点-买家需求清单｜自检要点：确认评价来源渠道对应正确｜关联检查项：属性核对、竞品评价对标', '', 'NONE', '渠道运营', '对应部门主管', '按自检要点完成后进入管理检查清单', '{}'::jsonb, 24) ON CONFLICT (rule_code) DO NOTHING;
INSERT INTO cfg_check_rule_dict (rule_code, orig_seq_label, item_tier, dept_name, group_name, item_title, pass_standard, error_condition, severity_level, resp_role_label, notify_target_label, default_action_desc, threshold_params_json, sla_hours) VALUES ('EMP-002', '2', 'EMP_EXEC', '运营组', '产品端', '新品自动上架-同步各渠道（抖音-天猫-视频号-小红书）', 'AI协助：以商品信息表+模特图/平铺细节图/尺码表为源，自动生成各渠道上架草稿｜频率/标准：上新批次｜交付物：四渠道上架草稿｜自检要点：核对类目/SKU与价格｜关联检查项：属性核对', '', 'NONE', '渠道运营', '对应部门主管', '按自检要点完成后进入管理检查清单', '{}'::jsonb, 24) ON CONFLICT (rule_code) DO NOTHING;
INSERT INTO cfg_check_rule_dict (rule_code, orig_seq_label, item_tier, dept_name, group_name, item_title, pass_standard, error_condition, severity_level, resp_role_label, notify_target_label, default_action_desc, threshold_params_json, sla_hours) VALUES ('EMP-004', '4', 'EMP_EXEC', '运营组', '产品端', '各渠道可售库存计算（抖音-天猫-视频号-小红书）', 'AI协助：按公式自动计算：采购*3-订单；新品入库*3-已发-订单；老品（销退在途+销退在仓）*3-订单｜频率/标准：每日多次｜交付物：各渠道可售库存表｜自检要点：抽算几款核对口径｜关联检查项：库存预警', '', 'NONE', '渠道运营', '对应部门主管', '按自检要点完成后进入管理检查清单', '{}'::jsonb, 24) ON CONFLICT (rule_code) DO NOTHING;
INSERT INTO cfg_check_rule_dict (rule_code, orig_seq_label, item_tier, dept_name, group_name, item_title, pass_standard, error_condition, severity_level, resp_role_label, notify_target_label, default_action_desc, threshold_params_json, sla_hours) VALUES ('EMP-037', '37', 'EMP_EXEC', '采购组', '重复性工作', '直播过后的销售数据过一遍，和运营对下哪些是爆款、热销、滞销品', 'AI协助：AI按直播场次汇总销售，自动分层爆款/热销/滞销｜频率/标准：每场直播后｜交付物：销售分层清单｜自检要点：与运营确认分层一致｜关联检查项：采购单复核', '', 'NONE', '采购专员', '对应部门主管', '按自检要点完成后进入管理检查清单', '{}'::jsonb, 24) ON CONFLICT (rule_code) DO NOTHING;
INSERT INTO cfg_check_rule_dict (rule_code, orig_seq_label, item_tier, dept_name, group_name, item_title, pass_standard, error_condition, severity_level, resp_role_label, notify_target_label, default_action_desc, threshold_params_json, sla_hours) VALUES ('EMP-038', '38', 'EMP_EXEC', '采购组', '重复性工作', '同运营确认款式的售卖追单、后续销量预估增长情况', 'AI协助：AI给销量预估区间与依据，供追单沟通（日常销量）｜频率/标准：每场/每日｜交付物：追单建议表｜自检要点：预估有数据依据｜关联检查项：履约交期复核', '', 'NONE', '采购专员', '对应部门主管', '按自检要点完成后进入管理检查清单', '{}'::jsonb, 24) ON CONFLICT (rule_code) DO NOTHING;
INSERT INTO cfg_check_rule_dict (rule_code, orig_seq_label, item_tier, dept_name, group_name, item_title, pass_standard, error_condition, severity_level, resp_role_label, notify_target_label, default_action_desc, threshold_params_json, sla_hours) VALUES ('EMP-039', '39', 'EMP_EXEC', '采购组', '重复性工作', '根据首日销量+日常出单+销售预估增长情况进行采购下单', 'AI协助：按三要素生成下单测算，AI出建议量，人确认｜频率/标准：按补货节奏｜交付物：采购单草稿｜自检要点：测算口径一致｜关联检查项：采购单复核', '', 'NONE', '采购专员', '对应部门主管', '按自检要点完成后进入管理检查清单', '{}'::jsonb, 24) ON CONFLICT (rule_code) DO NOTHING;
INSERT INTO cfg_check_rule_dict (rule_code, orig_seq_label, item_tier, dept_name, group_name, item_title, pass_standard, error_condition, severity_level, resp_role_label, notify_target_label, default_action_desc, threshold_params_json, sla_hours) VALUES ('EMP-040', '40', 'EMP_EXEC', '采购组', '重复性工作', '了解供应商的货的具体情况+产能情况', 'AI协助：AI汇总已录入的供应商档案与历史交期，产能人工核实｜频率/标准：下单前｜交付物：供应商档案摘要（产能来源：直播表供应商提供的信息）｜自检要点：产能信息人工复核｜关联检查项：履约交期复核', '', 'NONE', '采购专员', '对应部门主管', '按自检要点完成后进入管理检查清单', '{}'::jsonb, 24) ON CONFLICT (rule_code) DO NOTHING;
INSERT INTO cfg_check_rule_dict (rule_code, orig_seq_label, item_tier, dept_name, group_name, item_title, pass_standard, error_condition, severity_level, resp_role_label, notify_target_label, default_action_desc, threshold_params_json, sla_hours) VALUES ('EMP-041', '41', 'EMP_EXEC', '采购组', '重复性工作', '跟进货期、催货、品质等情况，反馈跟进', 'AI协助：按交期节点自动提醒跟进，品质问题联动客服品控｜频率/标准：每日｜交付物：跟进记录表｜自检要点：超期项已升级｜关联检查项：履约交期复核', '', 'NONE', '采购专员', '对应部门主管', '按自检要点完成后进入管理检查清单', '{}'::jsonb, 24) ON CONFLICT (rule_code) DO NOTHING;
INSERT INTO cfg_check_rule_dict (rule_code, orig_seq_label, item_tier, dept_name, group_name, item_title, pass_standard, error_condition, severity_level, resp_role_label, notify_target_label, default_action_desc, threshold_params_json, sla_hours) VALUES ('EMP-042', '42', 'EMP_EXEC', '采购组', '重复性工作', '仓库到货出入库的及时性和采购单的下单数据对比', 'AI协助：对接出入库数据，超时未入库自动列出，超出可接受采购单的数据报异常｜频率/标准：每日｜交付物：到货及时性清单+超出采购单的入库净数明细清单｜自检要点：与仓库数据一致及采购单净入库数（比例范围内一致）｜关联检查项：发货出入库异常复核', '', 'NONE', '采购专员', '对应部门主管', '按自检要点完成后进入管理检查清单', '{}'::jsonb, 24) ON CONFLICT (rule_code) DO NOTHING;
INSERT INTO cfg_check_rule_dict (rule_code, orig_seq_label, item_tier, dept_name, group_name, item_title, pass_standard, error_condition, severity_level, resp_role_label, notify_target_label, default_action_desc, threshold_params_json, sla_hours) VALUES ('EMP-043', '43', 'EMP_EXEC', '采购组', '重复性工作', '库存动态实时监控了解', 'AI协助：AI刷新库存看板，异常波动标注｜频率/标准：实时｜交付物：库存看板｜自检要点：口径与运营一致｜关联检查项：库存异常预警报备', '', 'NONE', '采购专员', '对应部门主管', '按自检要点完成后进入管理检查清单', '{}'::jsonb, 24) ON CONFLICT (rule_code) DO NOTHING;
INSERT INTO cfg_check_rule_dict (rule_code, orig_seq_label, item_tier, dept_name, group_name, item_title, pass_standard, error_condition, severity_level, resp_role_label, notify_target_label, default_action_desc, threshold_params_json, sla_hours) VALUES ('EMP-033', '33', 'EMP_EXEC', '客服组', '客服赋能', '以图搜款：客户发局部细节图，人工比对检索非常耗时', 'AI协助：AI以图搜图/特征匹配，快速定位店内相似款｜频率/标准：每次咨询｜交付物：相似款候选列表｜自检要点：确认款号与实物一致｜关联检查项：产品信息调取', '', 'NONE', '客服专员', '对应部门主管', '按自检要点完成后进入管理检查清单', '{}'::jsonb, 24) ON CONFLICT (rule_code) DO NOTHING;
INSERT INTO cfg_check_rule_dict (rule_code, orig_seq_label, item_tier, dept_name, group_name, item_title, pass_standard, error_condition, severity_level, resp_role_label, notify_target_label, default_action_desc, threshold_params_json, sla_hours) VALUES ('EMP-034', '34', 'EMP_EXEC', '客服组', '客服赋能', '产品信息调取：回复专业参数需频繁查阅资料', 'AI协助：全店款式参数录入知识库，输入款号即时提取卖点与参数｜频率/标准：每次咨询｜交付物：款式参数答复｜自检要点：参数与表格一致｜关联检查项：话术优化', '', 'NONE', '客服专员', '对应部门主管', '按自检要点完成后进入管理检查清单', '{}'::jsonb, 24) ON CONFLICT (rule_code) DO NOTHING;
INSERT INTO cfg_check_rule_dict (rule_code, orig_seq_label, item_tier, dept_name, group_name, item_title, pass_standard, error_condition, severity_level, resp_role_label, notify_target_label, default_action_desc, threshold_params_json, sla_hours) VALUES ('EMP-035', '35', 'EMP_EXEC', '客服组', '客服赋能', '话术优化：客诉话术人工整理效率低', 'AI协助：AI分析沟通记录，自动生成/润色/迭代话术｜频率/标准：每周｜交付物：话术库更新｜自检要点：人工审核后使用｜关联检查项：品控问题复盘', '', 'NONE', '客服专员', '对应部门主管', '按自检要点完成后进入管理检查清单', '{}'::jsonb, 24) ON CONFLICT (rule_code) DO NOTHING;
INSERT INTO cfg_check_rule_dict (rule_code, orig_seq_label, item_tier, dept_name, group_name, item_title, pass_standard, error_condition, severity_level, resp_role_label, notify_target_label, default_action_desc, threshold_params_json, sla_hours) VALUES ('CHK-054', '54', 'MGMT_CHECK', '商品组', '复核查看', '审核直播表信息资料完成进度', '直播表必备字段填写完整，信息与实际商品、价格、库存一致，并已按时提交', '必填项未完成、信息缺失、未按时提交，或直播表信息与商品资料不一致', 'LOW', '商品专员', '商品主管+总经理', '退回补齐后再进入直播排期', '{}'::jsonb, 72) ON CONFLICT (rule_code) DO NOTHING;
INSERT INTO cfg_check_rule_dict (rule_code, orig_seq_label, item_tier, dept_name, group_name, item_title, pass_standard, error_condition, severity_level, resp_role_label, notify_target_label, default_action_desc, threshold_params_json, sla_hours) VALUES ('CHK-055', '55', 'MGMT_CHECK', '商品组', '复核查看', '新款erp录入进度', '已上架新款均已录入ERP，字段与商品主数据一致', '已上架未录入ERP，或ERP中价格、SKU、商品信息不一致', 'LOW', '商品专员', '商品主管', '补录并核对；异常款暂停推广或直播', '{}'::jsonb, 72) ON CONFLICT (rule_code) DO NOTHING;
INSERT INTO cfg_check_rule_dict (rule_code, orig_seq_label, item_tier, dept_name, group_name, item_title, pass_standard, error_condition, severity_level, resp_role_label, notify_target_label, default_action_desc, threshold_params_json, sla_hours) VALUES ('CHK-056', '56', 'MGMT_CHECK', '商品组', '复核查看', '下单款及采购款货期进度，超期预警', '下单款、采购款均按节点跟进，货期异常已提前预警并回写处理结果', '货期超期未处理，或供应商延期未提前反馈，影响到货、上架、直播或发货', 'MEDIUM', '商品/采购', '采购主管+总经理', '通知采购跟进并回写货期；确认是否延期、补货、调整直播或取消订单', '{}'::jsonb, 24) ON CONFLICT (rule_code) DO NOTHING;
INSERT INTO cfg_check_rule_dict (rule_code, orig_seq_label, item_tier, dept_name, group_name, item_title, pass_standard, error_condition, severity_level, resp_role_label, notify_target_label, default_action_desc, threshold_params_json, sla_hours) VALUES ('CHK-NEW1', '新增', 'MGMT_CHECK', '商品组', '复核查看', '供应商资料是否齐全，供应商履约异常是否及时发现并闭环', '供应商资料完整；异常已预警；责任人明确；处理结果已回写；重大事项已提交主管确认', '新供应商资料未登记；老供应商资料缺失；供应商延期、资料错误、价格不一致、库存不符、少发错发、质量问题、售后超时等异常未预警或未闭环', 'MEDIUM', '商品/采购', '商品主管+总经理', '生成异常记录，通知供应商整改并回写结果；涉及合作、淘汰、价格、扣款、条款变更由商品主管+总经理确认', '{}'::jsonb, 24) ON CONFLICT (rule_code) DO NOTHING;
INSERT INTO cfg_check_rule_dict (rule_code, orig_seq_label, item_tier, dept_name, group_name, item_title, pass_standard, error_condition, severity_level, resp_role_label, notify_target_label, default_action_desc, threshold_params_json, sla_hours) VALUES ('CHK-NEW2', '新增', 'MGMT_CHECK', '商品组', '复核查看', '样衣是否登记、状态是否更新、借还是否有记录、异常样衣是否跟进', '样衣登记完整；借还记录完整；状态更新及时；异常样衣有人跟进；不影响选品、拍摄或直播', '样衣未登记；状态未更新；借还无记录；样衣找不到、损坏、丢失、长期未归还；待确认、待拍摄、待归还、异常状态无人跟进', 'LOW', '商品专员', '商品主管', '补录并核对样衣信息；补齐借还记录；追回或确认异常原因；逾期未处理升级商品主管', '{}'::jsonb, 72) ON CONFLICT (rule_code) DO NOTHING;
INSERT INTO cfg_check_rule_dict (rule_code, orig_seq_label, item_tier, dept_name, group_name, item_title, pass_standard, error_condition, severity_level, resp_role_label, notify_target_label, default_action_desc, threshold_params_json, sla_hours) VALUES ('CHK-017', '17', 'MGMT_CHECK', '视觉组', '店铺巡店', '首页海报-跳转链接', '链接可正常跳转且落地页匹配', '链接失效或指向错误', 'MEDIUM', '视觉装修岗', '视觉主管', '通知视觉修复链接', '{}'::jsonb, 24) ON CONFLICT (rule_code) DO NOTHING;
INSERT INTO cfg_check_rule_dict (rule_code, orig_seq_label, item_tier, dept_name, group_name, item_title, pass_standard, error_condition, severity_level, resp_role_label, notify_target_label, default_action_desc, threshold_params_json, sla_hours) VALUES ('CHK-018', '18', 'MGMT_CHECK', '视觉组', '店铺巡店', '主图-牛皮癣、极限词', '主图无牛皮癣与极限词', '主图出现牛皮癣或极限词', 'HIGH', '设计', '视觉主管+总经理', '下架换图并复核', '{}'::jsonb, 4) ON CONFLICT (rule_code) DO NOTHING;
INSERT INTO cfg_check_rule_dict (rule_code, orig_seq_label, item_tier, dept_name, group_name, item_title, pass_standard, error_condition, severity_level, resp_role_label, notify_target_label, default_action_desc, threshold_params_json, sla_hours) VALUES ('CHK-019', '19', 'MGMT_CHECK', '视觉组', '店铺巡店', '详情页-尺码表完整性', '尺码表字段齐全', '尺码表缺项或与商品不符', 'LOW', '详情设计', '视觉主管', '补录尺码表', '{}'::jsonb, 72) ON CONFLICT (rule_code) DO NOTHING;
INSERT INTO cfg_check_rule_dict (rule_code, orig_seq_label, item_tier, dept_name, group_name, item_title, pass_standard, error_condition, severity_level, resp_role_label, notify_target_label, default_action_desc, threshold_params_json, sla_hours) VALUES ('CHK-020', '20', 'MGMT_CHECK', '视觉组', '店铺巡店', '价格机制-展示准确性', '展示价与台账一致', '展示价与台账不符', 'HIGH', '视觉/运营', '总经理', '修正展示价并复核', '{}'::jsonb, 4) ON CONFLICT (rule_code) DO NOTHING;
INSERT INTO cfg_check_rule_dict (rule_code, orig_seq_label, item_tier, dept_name, group_name, item_title, pass_standard, error_condition, severity_level, resp_role_label, notify_target_label, default_action_desc, threshold_params_json, sla_hours) VALUES ('CHK-021', '21', 'MGMT_CHECK', '视觉组', '店铺巡店', '关注重点-面料成分描述与吊牌是否一致（防职业打假）', '描述与吊牌逐项一致', '成分描述与吊牌不一致', 'HIGH', '详情设计', '总经理+合规', '立即修正并留痕，防职业打假', '{}'::jsonb, 4) ON CONFLICT (rule_code) DO NOTHING;
INSERT INTO cfg_check_rule_dict (rule_code, orig_seq_label, item_tier, dept_name, group_name, item_title, pass_standard, error_condition, severity_level, resp_role_label, notify_target_label, default_action_desc, threshold_params_json, sla_hours) VALUES ('CHK-022', '22', 'MGMT_CHECK', '视觉组', '店铺巡店', '关注重点-促销利益点（跨店满减/券后价）是否算错、过期是否及时下线', '算错即提示，过期即下线', '券后价/满减算错或过期未下线', 'HIGH', '活动运营', '总经理', '下线错误活动并复算', '{}'::jsonb, 4) ON CONFLICT (rule_code) DO NOTHING;
INSERT INTO cfg_check_rule_dict (rule_code, orig_seq_label, item_tier, dept_name, group_name, item_title, pass_standard, error_condition, severity_level, resp_role_label, notify_target_label, default_action_desc, threshold_params_json, sla_hours) VALUES ('CHK-025', '25', 'MGMT_CHECK', '视觉组', '素材分发与上架', 'AI视觉质检（前置）-色号一致性校验、页面违禁词检查、sku与规格颜色图不一致、尺寸合规裁剪', '四项均通过方可发布', '色号不一致/含违禁词/sku与规格颜色图不一致/尺寸不合规', 'MEDIUM', '素材/上架岗', '视觉主管', '拦截发布并返工', '{}'::jsonb, 24) ON CONFLICT (rule_code) DO NOTHING;
INSERT INTO cfg_check_rule_dict (rule_code, orig_seq_label, item_tier, dept_name, group_name, item_title, pass_standard, error_condition, severity_level, resp_role_label, notify_target_label, default_action_desc, threshold_params_json, sla_hours) VALUES ('CHK-027', '27', 'MGMT_CHECK', '视觉组', '素材分发与上架', '异常处理-输出异常拦截', '异常项发布前被拦截', '异常未拦截即发布', 'MEDIUM', '上架岗', '视觉主管', '拦截并派单修复', '{}'::jsonb, 24) ON CONFLICT (rule_code) DO NOTHING;
INSERT INTO cfg_check_rule_dict (rule_code, orig_seq_label, item_tier, dept_name, group_name, item_title, pass_standard, error_condition, severity_level, resp_role_label, notify_target_label, default_action_desc, threshold_params_json, sla_hours) VALUES ('CHK-032', '32', 'MGMT_CHECK', '视觉组', '白底图优化', '设计师负责-制定光影基准参数、审核色差保真度', '色差在基准参数范围内', '色差超出基准或纹理被重绘', 'HIGH', '设计师', '总经理', '退回重做并复核纹理', '{"max_delta_e":2.50,"min_texture_ssim":0.98,"provisional":true}'::jsonb, 4) ON CONFLICT (rule_code) DO NOTHING;
INSERT INTO cfg_check_rule_dict (rule_code, orig_seq_label, item_tier, dept_name, group_name, item_title, pass_standard, error_condition, severity_level, resp_role_label, notify_target_label, default_action_desc, threshold_params_json, sla_hours) VALUES ('CHK-003', '3', 'MGMT_CHECK', '运营组', '产品端', '新品上架-属性核对（整链接）', '类目/SKU-SKC/颜色/尺码/编码/价格/成分/尺码推荐/质检报告/报关单/发货时间/发货模板齐全且一致', '任一属性缺失或与商品表不符', 'MEDIUM', '渠道运营', '运营主管+总经理', '拦截上架并派回上架专员补正', '{}'::jsonb, 24) ON CONFLICT (rule_code) DO NOTHING;
INSERT INTO cfg_check_rule_dict (rule_code, orig_seq_label, item_tier, dept_name, group_name, item_title, pass_standard, error_condition, severity_level, resp_role_label, notify_target_label, default_action_desc, threshold_params_json, sla_hours) VALUES ('CHK-005', '5', 'MGMT_CHECK', '运营组', '产品端', '竞品评价对标分析', '每周输出对标差异，机会点有原文支撑', '我方差评主题集中在竞品少有提及处', 'LOW', '渠道运营', '运营主管', '转商品与运营复盘机会点', '{}'::jsonb, 72) ON CONFLICT (rule_code) DO NOTHING;
INSERT INTO cfg_check_rule_dict (rule_code, orig_seq_label, item_tier, dept_name, group_name, item_title, pass_standard, error_condition, severity_level, resp_role_label, notify_target_label, default_action_desc, threshold_params_json, sla_hours) VALUES ('CHK-006', '6', 'MGMT_CHECK', '运营组', '店铺预警', '各渠道店铺库存预警', '低于阈值即预警并提示补货', '任一渠道库存低于安全线', 'MEDIUM', '数据专员+运营', '采购+运营主管+总经理', '推送补货提示给采购和运营', '{"min_safety_stock_qty":15,"provisional":true}'::jsonb, 24) ON CONFLICT (rule_code) DO NOTHING;
INSERT INTO cfg_check_rule_dict (rule_code, orig_seq_label, item_tier, dept_name, group_name, item_title, pass_standard, error_condition, severity_level, resp_role_label, notify_target_label, default_action_desc, threshold_params_json, sla_hours) VALUES ('CHK-007', '7', 'MGMT_CHECK', '运营组', '店铺预警', '各渠道店铺订单超时预警', '临期订单在档位内全部筛出', '订单逼近超时档位未处理', 'MEDIUM', '运营/客服发货岗', '运营主管+总经理', '派单催发并回传结果', '{"buckets_hours":[24,48,72,168],"warn_lead_hours":[4,8,18,24]}'::jsonb, 24) ON CONFLICT (rule_code) DO NOTHING;
INSERT INTO cfg_check_rule_dict (rule_code, orig_seq_label, item_tier, dept_name, group_name, item_title, pass_standard, error_condition, severity_level, resp_role_label, notify_target_label, default_action_desc, threshold_params_json, sla_hours) VALUES ('CHK-008', '8', 'MGMT_CHECK', '运营组', '店铺预警', '价格异常预警', '活动价=售卖价，福利款低于原价有登记', '售卖价/活动价与台账不符', 'HIGH', '运营价格维护岗', '运营主管+总经理', '冻结异常价并通知运营复核', '{}'::jsonb, 4) ON CONFLICT (rule_code) DO NOTHING;
INSERT INTO cfg_check_rule_dict (rule_code, orig_seq_label, item_tier, dept_name, group_name, item_title, pass_standard, error_condition, severity_level, resp_role_label, notify_target_label, default_action_desc, threshold_params_json, sla_hours) VALUES ('CHK-009', '9', 'MGMT_CHECK', '运营组', '店铺预警', '流量异常波动预警', '异常涨跌触发并给出可能原因', '访客或转化率异常涨跌', 'MEDIUM', '投放/运营岗', '运营主管', '提示运营核查投放/活动', '{"min_uv_sample":100,"uv_fluct_pct":30.0,"cvr_drop_pct":25.0,"provisional":true}'::jsonb, 24) ON CONFLICT (rule_code) DO NOTHING;
INSERT INTO cfg_check_rule_dict (rule_code, orig_seq_label, item_tier, dept_name, group_name, item_title, pass_standard, error_condition, severity_level, resp_role_label, notify_target_label, default_action_desc, threshold_params_json, sla_hours) VALUES ('CHK-010', '10', 'MGMT_CHECK', '运营组', '店铺预警', '退款退货异常预警', '超阈值预警并定位问题商品/批次', '退款率或退货率超过阈值', 'MEDIUM', '运营/商品', '运营主管+客服主管+总经理', '转客服-品控-运营复盘与批次核查', '{"min_order_sample":20,"max_refund_rate_pct":45.0,"max_return_rate_pct":55.0,"max_quality_return_pct":8.0,"provisional":true}'::jsonb, 24) ON CONFLICT (rule_code) DO NOTHING;
INSERT INTO cfg_check_rule_dict (rule_code, orig_seq_label, item_tier, dept_name, group_name, item_title, pass_standard, error_condition, severity_level, resp_role_label, notify_target_label, default_action_desc, threshold_params_json, sla_hours) VALUES ('CHK-011', '11', 'MGMT_CHECK', '运营组', '店铺预警', '违规/降权风险预警', '命中违规词即预警，人工复核', '命中违规词或风险表达', 'HIGH', '视觉+运营', '总经理+合规', '下架整改并复核后恢复', '{}'::jsonb, 4) ON CONFLICT (rule_code) DO NOTHING;
INSERT INTO cfg_check_rule_dict (rule_code, orig_seq_label, item_tier, dept_name, group_name, item_title, pass_standard, error_condition, severity_level, resp_role_label, notify_target_label, default_action_desc, threshold_params_json, sla_hours) VALUES ('CHK-013', '13', 'MGMT_CHECK', '运营组', '团队管理', '各渠道工作进度汇报-结果汇报（周/月）', '未完成项标注责任人与原因', '计划工作未完成且无说明', 'MEDIUM', '各组员', '运营主管+总经理', '督办未完成项并回写结果', '{}'::jsonb, 24) ON CONFLICT (rule_code) DO NOTHING;
INSERT INTO cfg_check_rule_dict (rule_code, orig_seq_label, item_tier, dept_name, group_name, item_title, pass_standard, error_condition, severity_level, resp_role_label, notify_target_label, default_action_desc, threshold_params_json, sla_hours) VALUES ('CHK-014', '14', 'MGMT_CHECK', '运营组', '团队管理', '组内中台（复盘、每周新品卖点）', '沉淀条目可检索、可复用', '高频问题重复出现未沉淀', 'LOW', '运营主管', '运营主管', '补充知识条目并更新工作台', '{}'::jsonb, 72) ON CONFLICT (rule_code) DO NOTHING;
INSERT INTO cfg_check_rule_dict (rule_code, orig_seq_label, item_tier, dept_name, group_name, item_title, pass_standard, error_condition, severity_level, resp_role_label, notify_target_label, default_action_desc, threshold_params_json, sla_hours) VALUES ('CHK-044', '44', 'MGMT_CHECK', '采购组', '复核点', '价格和合作方式复核：采购价格差异和可谈判空间点、合作方式', '差异有依据，合作方式留痕', '采购价明显高于历史或同类', 'MEDIUM', '采购主管', '采购主管', '触发议价复核', '{"max_over_hist_pct":0.0,"max_over_cat_avg_pct":10.0,"provisional":true}'::jsonb, 24) ON CONFLICT (rule_code) DO NOTHING;
INSERT INTO cfg_check_rule_dict (rule_code, orig_seq_label, item_tier, dept_name, group_name, item_title, pass_standard, error_condition, severity_level, resp_role_label, notify_target_label, default_action_desc, threshold_params_json, sla_hours) VALUES ('CHK-045', '45', 'MGMT_CHECK', '采购组', '复核点', '采购单复核：采购单比例是否异常、虚高尤其重视', '比例在历史合理区间', '比例异常或超量（原文“需高”经采购组长确认为“虚高尤其重视”）', 'MEDIUM', '采购专员', '采购主管+总经理', '拦截采购单并人工复核', '{"max_over_order_rate_pct":20.0,"max_size_ratio_dev_pct":10.0,"provisional":true}'::jsonb, 24) ON CONFLICT (rule_code) DO NOTHING;
INSERT INTO cfg_check_rule_dict (rule_code, orig_seq_label, item_tier, dept_name, group_name, item_title, pass_standard, error_condition, severity_level, resp_role_label, notify_target_label, default_action_desc, threshold_params_json, sla_hours) VALUES ('CHK-046', '46', 'MGMT_CHECK', '采购组', '复核点', '履约交期跟进复核：供应商履约期和出货量情况', '按交期履约，偏差有说明', '履约延期或出货量偏差（偏差比例需事先确定）', 'MEDIUM', '采购专员', '采购主管/跟单', '催货并更新交期', '{"max_shipment_diff_pct":5.0,"provisional":true}'::jsonb, 24) ON CONFLICT (rule_code) DO NOTHING;
INSERT INTO cfg_check_rule_dict (rule_code, orig_seq_label, item_tier, dept_name, group_name, item_title, pass_standard, error_condition, severity_level, resp_role_label, notify_target_label, default_action_desc, threshold_params_json, sla_hours) VALUES ('CHK-047', '47', 'MGMT_CHECK', '采购组', '复核点', '发货出入库异常复核', '单据与实物一致；出入库净数与采购单数量在可接受容差比范围内一致（容差比需事先规定）', '发货/出入库数据对不上，或超出采购单容差比', 'MEDIUM', '采购/仓库', '采购主管', '核查差异并更正', '{"max_inbound_tolerance_pct":3.0,"max_inbound_delay_hours":24,"provisional":true}'::jsonb, 24) ON CONFLICT (rule_code) DO NOTHING;
INSERT INTO cfg_check_rule_dict (rule_code, orig_seq_label, item_tier, dept_name, group_name, item_title, pass_standard, error_condition, severity_level, resp_role_label, notify_target_label, default_action_desc, threshold_params_json, sla_hours) VALUES ('CHK-048', '48', 'MGMT_CHECK', '采购组', '复核点', '库存异常预警报备', '异常库存及时报备', '库存异常未报备', 'MEDIUM', '采购专员/仓库', '总经理', '触发报备并通知相关岗位', '{}'::jsonb, 24) ON CONFLICT (rule_code) DO NOTHING;
INSERT INTO cfg_check_rule_dict (rule_code, orig_seq_label, item_tier, dept_name, group_name, item_title, pass_standard, error_condition, severity_level, resp_role_label, notify_target_label, default_action_desc, threshold_params_json, sla_hours) VALUES ('CHK-036', '36', 'MGMT_CHECK', '客服组', '客服赋能', '品控问题复盘', '高频/重大质量问题有对应标准应答话术，且同类问题有复盘', '高频/重大质量问题缺少标准应答话术，且同类问题重复出现', 'MEDIUM', '客服主管', '客服主管+后道仓管（采购需知会）', '①梳理高频问题清单，补齐标准话术并落地；②将高频款式生成预警单通知后道仓管，每月对比复盘验证品控是否改善', '{}'::jsonb, 24) ON CONFLICT (rule_code) DO NOTHING;

COMMIT;