-- =========================================================
-- AgriSmart Migration 017: Smart Mandi Market Price Foundation
-- Feature Upgrade 12 - Phase 1
-- =========================================================

CREATE TABLE IF NOT EXISTS `market_price_records` (
    `id` INT AUTO_INCREMENT PRIMARY KEY,
    `commodity_name` VARCHAR(120) NOT NULL,
    `commodity_category` VARCHAR(80) NOT NULL DEFAULT 'Other',
    `market_name` VARCHAR(150) NOT NULL,
    `district` VARCHAR(120) NOT NULL,
    `state` VARCHAR(100) NOT NULL,
    `variety` VARCHAR(120) NOT NULL DEFAULT 'Standard',
    `grade` VARCHAR(60) NULL,
    `minimum_price` DECIMAL(12, 2) NULL,
    `maximum_price` DECIMAL(12, 2) NULL,
    `modal_price` DECIMAL(12, 2) NULL,
    `price_unit` VARCHAR(40) NOT NULL DEFAULT 'INR/Quintal',
    `arrival_date` DATE NOT NULL,
    `source` VARCHAR(150) NOT NULL,
    `fetched_at` TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    `created_at` TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    `updated_at` TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    UNIQUE KEY `uk_market_price_dedup` (`market_name`, `commodity_name`, `variety`, `arrival_date`),
    INDEX `idx_market_commodity_date` (`commodity_name`, `arrival_date`),
    INDEX `idx_market_location` (`state`, `district`, `market_name`),
    INDEX `idx_market_arrival_date` (`arrival_date`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
