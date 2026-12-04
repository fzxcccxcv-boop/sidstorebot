import os
import io
import uuid
import random
from urllib.parse import urlencode
from datetime import datetime, timezone
import aiosqlite
import qrcode

from aiogram import Bot, F, Router
from aiogram.enums import ButtonStyle
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    BufferedInputFile,
    CallbackQuery,
    InlineKeyboardMarkup,
    LabeledPrice,
    Message,
    PreCheckoutQuery,
)

from database import DB_PATH, USDT_INR_RATE, credit_deposit
from keyboards import btn

pay_router = Router()

UPI_VPA = os.getenv("UPI_VPA", "merchant@bharatpe").strip()
UPI_PAYEE = os.getenv("UPI_PAYEE_NAME", "Heart Tg Store").strip()
BEP20_ADDRESS = os.getenv("USDT_BEP20_ADDRESS", "0xYourBEP20WalletAddressHere").strip()
PUBLIC_URL = os.getenv("PUBLIC_WEBHOOK_URL", "").rstrip("/")
OWNER_IDS = {int(x.strip()) for x in os.getenv("OWNER_IDS", "").split(",") if x.strip()}


class DepositFSM(StatesGroup):
    waiting_amount = State()
    waiting_utr = State()
    waiting_txid = State()


def make_qr_png(payload: str) -> bytes:
    qr = qrcode.QRCode(box_size=10, border=3)
    qr.add_data(payload)
    qr.make(fit=True)
    img = qr.make_image(fill_color="#0F172A", back_color="#FFFFFF")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


@pay_router.callback_query(F.data.startswith("dep:"))
async def cb_choose_deposit_method(call: CallbackQuery, state: FSMContext) -> None:
    method = call.data.split(":")[1]
    await state.update_data(method=method)
    await state.set_state(DepositFSM.waiting_amount)

    if method == "STARS":
        prompt = (
            "⭐ <b>Telegram Stars (Auto)</b>\n"
            f"Rate: <code>1 Star = ₹1.80</code>\n\n"
            "Enter the number of <b>Telegram Stars</b> to pay (e.g. <code>50</code>, <code>100</code>, <code>250</code>):"
        )
    elif method in {"CRYPTO", "USDT_BEP20"}:
        prompt = (
            f"💵 <b>{method.replace('_', ' ')} Deposit</b>\n"
            f"Rate: <code>1 USDT = ₹{USDT_INR_RATE:.2f}</code>\n\n"
            "Enter amount in <b>USDT</b> (minimum <code>1</code> USDT):"
        )
    else:
        prompt = (
            "📱 <b>UPI Deposit (BharatPe / Paytm / GPay)</b>\n"
            f"Rate: <code>1 USDT = ₹{USDT_INR_RATE:.2f}</code>\n\n"
            "Enter amount in <b>INR (₹)</b> (minimum <code>₹20</code>):"
        )

    await call.message.edit_text(prompt, parse_mode="HTML")


