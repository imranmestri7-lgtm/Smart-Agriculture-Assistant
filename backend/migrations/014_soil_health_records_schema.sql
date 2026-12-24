-- =========================================================
-- AgriSmart Migration 014: Smart Soil Health Foundation Schema
-- Feature Upgrade 11 - Phase 1
-- =========================================================

CREATE TABLE IF NOT EXISTS `soil_test_records` (
    `id` INT AUTO_INCREMENT PRIMARY KEY,
    `farmer_id` INT NOT NULL,
    `farm_id` INT NULL,
    `soil_type` VARCHAR(60) NOT NULL,
    `soil_ph` DECIMAL(4, 2) NOT NULL,
    `nitrogen_level` DECIMAL(8, 2) NOT NULL,
    `phosphorus_level` DECIMAL(8, 2) NOT NULL,
    `potassium_level` DECIMAL(8, 2) NOT NULL,
    `organic_carbon` DECIMAL(5, 2) NOT NULL,
    `electrical_conductivity` DECIMAL(6, 2) NULL,
    `testing_date` DATE NOT NULL,
    `laboratory_name` VARCHAR(150) NULL,
    `notes` TEXT NULL,
    `created_at` TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    `updated_at` TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    CONSTRAINT `fk_soil_test_farmer` FOREIGN KEY (`farmer_id`) REFERENCES `users` (`id`) ON DELETE CASCADE,
    CONSTRAINT `fk_soil_test_farm` FOREIGN KEY (`farm_id`) REFERENCES `farms` (`id`) ON DELETE SET NULL,
    INDEX `idx_soil_test_farmer_date` (`farmer_id`, `testing_date`),
    INDEX `idx_soil_test_farm` (`farm_id`),
    INDEX `idx_soil_test_soil_type` (`soil_type`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
