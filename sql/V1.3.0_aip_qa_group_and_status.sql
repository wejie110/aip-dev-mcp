-- =====================================================================
-- HIAIP 走查与测试登记平台 —— V1.3 增量脚本
--   1. 人工分组：qa_group + qa_requirement.group_id（左栏可按自定义组归类）
--   2. 人工改状态：status_source / status_updated_by / status_updated_at
--      —— 人改过之后，agent 的 ingest 不再覆盖 status（状态是人的判断，不是 agent 的）
-- 可重复执行。
-- =====================================================================

USE `aip_qa`;

CREATE TABLE IF NOT EXISTS `qa_group` (
  `id`         bigint      NOT NULL AUTO_INCREMENT,
  `group_name` varchar(64) NOT NULL                COMMENT '分组名，如 喜旺专项 / 4.3.1 本期验收',
  `sort_no`    int         NOT NULL DEFAULT 0      COMMENT '排序，小的在前',
  `created_by` varchar(64) DEFAULT NULL            COMMENT '创建人',
  `created_at` datetime    NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at` datetime    NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_group_name` (`group_name`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='需求分组（人工维护）';

SET @s = (SELECT IF(
  (SELECT COUNT(*) FROM information_schema.COLUMNS
     WHERE TABLE_SCHEMA='aip_qa' AND TABLE_NAME='qa_requirement' AND COLUMN_NAME='group_id') = 0,
  'ALTER TABLE `qa_requirement` ADD COLUMN `group_id` bigint NULL COMMENT ''所属分组，NULL=未分组'' AFTER `team`, ADD KEY `idx_group` (`group_id`)',
  'SELECT ''skip: qa_requirement.group_id exists'' AS msg'));
PREPARE s FROM @s; EXECUTE s; DEALLOCATE PREPARE s;

SET @s = (SELECT IF(
  (SELECT COUNT(*) FROM information_schema.COLUMNS
     WHERE TABLE_SCHEMA='aip_qa' AND TABLE_NAME='qa_requirement' AND COLUMN_NAME='status_source') = 0,
  'ALTER TABLE `qa_requirement` ADD COLUMN `status_source` varchar(8) NOT NULL DEFAULT ''agent'' COMMENT ''状态来源：agent=ingest 写入 / human=人工改过，此后 ingest 不再覆盖''',
  'SELECT ''skip: qa_requirement.status_source exists'' AS msg'));
PREPARE s FROM @s; EXECUTE s; DEALLOCATE PREPARE s;

SET @s = (SELECT IF(
  (SELECT COUNT(*) FROM information_schema.COLUMNS
     WHERE TABLE_SCHEMA='aip_qa' AND TABLE_NAME='qa_requirement' AND COLUMN_NAME='status_updated_by') = 0,
  'ALTER TABLE `qa_requirement` ADD COLUMN `status_updated_by` varchar(64) NULL COMMENT ''最后改状态的人''',
  'SELECT ''skip: status_updated_by exists'' AS msg'));
PREPARE s FROM @s; EXECUTE s; DEALLOCATE PREPARE s;

SET @s = (SELECT IF(
  (SELECT COUNT(*) FROM information_schema.COLUMNS
     WHERE TABLE_SCHEMA='aip_qa' AND TABLE_NAME='qa_requirement' AND COLUMN_NAME='status_updated_at') = 0,
  'ALTER TABLE `qa_requirement` ADD COLUMN `status_updated_at` datetime NULL COMMENT ''最后改状态的时间''',
  'SELECT ''skip: status_updated_at exists'' AS msg'));
PREPARE s FROM @s; EXECUTE s; DEALLOCATE PREPARE s;

-- 看板列表用：需求 + 分组名（未分组为 NULL）
CREATE OR REPLACE VIEW `v_qa_requirement_board` AS
SELECT
  r.`id`, r.`jira_no`, r.`related_jira`, r.`title`, r.`customer`, r.`category`,
  r.`version`, r.`status`, r.`final_verdict`, r.`last_run_at`,
  r.`owner`, r.`team`, r.`group_id`, g.`group_name`,
  r.`status_source`, r.`status_updated_by`,
  COALESCE(x.`run_cnt`, 0)      AS `run_cnt`,
  x.`last_round`, x.`last_verdict`,
  x.`last_cnt_pass`, x.`last_cnt_fail`, x.`last_cnt_blocked`, x.`last_cnt_not_run`,
  (SELECT COUNT(*) FROM `qa_review_finding` f
     WHERE f.`requirement_id` = r.`id` AND f.`status` = 'open')                  AS `open_findings`,
  (SELECT COUNT(*) FROM `qa_test_case` c
     WHERE c.`requirement_id` = r.`id` AND c.`is_active` = 1)                     AS `case_cnt`,
  ROUND(CASE WHEN x.`last_cnt_pass` + x.`last_cnt_fail` + x.`last_cnt_blocked` = 0 THEN NULL
        ELSE 100.0 * x.`last_cnt_pass` /
             (x.`last_cnt_pass` + x.`last_cnt_fail` + x.`last_cnt_blocked`) END, 1) AS `last_pass_rate`
FROM `qa_requirement` r
LEFT JOIN `qa_group` g ON g.`id` = r.`group_id`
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
