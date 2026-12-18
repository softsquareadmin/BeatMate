-- Preserve existing visits as Retailer, matching the upload form's default.
ALTER TABLE sessions
    ADD COLUMN IF NOT EXISTS outlet_type VARCHAR(20) NOT NULL DEFAULT 'retailer';
