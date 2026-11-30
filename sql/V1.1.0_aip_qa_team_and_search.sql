-- =====================================================================
-- HIAIP 走查与测试登记平台 —— V1.1 增量脚本（团队协作 + 检索）
-- 目标：10.18.8.157:3306 / aip_qa
-- 前置：已执行 V1.0.0_aip_qa_init.sql
--
-- 新增内容：
--   1. 署名：需求负责人/参与人、轮次复核人、用例执行人、各表最后修改人
--   2. 成员表 qa_member（署名下拉 + 展示）
--   3. 讨论留痕 qa_note（挂在需求/发现/用例执行上，人写的备注与 AI 结论分开存）
--   4. 检索：标题中文全文索引（ngram）+ related_jira 多值索引
--
-- 可重复执行：所有 ALTER 都先查 information_schema，已存在则跳过。
-- =====================================================================

USE `aip_qa`;

-- ---------- 1. qa_requirement：负责人 / 参与人 / 最后修改人 ----------
SET @s = (SELECT IF(
  (SELECT COUNT(*) FROM information_schema.COLUMNS
     WHERE TABLE_SCHEMA='aip_qa' AND TABLE_NAME='qa_requirement' AND COLUMN_NAME='owner') = 0,
  'ALTER TABLE `qa_requirement` ADD COLUMN `owner` varchar(64) NULL COMMENT ''负责人（主责验证人）'' AFTER `requester`',
  'SELECT ''skip: qa_requirement.owner exists'' AS msg'));
PREPARE s FROM @s; EXECUTE s; DEALLOCATE PREPARE s;

SET @s = (SELECT IF(
  (SELECT COUNT(*) FROM information_schema.COLUMNS
     WHERE TABLE_SCHEMA='aip_qa' AND TABLE_NAME='qa_requirement' AND COLUMN_NAME='team') = 0,
  'ALTER TABLE `qa_requirement` ADD COLUMN `team` json NULL COMMENT ''参与人数组 ["刘伟杰","张三"]'' AFTER `owner`',
  'SELECT ''skip: qa_requirement.team exists'' AS msg'));
PREPARE s FROM @s; EXECUTE s; DEALLOCATE PREPARE s;

SET @s = (SELECT IF(
  (SELECT COUNT(*) FROM information_schema.COLUMNS
     WHERE TABLE_SCHEMA='aip_qa' AND TABLE_NAME='qa_requirement' AND COLUMN_NAME='updated_by') = 0,
  'ALTER TABLE `qa_requirement` ADD COLUMN `updated_by` varchar(64) NULL COMMENT ''最后修改人（协作冲突排查用）''',
  'SELECT ''skip: qa_requirement.updated_by exists'' AS msg'));
PREPARE s FROM @s; EXECUTE s; DEALLOCATE PREPARE s;

-- ---------- 2. qa_run：复核人 ----------
SET @s = (SELECT IF(
  (SELECT COUNT(*) FROM information_schema.COLUMNS
     WHERE TABLE_SCHEMA='aip_qa' AND TABLE_NAME='qa_run' AND COLUMN_NAME='reviewer') = 0,
  'ALTER TABLE `qa_run` ADD COLUMN `reviewer` varchar(64) NULL COMMENT ''复核人（第二人复核，非必填）'' AFTER `operator`',
  'SELECT ''skip: qa_run.reviewer exists'' AS msg'));
PREPARE s FROM @s; EXECUTE s; DEALLOCATE PREPARE s;

SET @s = (SELECT IF(
  (SELECT COUNT(*) FROM information_schema.COLUMNS
     WHERE TABLE_SCHEMA='aip_qa' AND TABLE_NAME='qa_run' AND COLUMN_NAME='updated_by') = 0,
  'ALTER TABLE `qa_run` ADD COLUMN `updated_by` varchar(64) NULL COMMENT ''最后修改人''',
  'SELECT ''skip: qa_run.updated_by exists'' AS msg'));
