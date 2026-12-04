from aiogram.enums import ButtonStyle
from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
)


def btn(
    text: str,
    callback_data: str | None = None,
    url: str | None = None,
    switch_inline_query: str | None = None,
    style: ButtonStyle = ButtonStyle.PRIMARY,
) -> InlineKeyboardButton:
    kwargs: dict = {"text": text, "style": style}
    if callback_data is not None:
        kwargs["callback_data"] = callback_data
    if url is not None:
        kwargs["url"] = url
    if switch_inline_query is not None:
        kwargs["switch_inline_query"] = switch_inline_query
    return InlineKeyboardButton(**kwargs)


def main_reply_keyboard(is_owner: bool = False) -> ReplyKeyboardMarkup:
    """Exact 4-row persistent bottom menu bar from the video."""
    rows = [
        [KeyboardButton(text="🛒 Products"), KeyboardButton(text="💰 Sell Accounts")],
        [KeyboardButton(text="👤 Profile"), KeyboardButton(text="💳 Deposit")],
        [KeyboardButton(text="🎁 Refer & Earn"), KeyboardButton(text="🔑 API")],
        [KeyboardButton(text="🎧 Support")],
    ]
    if is_owner:
        rows.append([KeyboardButton(text="👑 Owner Panel")])
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True, is_persistent=True)


def products_menu_kb(counts: dict) -> InlineKeyboardMarkup:
    """Live stock counts embedded inside the exact category buttons."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                btn(
                    "📜 First read all the policy, then buy an account.",
                    "prod_policy",
                    style=ButtonStyle.DANGER,
                )
            ],
            [
                btn(
                    "Buy Account - Readymade Telegram",
                    "cat:CLEAN",
                    style=ButtonStyle.SUCCESS,
                )
            ],
            [
                btn(
                    f"⚠️ Limit/Spam ({counts.get('SPAM', 0)})",
                    "cat:SPAM",
                    style=ButtonStyle.PRIMARY,
                )
            ],
            [
                btn(
                    f"🏛️ Aged ({counts.get('AGED', 0)})",
                    "cat:AGED",
                    style=ButtonStyle.PRIMARY,
                )
            ],
            [
                btn(
                    f"🎭 Fake/Scam tag ({counts.get('FAKE_SCAM', 0)})",
                    "cat:FAKE_SCAM",
                    style=ButtonStyle.PRIMARY,
                )
            ],
            [
                btn(
                    "⚡ Phishing/Unverified Account Direct Login",
                    "cat:SERVER2_WARN",
                    style=ButtonStyle.PRIMARY,
                )
            ],
            [
                btn(
                    "📱 Number Change - Virtual Account",
                    "cat:VIRTUAL_OTP",
                    style=ButtonStyle.PRIMARY,
                )
            ],
            [
                btn(
                    "🔍 Search All Servers",
                    "search_servers",
                    style=ButtonStyle.SUCCESS,
                )
            ],
        ]
    )


def deposit_methods_kb() -> InlineKeyboardMarkup:
    """Exact 5 payment methods shown in the Deposit menu."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [btn("📱 UPI QR Code", "dep:UPI_QR", style=ButtonStyle.SUCCESS)],
            [btn("⚡ UPI Auto (Instant)", "dep:UPI_AUTO", style=ButtonStyle.SUCCESS)],
            [btn("🪙 Auto Crypto (Instant)", "dep:CRYPTO", style=ButtonStyle.PRIMARY)],
            [btn("⭐ Telegram Stars (Auto)", "dep:STARS", style=ButtonStyle.PRIMARY)],
            [btn("💵 USDT (BEP20)", "dep:USDT_BEP20", style=ButtonStyle.PRIMARY)],
        ]
    )
