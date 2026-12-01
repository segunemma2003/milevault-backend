-- Run manually against existing PostgreSQL databases if tables were created before these columns existed.
-- Safe to run once; ignore errors if columns already exist.

-- Users: reputation + risk (required by app.models.user.User — fixes UndefinedColumn on Railway if DB is old)
ALTER TABLE users ADD COLUMN IF NOT EXISTS rating DOUBLE PRECISION DEFAULT 0.0;
ALTER TABLE users ADD COLUMN IF NOT EXISTS rating_count DOUBLE PRECISION DEFAULT 0.0;
ALTER TABLE users ADD COLUMN IF NOT EXISTS completion_rate DOUBLE PRECISION DEFAULT 0.0;
ALTER TABLE users ADD COLUMN IF NOT EXISTS dispute_rate DOUBLE PRECISION DEFAULT 0.0;
ALTER TABLE users ADD COLUMN IF NOT EXISTS total_volume DOUBLE PRECISION DEFAULT 0.0;
ALTER TABLE users ADD COLUMN IF NOT EXISTS badges JSONB DEFAULT '[]'::jsonb;
ALTER TABLE users ADD COLUMN IF NOT EXISTS wallet_frozen BOOLEAN DEFAULT false;
ALTER TABLE users ADD COLUMN IF NOT EXISTS withdrawals_blocked BOOLEAN DEFAULT false;
ALTER TABLE users ADD COLUMN IF NOT EXISTS withdrawal_cooldown_until TIMESTAMP;
ALTER TABLE users ADD COLUMN IF NOT EXISTS risk_score DOUBLE PRECISION DEFAULT 0.0;
ALTER TABLE users ADD COLUMN IF NOT EXISTS email_verification_token VARCHAR(128);
ALTER TABLE users ADD COLUMN IF NOT EXISTS email_verification_expires_at TIMESTAMP;
CREATE INDEX IF NOT EXISTS ix_users_email_verification_token ON users(email_verification_token);
ALTER TABLE users ADD COLUMN IF NOT EXISTS password_reset_token VARCHAR(128);
ALTER TABLE users ADD COLUMN IF NOT EXISTS password_reset_expires_at TIMESTAMP;
CREATE INDEX IF NOT EXISTS ix_users_password_reset_token ON users(password_reset_token);
ALTER TABLE user_settings ADD COLUMN IF NOT EXISTS interface_language VARCHAR(20) DEFAULT 'en';

ALTER TABLE milestones ADD COLUMN IF NOT EXISTS delivery_title VARCHAR(300);
ALTER TABLE milestones ADD COLUMN IF NOT EXISTS delivery_external_links JSON DEFAULT '[]';
ALTER TABLE milestones ADD COLUMN IF NOT EXISTS delivery_version_notes TEXT;
ALTER TABLE milestones ADD COLUMN IF NOT EXISTS invalid_delivery_reported BOOLEAN DEFAULT false;
ALTER TABLE milestones ADD COLUMN IF NOT EXISTS invalid_delivery_report_note TEXT;
ALTER TABLE milestones ADD COLUMN IF NOT EXISTS milestone_action_logs JSON DEFAULT '[]';
ALTER TABLE milestones ADD COLUMN IF NOT EXISTS funded_amount DOUBLE PRECISION DEFAULT 0.0;
ALTER TABLE milestones ADD COLUMN IF NOT EXISTS is_funded BOOLEAN DEFAULT false;
ALTER TABLE milestones ADD COLUMN IF NOT EXISTS funding_deadline TIMESTAMP;
ALTER TABLE milestones ADD COLUMN IF NOT EXISTS delivered_at TIMESTAMP;
ALTER TABLE milestones ADD COLUMN IF NOT EXISTS auto_release_at TIMESTAMP;
ALTER TABLE milestones ADD COLUMN IF NOT EXISTS delivery_note TEXT;
ALTER TABLE milestones ADD COLUMN IF NOT EXISTS delivery_attachments JSON DEFAULT '[]';
ALTER TABLE milestones ADD COLUMN IF NOT EXISTS revision_note TEXT;

ALTER TABLE disputes ADD COLUMN IF NOT EXISTS milestone_id VARCHAR REFERENCES milestones(id) ON DELETE SET NULL;
ALTER TABLE disputes ADD COLUMN IF NOT EXISTS evidence_urls JSON DEFAULT '[]';

ALTER TABLE platform_settings ADD COLUMN IF NOT EXISTS high_value_checklist_threshold DOUBLE PRECISION;
ALTER TABLE platform_settings ADD COLUMN IF NOT EXISTS funding_deadline_days INTEGER NOT NULL DEFAULT 14;
ALTER TABLE platform_settings ADD COLUMN IF NOT EXISTS auto_release_days INTEGER NOT NULL DEFAULT 5;
ALTER TABLE platform_settings ADD COLUMN IF NOT EXISTS require_email_verification BOOLEAN NOT NULL DEFAULT true;

