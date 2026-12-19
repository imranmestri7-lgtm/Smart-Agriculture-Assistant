-- =========================================================
-- AgriSmart Migration 013: Smart Weather Alerts Schema
-- Feature Upgrade 10, Phase 3
-- =========================================================

CREATE TABLE IF NOT EXISTS `smart_weather_alerts` (
    `id` INT AUTO_INCREMENT PRIMARY KEY,
    `user_id` INT NOT NULL,
    `farm_id` INT NOT NULL,
    `crop_id` INT NULL,
    `crop_source` VARCHAR(20) NOT NULL DEFAULT 'crop',
    `crop_name` VARCHAR(120) NOT NULL,
    `farm_name` VARCHAR(150) NOT NULL DEFAULT '',
    `risk_type` VARCHAR(40) NOT NULL,
    `risk_level` VARCHAR(20) NOT NULL DEFAULT 'Moderate',
    `forecast_period` VARCHAR(100) NOT NULL DEFAULT '',
    `observed_metric` VARCHAR(150) NOT NULL DEFAULT '',
    `why_affected` TEXT NULL,
    `precautions_json` TEXT NULL,
    `status` VARCHAR(20) NOT NULL DEFAULT 'active', -- 'active', 'resolved'
    `alert_key` VARCHAR(160) NOT NULL,
    `notification_id` INT NULL,
    `last_evaluated_at` TIMESTAMP NULL DEFAULT CURRENT_TIMESTAMP,
    `resolved_at` TIMESTAMP NULL DEFAULT NULL,
    `created_at` TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    `updated_at` TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    CONSTRAINT `fk_swalerts_user` FOREIGN KEY (`user_id`) REFERENCES `users` (`id`) ON DELETE CASCADE,
    CONSTRAINT `fk_swalerts_farm` FOREIGN KEY (`farm_id`) REFERENCES `farms` (`id`) ON DELETE CASCADE,
    CONSTRAINT `fk_swalerts_notif` FOREIGN KEY (`notification_id`) REFERENCES `notifications` (`id`) ON DELETE SET NULL,
    INDEX `idx_swalerts_user_status` (`user_id`, `status`),
    INDEX `idx_swalerts_farm` (`farm_id`),
    INDEX `idx_swalerts_notif` (`notification_id`),
    UNIQUE KEY `uk_swalerts_user_key` (`user_id`, `alert_key`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