@pay_router.message(DepositFSM.waiting_amount)
async def msg_deposit_amount(message: Message, state: FSMContext, bot: Bot) -> None:
    data = await state.get_data()
    method = data.get("method", "UPI_QR")
    try:
        val = float(message.text.strip())
        if val <= 0:
            raise ValueError
    except Exception:
        await message.answer("❌ Enter a valid positive number.")
        return

    await state.clear()
    pay_id = f"DEP{uuid.uuid4().hex[:8].upper()}"
    now = datetime.now(timezone.utc).isoformat()

    # ── 1. Native Telegram Stars (XTR) Auto Invoice ───────────────────────────
    if method == "STARS":
        stars_qty = max(1, int(round(val)))
        inr_credit = round(stars_qty * 1.80, 2)
        await bot.send_invoice(
            chat_id=message.chat.id,
            title="HeartTgStore Wallet Top-Up",
            description=f"Instant credit of ₹{inr_credit:.2f} (${inr_credit / USDT_INR_RATE:.2f}) to your store wallet.",
            payload=f"stars:{pay_id}:{inr_credit}",
            provider_token="",  # Empty string required for Telegram Stars (XTR)
            currency="XTR",
            prices=[LabeledPrice(label=f"Wallet ₹{inr_credit:.0f}", amount=stars_qty)],
        )
        return

    # ── 2. USDT (BEP20) / Crypto Deposit ─────────────────────────────────────
    if method in {"CRYPTO", "USDT_BEP20"}:
        inr_credit = round(val * USDT_INR_RATE, 2)
        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute(
                "INSERT INTO deposits (payment_id, user_id, method, base_inr, payable_inr, status, created_at) VALUES (?, ?, ?, ?, ?, 'PENDING', ?)",
                (pay_id, message.from_user.id, method, inr_credit, val, now),
            )
            await db.commit()

        qr_bytes = make_qr_png(BEP20_ADDRESS)
        await message.answer_photo(
            photo=BufferedInputFile(qr_bytes, filename=f"{pay_id}_bep20.png"),
            caption=(
                f"💵 <b>USDT (BEP20 / BSC) DEPOSIT</b>\n"
                f"━━━━━━━━━━━━━━━━━━━━━━\n"
                f"🆔 <b>Order:</b> <code>{pay_id}</code>\n"
                f"🪙 <b>Send Exact:</b> <code>{val:.2f} USDT</code> (Network: <b>BEP20</b>)\n"
                f"💰 <b>Wallet Credit:</b> <code>₹{inr_credit:.2f}</code>\n"
                f"📬 <b>Address:</b>\n<code>{BEP20_ADDRESS}</code>"
            ),
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[
                    [btn("✅ Submit TXID Hash", f"claim_txid:{pay_id}", style=ButtonStyle.SUCCESS)]
                ]
            ),
            parse_mode="HTML",
        )
        return

    # ── 3. Direct BharatPe / Paytm UPI QR & Intent Link ──────────────────────
    if val < 10:
        await message.answer("❌ Minimum UPI deposit is ₹10.")
        return

    paise = random.randint(1, 49) / 100.0
    payable_inr = round(val + paise, 2)
    upi_uri = (
        "upi://pay?"
        + urlencode(
            {
                "pa": UPI_VPA,
                "pn": UPI_PAYEE,
                "am": f"{payable_inr:.2f}",
                "cu": "INR",
                "tn": f"Order {pay_id}",
                "tr": pay_id,
            }
        )
    )

    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT INTO deposits (payment_id, user_id, method, base_inr, payable_inr, status, created_at) VALUES (?, ?, ?, ?, ?, 'PENDING', ?)",
            (pay_id, message.from_user.id, method, val, payable_inr, now),
        )
        await db.commit()

    kb_rows = []
    if PUBLIC_URL:
        kb_rows.append(
            [
                btn(
                    f"⚡ Pay ₹{payable_inr:.2f} via UPI App",
                    url=f"{PUBLIC_URL}/upi-pay/{pay_id}",
                    style=ButtonStyle.SUCCESS,
                )
            ]
        )
    kb_rows.append(
        [btn("✅ Submit 12-Digit UTR", f"claim_utr:{pay_id}", style=ButtonStyle.PRIMARY)]
    )

    await message.answer_photo(
        photo=BufferedInputFile(make_qr_png(upi_uri), filename=f"{pay_id}_upi.png"),
        caption=(
            f"📱 <b>UPI QR CODE PAYMENT</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━━━\n"
            f"🆔 <b>Invoice:</b> <code>{pay_id}</code>\n"
            f"💰 <b>Pay Exact Amount:</b> <code>₹{payable_inr:.2f}</code>\n"
            f"🏦 <b>UPI ID:</b> <code>{UPI_VPA}</code>\n"
            f"<i>Scan with Paytm, BharatPe, PhonePe, or GPay and pay exact decimal amount.</i>"
        ),
        reply_markup=InlineKeyboardMarkup(inline_keyboard=kb_rows),
        parse_mode="HTML",
    )


@pay_router.pre_checkout_query()
async def on_stars_pre_checkout(query: PreCheckoutQuery) -> None:
    await query.answer(ok=True)


@pay_router.message(F.successful_payment)
async def on_stars_paid(message: Message) -> None:
    payload = message.successful_payment.invoice_payload
    if not payload.startswith("stars:"):
        return
    _, pay_id, inr_str = payload.split(":")
    inr_amt = float(inr_str)
    new_bal = await credit_deposit(DB_PATH, message.from_user.id, inr_amt)
    await message.answer(
        f"⭐ <b>Telegram Stars Payment Confirmed!</b>\n"
        f"➕ Credited: <code>₹{inr_amt:.2f}</code> (${inr_amt / USDT_INR_RATE:.2f})\n"
        f"💳 New Balance: <code>₹{new_bal:.2f}</code>",
        parse_mode="HTML",
    )


@pay_router.callback_query(F.data.startswith("claim_utr:"))
async def cb_claim_utr(call: CallbackQuery, state: FSMContext) -> None:
    await state.update_data(pay_id=call.data.split(":")[1])
    await state.set_state(DepositFSM.waiting_utr)
    await call.message.answer("🔢 Enter your <b>12-digit UPI UTR Reference Number</b>:", parse_mode="HTML")


