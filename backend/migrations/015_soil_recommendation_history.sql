-- =========================================================
-- AgriSmart Migration 015: Soil Recommendation History Schema
-- Feature Upgrade 11 - Phase 2
-- =========================================================

CREATE TABLE IF NOT EXISTS `soil_recommendation_history` (
    `id` INT AUTO_INCREMENT PRIMARY KEY,
    `farmer_id` INT NOT NULL,
    `record_id` INT NOT NULL,
    `farm_id` INT NULL,
    `crop_name` VARCHAR(100) NOT NULL,
    `growth_stage` VARCHAR(50) NULL,
    `crop_plan_id` INT NULL,
    `overall_status` VARCHAR(40) NOT NULL DEFAULT 'Balanced',
    `attention_count` INT NOT NULL DEFAULT 0,
    `summary_text` TEXT NULL,
    `recommendations_json` LONGTEXT NOT NULL,
    `retest_guidance` VARCHAR(255) NULL,
    `created_at` TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT `fk_soil_rec_farmer` FOREIGN KEY (`farmer_id`) REFERENCES `users` (`id`) ON DELETE CASCADE,
    CONSTRAINT `fk_soil_rec_record` FOREIGN KEY (`record_id`) REFERENCES `soil_test_records` (`id`) ON DELETE CASCADE,
    CONSTRAINT `fk_soil_rec_farm` FOREIGN KEY (`farm_id`) REFERENCES `farms` (`id`) ON DELETE SET NULL,
    CONSTRAINT `fk_soil_rec_plan` FOREIGN KEY (`crop_plan_id`) REFERENCES `crop_plans` (`id`) ON DELETE SET NULL,
    INDEX `idx_soil_rec_farmer_created` (`farmer_id`, `created_at`),
    INDEX `idx_soil_rec_record` (`record_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
