import os
import uuid
import asyncio
from datetime import datetime, timezone
import aiosqlite
from dotenv import load_dotenv

from aiogram import Bot, Dispatcher, F, Router
from aiogram.enums import ButtonStyle
from aiogram.filters import CommandStart, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from database import (
    DB_PATH,
    USDT_INR_RATE,
    init_db,
    upsert_user,
    get_user,
    debit_purchase,
    get_or_create_api_key,
    fmt_dual,
)
from keyboards import btn, main_reply_keyboard, products_menu_kb, deposit_methods_kb
from payments_hub import pay_router

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN", "")
BOT_USERNAME = os.getenv("BOT_USERNAME", "HeartTgStore_bot").lstrip("@")
OWNER_IDS = {int(x.strip()) for x in os.getenv("OWNER_IDS", "").split(",") if x.strip()}
RECEIVER_BOT_URL = os.getenv("RECEIVER_BOT_URL", "https://t.me/TgRecieverBot")
CHANNEL_URL = os.getenv("CHANNEL_URL", "https://t.me/HeartTgStock")
BACKUP_CHANNEL_URL = os.getenv("BACKUP_CHANNEL_URL", "https://t.me/HeartTgBackup")
GROUP_URL = os.getenv("GROUP_URL", "https://t.me/HeartTgChat")
SUPPORT_URL = os.getenv("SUPPORT_URL", "https://t.me/HeartStoreSupport")

router = Router()


class StoreSearchFSM(StatesGroup):
    waiting_server_query = State()
    adm_add_stock = State()


# ── /start Welcome Screen ────────────────────────────────────────────────────
@router.message(CommandStart())
async def cmd_start(message: Message, command: CommandObject, state: FSMContext) -> None:
    await state.clear()
    ref_id = None
    if command.args and command.args.startswith("ref_"):
        try:
            ref_id = int(command.args.split("_", 1)[1])
        except ValueError:
            ref_id = None

    user = await upsert_user(
        DB_PATH,
        message.from_user.id,
        message.from_user.username,
        message.from_user.full_name,
        referred_by=ref_id,
    )
    if user["is_banned"]:
        await message.answer("🚫 Your account has been suspended.")
        return

    ref_link = f"https://t.me/{BOT_USERNAME}?start=ref_{message.from_user.id}"
    await message.answer(
        f"🎁 <b>Earn Money!</b>\n"
        f"Refer friends and earn per valid referral!\n"
        f"🔗 <code>{ref_link}</code>\n\n"
        f"🛒 <b>Choose the items you need:</b>\n\n"
        f"❗️ <i>If you have not used our products before, please make a small test purchase first to avoid unnecessary disputes! Thank you for your cooperation.</i>",
        reply_markup=main_reply_keyboard(message.from_user.id in OWNER_IDS),
        parse_mode="HTML",
    )
    await message.answer(
        "📢 <b>Updates, stock and offers:</b>",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[[btn("📢 Channel", url=CHANNEL_URL, style=ButtonStyle.PRIMARY)]]
        ),
        parse_mode="HTML",
    )


# ── 1. 🛒 Products Menu (Live Counts in Buttons) ─────────────────────────────
async def get_category_counts() -> dict:
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute(
            "SELECT category, COUNT(*) FROM ready_sessions WHERE is_sold = 0 AND server_tier = 'main' GROUP BY category"
        )
        return {r[0]: int(r[1]) for r in await cur.fetchall()}


@router.message(F.text == "🛒 Products")
async def msg_products(message: Message, state: FSMContext) -> None:
    await state.clear()
    counts = await get_category_counts()
    await message.answer(
        "🛒 <b>Products</b>\n\nChoose what you want to buy:",
        reply_markup=products_menu_kb(counts),
        parse_mode="HTML",
    )


