-- Voice AI Gateway - MySQL initialization
-- This runs once when the container starts with a fresh volume.
-- SQLAlchemy handles table creation via create_all(); this just ensures
-- charset and timezone are correct.

SET NAMES utf8mb4;
SET time_zone = '+00:00';

ALTER DATABASE voiceai
    CHARACTER SET = utf8mb4
    COLLATE = utf8mb4_unicode_ci;

-- Enable event scheduler (for future scheduled cleanup jobs)
SET GLOBAL event_scheduler = ON;
