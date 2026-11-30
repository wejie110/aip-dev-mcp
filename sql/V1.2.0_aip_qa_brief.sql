-- =====================================================================
-- HIAIP 走查与测试登记平台 —— V1.2 增量脚本（需求描述 + 简要设计方案）
-- 目标：10.18.8.157:3306 / aip_qa
-- 前置：V1.0.0（建库）、V1.1.0（团队 + 检索）
--
-- 目的：点开一个需求就能看到「这需求到底要做什么」和「怎么设计的」，
--       不用再回 D 盘翻 SD 文档（团队里别人机器上根本没有那个路径）。
--
-- 存什么：
--   desc_md   —— SD「## 需求描述」原文快照（原样存，不改写）
--   design_md —— 简要设计方案：agent 从 SD「实现思路和实现方案 + 接口 + 数据库设计」
--                抽取成 5~8 条要点 + 一张接口/库表小表，限 80 行以内
-- 为什么存快照而不是实时读文件：
--   1) 团队各人机器路径不同，读不到；
--   2) 登记时的 SD 版本就是"当时验的是什么"，sd_doc_hash 变了说明 SD 改过、这页要复核。
--
-- 可重复执行：ALTER 前查 information_schema。
-- =====================================================================

USE `aip_qa`;

SET @s = (SELECT IF(
  (SELECT COUNT(*) FROM information_schema.COLUMNS
     WHERE TABLE_SCHEMA='aip_qa' AND TABLE_NAME='qa_requirement' AND COLUMN_NAME='desc_md') = 0,
  'ALTER TABLE `qa_requirement` ADD COLUMN `desc_md` mediumtext NULL COMMENT ''需求描述快照（SD ## 需求描述 原文）'' AFTER `accept_basis`',
  'SELECT ''skip: qa_requirement.desc_md exists'' AS msg'));
PREPARE s FROM @s; EXECUTE s; DEALLOCATE PREPARE s;

SET @s = (SELECT IF(
  (SELECT COUNT(*) FROM information_schema.COLUMNS
     WHERE TABLE_SCHEMA='aip_qa' AND TABLE_NAME='qa_requirement' AND COLUMN_NAME='design_md') = 0,
  'ALTER TABLE `qa_requirement` ADD COLUMN `design_md` mediumtext NULL COMMENT ''简要设计方案（agent 从 SD 抽取，限 80 行）'' AFTER `desc_md`',
  'SELECT ''skip: qa_requirement.design_md exists'' AS msg'));
PREPARE s FROM @s; EXECUTE s; DEALLOCATE PREPARE s;

SET @s = (SELECT IF(
  (SELECT COUNT(*) FROM information_schema.COLUMNS
     WHERE TABLE_SCHEMA='aip_qa' AND TABLE_NAME='qa_requirement' AND COLUMN_NAME='desc_src') = 0,
  'ALTER TABLE `qa_requirement` ADD COLUMN `desc_src` varchar(255) NULL COMMENT ''抽取来源：SD 文件名 + 章节 + 登记轮次'' AFTER `design_md`',
  'SELECT ''skip: qa_requirement.desc_src exists'' AS msg'));
PREPARE s FROM @s; EXECUTE s; DEALLOCATE PREPARE s;

-- 看板首屏：需求描述/设计摘要是否已登记（列表页标红提示"还没录"）
CREATE OR REPLACE VIEW `v_qa_requirement_brief` AS
SELECT
  r.`id`,
  r.`jira_no`,
  LEFT(r.`desc_md`, 200)                                        AS `desc_preview`,
  CHAR_LENGTH(IFNULL(r.`desc_md`, ''))                          AS `desc_len`,
  CHAR_LENGTH(IFNULL(r.`design_md`, ''))                        AS `design_len`,
  (CHAR_LENGTH(IFNULL(r.`desc_md`,'')) > 0
   AND CHAR_LENGTH(IFNULL(r.`design_md`,'')) > 0)               AS `has_brief`,
  r.`desc_src`,
  r.`sd_doc_hash`
FROM `qa_requirement` r;