ALTER TABLE transactions ADD COLUMN IF NOT EXISTS initiated_by_user_id VARCHAR REFERENCES users(id);
UPDATE transactions SET initiated_by_user_id = buyer_id WHERE initiated_by_user_id IS NULL AND buyer_id IS NOT NULL;
ALTER TABLE transactions ADD COLUMN IF NOT EXISTS funding_deadline TIMESTAMP;
ALTER TABLE transactions ADD COLUMN IF NOT EXISTS funded_milestones INTEGER DEFAULT 0;
ALTER TABLE transactions ADD COLUMN IF NOT EXISTS locked_exchange_rate DOUBLE PRECISION;
ALTER TABLE transactions ADD COLUMN IF NOT EXISTS locked_rate_from VARCHAR(10);
ALTER TABLE transactions ADD COLUMN IF NOT EXISTS locked_rate_to VARCHAR(10);

ALTER TABLE wallet_balances ADD COLUMN IF NOT EXISTS escrow_amount DOUBLE PRECISION DEFAULT 0.0;
ALTER TABLE wallet_balances ADD COLUMN IF NOT EXISTS pending_amount DOUBLE PRECISION DEFAULT 0.0;

ALTER TABLE wallet_transactions ADD COLUMN IF NOT EXISTS flagged_high_risk BOOLEAN DEFAULT false;
ALTER TABLE wallet_transactions ADD COLUMN IF NOT EXISTS milestone_id VARCHAR REFERENCES milestones(id) ON DELETE SET NULL;

ALTER TABLE refunds ADD COLUMN IF NOT EXISTS milestone_id VARCHAR REFERENCES milestones(id) ON DELETE SET NULL;

ALTER TABLE transactions ADD COLUMN IF NOT EXISTS stale_activity_warn_sent_at TIMESTAMP;

ALTER TABLE platform_settings ADD COLUMN IF NOT EXISTS invite_expiry_days INTEGER NOT NULL DEFAULT 30;
ALTER TABLE platform_settings ADD COLUMN IF NOT EXISTS stale_activity_warn_days INTEGER NOT NULL DEFAULT 90;