@pay_router.message(DepositFSM.waiting_utr)
async def msg_claim_utr(message: Message, state: FSMContext, bot: Bot) -> None:
    utr = message.text.strip()
    if not (utr.isdigit() and len(utr) == 12):
        await message.answer("❌ Enter a valid 12-digit numeric UTR.")
        return
    pay_id = (await state.get_data()).get("pay_id")
    await state.clear()

    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        if await (
            await db.execute("SELECT 1 FROM deposits WHERE utr_or_txid = ?", (utr,))
        ).fetchone():
            await message.answer("🚫 This UTR has already been claimed!")
            return
        inv = await (
            await db.execute("SELECT * FROM deposits WHERE payment_id = ?", (pay_id,))
        ).fetchone()
        if not inv or inv["status"] == "PAID":
            return
        await db.execute(
            "UPDATE deposits SET utr_or_txid = ?, status = 'UNDER_REVIEW' WHERE payment_id = ?",
            (utr, pay_id),
        )
        await db.commit()

    await message.answer("⏳ <b>UTR Submitted!</b> Verifying your deposit...", parse_mode="HTML")
    for oid in OWNER_IDS:
        try:
            await bot.send_message(
                oid,
                f"💳 <b>UPI Deposit Claim</b>\nUser: <code>{message.from_user.id}</code>\n"
                f"Amount: <code>₹{inv['payable_inr']:.2f}</code> | UTR: <code>{utr}</code>",
                reply_markup=InlineKeyboardMarkup(
                    inline_keyboard=[
                        [
                            btn("✅ Approve", f"dep_ok:{pay_id}", style=ButtonStyle.SUCCESS),
                            btn("❌ Reject", f"dep_no:{pay_id}", style=ButtonStyle.DANGER),
                        ]
                    ]
                ),
                parse_mode="HTML",
            )
        except Exception:
            pass


@pay_router.callback_query(F.data.startswith("claim_txid:"))
async def cb_claim_txid(call: CallbackQuery, state: FSMContext) -> None:
    await state.update_data(pay_id=call.data.split(":")[1])
    await state.set_state(DepositFSM.waiting_txid)
    await call.message.answer("🔗 Paste your <b>BEP20 Transaction Hash (TXID)</b>:", parse_mode="HTML")


@pay_router.message(DepositFSM.waiting_txid)
async def msg_claim_txid(message: Message, state: FSMContext, bot: Bot) -> None:
    txid = message.text.strip()
    if len(txid) < 20:
        await message.answer("❌ Enter a valid transaction hash.")
        return
    pay_id = (await state.get_data()).get("pay_id")
    await state.clear()

    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        inv = await (
            await db.execute("SELECT * FROM deposits WHERE payment_id = ?", (pay_id,))
        ).fetchone()
        if not inv or inv["status"] == "PAID":
            return
        await db.execute(
            "UPDATE deposits SET utr_or_txid = ?, status = 'UNDER_REVIEW' WHERE payment_id = ?",
            (txid, pay_id),
        )
        await db.commit()

    await message.answer("⏳ <b>TXID Submitted!</b> Crediting after confirmation.", parse_mode="HTML")
    for oid in OWNER_IDS:
        try:
            await bot.send_message(
                oid,
                f"🪙 <b>USDT Deposit Claim</b>\nUser: <code>{message.from_user.id}</code>\n"
                f"Credit: <code>₹{inv['base_inr']:.2f}</code> ({inv['payable_inr']} USDT)\nTXID: <code>{txid}</code>",
                reply_markup=InlineKeyboardMarkup(
                    inline_keyboard=[
                        [
                            btn("✅ Approve", f"dep_ok:{pay_id}", style=ButtonStyle.SUCCESS),
                            btn("❌ Reject", f"dep_no:{pay_id}", style=ButtonStyle.DANGER),
                        ]
                    ]
                ),
                parse_mode="HTML",
            )
        except Exception:
            pass


@pay_router.callback_query(F.data.startswith("dep_ok:"))
async def cb_owner_approve_deposit(call: CallbackQuery, bot: Bot) -> None:
    if call.from_user.id not in OWNER_IDS:
        return
    pay_id = call.data.split(":")[1]
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        inv = await (
            await db.execute("SELECT * FROM deposits WHERE payment_id = ?", (pay_id,))
        ).fetchone()
        if not inv or inv["status"] == "PAID":
            await call.answer("Already processed.", show_alert=True)
            return
        await db.execute("UPDATE deposits SET status = 'PAID' WHERE payment_id = ?", (pay_id,))
        await db.commit()

    credit_amt = float(inv["payable_inr"] if inv["method"].startswith("UPI") else inv["base_inr"])
    new_bal = await credit_deposit(DB_PATH, inv["user_id"], credit_amt)
    await call.message.edit_text(f"✅ Approved <code>{pay_id}</code> (+₹{credit_amt:.2f})", parse_mode="HTML")
    try:
        await bot.send_message(
            inv["user_id"],
            f"✅ <b>Deposit Approved!</b>\n➕ Added: <code>₹{credit_amt:.2f}</code>\n💳 Balance: <code>₹{new_bal:.2f}</code>",
            parse_mode="HTML",
        )
    except Exception:
        pass


@pay_router.callback_query(F.data.startswith("dep_no:"))
async def cb_owner_reject_deposit(call: CallbackQuery) -> None:
    if call.from_user.id not in OWNER_IDS:
        return
    pay_id = call.data.split(":")[1]
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("UPDATE deposits SET status = 'REJECTED' WHERE payment_id = ?", (pay_id,))
        await db.commit()
    await call.message.edit_text(f"❌ Rejected <code>{pay_id}</code>", parse_mode="HTML")
