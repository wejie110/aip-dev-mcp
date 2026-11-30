-- =====================================================================
-- HIAIP 走查与测试登记平台 —— 初始化脚本 V1.0.0（MySQL 8.0 版）
-- 目标：10.18.8.157:3306 / 库 aip_qa   （实测 8.0.46-0ubuntu0.24.04.5，hostname u157）
-- 账号：aip（实测具备全局 CREATE / ALTER / DROP 权限）
--
-- 相对 5.7 版用到的 8.0 能力：
--   * JSON 列 + 多值索引(multi-valued index, 8.0.17+)  → tags 可直接 MEMBER OF 检索
--   * CHECK 约束（8.0.16+ 真实强制）                    → 枚举值脏数据在库层被拒
--   * 窗口函数                                          → 视图一次取「最近一轮」，不再嵌套子查询
--   * 生成列(STORED) + 索引                             → cnt_total 等派生字段可排序
--   * utf8mb4_0900_ai_ci
--
-- 红线：本库只登记走查/测试结论，不镜像任何业务库数据。
-- 脚本可重复执行（IF NOT EXISTS）；列变更另出 update 脚本。
-- =====================================================================

CREATE DATABASE IF NOT EXISTS `aip_qa`
  DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;

USE `aip_qa`;

-- ---------------------------------------------------------------------
-- 1. 需求登记
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `qa_requirement` (
  `id`            bigint       NOT NULL AUTO_INCREMENT,
  `jira_no`       varchar(64)  NOT NULL                COMMENT '主需求号，如 HIAIP-8287',
  `related_jira`  json         NOT NULL DEFAULT (JSON_ARRAY()) COMMENT '同批其它需求号数组，如 ["HIAIP-8248","HIAIP-8249"]',
  `title`         varchar(255) NOT NULL                COMMENT '需求名称',
  `customer`      varchar(64)  DEFAULT NULL            COMMENT '客户/项目：天福/喜旺/南非/南国/爱森',
  `category`      varchar(64)  DEFAULT NULL            COMMENT '类别：单据/报表/支付/主数据/前端页面/接口透传/定时任务',
  `version`       varchar(32)  DEFAULT NULL            COMMENT '所属版本，如 4.3.1',
  `requester`     varchar(64)  DEFAULT NULL            COMMENT '需求提出人',
  `services`      json         DEFAULT NULL            COMMENT '参与服务数组，如 ["aip-nsos","aip-sale"]',
  `sd_doc_path`   varchar(500) DEFAULT NULL            COMMENT 'SD 设计文档绝对路径',
  `sd_doc_hash`   char(64)     DEFAULT NULL            COMMENT 'SD 内容 sha256，变更后提示用例需复核',
  `accept_basis`  text                                 COMMENT '判定依据清单（xlsx/FDD/确认事项，及其它材料是否仅参考）',
  `status`        varchar(24)  NOT NULL DEFAULT 'draft' COMMENT '需求状态',
  `final_verdict` varchar(24)  DEFAULT NULL            COMMENT '最终结论：pass/pass_with_risk/fail/on_hold',
  `verdict_note`  text                                 COMMENT '最终走查方案与放行意见（含不测项及原因）',
  `first_run_at`  datetime     DEFAULT NULL,
  `last_run_at`   datetime     DEFAULT NULL,
  `accepted_at`   datetime     DEFAULT NULL,
  `created_at`    datetime     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at`    datetime     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_jira` (`jira_no`),
  KEY `idx_status` (`status`),
  KEY `idx_customer` (`customer`, `version`),
  CONSTRAINT `ck_req_status` CHECK (`status` IN
    ('draft','design_done','reviewing','fixing','retesting','accepted','accepted_with_risk','on_hold')),
  CONSTRAINT `ck_req_verdict` CHECK (`final_verdict` IS NULL OR `final_verdict` IN
    ('pass','pass_with_risk','fail','on_hold'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='需求登记';

-- ---------------------------------------------------------------------
-- 2. 走查/测试范围项　「最终走查方案」= 本表 in_scope 集合 + skip_reason
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `qa_scope_item` (
  `id`             bigint       NOT NULL AUTO_INCREMENT,
  `requirement_id` bigint       NOT NULL,
  `item_type`      varchar(16)  NOT NULL                COMMENT 'api/feature/page/job/config/mq',
  `item_code`      varchar(128) NOT NULL                COMMENT 'nsos.confirmZcys / pos/ScreenAd.vue / job:xxx',
  `item_name`      varchar(255) DEFAULT NULL            COMMENT '中文名',
  `service`        varchar(64)  DEFAULT NULL            COMMENT '所属服务',
  `entry`          varchar(255) DEFAULT NULL            COMMENT '代码入口 Controller.方法 / 文件路径',
  `impl_class`     varchar(255) DEFAULT NULL            COMMENT '实现类（取 intf_define.impl_class）',
  `db_tables`      varchar(500) DEFAULT NULL            COMMENT '涉及库表，逗号分隔',
  `doc_section`    varchar(255) DEFAULT NULL            COMMENT 'SD 章节',
  `in_scope`       tinyint(1)   NOT NULL DEFAULT 1      COMMENT '1=本轮范围内 0=明确不做',
  `skip_reason`    varchar(500) DEFAULT NULL            COMMENT '不测原因',
  `created_at`     datetime     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at`     datetime     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_req_item` (`requirement_id`, `item_type`, `item_code`),
  KEY `idx_req` (`requirement_id`, `in_scope`),
  CONSTRAINT `ck_scope_type` CHECK (`item_type` IN ('api','feature','page','job','config','mq')),
  CONSTRAINT `ck_scope_inscope` CHECK (`in_scope` IN (0,1)),
  CONSTRAINT `ck_scope_skip` CHECK (`in_scope` = 1 OR `skip_reason` IS NOT NULL)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='走查/测试范围项';

-- ---------------------------------------------------------------------
-- 3. 执行轮次（一轮 = 一份报告；走查与测试可同轮）
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `qa_run` (
  `id`             bigint       NOT NULL AUTO_INCREMENT,
  `run_no`         varchar(64)  NOT NULL                COMMENT '轮次号 8287-R2-20261124，人工可读且唯一',
  `requirement_id` bigint       NOT NULL,
  `run_type`       varchar(16)  NOT NULL DEFAULT 'mixed' COMMENT 'walkthrough/apitest/mixed',
  `round_no`       int          NOT NULL DEFAULT 1      COMMENT '第几轮',
  `title`          varchar(255) DEFAULT NULL            COMMENT '本轮说明',
  `env`            varchar(255) DEFAULT NULL            COMMENT '网关/库/门店/分片',
  `code_version`   varchar(128) DEFAULT NULL            COMMENT '分支@commit',
  `operator`       varchar(64)  DEFAULT NULL            COMMENT '执行人',
  `started_at`     datetime     DEFAULT NULL,
  `finished_at`    datetime     DEFAULT NULL,
  `verdict`        varchar(16)  DEFAULT NULL            COMMENT '总判定',
  `cnt_pass`       int          NOT NULL DEFAULT 0,
  `cnt_fail`       int          NOT NULL DEFAULT 0,
  `cnt_blocked`    int          NOT NULL DEFAULT 0,
  `cnt_skip`       int          NOT NULL DEFAULT 0,
  `cnt_not_run`    int          NOT NULL DEFAULT 0,
  `cnt_total`      int          GENERATED ALWAYS AS
                   (`cnt_pass` + `cnt_fail` + `cnt_blocked` + `cnt_skip` + `cnt_not_run`) STORED
                                                          COMMENT '生成列：用例总数',
  `summary_md`     text                                 COMMENT '结论摘要（渲染报告第一章）',
  `report_path`    varchar(500) DEFAULT NULL            COMMENT '渲染出的 md 报告路径',
  `data_dir`       varchar(500) DEFAULT NULL            COMMENT 'run.json 与证据目录',
  `note`           text,
  `created_at`     datetime     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at`     datetime     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_run_no` (`run_no`),
  KEY `idx_req_round` (`requirement_id`, `round_no`),
  KEY `idx_verdict` (`verdict`),
  CONSTRAINT `ck_run_type` CHECK (`run_type` IN ('walkthrough','apitest','mixed')),
  CONSTRAINT `ck_run_verdict` CHECK (`verdict` IS NULL OR `verdict` IN ('PASS','FAIL','BLOCKED','MIXED','NOT_RUN'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='走查/测试执行轮次';

-- ---------------------------------------------------------------------
-- 4. 走查发现（跨轮次稳定身份；status 演进即历史）
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `qa_review_finding` (
  `id`              bigint       NOT NULL AUTO_INCREMENT,
  `requirement_id`  bigint       NOT NULL,
  `finding_no`      varchar(32)  NOT NULL                COMMENT '需求内稳定编号 F1/D1/Q1',
  `first_run_id`    bigint       NOT NULL                COMMENT '首次提出轮次',
  `last_run_id`     bigint       DEFAULT NULL            COMMENT '最近涉及轮次',
  `finding_type`    varchar(24)  NOT NULL                COMMENT '类型',
  `severity`        varchar(16)  DEFAULT NULL            COMMENT '级别',
  `title`           varchar(255) NOT NULL,
  `location`        varchar(500) DEFAULT NULL            COMMENT '文件:行号',
  `basis`           varchar(500) DEFAULT NULL            COMMENT '口径出处：文件+行号+原文',
  `expectation`     text                                 COMMENT '要求是什么',
  `actual`          text                                 COMMENT '实现/实测是什么',
  `impact`          text                                 COMMENT '影响（首轮影响…现已修复）',
  `suggestion`      text                                 COMMENT '建议/修法',
  `status`          varchar(24)  NOT NULL DEFAULT 'open' COMMENT '处置状态',
  `resolved_run_id` bigint       DEFAULT NULL            COMMENT '在哪轮确认修复/关闭',
  `created_at`      datetime     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at`      datetime     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_req_finding` (`requirement_id`, `finding_no`),
  KEY `idx_run` (`last_run_id`),
  KEY `idx_open` (`requirement_id`, `status`, `severity`),
  CONSTRAINT `ck_finding_type` CHECK (`finding_type` IN
    ('defect','non_blocking','doc_outdated','doc_conflict','impl_decision','question')),
  CONSTRAINT `ck_finding_sev` CHECK (`severity` IS NULL OR `severity` IN ('blocker','major','minor','info')),
  CONSTRAINT `ck_finding_status` CHECK (`status` IN
    ('open','fixed','wontfix','clarified','accepted_asis','closed'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='走查发现';

-- ---------------------------------------------------------------------
-- 5. 用例资产（case_key 语义键，支持跨需求复用统计）
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `qa_test_case` (
  `id`              bigint       NOT NULL AUTO_INCREMENT,
  `requirement_id`  bigint       NOT NULL,
  `scope_item_id`   bigint       DEFAULT NULL            COMMENT '归属接口/功能',
  `case_key`        varchar(64)  NOT NULL                COMMENT '需求内用例键 C01 / VALID-REQUIRED-MISSING',
  `title`           varchar(255) NOT NULL                COMMENT '场景名',
  `category`        varchar(32)  DEFAULT NULL            COMMENT '类别',
  `priority`        varchar(8)   DEFAULT NULL            COMMENT 'P0/P1/P2',
  `precondition`    text                                 COMMENT '前置条件',
  `input_template`  json         DEFAULT NULL            COMMENT '入参模板（支持占位符字符串）',
  `expected`        text                                 COMMENT '预期结果（按文档独立推导）',
  `source`          varchar(24)  DEFAULT NULL            COMMENT 'sd_test_item/manual/defect_regression/matrix',
  `sd_ref`          varchar(255) DEFAULT NULL            COMMENT 'SD 章节或测试项编号',
  `tags`            json         NOT NULL DEFAULT (JSON_ARRAY()) COMMENT '标签数组 ["缓存","分片"]',
  `is_active`       tinyint(1)   NOT NULL DEFAULT 1      COMMENT '0=已废弃',
  `created_at`      datetime     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at`      datetime     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_req_case` (`requirement_id`, `case_key`),
  KEY `idx_scope` (`scope_item_id`),
  KEY `idx_cat` (`category`, `priority`),
  -- 注意：不要给 tags 建多值索引。JSON 列只能用表达式默认值 DEFAULT (JSON_ARRAY())，
  -- 二者组合下省略该列的 INSERT 会报 3903 Invalid JSON value for CAST（实测 8.0.46）。
  -- tags 检索量极小，JSON_CONTAINS / MEMBER OF 全表扫足够。
  CONSTRAINT `ck_case_cat` CHECK (`category` IS NULL OR `category` IN
    ('normal','validation','boundary','no_data','cache','push','concurrency','regression')),
  CONSTRAINT `ck_case_prio` CHECK (`priority` IS NULL OR `priority` IN ('P0','P1','P2')),
  CONSTRAINT `ck_case_source` CHECK (`source` IS NULL OR `source` IN
    ('sd_test_item','manual','defect_regression','matrix')),
  CONSTRAINT `ck_case_active` CHECK (`is_active` IN (0,1)),
  CONSTRAINT `ck_case_expected` CHECK (CHAR_LENGTH(`expected`) > 0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='测试用例资产';

-- ---------------------------------------------------------------------
-- 6. 用例执行快照（一轮 × 一条用例 × 一次调用 = 一行）
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `qa_case_run` (
  `id`                bigint      NOT NULL AUTO_INCREMENT,
  `run_id`            bigint      NOT NULL,
  `case_id`           bigint      DEFAULT NULL            COMMENT '关联用例；临时用例可空',
  `case_key`          varchar(64) NOT NULL                COMMENT '冗余，防用例改名',
  `scope_code`        varchar(128) DEFAULT NULL           COMMENT '冗余：接口方法名/页面标识',
  `seq`               int         NOT NULL DEFAULT 1      COMMENT '同 run 同 case 的第几次调用',
  `verdict`           varchar(16) NOT NULL                COMMENT '判定',
  `input_json`        json        DEFAULT NULL            COMMENT '实际入参',
  `expected_snapshot` text                                COMMENT '本次预期快照',
  `actual_json`       json        DEFAULT NULL            COMMENT '实际响应/实际值',
  `assertion`         text                                COMMENT '断言要点/逐字段差异',
  `fail_reason`       varchar(500) DEFAULT NULL           COMMENT '失败/阻塞原因一句话',
  `fail_owner`        varchar(16) DEFAULT NULL            COMMENT '归因',
  `evidence_id`       bigint      DEFAULT NULL,
  `cost_ms`           int         DEFAULT NULL            COMMENT '耗时（缓存命中判定用）',
  `executed_at`       datetime    DEFAULT NULL,
  `created_at`        datetime    NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `idx_run` (`run_id`),
  KEY `idx_case` (`case_id`),
  KEY `idx_verdict` (`run_id`, `verdict`),
  KEY `idx_owner` (`fail_owner`),
  CONSTRAINT `ck_cr_verdict` CHECK (`verdict` IN ('PASS','FAIL','BLOCKED','SKIP','NOT_RUN')),
  CONSTRAINT `ck_cr_owner` CHECK (`fail_owner` IS NULL OR `fail_owner` IN
    ('our_code','our_input','our_data','env','vendor','unknown')),
  -- 非 PASS 必须有一句话说明：把「失败先落到我方输入/代码/造数」的口径变成库约束
  CONSTRAINT `ck_cr_reason` CHECK (`verdict` = 'PASS' OR `fail_reason` IS NOT NULL)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='用例执行结果';

-- ---------------------------------------------------------------------
-- 7. 证据（日志原文/响应/SQL 结果/脚本/截图）
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `qa_evidence` (
  `id`             bigint       NOT NULL AUTO_INCREMENT,
  `requirement_id` bigint       NOT NULL,
  `run_id`         bigint       DEFAULT NULL,
  `owner_type`     varchar(16)  NOT NULL                COMMENT 'finding/case_run/run',
  `owner_id`       bigint       NOT NULL,
  `kind`           varchar(24)  NOT NULL                COMMENT 'log/sql/resp/file/screenshot/script',
  `title`          varchar(255) DEFAULT NULL,
  `content`        mediumtext                           COMMENT '内容原文（≤256KB 内嵌）',
  `file_path`      varchar(500) DEFAULT NULL            COMMENT '大文件路径',
  `sha256`         char(64)     DEFAULT NULL            COMMENT '内容指纹，同证据去重',
  `captured_at`    datetime     DEFAULT NULL,
  `created_at`     datetime     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `idx_owner` (`owner_type`, `owner_id`),
  KEY `idx_run` (`run_id`),
  KEY `idx_sha` (`sha256`),
  CONSTRAINT `ck_ev_owner` CHECK (`owner_type` IN ('finding','case_run','run')),
  CONSTRAINT `ck_ev_kind` CHECK (`kind` IN ('log','sql','resp','file','screenshot','script'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='证据';

-- ---------------------------------------------------------------------
-- 8. 测试数据登记（造了什么、覆盖什么钉子、清没清）
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `qa_dataset` (
  `id`             bigint       NOT NULL AUTO_INCREMENT,
  `requirement_id` bigint       NOT NULL,
  `run_id`         bigint       DEFAULT NULL,
  `env_db`         varchar(64)  DEFAULT NULL            COMMENT '物理库 aip4_nsos',
  `table_name`     varchar(128) NOT NULL                COMMENT '表名（可含分片后缀）',
  `shard_no`       int          DEFAULT NULL,
  `data_key`       varchar(128) DEFAULT NULL            COMMENT '门店/款机/伙伴编码',
  `prefix`         varchar(64)  DEFAULT NULL            COMMENT '清理用单号前缀 TEST8287',
  `row_count`      int          DEFAULT NULL,
  `keyword`        varchar(255) DEFAULT NULL            COMMENT '覆盖点：日期错位/净额0/区间左闭右开',
  `cleaned`        tinyint(1)   NOT NULL DEFAULT 0,
  `cleaned_at`     datetime     DEFAULT NULL,
  `created_at`     datetime     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `idx_req` (`requirement_id`),
  KEY `idx_clean` (`cleaned`),
  KEY `idx_table` (`env_db`, `table_name`),
  CONSTRAINT `ck_ds_clean` CHECK (`cleaned` IN (0,1))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='测试数据登记';

-- =====================================================================
-- 视图
-- =====================================================================

-- 视图 1：需求看板（窗口函数取最近一轮，8.0 专用）
CREATE OR REPLACE VIEW `v_qa_requirement_board` AS
SELECT
  r.`id`, r.`jira_no`, r.`related_jira`, r.`title`, r.`customer`, r.`category`,
  r.`version`, r.`status`, r.`final_verdict`, r.`last_run_at`,
  COALESCE(x.`run_cnt`, 0)      AS `run_cnt`,
  x.`last_round`,
  x.`last_verdict`,
  x.`last_cnt_pass`,
  x.`last_cnt_fail`,
  x.`last_cnt_blocked`,
  x.`last_cnt_not_run`,
  (SELECT COUNT(*) FROM `qa_review_finding` f
     WHERE f.`requirement_id` = r.`id` AND f.`status` = 'open')                  AS `open_findings`,
  (SELECT COUNT(*) FROM `qa_test_case` c
     WHERE c.`requirement_id` = r.`id` AND c.`is_active` = 1)                     AS `case_cnt`,
  ROUND(CASE WHEN x.`last_cnt_pass` + x.`last_cnt_fail` + x.`last_cnt_blocked` = 0 THEN NULL
        ELSE 100.0 * x.`last_cnt_pass` /
             (x.`last_cnt_pass` + x.`last_cnt_fail` + x.`last_cnt_blocked`) END, 1) AS `last_pass_rate`
FROM `qa_requirement` r
LEFT JOIN (
  SELECT
    u.`requirement_id`,
    COUNT(*) OVER (PARTITION BY u.`requirement_id`)                       AS `run_cnt`,
    ROW_NUMBER() OVER (PARTITION BY u.`requirement_id`
                       ORDER BY u.`round_no` DESC, u.`id` DESC)            AS rn,
    u.`round_no`  AS `last_round`,
    u.`verdict`   AS `last_verdict`,
    u.`cnt_pass`  AS `last_cnt_pass`,
    u.`cnt_fail`  AS `last_cnt_fail`,
    u.`cnt_blocked` AS `last_cnt_blocked`,
    u.`cnt_not_run` AS `last_cnt_not_run`
  FROM `qa_run` u
) x ON x.`requirement_id` = r.`id` AND x.rn = 1;

-- 视图 2：用例矩阵（详情页表格直接吃）
CREATE OR REPLACE VIEW `v_qa_case_matrix` AS
SELECT
  u.`requirement_id`, u.`id` AS `run_id`, u.`run_no`, u.`round_no`,
  s.`item_code` AS `scope_code`, s.`item_name` AS `scope_name`,
  c.`id` AS `case_id`, c.`case_key`, c.`title`, c.`category`, c.`priority`,
  cr.`id` AS `case_run_id`, cr.`verdict`, cr.`fail_owner`, cr.`cost_ms`, cr.`executed_at`
FROM `qa_case_run` cr
JOIN `qa_run` u            ON u.`id` = cr.`run_id`
LEFT JOIN `qa_test_case` c ON c.`id` = cr.`case_id`
LEFT JOIN `qa_scope_item` s ON s.`id` = c.`scope_item_id`;

-- 视图 3：按「场景类别」统计通过率（跨需求）
-- 注意：case_key 是需求内编号（C01/C02…），跨需求按它聚合没有意义，只能按 category
CREATE OR REPLACE VIEW `v_qa_case_history` AS
SELECT
  IFNULL(c.`category`, '未分类')                          AS `category`,
  COUNT(DISTINCT u.`requirement_id`)                      AS `req_cnt`,
  COUNT(*)                                               AS `run_cnt`,
  SUM(cr.`verdict` = 'PASS')                             AS `pass_cnt`,
  SUM(cr.`verdict` = 'FAIL')                             AS `fail_cnt`,
  SUM(cr.`verdict` = 'BLOCKED')                          AS `blocked_cnt`,
  ROUND(100.0 * SUM(cr.`verdict` = 'PASS') / COUNT(*), 1) AS `pass_rate`,
  MAX(cr.`executed_at`)                                  AS `last_executed_at`
FROM `qa_case_run` cr
JOIN `qa_run` u            ON u.`id` = cr.`run_id`
LEFT JOIN `qa_test_case` c ON c.`id` = cr.`case_id`
GROUP BY IFNULL(c.`category`, '未分类');
