# redeem_code_bot.py

import logging
import sqlite3
import random
import string
import asyncio
from datetime import datetime, timedelta

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    MessageHandler,
    filters,
    ContextTypes,
    ConversationHandler,
)
from telegram.constants import ParseMode

# ==================== CONFIGURATION ====================
BOT_TOKEN = "8821110467:AAGXUE5DiNAo_Xq6lFZGxVkMOlnwECT9JmU"  # Replace with your bot token
ADMIN_IDS = [8923985884]  # Replace with admin user IDs
OWNER_USERNAME = "@SULTANxBHAI"
BRAND_NAME = "SULTAN VIP REDEEM"

# Conversation states
GET_REDEEM_CODE = 1

# Enable logging
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

# ==================== SHAYARI BANK ====================
SHAYARI_LIST = {
    "en": [
        "Consistency beats luck—every single referral builds your crown.",
        "Silent grind today, loud rewards tomorrow.",
        "Small steps in the dark still move you toward the light.",
    ],
    "hi": [
        "खामोशी से चलती मेहनत एक दिन शोर मचाती है,\nहर एक कोशिश तुम्हें मंज़िल के करीब ले आती है।",
        "भीड़ से अलग जो खुद पर यकीन रखता है,\nवही असली बादशाह बनकर निकलता है।",
        "आज का सब्र कल का ताज बनेगा,\nबस अपना रास्ता कभी मत बदलना।",
    ],
    "pa": [
        "ਚੁੱਪ ਕਰਕੇ ਕੀਤੀ ਮਿਹਨਤ ਇੱਕ ਦਿਨ ਰੰਗ ਲਿਆਉਂਦੀ ਹੈ,\nਹਰ ਕੋਸ਼ਿਸ਼ ਮੰਜ਼ਿਲ ਦੇ ਨੇੜੇ ਲੈ ਆਉਂਦੀ ਹੈ।",
        "ਜੋ ਆਪਣੇ ਆਪ 'ਤੇ ਯਕੀਨ ਰੱਖਦਾ ਹੈ,\nਉਹੀ ਅਸਲੀ ਸਰਦਾਰ ਬਣਦਾ ਹੈ।",
    ],
}

TEXTS = {
    "en": {
        "welcome": (
            "🎯 **Welcome to {brand}!**\n\n"
            "👤 Name: {name}\n"
            "🔑 Code: `{code}`\n"
            "🔗 Link: {link}\n\n"
            "⭐ Credits: `{credits}`\n"
            "👥 Referrals: `{referrals}/30`\n"
            "👑 Owner: {owner}\n\n"
            "📌 Get 30 referrals to earn 30 credits!"
        ),
        "lang_set": "✅ Language updated to **English**.",
        "shayari_title": "✨ **Shayari**\n\n{shayari}",
        "unauthorized": "❌ Unauthorized. Admin access only.",
    },
    "hi": {
        "welcome": (
            "🎯 **{brand} में आपका स्वागत है!**\n\n"
            "👤 नाम: {name}\n"
            "🔑 कोड: `{code}`\n"
            "🔗 लिंक: {link}\n\n"
            "⭐ क्रेडिट्स: `{credits}`\n"
            "👥 रेफरल: `{referrals}/30`\n"
            "👑 ओनर: {owner}\n\n"
            "📌 30 रेफरल पूरे करें और 30 क्रेडिट्स पाएं!"
        ),
        "lang_set": "✅ भाषा **हिन्दी** सेट हो गई है।",
        "shayari_title": "✨ **शायरी**\n\n{shayari}",
        "unauthorized": "❌ अनुमति नहीं है। यह सिर्फ एडमिन के लिए है।",
    },
    "pa": {
        "welcome": (
            "🎯 **{brand} ਵਿੱਚ ਜੀ ਆਇਆਂ ਨੂੰ!**\n\n"
            "👤 ਨਾਮ: {name}\n"
            "🔑 ਕੋਡ: `{code}`\n"
            "🔗 ਲਿੰਕ: {link}\n\n"
            "⭐ ਕ੍ਰੈਡਿਟਸ: `{credits}`\n"
            "👥 ਰੈਫਰਲ: `{referrals}/30`\n"
            "👑 ਮਾਲਕ: {owner}\n\n"
            "📌 30 ਰੈਫਰਲ ਪੂਰੇ ਕਰੋ ਅਤੇ 30 ਕ੍ਰੈਡਿਟਸ ਲਓ!"
        ),
        "lang_set": "✅ ਭਾਸ਼ਾ **ਪੰਜਾਬੀ** ਸੈੱਟ ਹੋ ਗਈ ਹੈ।",
        "shayari_title": "✨ **ਸ਼ਾਇਰੀ**\n\n{shayari}",
        "unauthorized": "❌ ਇਜਾਜ਼ਤ ਨਹੀਂ ਹੈ। ਸਿਰਫ਼ ਐਡਮਿਨ ਲਈ।",
    },
}


def is_admin(user_id: int) -> bool:
    return user_id in ADMIN_IDS