@router.callback_query(F.data == "back_products")
async def cb_back_products(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    counts = await get_category_counts()
    await call.message.edit_text(
        "🛒 <b>Products</b>\n\nChoose what you want to buy:",
        reply_markup=products_menu_kb(counts),
        parse_mode="HTML",
    )


@router.callback_query(F.data == "prod_policy")
async def cb_prod_policy(call: CallbackQuery) -> None:
    await call.answer(
        "All accounts are checked before delivery. Always test with 1 account before placing bulk orders.",
        show_alert=True,
    )


# ── Category Browsing (Readymade / Limit-Spam / Aged / Fake-Scam / Server 2) ─
@router.callback_query(F.data.startswith("cat:"))
async def cb_open_category(call: CallbackQuery) -> None:
    cat = call.data.split(":")[1]

    # Fake/Scam Sub-Menu: Spam (0) vs No Spam (4)
    if cat == "FAKE_SCAM":
        async with aiosqlite.connect(DB_PATH) as db:
            cur = await db.execute(
                "SELECT is_spam_flag, COUNT(*) FROM ready_sessions WHERE is_sold = 0 AND category = 'FAKE_SCAM' GROUP BY is_spam_flag"
            )
            sub_counts = {int(r[0]): int(r[1]) for r in await cur.fetchall()}

        await call.message.edit_text(
            "🎭 <b>Fake/Scam tag accounts</b>\n\n"
            "These accounts carry Telegram's permanent FAKE / SCAM label.\n\n"
            "<b>Choose:</b>",
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[
                    [btn(f"🔴 Spam ({sub_counts.get(1, 0)})", "fakescam_list:1", style=ButtonStyle.DANGER)],
                    [btn(f"🟢 No Spam ({sub_counts.get(0, 0)})", "fakescam_list:0", style=ButtonStyle.SUCCESS)],
                    [btn("🔙 Back to products", "back_products", style=ButtonStyle.PRIMARY)],
                ]
            ),
            parse_mode="HTML",
        )
        return

    # Server 2 — Cheap Accounts Warning Gate
    if cat == "SERVER2_WARN":
        await call.message.edit_text(
            "🗄️ <b>Server 2 — Cheap Accounts</b>\n\n"
            "⚠️ <b>No Refund Policy</b>\n"
            "There is no refund in any situation on this server — all sales are final. Prices are low because of this.\n\n"
            "Tap <b>Buy Products</b> only if you agree.",
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[
                    [btn("✅ Buy Products", "server2_list", style=ButtonStyle.SUCCESS)],
                    [btn("🔙 Back", "back_products", style=ButtonStyle.DANGER)],
                ]
            ),
            parse_mode="HTML",
        )
        return

    # Virtual OTP Numbers Menu
    if cat == "VIRTUAL_OTP":
        async with aiosqlite.connect(DB_PATH) as db:
            db.row_factory = aiosqlite.Row
            rows = [
                dict(r)
                for r in await (
                    await db.execute("SELECT * FROM otp_catalog WHERE active = 1 ORDER BY price_inr ASC")
                ).fetchall()
            ]
        kb_rows = [
            [
                btn(
                    f"{r['country_name']} ({r['service'].upper()}) | ${r['price_inr'] / USDT_INR_RATE:.2f} (₹{r['price_inr']:.0f})",
                    f"buy_otp:{r['id']}",
                    style=ButtonStyle.SUCCESS,
                )
            ]
            for r in rows
        ]
        kb_rows.append([btn("🔙 Back to Products", "back_products", style=ButtonStyle.DANGER)])
        await call.message.edit_text(
            f"📱 <b>Number Change - Virtual Account</b>\n"
            f"Rate: <code>1 USDT = ₹{USDT_INR_RATE:.2f}</code>\n\nChoose a country:",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=kb_rows),
            parse_mode="HTML",
        )
        return

    # Standard Main Server Categories: CLEAN | SPAM | AGED
    await render_session_country_list(call, server_tier="main", category=cat)


@router.callback_query(F.data.startswith("fakescam_list:"))
async def cb_fakescam_list(call: CallbackQuery) -> None:
    spam_flag = int(call.data.split(":")[1])
    await render_session_country_list(
        call, server_tier="main", category="FAKE_SCAM", is_spam_flag=spam_flag
    )


