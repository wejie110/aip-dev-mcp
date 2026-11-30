-- =====================================================================
-- HIAIP 走查与测试登记平台 —— V1.4 增量脚本（P2：模板 + 导入 + 导出）
--   1. qa_test_case.source 允许 'template'（模板生成）
--   2. 新增 pattern_key（跨需求模式键）、template_key（来源模板）
--   3. idx_req_sdref：加速 import-sd 的幂等查重
--      ★ 不加唯一键：历史手工数据里同一个 sd_ref 可能挂多条用例
--        （实测 7 组重复，如「补充用例」下有 2 条），加唯一键会建不上。
--        幂等改在代码里做：按 (requirement_id, sd_ref) 查出 1 条则更新、
--        0 条则新增、多条则跳过并告警。
--   4. qa_template_apply：模板套用留痕
-- 可重复执行。
-- =====================================================================

USE `aip_qa`;

-- ── 1. source 允许 template ────────────────────────────────────────────
SET @s = (SELECT IF(
  (SELECT COUNT(*) FROM information_schema.TABLE_CONSTRAINTS
     WHERE CONSTRAINT_SCHEMA='aip_qa' AND TABLE_NAME='qa_test_case'
       AND CONSTRAINT_NAME='ck_case_source') > 0,
  'ALTER TABLE `qa_test_case` DROP CHECK `ck_case_source`',
  'SELECT ''skip: ck_case_source not exists'' AS msg'));
PREPARE s FROM @s; EXECUTE s; DEALLOCATE PREPARE s;

SET @s = (SELECT IF(
  (SELECT COUNT(*) FROM information_schema.TABLE_CONSTRAINTS
     WHERE CONSTRAINT_SCHEMA='aip_qa' AND TABLE_NAME='qa_test_case'
       AND CONSTRAINT_NAME='ck_case_source') = 0,
  'ALTER TABLE `qa_test_case` ADD CONSTRAINT `ck_case_source` CHECK (`source` IN (''sd_test_item'',''manual'',''defect_regression'',''matrix'',''template''))',
  'SELECT ''skip: ck_case_source exists'' AS msg'));
PREPARE s FROM @s; EXECUTE s; DEALLOCATE PREPARE s;

-- ── 2. pattern_key / template_key ──────────────────────────────────────
SET @s = (SELECT IF(
  (SELECT COUNT(*) FROM information_schema.COLUMNS
     WHERE TABLE_SCHEMA='aip_qa' AND TABLE_NAME='qa_test_case' AND COLUMN_NAME='pattern_key') = 0,
  'ALTER TABLE `qa_test_case` ADD COLUMN `pattern_key` varchar(64) NULL COMMENT ''跨需求模式键，如 empty-fallback / boundary-length'' AFTER `category`, ADD KEY `idx_pattern` (`pattern_key`)',
  'SELECT ''skip: pattern_key exists'' AS msg'));
PREPARE s FROM @s; EXECUTE s; DEALLOCATE PREPARE s;

SET @s = (SELECT IF(
  (SELECT COUNT(*) FROM information_schema.COLUMNS
     WHERE TABLE_SCHEMA='aip_qa' AND TABLE_NAME='qa_test_case' AND COLUMN_NAME='template_key') = 0,
  'ALTER TABLE `qa_test_case` ADD COLUMN `template_key` varchar(64) NULL COMMENT ''生成它的模板，如 maindata-field'' AFTER `pattern_key`, ADD KEY `idx_template` (`template_key`)',
  'SELECT ''skip: template_key exists'' AS msg'));
PREPARE s FROM @s; EXECUTE s; DEALLOCATE PREPARE s;

-- ── 3. idx_req_sdref（普通索引，非唯一）───────────────────────────────
SET @s = (SELECT IF(
  (SELECT COUNT(*) FROM information_schema.STATISTICS
     WHERE TABLE_SCHEMA='aip_qa' AND TABLE_NAME='qa_test_case' AND INDEX_NAME='idx_req_sdref') = 0,
  'ALTER TABLE `qa_test_case` ADD KEY `idx_req_sdref` (`requirement_id`, `sd_ref`(120))',
  'SELECT ''skip: idx_req_sdref exists'' AS msg'));
PREPARE s FROM @s; EXECUTE s; DEALLOCATE PREPARE s;

-- ── 4. 模板套用留痕 ─────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS `qa_template_apply` (
  `id`             bigint      NOT NULL AUTO_INCREMENT,
  `requirement_id` bigint      NOT NULL                COMMENT '需求 id',
  `template_key`   varchar(64) NOT NULL                COMMENT '模板 key',
  `vars_json`      json        NOT NULL                COMMENT '套用时的变量，如 {"field":"weigh_code","table":"vctl_posplu"}',
  `case_cnt`       int         NOT NULL DEFAULT 0      COMMENT '实际新增数',
  `skipped_cnt`    int         NOT NULL DEFAULT 0      COMMENT '因已存在而跳过数',
  `applied_by`     varchar(64) DEFAULT NULL            COMMENT '谁套的',
  `applied_at`     datetime    NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `idx_req` (`requirement_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='模板套用记录';

SELECT 'V1.4.0 done' AS result;
