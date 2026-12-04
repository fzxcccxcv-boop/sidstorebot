import os
import secrets
import aiosqlite
from datetime import datetime, timezone

DB_PATH = os.getenv("DB_PATH", "heart_tg_store.db")
USDT_INR_RATE = float(os.getenv("USDT_INR_RATE", "100.0"))


def fmt_dual(inr_amount: float) -> str:
    usd = inr_amount / USDT_INR_RATE
    return f"${usd:.2f} • ₹{inr_amount:.0f}"


async def init_db(db_path: str = DB_PATH) -> None:
    async with aiosqlite.connect(db_path) as db:
        await db.execute("PRAGMA journal_mode=WAL;")
        await db.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                username TEXT,
                full_name TEXT,
                balance_inr REAL DEFAULT 0.0,
                deposited_inr REAL DEFAULT 0.0,
                spent_inr REAL DEFAULT 0.0,
                purchases_count INTEGER DEFAULT 0,
                referred_by INTEGER DEFAULT NULL,
                ref_count INTEGER DEFAULT 0,
                weekly_refs INTEGER DEFAULT 0,
                ref_earned_inr REAL DEFAULT 0.0,
                is_banned INTEGER DEFAULT 0,
                created_at TEXT
            );

            CREATE TABLE IF NOT EXISTS ready_sessions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                server_tier TEXT DEFAULT 'main',          -- 'main' | 'server2_cheap'
                category TEXT DEFAULT 'CLEAN',            -- 'CLEAN' | 'SPAM' | 'AGED' | 'FAKE_SCAM'
                is_spam_flag INTEGER DEFAULT 0,           -- 0 = No Spam, 1 = Spam
                account_year INTEGER DEFAULT NULL,        -- e.g. 2016..2025 for AGED
                country_name TEXT NOT NULL,               -- e.g. '🇺🇸 USA', '🇮🇳 India'
                dial_code TEXT NOT NULL,                  -- e.g. '1', '91', '57'
                phone_number TEXT NOT NULL,
                session_string TEXT NOT NULL,
                twofa_pass TEXT DEFAULT 'None',
                price_inr REAL NOT NULL,
                is_sold INTEGER DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS otp_catalog (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                service TEXT NOT NULL,
                country_code TEXT NOT NULL,
                fivesim_country TEXT NOT NULL,
                country_name TEXT NOT NULL,
                dial_code TEXT NOT NULL,
                price_inr REAL NOT NULL,
                active INTEGER DEFAULT 1
            );

            CREATE TABLE IF NOT EXISTS orders (
                order_id TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL,
                order_type TEXT NOT NULL,                 -- 'SESSION' | 'OTP'
                server_label TEXT DEFAULT 'Server 1',
                category_label TEXT NOT NULL,
                country_name TEXT NOT NULL,
                phone_number TEXT NOT NULL,
                price_inr REAL NOT NULL,
                otp_code TEXT,
                session_string TEXT,
                twofa_pass TEXT DEFAULT 'None',
                activation_id TEXT,
                provider TEXT DEFAULT 'stock',
                status TEXT NOT NULL,
                created_at TEXT
            );

            CREATE TABLE IF NOT EXISTS deposits (
                payment_id TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL,
                method TEXT NOT NULL,                     -- 'UPI_QR' | 'UPI_AUTO' | 'CRYPTO' | 'STARS' | 'USDT_BEP20'
                base_inr REAL NOT NULL,
                payable_inr REAL NOT NULL,
                utr_or_txid TEXT UNIQUE,
                status TEXT NOT NULL,                     -- 'PENDING' | 'UNDER_REVIEW' | 'PAID' | 'REJECTED'
                created_at TEXT
            );

            CREATE TABLE IF NOT EXISTS reseller_keys (
                api_key TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL UNIQUE,
                is_active INTEGER DEFAULT 1,
                created_at TEXT
            );
            """
        )

        cur = await db.execute("SELECT COUNT(*) FROM otp_catalog")
        if (await cur.fetchone())[0] == 0:
            await db.executemany(
                """
                INSERT INTO otp_catalog (service, country_code, fivesim_country, country_name, dial_code, price_inr)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                [
                    ("tg", "187", "usa", "🇺🇸 USA", "1", 40.0),
                    ("tg", "22", "india", "🇮🇳 India", "91", 36.0),
                    ("tg", "6", "indonesia", "🇮🇩 Indonesia", "62", 22.0),
                    ("tg", "10", "vietnam", "🇻🇳 Vietnam", "84", 24.0),
                    ("wa", "22", "india", "🇮🇳 India", "91", 60.0),
                    ("wa", "187", "usa", "🇺🇸 USA", "1", 65.0),
                ],
            )
        await db.commit()


