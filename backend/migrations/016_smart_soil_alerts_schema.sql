-- =========================================================
-- AgriSmart Migration 016: Smart Soil Health Alerts & Retesting Schema
-- Feature Upgrade 11 - Phase 3
-- =========================================================

CREATE TABLE IF NOT EXISTS `smart_soil_alerts` (
    `id` INT AUTO_INCREMENT PRIMARY KEY,
    `farmer_id` INT NOT NULL,
    `record_id` INT NOT NULL,
    `farm_id` INT NULL,
    `alert_kind` VARCHAR(30) NOT NULL DEFAULT 'alert', -- 'alert' | 'retest_reminder'
    `parameter` VARCHAR(60) NOT NULL,
    `severity` VARCHAR(20) NOT NULL DEFAULT 'Medium', -- 'Low' | 'Medium' | 'High'
    `title` VARCHAR(200) NOT NULL,
    `description` TEXT NOT NULL,
    `recommended_action` TEXT NOT NULL,
    `alert_key` VARCHAR(160) NOT NULL,
    `status` VARCHAR(20) NOT NULL DEFAULT 'active', -- 'active' | 'resolved' | 'completed' | 'postponed'
    `due_date` DATE NULL,
    `postponed_until` DATE NULL,
    `retest_reason` TEXT NULL,
    `notification_id` INT NULL,
    `resolved_at` TIMESTAMP NULL DEFAULT NULL,
    `created_at` TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    `updated_at` TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    CONSTRAINT `fk_ssalerts_farmer` FOREIGN KEY (`farmer_id`) REFERENCES `users` (`id`) ON DELETE CASCADE,
    CONSTRAINT `fk_ssalerts_record` FOREIGN KEY (`record_id`) REFERENCES `soil_test_records` (`id`) ON DELETE CASCADE,
    CONSTRAINT `fk_ssalerts_farm` FOREIGN KEY (`farm_id`) REFERENCES `farms` (`id`) ON DELETE SET NULL,
    CONSTRAINT `fk_ssalerts_notif` FOREIGN KEY (`notification_id`) REFERENCES `notifications` (`id`) ON DELETE SET NULL,
    INDEX `idx_ssalerts_farmer_status` (`farmer_id`, `status`),
    INDEX `idx_ssalerts_record` (`record_id`),
    INDEX `idx_ssalerts_notif` (`notification_id`),
    UNIQUE KEY `uk_ssalerts_farmer_key` (`farmer_id`, `alert_key`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

ALTER TABLE `notification_preferences`
    ADD COLUMN IF NOT EXISTS `soil_alerts` TINYINT(1) NOT NULL DEFAULT 1,
    ADD COLUMN IF NOT EXISTS `soil_retest_interval_days` INT NOT NULL DEFAULT 180;