PREPARE s FROM @s; EXECUTE s; DEALLOCATE PREPARE s;

-- ---------- 3. qa_case_run：执行人 ----------
SET @s = (SELECT IF(
  (SELECT COUNT(*) FROM information_schema.COLUMNS
     WHERE TABLE_SCHEMA='aip_qa' AND TABLE_NAME='qa_case_run' AND COLUMN_NAME='executed_by') = 0,
  'ALTER TABLE `qa_case_run` ADD COLUMN `executed_by` varchar(64) NULL COMMENT ''本条用例实际执行人'' AFTER `executed_at`',
  'SELECT ''skip: qa_case_run.executed_by exists'' AS msg'));
PREPARE s FROM @s; EXECUTE s; DEALLOCATE PREPARE s;

-- ---------- 4. qa_review_finding：最后修改人 ----------
SET @s = (SELECT IF(
  (SELECT COUNT(*) FROM information_schema.COLUMNS
     WHERE TABLE_SCHEMA='aip_qa' AND TABLE_NAME='qa_review_finding' AND COLUMN_NAME='updated_by') = 0,
  'ALTER TABLE `qa_review_finding` ADD COLUMN `updated_by` varchar(64) NULL COMMENT ''最后修改人（多人改同一发现时排查覆盖）''',
  'SELECT ''skip: qa_review_finding.updated_by exists'' AS msg'));
PREPARE s FROM @s; EXECUTE s; DEALLOCATE PREPARE s;