async def upsert_user(
    db_path: str, user_id: int, username: str, full_name: str, referred_by: int | None = None
) -> dict:
    now = datetime.now(timezone.utc).isoformat()
    async with aiosqlite.connect(db_path) as db:
        db.row_factory = aiosqlite.Row
        exists = await (
            await db.execute("SELECT user_id FROM users WHERE user_id = ?", (user_id,))
        ).fetchone()
        if not exists:
            valid_ref = referred_by if (referred_by and referred_by != user_id) else None
            await db.execute(
                """
                INSERT INTO users (user_id, username, full_name, referred_by, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (user_id, username or "", full_name or "User", valid_ref, now),
            )
            if valid_ref:
                await db.execute(
                    "UPDATE users SET ref_count = ref_count + 1, weekly_refs = weekly_refs + 1 WHERE user_id = ?",
                    (valid_ref,),
                )
        else:
            await db.execute(
                "UPDATE users SET username = ?, full_name = ? WHERE user_id = ?",
                (username or "", full_name or "User", user_id),
            )
        await db.commit()
        return dict(
            await (await db.execute("SELECT * FROM users WHERE user_id = ?", (user_id,))).fetchone()
        )


async def get_user(db_path: str, user_id: int) -> dict | None:
    async with aiosqlite.connect(db_path) as db:
        db.row_factory = aiosqlite.Row
        row = await (
            await db.execute("SELECT * FROM users WHERE user_id = ?", (user_id,))
        ).fetchone()
        return dict(row) if row else None


async def credit_deposit(db_path: str, user_id: int, amount_inr: float) -> float:
    async with aiosqlite.connect(db_path) as db:
        await db.execute(
            """
            UPDATE users
            SET balance_inr = balance_inr + ?, deposited_inr = deposited_inr + ?
            WHERE user_id = ?
            """,
            (amount_inr, amount_inr, user_id),
        )
        # 5% referral reward
        row = await (
            await db.execute("SELECT referred_by FROM users WHERE user_id = ?", (user_id,))
        ).fetchone()
        if row and row[0]:
            bonus = round(amount_inr * 0.05, 2)
            if bonus > 0:
                await db.execute(
                    "UPDATE users SET balance_inr = balance_inr + ?, ref_earned_inr = ref_earned_inr + ? WHERE user_id = ?",
                    (bonus, bonus, row[0]),
                )
        await db.commit()
        bal = (
            await (await db.execute("SELECT balance_inr FROM users WHERE user_id = ?", (user_id,))).fetchone()
        )[0]
        return float(bal)


async def debit_purchase(db_path: str, user_id: int, price_inr: float) -> float:
    async with aiosqlite.connect(db_path) as db:
        await db.execute(
            """
            UPDATE users
            SET balance_inr = balance_inr - ?, spent_inr = spent_inr + ?, purchases_count = purchases_count + 1
            WHERE user_id = ?
            """,
            (price_inr, price_inr, user_id),
        )
        await db.commit()
        bal = (
            await (await db.execute("SELECT balance_inr FROM users WHERE user_id = ?", (user_id,))).fetchone()
        )[0]
        return float(bal)


async def get_or_create_api_key(db_path: str, user_id: int, rotate: bool = False) -> str:
    now = datetime.now(timezone.utc).isoformat()
    async with aiosqlite.connect(db_path) as db:
        if not rotate:
            row = await (
                await db.execute(
                    "SELECT api_key FROM reseller_keys WHERE user_id = ? AND is_active = 1",
                    (user_id,),
                )
            ).fetchone()
            if row:
                return row[0]
        key = f"heart_live_{secrets.token_hex(20)}"
        await db.execute(
            """
            INSERT INTO reseller_keys (api_key, user_id, is_active, created_at)
            VALUES (?, ?, 1, ?)
            ON CONFLICT(user_id) DO UPDATE SET api_key = excluded.api_key, created_at = excluded.created_at
            """,
            (key, user_id, now),
        )
        await db.commit()
        return key