@router.callback_query(F.data == "server2_list")
async def cb_server2_list(call: CallbackQuery) -> None:
    await render_session_country_list(call, server_tier="server2_cheap", category="CLEAN")


async def render_session_country_list(
    call: CallbackQuery,
    server_tier: str,
    category: str,
    is_spam_flag: int | None = None,
) -> None:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        if is_spam_flag is not None:
            cur = await db.execute(
                """
                SELECT country_name, account_year, price_inr, COUNT(*) AS qty
                FROM ready_sessions
                WHERE is_sold = 0 AND server_tier = ? AND category = ? AND is_spam_flag = ?
                GROUP BY country_name, account_year, price_inr
                ORDER BY country_name ASC, account_year ASC
                """,
                (server_tier, category, is_spam_flag),
            )
        else:
            cur = await db.execute(
                """
                SELECT country_name, account_year, price_inr, COUNT(*) AS qty
                FROM ready_sessions
                WHERE is_sold = 0 AND server_tier = ? AND category = ?
                GROUP BY country_name, account_year, price_inr
                ORDER BY country_name ASC, account_year ASC
                """,
                (server_tier, category),
            )
        groups = [dict(r) for r in await cur.fetchall()]

    if not groups:
        await call.answer("Out of stock in this section right now!", show_alert=True)
        return

    kb_rows = []
    for idx, g in enumerate(groups):
        usd = float(g["price_inr"]) / USDT_INR_RATE
        yr_part = f" - {g['account_year']}" if g["account_year"] else ""
        tag_part = " - FAKE" if category == "FAKE_SCAM" else ""
        # Exact button format from video: "India - 2018 | $0.70 | 1"
        label = f"{g['country_name']}{yr_part}{tag_part} | ${usd:.2f} | {g['qty']}"
        sf_val = -1 if is_spam_flag is None else is_spam_flag
        kb_rows.append(
            [
                btn(
                    label,
                    f"buy_ses:{server_tier}:{category}:{sf_val}:{idx}",
                    style=ButtonStyle.SUCCESS,
                )
            ]
        )

    kb_rows.append([btn("🔍 - Quick search.", "search_servers", style=ButtonStyle.PRIMARY)])
    kb_rows.append([btn("🔙 Back to Quality", "back_products", style=ButtonStyle.DANGER)])

    header_title = (
        f"Main Server — Fake/Scam - {'Spam' if is_spam_flag == 1 else 'No Spam'}"
        if category == "FAKE_SCAM"
        else ("Server 2 — Cheap Accounts" if server_tier == "server2_cheap" else f"Main Server — {category}")
    )
    await call.message.edit_text(
        f"🗄️ <b>{header_title}</b>\n\n"
        f"Choose the country you want to buy from the list:\n"
        f"Rate: <code>1 USDT = ₹{USDT_INR_RATE:.2f}</code>",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=kb_rows),
        parse_mode="HTML",
    )