-- ---------- 5. 成员表 ----------
CREATE TABLE IF NOT EXISTS `qa_member` (
  `id`          bigint      NOT NULL AUTO_INCREMENT,
  `member_code` varchar(64) NOT NULL                COMMENT '登录名/工号，署名用这个',
  `member_name` varchar(64) NOT NULL                COMMENT '显示名',
  `role`        varchar(24) DEFAULT NULL            COMMENT 'dev/qa/pm/lead/ops',
  `email`       varchar(128) DEFAULT NULL,
  `is_active`   tinyint(1)  NOT NULL DEFAULT 1,
  `created_at`  datetime    NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at`  datetime    NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_member_code` (`member_code`),
  CONSTRAINT `ck_member_role` CHECK (`role` IS NULL OR `role` IN ('dev','qa','pm','lead','ops')),
  CONSTRAINT `ck_member_active` CHECK (`is_active` IN (0,1))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='团队成员';

-- ---------- 6. 讨论留痕 ----------
CREATE TABLE IF NOT EXISTS `qa_note` (
  `id`             bigint      NOT NULL AUTO_INCREMENT,
  `requirement_id` bigint      NOT NULL,
  `owner_type`     varchar(16) NOT NULL                COMMENT '挂在哪：requirement/finding/case_run',
  `owner_id`       bigint      NOT NULL,
  `author`         varchar(64) NOT NULL                COMMENT '留言人 member_code',
  `category`       varchar(16) NOT NULL DEFAULT 'discuss' COMMENT 'discuss/decision/risk',
  `content`        text        NOT NULL                COMMENT '正文（支持简单 md）',
  `created_at`     datetime    NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `idx_owner` (`owner_type`, `owner_id`),
  KEY `idx_req` (`requirement_id`, `created_at`),
  CONSTRAINT `ck_note_owner` CHECK (`owner_type` IN ('requirement','finding','case_run')),
  CONSTRAINT `ck_note_cat` CHECK (`category` IN ('discuss','decision','risk'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='讨论留痕（人写，与 AI 结论分开存）';

-- ---------- 7. 检索：需求标题中文全文索引（ngram） ----------
SET @s = (SELECT IF(
  (SELECT COUNT(*) FROM information_schema.STATISTICS
     WHERE TABLE_SCHEMA='aip_qa' AND TABLE_NAME='qa_requirement' AND INDEX_NAME='ft_title') = 0,
  'ALTER TABLE `qa_requirement` ADD FULLTEXT INDEX `ft_title` (`title`) WITH PARSER ngram',
  'SELECT ''skip: ft_title exists'' AS msg'));
PREPARE s FROM @s; EXECUTE s; DEALLOCATE PREPARE s;

-- ---------- 8. 检索：related_jira 不建多值索引（实测踩坑） ----------
-- 原计划：ALTER TABLE qa_requirement ADD INDEX idx_related_jira ((CAST(related_jira AS CHAR(24) ARRAY)));
-- 实测（8.0.46）不可用：
--   1) JSON 列不能用常量默认值，ALTER ... SET DEFAULT ('[]') 直接报 1101；
--   2) 于是只能保留 DEFAULT (JSON_ARRAY())，而「表达式默认值 + 多值索引」组合下，
--      任何省略 related_jira 的 INSERT 都会报
--      3903 Invalid JSON value for CAST for functional index 'idx_related_jira'。
-- 结论：需求表规模只有几十~几百行，JSON_SEARCH 全表扫毫无压力，多值索引性价比为负。
-- 保留中文全文索引（ft_title）即可，它不受此坑影响。

-- =====================================================================
-- 检索视图：一个 UNION 覆盖「需求 / 走查发现 / 用例」三类命中
-- 关键：每类都拼出 search_text，把 related_jira（关联号）、team（人员）、
--       basis/expected 一起纳入，否则搜 8248 命不中 HIAIP-8247。
-- 查询：SELECT hit_type, ref_no, title FROM v_qa_search WHERE search_text LIKE '%8248%'
-- =====================================================================
CREATE OR REPLACE VIEW `v_qa_search` AS
SELECT
  'requirement' AS `hit_type`,
  r.`jira_no`   AS `ref_no`,
  r.`id`        AS `ref_id`,
  r.`title`     AS `title`,
  CONCAT(IFNULL(r.`customer`,'-'), ' / ', IFNULL(r.`version`,'-'), ' / ', r.`status`) AS `subtitle`,
  r.`last_run_at` AS `ts`,
  LOWER(CONCAT_WS(' ', r.`jira_no`, IFNULL(JSON_UNQUOTE(r.`related_jira`),''), r.`title`,
                  IFNULL(r.`customer`,''), IFNULL(r.`owner`,''), IFNULL(JSON_UNQUOTE(r.`team`),''))) AS `search_text`
FROM `qa_requirement` r
UNION ALL
SELECT
  'finding' AS `hit_type`,
  CONCAT(r2.`jira_no`, ' ', f.`finding_no`) AS `ref_no`,
  f.`id` AS `ref_id`,
  f.`title` AS `title`,
  CONCAT(f.`finding_type`, ' / ', IFNULL(f.`severity`,'-'), ' / ', f.`status`) AS `subtitle`,
  f.`updated_at` AS `ts`,
  LOWER(CONCAT_WS(' ', r2.`jira_no`, f.`finding_no`, f.`title`,
                  IFNULL(f.`basis`,''), IFNULL(f.`location`,''), IFNULL(f.`actual`,''))) AS `search_text`
FROM `qa_review_finding` f
JOIN `qa_requirement` r2 ON r2.`id` = f.`requirement_id`
UNION ALL
SELECT
  'case' AS `hit_type`,
  CONCAT(r3.`jira_no`, ' ', c.`case_key`) AS `ref_no`,
  c.`id` AS `ref_id`,
  c.`title` AS `title`,
  CONCAT(IFNULL(c.`category`,'-'), ' / ', IFNULL(c.`priority`,'-')) AS `subtitle`,
  c.`updated_at` AS `ts`,
  LOWER(CONCAT_WS(' ', r3.`jira_no`, c.`case_key`, c.`title`,
                  IFNULL(c.`expected`,''), IFNULL(JSON_UNQUOTE(c.`tags`),''))) AS `search_text`
FROM `qa_test_case` c
JOIN `qa_requirement` r3 ON r3.`id` = c.`requirement_id`;