# ==================== DATABASE ====================
class Database:
    def __init__(self, db_path="redeem_bot.db"):
        self.conn = sqlite3.connect(db_path, check_same_thread=False)
        self.cursor = self.conn.cursor()
        self.init_tables()

    def init_tables(self):
        self.cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                username TEXT,
                first_name TEXT,
                last_name TEXT,
                join_date TIMESTAMP,
                referral_code TEXT UNIQUE,
                referred_by INTEGER,
                credits INTEGER DEFAULT 0,
                referrals_count INTEGER DEFAULT 0,
                total_withdrawals INTEGER DEFAULT 0,
                language TEXT DEFAULT 'hi'
            )
            """
        )
        # Safe migration for existing DBs without language column
        self.cursor.execute("PRAGMA table_info(users)")
        cols = [row[1] for row in self.cursor.fetchall()]
        if "language" not in cols:
            self.cursor.execute("ALTER TABLE users ADD COLUMN language TEXT DEFAULT 'hi'")

        self.cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS referrals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                referrer_id INTEGER,
                referred_id INTEGER UNIQUE,
                referral_date TIMESTAMP,
                status TEXT DEFAULT 'pending'
            )
            """
        )

        self.cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS withdrawals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER,
                amount INTEGER,
                request_date TIMESTAMP,
                status TEXT DEFAULT 'pending',
                redeem_code TEXT
            )
            """
        )

        self.cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS redeem_codes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                code TEXT UNIQUE,
                amount INTEGER,
                created_by INTEGER,
                created_date TIMESTAMP,
                used BOOLEAN DEFAULT 0,
                used_by INTEGER,
                used_date TIMESTAMP,
                expiry_date TIMESTAMP
            )
            """
        )

        self.cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS private_codes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                code TEXT,
                user_id INTEGER,
                sent_date TIMESTAMP,
                viewed BOOLEAN DEFAULT 0
            )
            """
        )

        self.cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS credit_transactions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER,
                amount INTEGER,
                reason TEXT,
                timestamp TIMESTAMP
            )
            """
        )

        self.conn.commit()

    def add_user(self, user_id: int, username: str, first_name: str, last_name: str = ""):
        try:
            referral_code = self.generate_referral_code()
            self.cursor.execute(
                """
                INSERT OR IGNORE INTO users
                (user_id, username, first_name, last_name, join_date, referral_code)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (user_id, username, first_name, last_name, datetime.now(), referral_code),
            )
            self.conn.commit()
            return True
        except Exception as e:
            logger.error(f"Error adding user: {e}")
            return False

    def generate_referral_code(self):
        while True:
            code = "".join(random.choices(string.ascii_uppercase + string.digits, k=8))
            self.cursor.execute("SELECT user_id FROM users WHERE referral_code = ?", (code,))
            if not self.cursor.fetchone():
                return code

    def get_user(self, user_id: int):
        self.cursor.execute("SELECT * FROM users WHERE user_id = ?", (user_id,))
        return self.cursor.fetchone()

    def get_language(self, user_id: int) -> str:
        self.cursor.execute("SELECT language FROM users WHERE user_id = ?", (user_id,))
        row = self.cursor.fetchone()
        return row[0] if row and row[0] in TEXTS else "hi"

    def set_language(self, user_id: int, lang: str) -> bool:
        if lang not in TEXTS:
            return False
        self.cursor.execute("UPDATE users SET language = ? WHERE user_id = ?", (lang, user_id))
        self.conn.commit()
        return True

    def update_user_credits(self, user_id: int, amount: int):
        self.cursor.execute(
            "UPDATE users SET credits = credits + ? WHERE user_id = ?",
            (amount, user_id),
        )
        self.conn.commit()
        return True

    def set_user_credits(self, user_id: int, amount: int):
        self.cursor.execute(
            "UPDATE users SET credits = ? WHERE user_id = ?",
            (amount, user_id),
        )
        self.conn.commit()
        return True

    def add_referral(self, referrer_id: int, referred_id: int):
        try:
            self.cursor.execute("SELECT id FROM referrals WHERE referred_id = ?", (referred_id,))
            if self.cursor.fetchone():
                return False

            self.cursor.execute(
                """
                INSERT INTO referrals (referrer_id, referred_id, referral_date, status)
                VALUES (?, ?, ?, 'completed')
                """,
                (referrer_id, referred_id, datetime.now()),
            )
            self.cursor.execute(
                "UPDATE users SET referrals_count = referrals_count + 1 WHERE user_id = ?",
                (referrer_id,),
            )
            self.cursor.execute(
                "SELECT referrals_count, credits FROM users WHERE user_id = ?",
                (referrer_id,),
            )
            result = self.cursor.fetchone()
            if result and result[0] >= 30 and result[1] == 0:
                self.cursor.execute("UPDATE users SET credits = 30 WHERE user_id = ?", (referrer_id,))

            self.conn.commit()
            return True
        except Exception as e:
            logger.error(f"Error adding referral: {e}")
            return False

    def get_referral_count(self, user_id: int) -> int:
        self.cursor.execute("SELECT referrals_count FROM users WHERE user_id = ?", (user_id,))
        result = self.cursor.fetchone()
        return result[0] if result else 0

    def get_referrals_list(self, user_id: int):
        self.cursor.execute(
            """
            SELECT u.username, u.first_name, r.referral_date
            FROM referrals r
            JOIN users u ON r.referred_id = u.user_id
            WHERE r.referrer_id = ? AND r.status = 'completed'
            ORDER BY r.referral_date DESC
            """,
            (user_id,),
        )
        return self.cursor.fetchall()

    def add_withdrawal(self, user_id: int, amount: int):
        try:
            self.cursor.execute("SELECT credits FROM users WHERE user_id = ?", (user_id,))
            result = self.cursor.fetchone()
            if not result or result[0] < amount:
                return False

            self.cursor.execute(
                """
                INSERT INTO withdrawals (user_id, amount, request_date, status)
                VALUES (?, ?, ?, 'pending')
                """,
                (user_id, amount, datetime.now()),
            )
            self.cursor.execute(
                "UPDATE users SET credits = credits - ? WHERE user_id = ?",
                (amount, user_id),
            )
            self.conn.commit()
            return True
        except Exception as e:
            logger.error(f"Error adding withdrawal: {e}")
            return False

    def get_pending_withdrawals(self):
        self.cursor.execute(
            """
            SELECT w.id, w.user_id, u.username, u.first_name, w.amount, w.request_date
            FROM withdrawals w
            JOIN users u ON w.user_id = u.user_id
            WHERE w.status = 'pending'
            ORDER BY w.request_date ASC
            """
        )
        return self.cursor.fetchall()

    def update_withdrawal(self, withdrawal_id: int, status: str, code: str = ""):
        try:
            self.cursor.execute(
                "UPDATE withdrawals SET status = ?, redeem_code = ? WHERE id = ?",
                (status, code, withdrawal_id),
            )
            if status == "completed" and code:
                self.cursor.execute("SELECT user_id FROM withdrawals WHERE id = ?", (withdrawal_id,))
                result = self.cursor.fetchone()
                if result:
                    user_id = result[0]
                    self.cursor.execute(
                        "INSERT INTO private_codes (code, user_id, sent_date) VALUES (?, ?, ?)",
                        (code, user_id, datetime.now()),
                    )
                    self.cursor.execute(
                        "UPDATE users SET total_withdrawals = total_withdrawals + 1 WHERE user_id = ?",
                        (user_id,),
                    )
            self.conn.commit()
            return True
        except Exception as e:
            logger.error(f"Error updating withdrawal: {e}")
            return False

    def get_withdrawal_history(self, user_id: int):
        self.cursor.execute(
            """
            SELECT id, amount, request_date, status, redeem_code
            FROM withdrawals
            WHERE user_id = ?
            ORDER BY request_date DESC
            LIMIT 10
            """,
            (user_id,),
        )
        return self.cursor.fetchall()

    def redeem_code_exists(self, code: str):
        self.cursor.execute("SELECT id FROM redeem_codes WHERE code = ? AND used = 0", (code,))
        return self.cursor.fetchone() is not None

    def add_redeem_code(self, code: str, amount: int, admin_id: int):
        try:
            expiry_date = datetime.now() + timedelta(days=30)
            self.cursor.execute(
                """
                INSERT INTO redeem_codes (code, amount, created_by, created_date, expiry_date)
                VALUES (?, ?, ?, ?, ?)
                """,
                (code, amount, admin_id, datetime.now(), expiry_date),
            )
            self.conn.commit()
            return True
        except Exception as e:
            logger.error(f"Error adding redeem code: {e}")
            return False

    def get_all_redeem_codes(self):
        self.cursor.execute(
            """
            SELECT code, amount, created_date, used, used_by, expiry_date
            FROM redeem_codes
            ORDER BY created_date DESC
            """
        )
        return self.cursor.fetchall()

    def get_private_codes_for_user(self, user_id: int):
        self.cursor.execute(
            "SELECT code, sent_date, viewed FROM private_codes WHERE user_id = ? ORDER BY sent_date DESC",
            (user_id,),
        )
        return self.cursor.fetchall()

    def mark_code_as_viewed(self, code: str, user_id: int):
        self.cursor.execute(
            "UPDATE private_codes SET viewed = 1 WHERE code = ? AND user_id = ?",
            (code, user_id),
        )
        self.conn.commit()

    def get_all_users(self):
        self.cursor.execute(
            "SELECT user_id, username, first_name, credits FROM users ORDER BY join_date DESC"
        )
        return self.cursor.fetchall()

    def get_user_withdrawal(self, withdrawal_id: int):
        self.cursor.execute(
            "SELECT user_id, amount, status, redeem_code FROM withdrawals WHERE id = ?",
            (withdrawal_id,),
        )
        return self.cursor.fetchone()

    def find_user_by_username_or_id(self, search_term: str):
        try:
            user_id = int(search_term)
            self.cursor.execute(
                "SELECT user_id, username, first_name, credits FROM users WHERE user_id = ?",
                (user_id,),
            )
            return self.cursor.fetchone()
        except ValueError:
            username = search_term.replace("@", "")
            self.cursor.execute(
                "SELECT user_id, username, first_name, credits FROM users WHERE username LIKE ?",
                (f"%{username}%",),
            )
            return self.cursor.fetchone()

    def close(self):
        self.conn.close()


# ==================== MAIN BOT ====================
class RedeemBot:
    def __init__(self, token: str):
        self.token = token
        self.db = Database()
        self.application = Application.builder().token(token).build()
        self.setup_handlers()

    def setup_handlers(self):
        # User commands
        self.application.add_handler(CommandHandler("start", self.start_command))
        self.application.add_handler(CommandHandler("help", self.help_command))
        self.application.add_handler(CommandHandler("profile", self.profile_command))
        self.application.add_handler(CommandHandler("referrals", self.referrals_command))
        self.application.add_handler(CommandHandler("withdraw", self.withdraw_command))
        self.application.add_handler(CommandHandler("history", self.history_command))
        self.application.add_handler(CommandHandler("mycodes", self.mycodes_command))
        self.application.add_handler(CommandHandler("lang", self.lang_command))
        self.application.add_handler(CommandHandler("shayari", self.shayari_command))

        # Conversation handler for /addcode (registered BEFORE standalone /addcode)
        add_code_conv = ConversationHandler(
            entry_points=[CommandHandler("addcode", self.addcode_command)],
            states={
                GET_REDEEM_CODE: [
                    MessageHandler(filters.TEXT & ~filters.COMMAND, self.get_code_details)
                ],
            },
            fallbacks=[CommandHandler("cancel", self.cancel_command)],
        )
        self.application.add_handler(add_code_conv)

        # Admin commands
        self.application.add_handler(CommandHandler("admin", self.admin_command))
        self.application.add_handler(CommandHandler("pending", self.pending_command))
        self.application.add_handler(CommandHandler("listcodes", self.listcodes_command))
        self.application.add_handler(CommandHandler("stats", self.stats_command))
        self.application.add_handler(CommandHandler("broadcast", self.broadcast_command))
        self.application.add_handler(CommandHandler("sendcode", self.sendcode_command))
        self.application.add_handler(CommandHandler("addcredits", self.addcredits_command))
        self.application.add_handler(CommandHandler("deductcredits", self.deductcredits_command))
        self.application.add_handler(CommandHandler("setcredits", self.setcredits_command))
        self.application.add_handler(CommandHandler("finduser", self.finduser_command))

        # Callback query handler
        self.application.add_handler(CallbackQueryHandler(self.callback_handler))

        # Error handler
        self.application.add_error_handler(self.error_handler)

    def _build_menu_keyboard(self, user_id: int) -> InlineKeyboardMarkup:
        keyboard = [
            [InlineKeyboardButton("👤 Profile", callback_data="profile")],
            [InlineKeyboardButton("👥 Referrals", callback_data="referrals")],
            [InlineKeyboardButton("💰 Withdraw", callback_data="withdraw")],
            [InlineKeyboardButton("📊 History", callback_data="history")],
            [InlineKeyboardButton("🎟️ My Codes", callback_data="mycodes")],
            [InlineKeyboardButton("✨ Shayari", callback_data="shayari")],
            [InlineKeyboardButton("🌐 Language", callback_data="lang_menu")],
        ]
        if is_admin(user_id):
            keyboard.append([InlineKeyboardButton("⚙️ Admin Panel", callback_data="admin_panel")])
        return InlineKeyboardMarkup(keyboard)

    async def _notify_admins_start(self, context: ContextTypes.DEFAULT_TYPE, user):
        uname = f"@{user.username}" if user.username else "No username"
        notice = (
            f"🔔 **Bot Started**\n"
            f"👤 {user.first_name or ''} ({uname})\n"
            f"🆔 `{user.id}`"
        )
        for admin_id in ADMIN_IDS:
            if admin_id == user.id:
                continue
            try:
                await context.bot.send_message(chat_id=admin_id, text=notice, parse_mode=ParseMode.MARKDOWN)
            except Exception:
                pass

    # ==================== CALLBACK HANDLER ====================
    async def callback_handler(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        query = update.callback_query
        await query.answer()

        user_id = update.effective_user.id
        data = query.data

        try:
            if data == "profile":
                await self.show_profile(query, user_id)
            elif data == "referrals":
                await self.show_referrals(query, context, user_id)
            elif data == "withdraw":
                await self.show_withdraw(query, user_id)
            elif data == "history":
                await self.show_history(query, user_id)
            elif data == "mycodes":
                await self.show_mycodes(query, user_id)
            elif data == "shayari":
                await self.show_shayari(query, user_id)
            elif data == "lang_menu":
                kb = InlineKeyboardMarkup(
                    [
                        [InlineKeyboardButton("🇮🇳 हिन्दी", callback_data="setlang_hi")],
                        [InlineKeyboardButton("🇬🇧 English", callback_data="setlang_en")],
                        [InlineKeyboardButton("🇮🇳 ਪੰਜਾਬੀ", callback_data="setlang_pa")],
                        [InlineKeyboardButton("🔙 Back", callback_data="back")],
                    ]
                )
                await query.edit_message_text("🌐 **Select Language / भाषा चुनें:**", parse_mode=ParseMode.MARKDOWN, reply_markup=kb)
            elif data.startswith("setlang_"):
                lang = data.split("_", 1)[1]
                self.db.set_language(user_id, lang)
                await query.edit_message_text(TEXTS[lang]["lang_set"], parse_mode=ParseMode.MARKDOWN)
                await self.show_start(query, context, user_id)
            elif data == "admin_panel":
                await self.show_admin(query, user_id)
            elif data == "back":
                await self.show_start(query, context, user_id)
            elif data.startswith("admin_"):
                await self.handle_admin_action(query, context, user_id, data)
            elif data.startswith("withdraw_"):
                await self.handle_withdraw_action(query, context, user_id, data)
            elif data.startswith("code_"):
                await self.handle_code_action(query, user_id, data)
            else:
                await query.edit_message_text("❌ Unknown action.")
        except Exception as e:
            logger.error(f"Callback error: {e}")
            await query.edit_message_text("⚠️ Error occurred. Try again.")

    # ==================== SHOW METHODS ====================
    async def show_start(self, query, context, user_id):
        lang = self.db.get_language(user_id)
        user_data = self.db.get_user(user_id)
        credits = user_data[7] if user_data else 0
        referrals = self.db.get_referral_count(user_id)
        referral_code = user_data[5] if user_data else ""
        bot_user = context.bot.username or ""
        referral_link = f"https://t.me/{bot_user}?start={referral_code}" if (referral_code and bot_user) else ""

        message = TEXTS[lang]["welcome"].format(
            brand=BRAND_NAME,
            name=query.from_user.first_name or "",
            code=referral_code,
            link=referral_link,
            credits=credits,
            referrals=referrals,
            owner=OWNER_USERNAME,
        )
        await query.edit_message_text(
            message,
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=self._build_menu_keyboard(user_id),
        )

    async def show_shayari(self, query, user_id):
        lang = self.db.get_language(user_id)
        line = random.choice(SHAYARI_LIST.get(lang, SHAYARI_LIST["hi"]))
        kb = InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("🔁 Next Shayari", callback_data="shayari")],
                [InlineKeyboardButton("🔙 Back", callback_data="back")],
            ]
        )
        await query.edit_message_text(
            TEXTS[lang]["shayari_title"].format(shayari=line),
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=kb,
        )

    async def show_profile(self, query, user_id):
        user_data = self.db.get_user(user_id)
        if not user_data:
            await query.edit_message_text("⚠️ Please use /start.")
            return
        referrals = self.db.get_referral_count(user_id)
        codes = self.db.get_private_codes_for_user(user_id)
        text = (
            f"👤 **Profile**\n\n"
            f"🆔 ID: `{user_id}`\n"
            f"👤 Name: {user_data[2]} {user_data[3] or ''}\n"
            f"🔗 Code: `{user_data[5]}`\n"
            f"📅 Joined: {str(user_data[4])[:10]}\n\n"
            f"⭐ Credits: `{user_data[7]}`\n"
            f"👥 Referrals: `{referrals}/30`\n"
            f"🎁 Withdrawals: `{user_data[9]}`\n"
            f"🎟️ Codes: `{len(codes)}`"
        )
        keyboard = [[InlineKeyboardButton("🔙 Back", callback_data="back")]]
        await query.edit_message_text(text, parse_mode=ParseMode.MARKDOWN, reply_markup=InlineKeyboardMarkup(keyboard))

    async def show_referrals(self, query, context, user_id):
        referrals = self.db.get_referrals_list(user_id)
        count = len(referrals)
        if count == 0:
            user_data = self.db.get_user(user_id)
            code = user_data[5] if user_data else ""
            text = f"📭 **No referrals yet!**\n\nShare: https://t.me/{context.bot.username}?start={code}"
        else:
            text = f"👥 **Referrals ({count}/30)**\n\n"
            for i, (username, first_name, date) in enumerate(referrals[:10], 1):
                name = f"@{username}" if username else first_name
                text += f"{i}. {name} - {str(date)[:10]}\n"
            if count > 10:
                text += f"\n... and {count - 10} more"
            if count >= 30:
                text += "\n\n🎉 **30 referrals reached!**"
        keyboard = [[InlineKeyboardButton("🔙 Back", callback_data="back")]]
        await query.edit_message_text(text, parse_mode=ParseMode.MARKDOWN, reply_markup=InlineKeyboardMarkup(keyboard))

    async def show_withdraw(self, query, user_id):
        user_data = self.db.get_user(user_id)
        if not user_data:
            await query.edit_message_text("⚠️ Please use /start.")
            return
        credits = user_data[7]
        referrals = self.db.get_referral_count(user_id)
        if referrals < 30:
            await query.edit_message_text(f"❌ Need 30 referrals. Current: `{referrals}/30`", parse_mode=ParseMode.MARKDOWN)
            return
        if credits < 30:
            await query.edit_message_text(f"❌ Need 30 credits. Current: `{credits}`", parse_mode=ParseMode.MARKDOWN)
            return
        keyboard = [
            [
                InlineKeyboardButton("✅ Confirm", callback_data=f"withdraw_confirm_{credits}"),
                InlineKeyboardButton("❌ Cancel", callback_data="withdraw_cancel"),
            ],
            [InlineKeyboardButton("🔙 Back", callback_data="back")],
        ]
        await query.edit_message_text(
            f"💳 **Withdraw**\n\nAmount: `{credits}` credits\n\n🔒 Code will be private.",
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=InlineKeyboardMarkup(keyboard),
        )

    async def show_history(self, query, user_id):
        history = self.db.get_withdrawal_history(user_id)
        if not history:
            text = "📭 No withdrawal history."
        else:
            text = "📊 **Withdrawal History**\n\n"
            for h in history:
                status = "✅" if h[3] == "completed" else "⏳" if h[3] == "pending" else "❌"
                text += f"{status} {h[1]} credits - {str(h[2])[:10]}\n"
                if h[4]:
                    text += f"   Code: `{h[4]}`\n"
                text += f"   Status: {h[3].upper()}\n\n"
        keyboard = [[InlineKeyboardButton("🔙 Back", callback_data="back")]]
        await query.edit_message_text(text, parse_mode=ParseMode.MARKDOWN, reply_markup=InlineKeyboardMarkup(keyboard))

    async def show_mycodes(self, query, user_id):
        codes = self.db.get_private_codes_for_user(user_id)
        if not codes:
            text = "🎟️ **No codes found.** Complete 30 referrals to get codes."
        else:
            text = "🎟️ **Your Codes**\n\n🔒 Only visible to you!\n\n"
            for code, sent_date, viewed in codes:
                status = "👁️ Viewed" if viewed else "🆕 New"
                text += f"📌 `{code}` - {status}\n   Received: {str(sent_date)[:10]}\n\n"
                if not viewed:
                    self.db.mark_code_as_viewed(code, user_id)
        keyboard = [[InlineKeyboardButton("🔙 Back", callback_data="back")]]
        await query.edit_message_text(text, parse_mode=ParseMode.MARKDOWN, reply_markup=InlineKeyboardMarkup(keyboard))

    async def show_admin(self, query, user_id):
        lang = self.db.get_language(user_id)
        if not is_admin(user_id):
            await query.edit_message_text(TEXTS[lang]["unauthorized"])
            return
        keyboard = [
            [InlineKeyboardButton("📋 Pending", callback_data="admin_pending")],
            [InlineKeyboardButton("➕ Add Code", callback_data="admin_addcode")],
            [InlineKeyboardButton("📤 Send Code", callback_data="admin_sendcode")],
            [InlineKeyboardButton("📚 List Codes", callback_data="admin_listcodes")],
            [InlineKeyboardButton("💳 Manage Credits", callback_data="admin_credits")],
            [InlineKeyboardButton("📊 Stats", callback_data="admin_stats")],
            [InlineKeyboardButton("📢 Broadcast", callback_data="admin_broadcast")],
            [InlineKeyboardButton("👥 Users", callback_data="admin_users")],
            [InlineKeyboardButton("🔙 Back", callback_data="back")],
        ]
        await query.edit_message_text("⚙️ **Admin Panel**", parse_mode=ParseMode.MARKDOWN, reply_markup=InlineKeyboardMarkup(keyboard))

    # ==================== ADMIN ACTION HANDLERS ====================
    async def handle_admin_action(self, query, context, user_id, data):
        lang = self.db.get_language(user_id)
        if not is_admin(user_id):
            await query.edit_message_text(TEXTS[lang]["unauthorized"])
            return

        parts = data.split("_")
        action = parts[1] if len(parts) > 1 else ""

        if action == "pending":
            await self.admin_pending(query)
        elif action == "addcode":
            await query.edit_message_text("Use /addcode command.")
        elif action == "sendcode":
            await query.edit_message_text("Use /sendcode <user_id> <code>")
        elif action == "listcodes":
            await self.admin_listcodes(query)
        elif action == "credits":
            await query.edit_message_text(
                "💳 **Manage Credits**\n\n"
                "/addcredits <user_id> <amount>\n"
                "/deductcredits <user_id> <amount>\n"
                "/setcredits <user_id> <amount>\n"
                "/finduser <user_id>",
                parse_mode=ParseMode.MARKDOWN,
            )
        elif action == "stats":
            await self.admin_stats(query)
        elif action == "broadcast":
            await query.edit_message_text("Use /broadcast <message>")
        elif action == "users":
            await self.admin_users(query)
        elif action in ("approve", "reject"):
            if len(parts) < 3:
                await query.edit_message_text("❌ Invalid.")
                return
            withdrawal_id = int(parts[2])
            status = "completed" if action == "approve" else "rejected"
            withdrawal = self.db.get_user_withdrawal(withdrawal_id)
            if not withdrawal:
                await query.edit_message_text("❌ Not found.")
                return
            if status == "completed" and not withdrawal[3]:
                await query.edit_message_text(f"❌ No code. Use /sendcode {withdrawal[0]} <code>")
                return
            if self.db.update_withdrawal(withdrawal_id, status, withdrawal[3] if status == "completed" else ""):
                user_id_to_notify = withdrawal[0]
                if status == "completed":
                    try:
                        await context.bot.send_message(
                            chat_id=user_id_to_notify,
                            text=f"✅ **Approved!**\n\n🎟️ Code: `{withdrawal[3]}`",
                            parse_mode=ParseMode.MARKDOWN,
                        )
                    except Exception:
                        pass
                else:
                    self.db.update_user_credits(user_id_to_notify, withdrawal[1])
                    try:
                        await context.bot.send_message(
                            chat_id=user_id_to_notify,
                            text=f"❌ **Rejected.**\n\n`{withdrawal[1]}` credits refunded.",
                            parse_mode=ParseMode.MARKDOWN,
                        )
                    except Exception:
                        pass
                await query.edit_message_text(f"✅ Withdrawal #{withdrawal_id} {status}!")
            else:
                await query.edit_message_text("❌ Failed.")

    async def handle_withdraw_action(self, query, context, user_id, data):
        parts = data.split("_")
        action = parts[1] if len(parts) > 1 else ""
        if action == "confirm":
            if len(parts) < 3:
                await query.edit_message_text("❌ Invalid.")
                return
            amount = int(parts[2])
            if self.db.add_withdrawal(user_id, amount):
                for admin_id in ADMIN_IDS:
                    try:
                        await context.bot.send_message(
                            chat_id=admin_id,
                            text=f"🆕 **New Withdrawal**\nUser: `{user_id}`\nAmount: `{amount}` credits",
                            parse_mode=ParseMode.MARKDOWN,
                        )
                    except Exception:
                        pass
                keyboard = [[InlineKeyboardButton("🔙 Back", callback_data="back")]]
                await query.edit_message_text(
                    f"✅ **Submitted!**\n\nAmount: `{amount}` credits\n\n⏳ Waiting for admin.",
                    parse_mode=ParseMode.MARKDOWN,
                    reply_markup=InlineKeyboardMarkup(keyboard),
                )
            else:
                await query.edit_message_text("❌ Failed. Not enough credits.")
        elif action == "cancel":
            keyboard = [[InlineKeyboardButton("🔙 Back", callback_data="back")]]
            await query.edit_message_text("✅ Cancelled.", reply_markup=InlineKeyboardMarkup(keyboard))

    async def handle_code_action(self, query, user_id, data):
        parts = data.split("_")
        if len(parts) < 3:
            return
        code = parts[2]
        self.db.mark_code_as_viewed(code, user_id)
        await query.edit_message_text(f"🎟️ **Code**\n\n`{code}`\n\n🔒 Private.", parse_mode=ParseMode.MARKDOWN)

    # ==================== ADMIN FUNCTIONS ====================
    async def admin_pending(self, query):
        pending = self.db.get_pending_withdrawals()
        if not pending:
            await query.edit_message_text("✅ No pending withdrawals.")
            return
        for w in pending:
            w_id, u_id, username, first_name, amount, date = w
            name = f"@{username}" if username else first_name
            keyboard = [
                [
                    InlineKeyboardButton("✅ Approve", callback_data=f"admin_approve_{w_id}"),
                    InlineKeyboardButton("❌ Reject", callback_data=f"admin_reject_{w_id}"),
                ]
            ]
            await query.message.reply_text(
                f"🆔 **#{w_id}**\n👤 {name} (ID: `{u_id}`)\n💰 `{amount}` credits\n📅 {date}",
                parse_mode=ParseMode.MARKDOWN,
                reply_markup=InlineKeyboardMarkup(keyboard),
            )
        await query.edit_message_text("📋 Showing all pending above.")

    async def admin_listcodes(self, query):
        codes = self.db.get_all_redeem_codes()
        if not codes:
            await query.edit_message_text("📭 No codes.")
            return
        text = "🎟️ **Codes**\n\n"
        for code, amount, created, used, used_by, expiry in codes[:20]:
            status = "✅ Used" if used else "🟢 Available"
            text += f"`{code}` - {amount} credits - {status}\n"
            if used:
                text += f"Used by: {used_by}\n"
            text += f"Expires: {str(expiry)[:10]}\n\n"
        if len(codes) > 20:
            text += f"\n... and {len(codes) - 20} more"
        await query.edit_message_text(text, parse_mode=ParseMode.MARKDOWN)

    async def admin_stats(self, query):
        self.db.cursor.execute("SELECT COUNT(*) FROM users")
        total_users = self.db.cursor.fetchone()[0]
        self.db.cursor.execute("SELECT SUM(credits) FROM users")
        total_credits = self.db.cursor.fetchone()[0] or 0
        self.db.cursor.execute("SELECT COUNT(*) FROM withdrawals WHERE status='pending'")
        pending = self.db.cursor.fetchone()[0]
        self.db.cursor.execute("SELECT COUNT(*) FROM redeem_codes WHERE used=0")
        available = self.db.cursor.fetchone()[0]
        text = (
            f"📊 **Stats**\n\n"
            f"👥 Users: `{total_users}`\n"
            f"⭐ Credits: `{total_credits}`\n"
            f"⏳ Pending: `{pending}`\n"
            f"🎟️ Available: `{available}`"
        )
        await query.edit_message_text(text, parse_mode=ParseMode.MARKDOWN)

    async def admin_users(self, query):
        users = self.db.get_all_users()
        text = "👥 **Users**\n\n"
        for i, (uid, username, first_name, credits) in enumerate(users[:20], 1):
            name = f"@{username}" if username else first_name
            text += f"{i}. {name} - `{uid}` - ⭐{credits}\n"
        if len(users) > 20:
            text += f"\n... and {len(users) - 20} more"
        await query.edit_message_text(text, parse_mode=ParseMode.MARKDOWN)

    # ==================== COMMAND HANDLERS ====================
    async def start_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        user = update.effective_user
        user_id = user.id
        self.db.add_user(user_id, user.username or "", user.first_name or "", user.last_name or "")
        await self._notify_admins_start(context, user)

        if context.args:
            referral_code = context.args[0]
            self.db.cursor.execute("SELECT user_id FROM users WHERE referral_code = ?", (referral_code,))
            referrer = self.db.cursor.fetchone()
            if referrer and referrer[0] != user_id:
                if self.db.add_referral(referrer[0], user_id):
                    await update.message.reply_text("✅ You've been referred successfully!")

        lang = self.db.get_language(user_id)
        user_data = self.db.get_user(user_id)
        credits = user_data[7] if user_data else 0
        referrals = self.db.get_referral_count(user_id)
        referral_code = user_data[5] if user_data else ""
        bot_user = context.bot.username or ""
        referral_link = f"https://t.me/{bot_user}?start={referral_code}" if (referral_code and bot_user) else ""

        message = TEXTS[lang]["welcome"].format(
            brand=BRAND_NAME,
            name=user.first_name or "",
            code=referral_code,
            link=referral_link,
            credits=credits,
            referrals=referrals,
            owner=OWNER_USERNAME,
        )
        await update.message.reply_text(
            message,
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=self._build_menu_keyboard(user_id),
        )

    async def lang_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        kb = InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("🇮🇳 हिन्दी", callback_data="setlang_hi")],
                [InlineKeyboardButton("🇬🇧 English", callback_data="setlang_en")],
                [InlineKeyboardButton("🇮🇳 ਪੰਜਾਬੀ", callback_data="setlang_pa")],
            ]
        )
        await update.message.reply_text("🌐 **Select Language / भाषा चुनें:**", parse_mode=ParseMode.MARKDOWN, reply_markup=kb)

    async def shayari_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        user_id = update.effective_user.id
        lang = self.db.get_language(user_id)
        line = random.choice(SHAYARI_LIST.get(lang, SHAYARI_LIST["hi"]))
        await update.message.reply_text(TEXTS[lang]["shayari_title"].format(shayari=line), parse_mode=ParseMode.MARKDOWN)

    async def help_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        user_id = update.effective_user.id
        text = (
            "📚 **Help**\n\n"
            "/start - Start bot\n/lang - Set language\n/shayari - Random shayari\n"
            "/profile - View profile\n/referrals - View referrals\n/withdraw - Withdraw credits\n"
            "/history - View history\n/mycodes - View codes\n/help - This message\n\n"
        )
        if is_admin(user_id):
            text += (
                "**Admin:**\n/admin - Panel\n/pending - Pending withdrawals\n/addcode - Add code\n"
                "/sendcode - Send code\n/listcodes - List codes\n/stats - Statistics\n"
                "/broadcast - Broadcast\n/addcredits - Add credits\n/deductcredits - Deduct credits\n"
                "/setcredits - Set credits\n/finduser - Find user"
            )
        await update.message.reply_text(text, parse_mode=ParseMode.MARKDOWN)

    async def profile_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        user_id = update.effective_user.id
        user_data = self.db.get_user(user_id)
        if not user_data:
            await update.message.reply_text("⚠️ Use /start to register.")
            return
        referrals = self.db.get_referral_count(user_id)
        codes = self.db.get_private_codes_for_user(user_id)
        text = (
            f"👤 **Profile**\n\n"
            f"🆔 ID: `{user_id}`\n"
            f"👤 Name: {user_data[2]} {user_data[3] or ''}\n"
            f"🔗 Code: `{user_data[5]}`\n"
            f"📅 Joined: {str(user_data[4])[:10]}\n\n"
            f"⭐ Credits: `{user_data[7]}`\n"
            f"👥 Referrals: `{referrals}/30`\n"
            f"🎁 Withdrawals: `{user_data[9]}`\n"
            f"🎟️ Codes: `{len(codes)}`"
        )
        await update.message.reply_text(text, parse_mode=ParseMode.MARKDOWN)

    async def referrals_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        user_id = update.effective_user.id
        referrals = self.db.get_referrals_list(user_id)
        count = len(referrals)
        if count == 0:
            user_data = self.db.get_user(user_id)
            code = user_data[5] if user_data else ""
            await update.message.reply_text(f"📭 **No referrals**\n\nShare: https://t.me/{context.bot.username}?start={code}", parse_mode=ParseMode.MARKDOWN)
            return
        text = f"👥 **Referrals ({count}/30)**\n\n"
        for i, (username, first_name, date) in enumerate(referrals[:10], 1):
            name = f"@{username}" if username else first_name
            text += f"{i}. {name} - {str(date)[:10]}\n"
        if count > 10:
            text += f"\n... and {count - 10} more"
        if count >= 30:
            text += "\n\n🎉 **30 referrals reached!**"
        await update.message.reply_text(text, parse_mode=ParseMode.MARKDOWN)

    async def withdraw_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        user_id = update.effective_user.id
        user_data = self.db.get_user(user_id)
        if not user_data:
            await update.message.reply_text("⚠️ Use /start.")
            return
        credits = user_data[7]
        referrals = self.db.get_referral_count(user_id)
        if referrals < 30:
            await update.message.reply_text(f"❌ Need 30 referrals. Current: `{referrals}/30`", parse_mode=ParseMode.MARKDOWN)
            return
        if credits < 30:
            await update.message.reply_text(f"❌ Need 30 credits. Current: `{credits}`", parse_mode=ParseMode.MARKDOWN)
            return
        keyboard = [
            [
                InlineKeyboardButton("✅ Confirm", callback_data=f"withdraw_confirm_{credits}"),
                InlineKeyboardButton("❌ Cancel", callback_data="withdraw_cancel"),
            ]
        ]
        await update.message.reply_text(
            f"💳 **Withdraw**\n\nAmount: `{credits}` credits\n\n🔒 Code will be private.",
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=InlineKeyboardMarkup(keyboard),
        )

    async def history_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        user_id = update.effective_user.id
        history = self.db.get_withdrawal_history(user_id)
        if not history:
            await update.message.reply_text("📭 No history.")
            return
        text = "📊 **History**\n\n"
        for h in history:
            status = "✅" if h[3] == "completed" else "⏳" if h[3] == "pending" else "❌"
            text += f"{status} {h[1]} credits - {str(h[2])[:10]}\n"
            if h[4]:
                text += f"   Code: `{h[4]}`\n"
            text += f"   Status: {h[3].upper()}\n\n"
        await update.message.reply_text(text, parse_mode=ParseMode.MARKDOWN)

    async def mycodes_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        user_id = update.effective_user.id
        codes = self.db.get_private_codes_for_user(user_id)
        if not codes:
            await update.message.reply_text("🎟️ **No codes.** Get 30 referrals to earn codes.", parse_mode=ParseMode.MARKDOWN)
            return
        text = "🎟️ **Your Codes**\n\n🔒 Private\n\n"
        for code, sent_date, viewed in codes:
            status = "👁️ Viewed" if viewed else "🆕 New"
            text += f"📌 `{code}` - {status}\n   {str(sent_date)[:10]}\n\n"
            if not viewed:
                self.db.mark_code_as_viewed(code, user_id)
        await update.message.reply_text(text, parse_mode=ParseMode.MARKDOWN)

    # ==================== ADMIN COMMANDS ====================
    async def admin_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        user_id = update.effective_user.id
        if not is_admin(user_id):
            await update.message.reply_text(TEXTS[self.db.get_language(user_id)]["unauthorized"])
            return
        keyboard = [
            [InlineKeyboardButton("📋 Pending", callback_data="admin_pending")],
            [InlineKeyboardButton("➕ Add Code", callback_data="admin_addcode")],
            [InlineKeyboardButton("📤 Send Code", callback_data="admin_sendcode")],
            [InlineKeyboardButton("📚 List Codes", callback_data="admin_listcodes")],
            [InlineKeyboardButton("💳 Credits", callback_data="admin_credits")],
            [InlineKeyboardButton("📊 Stats", callback_data="admin_stats")],
            [InlineKeyboardButton("📢 Broadcast", callback_data="admin_broadcast")],
            [InlineKeyboardButton("👥 Users", callback_data="admin_users")],
        ]
        await update.message.reply_text("⚙️ **Admin Panel**", parse_mode=ParseMode.MARKDOWN, reply_markup=InlineKeyboardMarkup(keyboard))

    async def pending_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        user_id = update.effective_user.id
        if not is_admin(user_id):
            await update.message.reply_text(TEXTS[self.db.get_language(user_id)]["unauthorized"])
            return
        pending = self.db.get_pending_withdrawals()
        if not pending:
            await update.message.reply_text("✅ No pending withdrawals.")
            return
        for w in pending:
            w_id, u_id, username, first_name, amount, date = w
            name = f"@{username}" if username else first_name
            keyboard = [
                [
                    InlineKeyboardButton("✅ Approve", callback_data=f"admin_approve_{w_id}"),
                    InlineKeyboardButton("❌ Reject", callback_data=f"admin_reject_{w_id}"),
                ]
            ]
            await update.message.reply_text(
                f"🆔 **#{w_id}**\n👤 {name} (ID: `{u_id}`)\n💰 `{amount}` credits\n📅 {date}",
                parse_mode=ParseMode.MARKDOWN,
                reply_markup=InlineKeyboardMarkup(keyboard),
            )

    async def addcode_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        user_id = update.effective_user.id
        if not is_admin(user_id):
            await update.message.reply_text(TEXTS[self.db.get_language(user_id)]["unauthorized"])
            return ConversationHandler.END
        context.user_data["adding_code"] = True
        await update.message.reply_text(
            "🎟️ **Add Code**\n\nFormat: `<code> <amount>`\nExample: `REDEEM123 30`\n\nSend /cancel to cancel.",
            parse_mode=ParseMode.MARKDOWN,
        )
        return GET_REDEEM_CODE

    async def get_code_details(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not context.user_data.get("adding_code"):
            return ConversationHandler.END
        try:
            parts = update.message.text.split()
            if len(parts) != 2:
                await update.message.reply_text("❌ Format: `<code> <amount>`", parse_mode=ParseMode.MARKDOWN)
                return GET_REDEEM_CODE
            code = parts[0].upper()
            amount = int(parts[1])
            if amount <= 0:
                await update.message.reply_text("❌ Amount must be > 0.")
                return GET_REDEEM_CODE
            if self.db.redeem_code_exists(code):
                await update.message.reply_text("❌ Code already exists.")
                return GET_REDEEM_CODE
            if self.db.add_redeem_code(code, amount, update.effective_user.id):
                await update.message.reply_text(f"✅ Code added: `{code}` - {amount} credits", parse_mode=ParseMode.MARKDOWN)
            else:
                await update.message.reply_text("❌ Failed to add code.")
            context.user_data["adding_code"] = False
            return ConversationHandler.END
        except ValueError:
            await update.message.reply_text("❌ Invalid amount.")
            return GET_REDEEM_CODE
        except Exception as e:
            await update.message.reply_text(f"❌ Error: {e}")
            return ConversationHandler.END

    async def sendcode_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        user_id = update.effective_user.id
        if not is_admin(user_id):
            await update.message.reply_text(TEXTS[self.db.get_language(user_id)]["unauthorized"])
            return
        if len(context.args) < 2:
            await update.message.reply_text("Usage: `/sendcode <user_id> <code>`", parse_mode=ParseMode.MARKDOWN)
            return
        try:
            target_user_id = int(context.args[0])
            code = context.args[1].upper()
            if not self.db.redeem_code_exists(code):
                await update.message.reply_text("❌ Code not found or already used.")
                return
            user_data = self.db.get_user(target_user_id)
            if not user_data:
                await update.message.reply_text("❌ User not found.")
                return
            self.db.cursor.execute(
                "UPDATE redeem_codes SET used = 1, used_by = ?, used_date = datetime('now') WHERE code = ?",
                (target_user_id, code),
            )
            self.db.cursor.execute(
                "INSERT INTO private_codes (code, user_id, sent_date) VALUES (?, ?, ?)",
                (code, target_user_id, datetime.now()),
            )
            self.db.conn.commit()
            try:
                await context.bot.send_message(
                    chat_id=target_user_id,
                    text=f"🎟️ **Code Received!**\n\n🔒 `{code}`\n\nPrivate code.",
                    parse_mode=ParseMode.MARKDOWN,
                )
                await update.message.reply_text(f"✅ Code sent to user {target_user_id}")
            except Exception as e:
                await update.message.reply_text(f"❌ Failed to send: {e}")
        except ValueError:
            await update.message.reply_text("❌ Invalid user ID.")
        except Exception as e:
            await update.message.reply_text(f"❌ Error: {e}")

    async def listcodes_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        user_id = update.effective_user.id
        if not is_admin(user_id):
            await update.message.reply_text(TEXTS[self.db.get_language(user_id)]["unauthorized"])
            return
        codes = self.db.get_all_redeem_codes()
        if not codes:
            await update.message.reply_text("📭 No codes.")
            return
        text = "🎟️ **Codes**\n\n"
        for code, amount, created, used, used_by, expiry in codes[:20]:
            status = "✅ Used" if used else "🟢 Available"
            text += f"`{code}` - {amount} credits - {status}\n"
            if used:
                text += f"Used by: {used_by}\n"
            text += f"Expires: {str(expiry)[:10]}\n\n"
        if len(codes) > 20:
            text += f"\n... and {len(codes) - 20} more"
        await update.message.reply_text(text, parse_mode=ParseMode.MARKDOWN)

    async def stats_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        user_id = update.effective_user.id
        if not is_admin(user_id):
            await update.message.reply_text(TEXTS[self.db.get_language(user_id)]["unauthorized"])
            return
        self.db.cursor.execute("SELECT COUNT(*) FROM users")
        total_users = self.db.cursor.fetchone()[0]
        self.db.cursor.execute("SELECT SUM(credits) FROM users")
        total_credits = self.db.cursor.fetchone()[0] or 0
        self.db.cursor.execute("SELECT COUNT(*) FROM withdrawals WHERE status='pending'")
        pending = self.db.cursor.fetchone()[0]
        self.db.cursor.execute("SELECT COUNT(*) FROM redeem_codes WHERE used=0")
        available = self.db.cursor.fetchone()[0]
        text = (
            f"📊 **Stats**\n\n"
            f"👥 Users: `{total_users}`\n"
            f"⭐ Credits: `{total_credits}`\n"
            f"⏳ Pending: `{pending}`\n"
            f"🎟️ Available: `{available}`"
        )
        await update.message.reply_text(text, parse_mode=ParseMode.MARKDOWN)

    async def broadcast_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        user_id = update.effective_user.id
        if not is_admin(user_id):
            await update.message.reply_text(TEXTS[self.db.get_language(user_id)]["unauthorized"])
            return
        if not context.args:
            await update.message.reply_text("Usage: `/broadcast <message>`", parse_mode=ParseMode.MARKDOWN)
            return
        message = " ".join(context.args)
        users = self.db.get_all_users()
        sent = 0
        for user in users:
            try:
                await context.bot.send_message(chat_id=user[0], text=f"📢 **Broadcast**\n\n{message}", parse_mode=ParseMode.MARKDOWN)
                sent += 1
                await asyncio.sleep(0.05)
            except Exception:
                pass
        await update.message.reply_text(f"✅ Sent to `{sent}` users.", parse_mode=ParseMode.MARKDOWN)

    async def addcredits_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        user_id = update.effective_user.id
        if not is_admin(user_id):
            await update.message.reply_text(TEXTS[self.db.get_language(user_id)]["unauthorized"])
            return
        if len(context.args) < 2:
            await update.message.reply_text("Usage: `/addcredits <user_id> <amount>`", parse_mode=ParseMode.MARKDOWN)
            return
        try:
            user_info = self.db.find_user_by_username_or_id(context.args[0])
            if not user_info:
                await update.message.reply_text("❌ User not found.")
                return
            target = user_info[0]
            amount = int(context.args[1])
            if amount <= 0:
                await update.message.reply_text("❌ Amount must be > 0.")
                return
            if self.db.update_user_credits(target, amount):
                user = self.db.get_user(target)
                await update.message.reply_text(f"✅ Added `+{amount}` credits.\nNew balance: `{user[7]}`", parse_mode=ParseMode.MARKDOWN)
            else:
                await update.message.reply_text("❌ Failed.")
        except ValueError:
            await update.message.reply_text("❌ Invalid amount.")
        except Exception as e:
            await update.message.reply_text(f"❌ Error: {e}")

    async def deductcredits_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        user_id = update.effective_user.id
        if not is_admin(user_id):
            await update.message.reply_text(TEXTS[self.db.get_language(user_id)]["unauthorized"])
            return
        if len(context.args) < 2:
            await update.message.reply_text("Usage: `/deductcredits <user_id> <amount>`", parse_mode=ParseMode.MARKDOWN)
            return
        try:
            user_info = self.db.find_user_by_username_or_id(context.args[0])
            if not user_info:
                await update.message.reply_text("❌ User not found.")
                return
            target = user_info[0]
            amount = int(context.args[1])
            if amount <= 0:
                await update.message.reply_text("❌ Amount must be > 0.")
                return
            current = self.db.get_user(target)
            if current[7] < amount:
                await update.message.reply_text(f"❌ User has only `{current[7]}` credits.", parse_mode=ParseMode.MARKDOWN)
                return
            if self.db.update_user_credits(target, -amount):
                user = self.db.get_user(target)
                await update.message.reply_text(f"✅ Deducted `-{amount}` credits.\nNew balance: `{user[7]}`", parse_mode=ParseMode.MARKDOWN)
            else:
                await update.message.reply_text("❌ Failed.")
        except ValueError:
            await update.message.reply_text("❌ Invalid amount.")
        except Exception as e:
            await update.message.reply_text(f"❌ Error: {e}")

    async def setcredits_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        user_id = update.effective_user.id
        if not is_admin(user_id):
            await update.message.reply_text(TEXTS[self.db.get_language(user_id)]["unauthorized"])
            return
        if len(context.args) < 2:
            await update.message.reply_text("Usage: `/setcredits <user_id> <amount>`", parse_mode=ParseMode.MARKDOWN)
            return
        try:
            user_info = self.db.find_user_by_username_or_id(context.args[0])
            if not user_info:
                await update.message.reply_text("❌ User not found.")
                return
            target = user_info[0]
            amount = int(context.args[1])
            if amount < 0:
                await update.message.reply_text("❌ Amount cannot be negative.")
                return
            if self.db.set_user_credits(target, amount):
                await update.message.reply_text(f"✅ Balance set to `{amount}` credits.", parse_mode=ParseMode.MARKDOWN)
            else:
                await update.message.reply_text("❌ Failed.")
        except ValueError:
            await update.message.reply_text("❌ Invalid amount.")
        except Exception as e:
            await update.message.reply_text(f"❌ Error: {e}")

    async def finduser_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        user_id = update.effective_user.id
        if not is_admin(user_id):
            await update.message.reply_text(TEXTS[self.db.get_language(user_id)]["unauthorized"])
            return
        if not context.args:
            await update.message.reply_text("Usage: `/finduser <user_id or username>`", parse_mode=ParseMode.MARKDOWN)
            return
        try:
            user_info = self.db.find_user_by_username_or_id(context.args[0])
            if not user_info:
                await update.message.reply_text("❌ User not found.")
                return
            target = user_info[0]
            user = self.db.get_user(target)
            if not user:
                await update.message.reply_text("❌ User data not found.")
                return
            referrals = self.db.get_referral_count(target)
            codes = self.db.get_private_codes_for_user(target)
            text = (
                f"👤 **User**\n\n"
                f"🆔 ID: `{target}`\n"
                f"👤 Name: {user[2]} {user[3] or ''}\n"
                f"🔗 Code: `{user[5]}`\n"
                f"📅 Joined: {str(user[4])[:10]}\n\n"
                f"⭐ Credits: `{user[7]}`\n"
                f"👥 Referrals: `{referrals}`\n"
                f"🎁 Withdrawals: `{user[9]}`\n"
                f"🎟️ Codes: `{len(codes)}`"
            )
            await update.message.reply_text(text, parse_mode=ParseMode.MARKDOWN)
        except Exception as e:
            await update.message.reply_text(f"❌ Error: {e}")

    async def cancel_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        context.user_data.clear()
        await update.message.reply_text("✅ Cancelled.")
        return ConversationHandler.END

    # ==================== ERROR HANDLER ====================
    async def error_handler(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        logger.error(f"Error: {context.error}")
        try:
            if update and update.effective_user:
                await context.bot.send_message(
                    chat_id=update.effective_user.id,
                    text="⚠️ An error occurred. Please try again.",
                )
        except Exception:
            pass

    # ==================== RUN ====================
    def run(self):
        logger.info("Starting bot...")
        self.application.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    bot = RedeemBot(BOT_TOKEN)
    bot.run()