@router.callback_query(F.data.startswith("buy_ses:"))
async def cb_buy_session_item(call: CallbackQuery) -> None:
    _, server_tier, category, sf_str, idx_str = call.data.split(":")
    sf_val = int(sf_str)
    idx = int(idx_str)
    user = await get_user(DB_PATH, call.from_user.id)

    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        if sf_val != -1:
            cur = await db.execute(
                """
                SELECT country_name, account_year, price_inr
                FROM ready_sessions
                WHERE is_sold = 0 AND server_tier = ? AND category = ? AND is_spam_flag = ?
                GROUP BY country_name, account_year, price_inr
                ORDER BY country_name ASC, account_year ASC
                """,
                (server_tier, category, sf_val),
            )
        else:
            cur = await db.execute(
                """
                SELECT country_name, account_year, price_inr
                FROM ready_sessions
                WHERE is_sold = 0 AND server_tier = ? AND category = ?
                GROUP BY country_name, account_year, price_inr
                ORDER BY country_name ASC, account_year ASC
                """,
                (server_tier, category),
            )
        groups = [dict(r) for r in await cur.fetchall()]
        if idx >= len(groups):
            await call.answer("Stock changed, please refresh.", show_alert=True)
            return

        target = groups[idx]
        price_inr = float(target["price_inr"])
        if float(user["balance_inr"]) < price_inr:
            await call.answer(
                f"Insufficient balance! Need ₹{price_inr:.0f} (${price_inr / USDT_INR_RATE:.2f}).",
                show_alert=True,
            )
            return

        if target["account_year"] is not None:
            acc = await (
                await db.execute(
                    """
                    SELECT * FROM ready_sessions
                    WHERE is_sold = 0 AND server_tier = ? AND category = ? AND country_name = ? AND account_year = ? AND price_inr = ?
                    LIMIT 1
                    """,
                    (server_tier, category, target["country_name"], target["account_year"], price_inr),
                )
            ).fetchone()
        else:
            acc = await (
                await db.execute(
                    """
                    SELECT * FROM ready_sessions
                    WHERE is_sold = 0 AND server_tier = ? AND category = ? AND country_name = ? AND account_year IS NULL AND price_inr = ?
                    LIMIT 1
                    """,
                    (server_tier, category, target["country_name"], price_inr),
                )
            ).fetchone()

        if not acc:
            await call.answer("Sold out!", show_alert=True)
            return

        upd = await db.execute(
            "UPDATE ready_sessions SET is_sold = 1 WHERE id = ? AND is_sold = 0", (acc["id"],)
        )
        if upd.rowcount == 0:
            await call.answer("Try again.", show_alert=True)
            return

        order_id = f"ORD-{uuid.uuid4().hex[:8].upper()}"
        srv_lbl = "Server 2" if server_tier == "server2_cheap" else "Server 1"
        await db.execute(
            """
            INSERT INTO orders (order_id, user_id, order_type, server_label, category_label, country_name, phone_number, price_inr, session_string, twofa_pass, status, created_at)
            VALUES (?, ?, 'SESSION', ?, ?, ?, ?, ?, ?, ?, 'COMPLETED', ?)
            """,
            (
                order_id,
                user["user_id"],
                srv_lbl,
                category,
                acc["country_name"],
                acc["phone_number"],
                price_inr,
                acc["session_string"],
                acc["twofa_pass"],
                datetime.now(timezone.utc).isoformat(),
            ),
        )
        await db.commit()

    new_bal = await debit_purchase(DB_PATH, user["user_id"], price_inr)
    await call.message.edit_text(
        f"✅ <b>Account Purchased Successfully!</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"🆔 <b>Order ID:</b> <code>{order_id}</code>\n"
        f"🌍 <b>Country:</b> {acc['country_name']} ({srv_lbl})\n"
        f"📞 <b>Phone:</b> <code>{acc['phone_number']}</code>\n"
        f"🔐 <b>2FA Password:</b> <code>{acc['twofa_pass']}</code>\n"
        f"💵 <b>Balance Left:</b> <code>{fmt_dual(new_bal)}</code>\n\n"
        f"🧬 <b>StringSession:</b>\n<code>{acc['session_string']}</code>",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[[btn("🔙 Back to Products", "back_products", style=ButtonStyle.SUCCESS)]]
        ),
        parse_mode="HTML",
    )


