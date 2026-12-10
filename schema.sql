CREATE TABLE IF NOT EXISTS transactions (
    id INTEGER PRIMARY KEY,
    stan TEXT NOT NULL,
    rrn TEXT NOT NULL,
    transaction_date TEXT NOT NULL,
    cardholder_ref TEXT,
    merchant_ref TEXT,
    operation TEXT NOT NULL,
    amount_minor INTEGER,
    currency TEXT,
    status TEXT NOT NULL DEFAULT 'PENDING',
    outcome_code TEXT,
    created_at TEXT NOT NULL,
    completed_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_transactions_correlation
    ON transactions(stan, rrn, transaction_date);

PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS authorized_merchants (
    merchant_ref TEXT PRIMARY KEY NOT NULL
);
INSERT OR IGNORE INTO authorized_merchants(merchant_ref) VALUES('MERCHANT0000001');
INSERT OR IGNORE INTO authorized_merchants(merchant_ref) VALUES('MERCHANT0000002');
INSERT OR IGNORE INTO authorized_merchants(merchant_ref) VALUES('MERCHANT0000003');
INSERT OR IGNORE INTO authorized_merchants(merchant_ref) VALUES('MERCHANT0000004');
INSERT OR IGNORE INTO authorized_merchants(merchant_ref) VALUES('MERCHANT0000005');
INSERT OR IGNORE INTO authorized_merchants(merchant_ref) VALUES('MERCHANT0000006');
INSERT OR IGNORE INTO authorized_merchants(merchant_ref) VALUES('MERCHANT0000007');
INSERT OR IGNORE INTO authorized_merchants(merchant_ref) VALUES('MERCHANT0000008');
INSERT OR IGNORE INTO authorized_merchants(merchant_ref) VALUES('MERCHANT0000009');
INSERT OR IGNORE INTO authorized_merchants(merchant_ref) VALUES('MERCHANT0000010');

-- Week 11 Day 4: externally administered merchant permissions.
CREATE TABLE IF NOT EXISTS merchant_permissions (
    merchant_ref TEXT NOT NULL,
    transaction_type TEXT NOT NULL,
    PRIMARY KEY (merchant_ref, transaction_type),
    FOREIGN KEY (merchant_ref) REFERENCES authorized_merchants(merchant_ref)
);
INSERT OR IGNORE INTO merchant_permissions(merchant_ref, transaction_type) VALUES
    ('MERCHANT0000001', '020000'),
    ('MERCHANT0000001', '02004F'),
    ('MERCHANT0000001', '020020'),
    ('MERCHANT0000002', '020000'),
    ('MERCHANT0000002', '02004F'),
    ('MERCHANT0000003', '020000'),
    ('MERCHANT0000004', '020000'),
    ('MERCHANT0000004', '010060'),
    ('MERCHANT0000005', '020000'),
    ('MERCHANT0000006', '020000'),
    ('MERCHANT0000007', '020000'),
    ('MERCHANT0000008', '020000'),
    ('MERCHANT0000009', '020000'),
    ('MERCHANT0000010', '020000');