-- FKs omitted so bootstrap succeeds on DBs where agent_requests/users exist but CREATE order differs.
CREATE TABLE IF NOT EXISTS agent_request_messages (
    id VARCHAR PRIMARY KEY,
    agent_request_id VARCHAR NOT NULL,
    author_user_id VARCHAR NOT NULL,
    author_role VARCHAR(20) NOT NULL,
    body TEXT NOT NULL,
    created_at TIMESTAMP DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_agent_request_messages_req ON agent_request_messages(agent_request_id);

ALTER TABLE agent_earnings ADD COLUMN IF NOT EXISTS admin_payout_approved BOOLEAN DEFAULT false;
ALTER TABLE agent_earnings ADD COLUMN IF NOT EXISTS admin_payout_approved_at TIMESTAMP;
ALTER TABLE agent_earnings ADD COLUMN IF NOT EXISTS admin_payout_approved_by VARCHAR REFERENCES users(id);

-- Role-specific admins (super / finance / support)
ALTER TABLE users ADD COLUMN IF NOT EXISTS admin_role VARCHAR(20);

-- Live face check: challenge shown to the KYC reviewer
ALTER TABLE kyc_documents ADD COLUMN IF NOT EXISTS notes TEXT;

-- Fees set by admin/finance: escrow fee locked per milestone, withdrawal fee, dispute fee
ALTER TABLE milestones ADD COLUMN IF NOT EXISTS buyer_fee DOUBLE PRECISION DEFAULT 0;
ALTER TABLE milestones ADD COLUMN IF NOT EXISTS seller_fee DOUBLE PRECISION DEFAULT 0;
ALTER TABLE wallet_transactions ADD COLUMN IF NOT EXISTS fee DOUBLE PRECISION;
ALTER TABLE platform_settings ADD COLUMN IF NOT EXISTS dispute_fee_fixed DOUBLE PRECISION DEFAULT 0;
ALTER TABLE platform_settings ADD COLUMN IF NOT EXISTS dispute_fee_percent DOUBLE PRECISION DEFAULT 0;

-- BVN verification (fingerprint + last 4 only) and receipt copies
ALTER TABLE users ADD COLUMN IF NOT EXISTS bvn_status VARCHAR(20);
ALTER TABLE users ADD COLUMN IF NOT EXISTS bvn_last4 VARCHAR(4);
ALTER TABLE users ADD COLUMN IF NOT EXISTS bvn_fingerprint VARCHAR(64);
ALTER TABLE users ADD COLUMN IF NOT EXISTS bvn_check_id VARCHAR(64);
ALTER TABLE users ADD COLUMN IF NOT EXISTS bvn_failure_reason VARCHAR(500);
ALTER TABLE users ADD COLUMN IF NOT EXISTS bvn_verified_at TIMESTAMP;
ALTER TABLE platform_settings ADD COLUMN IF NOT EXISTS receipts_copy_email VARCHAR(255);
ALTER TABLE platform_settings ADD COLUMN IF NOT EXISTS require_bvn BOOLEAN DEFAULT true;

-- Trust Score
ALTER TABLE users ADD COLUMN IF NOT EXISTS trust_score INTEGER;
ALTER TABLE users ADD COLUMN IF NOT EXISTS trust_breakdown JSON;
ALTER TABLE users ADD COLUMN IF NOT EXISTS trust_updated_at TIMESTAMP;
ALTER TABLE disputes ADD COLUMN IF NOT EXISTS ruled_against VARCHAR(10);

-- Ratings after each milestone as well as the whole deal
ALTER TABLE deal_reviews ADD COLUMN IF NOT EXISTS milestone_id VARCHAR REFERENCES milestones(id) ON DELETE CASCADE;
ALTER TABLE deal_reviews DROP CONSTRAINT IF EXISTS uq_review_per_party;
CREATE UNIQUE INDEX IF NOT EXISTS uq_review_deal ON deal_reviews(transaction_id, reviewer_id) WHERE milestone_id IS NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_review_milestone ON deal_reviews(milestone_id, reviewer_id) WHERE milestone_id IS NOT NULL;

-- Deal documents: receipt branding, OTP handover (deal_contracts table is created by create_all)
ALTER TABLE users ADD COLUMN IF NOT EXISTS business_name VARCHAR(200);
ALTER TABLE users ADD COLUMN IF NOT EXISTS business_logo_url VARCHAR;
ALTER TABLE users ADD COLUMN IF NOT EXISTS receipt_template VARCHAR(20);
ALTER TABLE milestones ADD COLUMN IF NOT EXISTS handover_code_hash VARCHAR(128);
ALTER TABLE milestones ADD COLUMN IF NOT EXISTS handover_code_expires_at TIMESTAMP;
ALTER TABLE milestones ADD COLUMN IF NOT EXISTS handover_attempts INTEGER DEFAULT 0;
ALTER TABLE milestones ADD COLUMN IF NOT EXISTS handover_confirmed_at TIMESTAMP;

-- Funding deadline: reminders and a grace period before an unfunded deal is cancelled
ALTER TABLE transactions ADD COLUMN IF NOT EXISTS funding_grace_until TIMESTAMP;
ALTER TABLE transactions ADD COLUMN IF NOT EXISTS funding_reminders JSON;
ALTER TABLE platform_settings ADD COLUMN IF NOT EXISTS funding_grace_days INTEGER DEFAULT 3;

-- Mutual cancellation: optional payment to the seller from escrow, and photos from both parties
ALTER TABLE transaction_cancellation_requests ADD COLUMN IF NOT EXISTS seller_payout DOUBLE PRECISION;
ALTER TABLE transaction_cancellation_requests ADD COLUMN IF NOT EXISTS settlement_fee DOUBLE PRECISION;
ALTER TABLE transaction_cancellation_requests ADD COLUMN IF NOT EXISTS evidence JSON;

-- Delivery (Shipbubble): admin switch and service fee (shipments table is created by create_all)
ALTER TABLE platform_settings ADD COLUMN IF NOT EXISTS delivery_enabled BOOLEAN DEFAULT TRUE;
ALTER TABLE platform_settings ADD COLUMN IF NOT EXISTS delivery_fee_percent DOUBLE PRECISION DEFAULT 2.5;
ALTER TABLE platform_settings ADD COLUMN IF NOT EXISTS delivery_mode VARCHAR(10) DEFAULT 'test';
ALTER TABLE shipments ADD COLUMN IF NOT EXISTS livemode BOOLEAN DEFAULT FALSE;

-- Referrals: invite code, who invited whom, admin switch and percentage (referral_rewards created by create_all)
ALTER TABLE users ADD COLUMN IF NOT EXISTS referral_code VARCHAR(16);
ALTER TABLE users ADD COLUMN IF NOT EXISTS referred_by VARCHAR REFERENCES users(id) ON DELETE SET NULL;
CREATE UNIQUE INDEX IF NOT EXISTS ix_users_referral_code ON users(referral_code);
ALTER TABLE platform_settings ADD COLUMN IF NOT EXISTS referral_enabled BOOLEAN DEFAULT TRUE;
ALTER TABLE platform_settings ADD COLUMN IF NOT EXISTS referral_percent DOUBLE PRECISION DEFAULT 1.0;
ALTER TABLE chat_messages ADD COLUMN IF NOT EXISTS read_at TIMESTAMP;
ALTER TABLE direct_messages ADD COLUMN IF NOT EXISTS read_at TIMESTAMP;
ALTER TABLE milestones ADD COLUMN IF NOT EXISTS receipt_attachments JSON;
ALTER TABLE transactions ADD COLUMN IF NOT EXISTS deal_kind VARCHAR(10);
ALTER TABLE transactions ADD COLUMN IF NOT EXISTS items JSON;