# ── 🔍 Search All Servers (By Country Name or Dial Code) ─────────────────────
@router.callback_query(F.data == "search_servers")
async def cb_search_servers(call: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(StoreSearchFSM.waiting_server_query)
    await call.message.answer(
        "🔍 <b>Search All Servers</b>\n\n"
        "Type a country name (e.g. <code>India</code>) or dial code (e.g. <code>91</code>):",
        parse_mode="HTML",
    )


@router.message(StoreSearchFSM.waiting_server_query)
async def msg_search_servers_results(message: Message, state: FSMContext) -> None:
    q = message.text.strip().lstrip("+")
    await state.clear()

    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute(
            """
            SELECT server_tier, category, country_name, MIN(price_inr) AS min_inr, COUNT(*) AS qty
            FROM ready_sessions
            WHERE is_sold = 0 AND (LOWER(country_name) LIKE ? OR dial_code = ?)
            GROUP BY server_tier, country_name
            ORDER BY min_inr ASC
            """,
            (f"%{q.lower()}%", q),
        )
        hits = [dict(r) for r in await cur.fetchall()]

    if not hits:
        await message.answer(
            f'🔍 <b>Results for "{message.text.strip()}"</b>\n\nNo active stock found matching your query.',
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[[btn("🔙 Back to Products", "back_products", style=ButtonStyle.DANGER)]]
            ),
            parse_mode="HTML",
        )
        return

    lines = [f'🔍 <b>Results for "{message.text.strip()}"</b>\n']
    kb_rows = []
    for h in hits:
        srv_name = "Server 1" if h["server_tier"] == "main" else "Server 2"
        usd = float(h["min_inr"]) / USDT_INR_RATE
        lines.append(f"🗄️ <b>{srv_name}</b>\n{h['country_name']} — <b>${usd:.2f}</b> • <b>x{h['qty']}</b>\n")
        kb_rows.append(
            [
                btn(
                    h["country_name"],
                    f"cat:{h['category'] if h['server_tier'] == 'main' else 'SERVER2_WARN'}",
                    style=ButtonStyle.SUCCESS,
                )
            ]
        )
    kb_rows.append([btn("🔙 Back to Products", "back_products", style=ButtonStyle.DANGER)])

    await message.answer(
        "\n".join(lines),
        reply_markup=InlineKeyboardMarkup(inline_keyboard=kb_rows),
        parse_mode="HTML",
    )


# ── 2. 💰 Sell Accounts ──────────────────────────────────────────────────────
@router.message(F.text == "💰 Sell Accounts")
async def msg_sell_accounts(message: Message) -> None:
    await message.answer(
        "💰 <b>Sell Your Telegram Accounts</b>\n\n"
        "Tap below to open our account-buying bot and start selling:",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [btn("🤖 Open @TgRecieverBot", url=RECEIVER_BOT_URL, style=ButtonStyle.SUCCESS)]
            ]
        ),
        parse_mode="HTML",
    )


# ── 3. 👤 Profile (Dual $ & ₹ + Inventory + Order Details) ───────────────────
@router.message(F.text == "👤 Profile")
async def msg_profile(message: Message) -> None:
    user = await get_user(DB_PATH, message.from_user.id)
    joined_dt = datetime.fromisoformat(user["created_at"]).strftime("%b %d, %Y, %I:%M %p")
    ref_link = f"https://t.me/{BOT_USERNAME}?start=ref_{user['user_id']}"

    await message.answer(
        f"👤 <b>Profile</b>\n\n"
        f"🆔 <b>ID:</b> <code>{user['user_id']}</code>\n"
        f"📅 <b>Joined:</b> {joined_dt}\n\n"
        f"<b>Wallet</b>\n"
        f"💵 <b>Balance:</b> <code>{fmt_dual(user['balance_inr'])}</code>\n"
        f"📥 <b>Deposited:</b> <code>{fmt_dual(user['deposited_inr'])}</code>\n"
        f"📤 <b>Spent:</b> <code>{fmt_dual(user['spent_inr'])}</code>\n"
        f"🛒 <b>Purchases:</b> <code>{user['purchases_count']}</code>\n\n"
        f"<b>Referral Program</b>\n"
        f"👥 <b>Referred:</b> <code>{user['ref_count']}</code>\n"
        f"💰 <b>Earned:</b> <code>{fmt_dual(user['ref_earned_inr'])}</code>\n\n"
        f"<b>Your Referral Link:</b>\n"
        f"<code>{ref_link}</code>\n\n"
        f"<i>Share your link and earn per valid referral!</i>",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [btn("📦 Inventory", "prof_inventory", style=ButtonStyle.PRIMARY)],
                [btn("🧾 Order Details", "prof_orders", style=ButtonStyle.PRIMARY)],
            ]
        ),
        parse_mode="HTML",
    )


@router.callback_query(F.data.in_({"prof_inventory", "prof_orders"}))
async def cb_profile_history(call: CallbackQuery) -> None:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        orders = [
            dict(r)
            for r in await (
                await db.execute(
                    "SELECT * FROM orders WHERE user_id = ? ORDER BY created_at DESC LIMIT 8",
                    (call.from_user.id,),
                )
            ).fetchall()
        ]
    if not orders:
        await call.answer("No purchases in your inventory yet.", show_alert=True)
        return

    lines = ["📦 <b>Your Purchased Inventory (Last 8)</b>\n━━━━━━━━━━━━━━━━━━━━━━"]
    for o in orders:
        lines.append(
            f"• <b>{o['order_id']}</b> | {o['country_name']}\n"
            f"  📞 <code>{o['phone_number']}</code> | 2FA: <code>{o['twofa_pass']}</code>"
        )
    await call.message.answer("\n".join(lines), parse_mode="HTML")


# ── 4. 💳 Deposit (5 Payment Methods) ────────────────────────────────────────
@router.message(F.text == "💳 Deposit")
async def msg_deposit(message: Message) -> None:
    await message.answer(
        "<b>HeartTgStore - Select Payment Method:</b>",
        reply_markup=deposit_methods_kb(),
        parse_mode="HTML",
    )


# ── 5. 🎁 Refer & Earn + Weekly Leaderboard ──────────────────────────────────
@router.message(F.text == "🎁 Refer & Earn")
async def msg_refer_earn(message: Message) -> None:
    ref_link = f"https://t.me/{BOT_USERNAME}?start=ref_{message.from_user.id}"
    await message.answer(
        f"🎁 <b>Referral Program</b>\n"
        f"Your Referral Link:\n"
        f"<code>{ref_link}</code>\n"
        f"<i>Tap to copy, then share on Telegram!</i>\n\n"
        f"📖 <b>How it counts:</b>\n"
        f"1️⃣ Share your link with friends\n"
        f"2️⃣ They join ALL required chats\n"
        f"3️⃣ They press Start — then it's valid and you're paid ✅\n\n"
        f"🏆 <i>There's also a weekly top-referrer leaderboard for bragging rights — check it below.</i>",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [btn("📢 Join Channel", url=CHANNEL_URL, style=ButtonStyle.PRIMARY)],
                [btn("🔄 Join Backup", url=BACKUP_CHANNEL_URL, style=ButtonStyle.PRIMARY)],
                [btn("👥 Join Group", url=GROUP_URL, style=ButtonStyle.PRIMARY)],
                [
                    btn(
                        "📤 Share My Link",
                        switch_inline_query=f"Buy cheap Telegram accounts from ₹36! {ref_link}",
                        style=ButtonStyle.SUCCESS,
                    )
                ],
                [btn("🏆 Weekly Leaderboard", "ref_leaderboard", style=ButtonStyle.PRIMARY)],
                [btn("🔄 Refresh", "ref_refresh", style=ButtonStyle.SUCCESS)],
            ]
        ),
        parse_mode="HTML",
    )


@router.callback_query(F.data == "ref_leaderboard")
async def cb_weekly_leaderboard(call: CallbackQuery) -> None:
    async with aiosqlite.connect(DB_PATH) as db:
        rows = await (
            await db.execute(
                "SELECT full_name, weekly_refs, ref_earned_inr FROM users WHERE weekly_refs > 0 ORDER BY weekly_refs DESC LIMIT 10"
            )
        ).fetchall()

    if not rows:
        await call.answer("No referrals recorded this week yet — be #1!", show_alert=True)
        return

    medals = ["🥇", "🥈", "🥉"] + ["🏅"] * 7
    lines = ["🏆 <b>Weekly Top-Referrer Leaderboard</b>\n━━━━━━━━━━━━━━━━━━━━━━"]
    for idx, (name, wrefs, earned) in enumerate(rows):
        lines.append(f"{medals[idx]} <b>{name}</b> — <code>{wrefs} refs</code> ({fmt_dual(earned)})")
    await call.message.answer("\n".join(lines), parse_mode="HTML")


@router.callback_query(F.data == "ref_refresh")
async def cb_ref_refresh(call: CallbackQuery) -> None:
    user = await get_user(DB_PATH, call.from_user.id)
    await call.answer(
        f"Total Referrals: {user['ref_count']} | Earned: {fmt_dual(user['ref_earned_inr'])}",
        show_alert=True,
    )


# ── 6. 🔑 API & 7. 🎧 Support ────────────────────────────────────────────────
@router.message(F.text == "🔑 API")
async def msg_api_key(message: Message) -> None:
    key = await get_or_create_api_key(DB_PATH, message.from_user.id)
    await message.answer(
        f"🔑 <b>Reseller REST API</b>\n\n"
        f"<b>API Key:</b> <code>{key}</code>\n"
        f"<b>Endpoint:</b> <code>POST /api/v1/buy</code>\n"
        f"<i>Use Header:</i> <code>Authorization: Bearer YOUR_KEY</code>",
        parse_mode="HTML",
    )


@router.message(F.text == "🎧 Support")
async def msg_support(message: Message) -> None:
    await message.answer(
        "🎧 <b>HeartTgStore Support & Relevant Information</b>\n\n"
        "⚠️ <i>All purchases made via HeartTgStore are final — no refunds or replacements will be provided under any circumstances, and all products are bought entirely at the buyer's own risk.</i>",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [btn("💬 Contact Support", url=SUPPORT_URL, style=ButtonStyle.PRIMARY)]
            ]
        ),
        parse_mode="HTML",
    )


# ── 8. 👑 Owner Panel (Quick Add Stock with Year / Category / Server Tier) ───
@router.message(F.text == "👑 Owner Panel")
async def msg_owner_panel(message: Message, state: FSMContext) -> None:
    if message.from_user.id not in OWNER_IDS:
        return
    await state.set_state(StoreSearchFSM.adm_add_stock)
    await message.answer(
        "👑 <b>Owner Quick Stock Importer</b>\n\n"
        "Send pipe-separated account data:\n"
        "<code>SERVER | CATEGORY | YEAR_OR_0 | SPAM_0_OR_1 | COUNTRY | DIAL | PHONE | 2FA | PRICE_INR | STRING_SESSION</code>\n\n"
        "Example (USA No-Spam ₹40):\n"
        "<code>main | CLEAN | 0 | 0 | 🇺🇸 USA | 1 | +12025550199 | pass123 | 40 | 1BVtsOH...</code>\n"
        "Example (India 2018 Aged ₹70):\n"
        "<code>main | AGED | 2018 | 0 | 🇮🇳 India | 91 | +919876543210 | None | 70 | 1BVtsOH...</code>",
        parse_mode="HTML",
    )


@router.message(StoreSearchFSM.adm_add_stock)
async def msg_owner_save_stock(message: Message, state: FSMContext) -> None:
    if message.from_user.id not in OWNER_IDS:
        return
    try:
        parts = [p.strip() for p in message.text.split("|")]
        srv, cat, yr_s, spam_s, cname, dial, phone, twofa, price_s, s_str = parts
        yr_val = int(yr_s) if int(yr_s) > 0 else None
        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute(
                """
                INSERT INTO ready_sessions (server_tier, category, is_spam_flag, account_year, country_name, dial_code, phone_number, session_string, twofa_pass, price_inr)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (srv, cat.upper(), int(spam_s), yr_val, cname, dial, phone, s_str, twofa, float(price_s)),
            )
            await db.commit()
        await state.clear()
        await message.answer("✅ Stock added and live in Products menu!")
    except Exception as exc:
        await message.answer(f"❌ Format error: {exc}")


async def main() -> None:
    await init_db(DB_PATH)
    bot = Bot(token=BOT_TOKEN)
    dp = Dispatcher()
    dp.include_router(pay_router)
    dp.include_router(router)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
