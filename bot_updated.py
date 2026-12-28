"""
Telegram Channel & Group Post Creator Bot
==========================================
A complete, production-ready Telegram bot for creating rich posts
(images + formatted text + custom emoji + unlimited inline buttons)
and publishing them to multiple channels and groups.

Features
--------
* Interactive 6-step post builder (images -> text -> buttons -> preview -> destination -> publish)
* Unlimited image collection with per-image removal and preview
* Telegram Premium Custom Emoji preservation (message entities kept verbatim)
* Bold / italic / underline / strikethrough / link / spoiler preservation
* Unlimited inline URL buttons (per Telegram API limits)
* Channel & group management with admin / posting permission verification
* Multi-destination publishing with success / failure report
* Full notification system (success, failure, broadcast, admin announcements)
* Secure admin panel with dashboard, user management, bans, broadcast, backup
* SQLite persistence with auto-initialisation
* Graceful shutdown, rate-limit handling, network error recovery

Usage
-----
    export BOT_TOKEN=123456:ABC-DEF...
    export ADMIN_IDS=11111111,22222222
    python bot.py
"""

from __future__ import annotations

import os
import sys
import json
import logging
import sqlite3
import asyncio
import re
import shutil
from datetime import datetime
from typing import Optional, List, Dict, Any, Tuple, Set
from contextlib import contextmanager

# ---------------------------------------------------------------------------
# Auto-install dependencies (so the bot runs from this single .py file on any
# host, even without a requirements.txt). Runs only if `telegram` is missing.
# ---------------------------------------------------------------------------
def _ensure_dependencies() -> None:
    try:
        import telegram  # noqa: F401
        return
    except ImportError:
        pass
    import subprocess
    import importlib
    import site
    print("📦 Installing python-telegram-bot (first run only)...", flush=True)
    pkg = "python-telegram-bot>=22.6"
    base = [sys.executable, "-m", "pip", "install", "--quiet", "--disable-pip-version-check"]
    attempts = (
        [],
        ["--user"],
        ["--break-system-packages"],
        ["--user", "--break-system-packages"],
    )
    ok = False
    for extra in attempts:
        try:
            if subprocess.run(base + extra + [pkg]).returncode == 0:
                ok = True
                break
        except Exception:
            pass
        # pip itself may be missing on minimal hosts
        try:
            subprocess.run([sys.executable, "-m", "ensurepip", "--upgrade"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            pass
    importlib.invalidate_caches()
    try:
        user_site = site.getusersitepackages()
        if user_site and user_site not in sys.path:
            sys.path.append(user_site)
    except Exception:
        pass
    try:
        import telegram  # noqa: F401
    except ImportError:
        raise SystemExit(
            "❌ Could not install python-telegram-bot automatically. "
            "Install it manually: pip install \"python-telegram-bot>=22.6\""
        )


_ensure_dependencies()


from telegram import (
    Update,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    KeyboardButtonRequestChat,
    ChatAdministratorRights,
    ReplyKeyboardMarkup,
    ReplyKeyboardRemove,
    CallbackQuery,
    InputMediaPhoto,
    MessageEntity,
    BotCommand,
    User as TGUser,
)
from telegram.constants import (
    ParseMode,
    ChatMemberStatus,
    ChatAction,
    ChatType,
)
from telegram.error import (
    BadRequest,
    Forbidden,
    TelegramError,
    NetworkError,
    RetryAfter,
)
# ---------------------------------------------------------------------------
# Auto button colours (Telegram Bot API 9.4+ `style`)
# Every callback button in the bot's own menus is coloured automatically.
# URL buttons on user posts keep the colour chosen in the post builder.
#   danger  (red)   -> back / cancel / delete / remove / ban / skip
#   success (green) -> create / add / publish / next / save / unban / confirm
#   primary (blue)  -> everything else
# Set AUTO_BUTTON_COLORS = False to turn it off.
# ---------------------------------------------------------------------------
AUTO_BUTTON_COLORS = True
_RED_WORDS = ("back", "cancel", "delete", "remove", "ban user", "🚫", "🗑", "❌", "🔙", "skip", "⏭", "close")
_GREEN_WORDS = ("create", "add", "publish", "next", "save", "unban", "confirm", "✅", "➕", "➡️", "✍️", "send", "yes")


# Global colour theme chosen in Admin Panel › 🎨 All Colour:
#   "mix" = per-button colours (default) | "primary" / "success" / "danger" = one colour everywhere
_THEME = "mix"


def _auto_style(text: str, callback_data: Optional[str]) -> str:
    if _THEME in ("primary", "success", "danger"):
        return _THEME
    t = (text or "").lower()
    if "unban" in t or t.startswith("✅"):
        return "success"
    if any(w in t for w in _RED_WORDS):
        return "danger"
    if any(w in t for w in _GREEN_WORDS):
        return "success"
    return "primary"


_BaseInlineKeyboardButton = InlineKeyboardButton


class InlineKeyboardButton(_BaseInlineKeyboardButton):  # type: ignore[no-redef]
    """InlineKeyboardButton that auto-applies a colour to callback buttons."""

    def __init__(self, text, *args, **kwargs):
        text = _localize_literal(text)
        if AUTO_BUTTON_COLORS and kwargs.get("callback_data") is not None and not kwargs.get("url"):
            api_kwargs = dict(kwargs.get("api_kwargs") or {})
            api_kwargs.setdefault("style", _auto_style(text, kwargs.get("callback_data")))
            kwargs["api_kwargs"] = api_kwargs
        super().__init__(text, *args, **kwargs)


from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    MessageHandler,
    ConversationHandler,
    ContextTypes,
    ApplicationHandlerStop,
    TypeHandler,
    filters,
)

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
BOT_TOKEN = os.environ.get("BOT_TOKEN", "9082011442:AAEYp2cXf5Blgd8CyrdSTOMCBi5WV9txLxs").strip()
ADMIN_IDS_ENV = os.environ.get("ADMIN_IDS", "8923985884").strip()
ADMIN_IDS: Set[int] = {int(x) for x in ADMIN_IDS_ENV.split(",") if x.strip().isdigit()}

if not BOT_TOKEN:
    print("=" * 60)
    print("ERROR: BOT_TOKEN environment variable is not set.")
    print("Get a token from @BotFather and run:")
    print("  export BOT_TOKEN=123456:ABC-DEF...")
    print("=" * 60)
    sys.exit(1)

if not re.fullmatch(r"\d{6,12}:[A-Za-z0-9_-]{30,}", BOT_TOKEN):
    print("ERROR: BOT_TOKEN looks invalid. Check it in @BotFather.")
    sys.exit(1)

if not ADMIN_IDS:
    print("=" * 60)
    print("WARNING: ADMIN_IDS is empty. Admin panel will be inaccessible.")
    print("Set it with comma-separated Telegram user IDs:")
    print('  export ADMIN_IDS=11111111,22222222')
    print("=" * 60)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "database.db")
BACKUP_DIR = os.path.join(BASE_DIR, "backups")

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
    handlers=[
        logging.FileHandler(os.path.join(BASE_DIR, "bot.log"), encoding="utf-8"),
        logging.StreamHandler(),
    ],
)


class _RedactSecrets(logging.Filter):
    """Never let the bot token reach log files / console."""
    _pat = re.compile(r"\d{6,12}:[A-Za-z0-9_-]{30,}")

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
            if BOT_TOKEN and BOT_TOKEN in msg or self._pat.search(msg):
                record.msg = self._pat.sub("<TOKEN>", msg)
                record.args = ()
        except Exception:  # noqa: BLE001
            pass
        return True


for _h in logging.getLogger().handlers:
    _h.addFilter(_RedactSecrets())
logger = logging.getLogger("post_creator_bot")
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("telegram").setLevel(logging.WARNING)

# ---------------------------------------------------------------------------
# Conversation states
# ---------------------------------------------------------------------------
(
    # Post creation
    POST_IMAGES,
    POST_TEXT,
    POST_BUTTONS_MENU,
    POST_BUTTON_NAME,
    POST_BUTTON_URL,
    POST_BUTTON_COLOR,
    POST_PREVIEW,
    POST_DESTINATION,
    # Channel / Group add
    ADD_CHANNEL_WAIT,
    ADD_GROUP_WAIT,
    # Admin
    ADMIN_BROADCAST_WAIT,
    ADMIN_NOTIFY_WAIT,
    ADMIN_SEARCH_WAIT,
    ADMIN_BAN_WAIT,
    ADMIN_UNBAN_WAIT,
    # Settings
    SETTINGS_WAIT,
) = range(16)

# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------
SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    user_id        INTEGER PRIMARY KEY,
    username       TEXT,
    first_name    TEXT,
    joined_at      TEXT NOT NULL,
    is_banned      INTEGER NOT NULL DEFAULT 0,
    posts_count    INTEGER NOT NULL DEFAULT 0,
    channels_count INTEGER NOT NULL DEFAULT 0,
    groups_count   INTEGER NOT NULL DEFAULT 0,
    last_activity  TEXT
);

CREATE TABLE IF NOT EXISTS admins (
    user_id    INTEGER PRIMARY KEY,
    added_at   TEXT NOT NULL,
    added_by   INTEGER
);

CREATE TABLE IF NOT EXISTS channels (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id       INTEGER NOT NULL,
    channel_id    INTEGER NOT NULL,
    channel_title TEXT,
    username       TEXT,
    added_at      TEXT NOT NULL,
    UNIQUE(channel_id, user_id)
);

CREATE TABLE IF NOT EXISTS groups (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL,
    group_id   INTEGER NOT NULL,
    group_title TEXT,
    username    TEXT,
    added_at   TEXT NOT NULL,
    UNIQUE(group_id, user_id)
);

CREATE TABLE IF NOT EXISTS posts (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id      INTEGER NOT NULL,
    text         TEXT,
    entities     TEXT,
    created_at   TEXT NOT NULL,
    status       TEXT NOT NULL DEFAULT 'draft'
);

CREATE TABLE IF NOT EXISTS post_images (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    post_id    INTEGER NOT NULL,
    file_id    TEXT NOT NULL,
    position   INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS inline_buttons (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    post_id    INTEGER NOT NULL,
    label      TEXT NOT NULL,
    url        TEXT NOT NULL,
    style      TEXT,
    row        INTEGER NOT NULL DEFAULT 0,
    position   INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS publishing_logs (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    post_id        INTEGER NOT NULL,
    user_id        INTEGER NOT NULL,
    destination_id INTEGER NOT NULL,
    destination_type TEXT,
    destination_name TEXT,
    status         TEXT NOT NULL,
    error_message  TEXT,
    published_at   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS notifications (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER,
    type       TEXT NOT NULL,
    title      TEXT,
    body       TEXT,
    created_at TEXT NOT NULL,
    is_read    INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS user_settings (
    user_id       INTEGER PRIMARY KEY,
    notifications_enabled INTEGER NOT NULL DEFAULT 1,
    language      TEXT NOT NULL DEFAULT 'en'
);

CREATE TABLE IF NOT EXISTS user_lang (
    user_id INTEGER PRIMARY KEY,
    lang    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS activity_logs (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER,
    action     TEXT NOT NULL,
    detail     TEXT,
    icon       TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS banned_users (
    user_id    INTEGER PRIMARY KEY,
    banned_at  TEXT NOT NULL,
    reason     TEXT
);
"""


@contextmanager
def db_conn():
    conn = sqlite3.connect(DB_PATH, timeout=30, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    try:
        yield conn
    finally:
        conn.close()


def init_db() -> None:
    os.makedirs(BACKUP_DIR, exist_ok=True)
    with db_conn() as conn:
        conn.executescript(SCHEMA)
        cols = [r["name"] for r in conn.execute("PRAGMA table_info(inline_buttons)").fetchall()]
        if "style" not in cols:
            conn.execute("ALTER TABLE inline_buttons ADD COLUMN style TEXT")
        ucols = [r["name"] for r in conn.execute("PRAGMA table_info(users)").fetchall()]
        if "is_premium" not in ucols:
            conn.execute("ALTER TABLE users ADD COLUMN is_premium INTEGER")
        for admin_id in ADMIN_IDS:
            conn.execute(
                "INSERT OR IGNORE INTO admins (user_id, added_at, added_by) VALUES (?, ?, ?)",
                (admin_id, datetime.utcnow().isoformat(), 0),
            )
    mb_init()
    jb_init()
    logger.info("Database initialised at %s", DB_PATH)


# --- User helpers ----------------------------------------------------------
def upsert_user(user: TGUser) -> None:
    with db_conn() as conn:
        existing = conn.execute(
            "SELECT user_id FROM users WHERE user_id = ?", (user.id,)
        ).fetchone()
        if existing:
            conn.execute(
                "UPDATE users SET username=?, first_name=?, last_activity=? WHERE user_id=?",
                (user.username, user.first_name, datetime.utcnow().isoformat(), user.id),
            )
        else:
            conn.execute(
                "INSERT INTO users (user_id, username, first_name, joined_at, last_activity) "
                "VALUES (?, ?, ?, ?, ?)",
                (user.id, user.username, user.first_name,
                 datetime.utcnow().isoformat(), datetime.utcnow().isoformat()),
            )
        conn.execute(
            "INSERT OR IGNORE INTO user_settings (user_id) VALUES (?)", (user.id,)
        )
        conn.execute("UPDATE users SET is_premium=? WHERE user_id=?",
                     (1 if getattr(user, "is_premium", None) else 0, user.id))


def is_banned(user_id: int) -> bool:
    with db_conn() as conn:
        row = conn.execute(
            "SELECT 1 FROM banned_users WHERE user_id = ?", (user_id,)
        ).fetchone()
        if row:
            return True
        row = conn.execute(
            "SELECT is_banned FROM users WHERE user_id = ?", (user_id,)
        ).fetchone()
        return bool(row and row["is_banned"])


def ban_user(user_id: int, reason: str = "") -> None:
    with db_conn() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO banned_users (user_id, banned_at, reason) VALUES (?, ?, ?)",
            (user_id, datetime.utcnow().isoformat(), reason),
        )
        conn.execute(
            "UPDATE users SET is_banned = 1 WHERE user_id = ?", (user_id,)
        )


def unban_user(user_id: int) -> None:
    with db_conn() as conn:
        conn.execute("DELETE FROM banned_users WHERE user_id = ?", (user_id,))
        conn.execute(
            "UPDATE users SET is_banned = 0 WHERE user_id = ?", (user_id,)
        )


def is_admin(user_id: int) -> bool:
    if user_id in ADMIN_IDS:
        return True
    with db_conn() as conn:
        row = conn.execute(
            "SELECT 1 FROM admins WHERE user_id = ?", (user_id,)
        ).fetchone()
        return row is not None


# --- Channel / Group helpers ----------------------------------------------
def add_channel(user_id: int, channel_id: int, title: str, username: Optional[str]) -> None:
    log_activity(user_id, "Channel connected", f"{title} ({channel_id})", "📢")
    with db_conn() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO channels (user_id, channel_id, channel_title, username, added_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (user_id, channel_id, title, username, datetime.utcnow().isoformat()),
        )
        conn.execute(
            "UPDATE users SET channels_count = channels_count + 1 WHERE user_id = ?",
            (user_id,),
        )


def remove_channel(user_id: int, channel_id: int) -> None:
    with db_conn() as conn:
        conn.execute(
            "DELETE FROM channels WHERE user_id = ? AND channel_id = ?",
            (user_id, channel_id),
        )
        conn.execute(
            "UPDATE users SET channels_count = MAX(channels_count - 1, 0) WHERE user_id = ?",
            (user_id,),
        )


def get_user_channels(user_id: int) -> List[sqlite3.Row]:
    with db_conn() as conn:
        return conn.execute(
            "SELECT * FROM channels WHERE user_id = ? ORDER BY added_at DESC",
            (user_id,),
        ).fetchall()


def add_group(user_id: int, group_id: int, title: str, username: Optional[str]) -> None:
    log_activity(user_id, "Group connected", f"{title} ({group_id})", "👥")
    with db_conn() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO groups (user_id, group_id, group_title, username, added_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (user_id, group_id, title, username, datetime.utcnow().isoformat()),
        )
        conn.execute(
            "UPDATE users SET groups_count = groups_count + 1 WHERE user_id = ?",
            (user_id,),
        )


def remove_group(user_id: int, group_id: int) -> None:
    with db_conn() as conn:
        conn.execute(
            "DELETE FROM groups WHERE user_id = ? AND group_id = ?",
            (user_id, group_id),
        )
        conn.execute(
            "UPDATE users SET groups_count = MAX(groups_count - 1, 0) WHERE user_id = ?",
            (user_id,),
        )


def get_user_groups(user_id: int) -> List[sqlite3.Row]:
    with db_conn() as conn:
        return conn.execute(
            "SELECT * FROM groups WHERE user_id = ? ORDER BY added_at DESC",
            (user_id,),
        ).fetchall()


# --- Post helpers ----------------------------------------------------------
def save_post(user_id: int, text: str, entities: Optional[str],
              images: List[str], buttons: List[Dict[str, Any]]) -> int:
    with db_conn() as conn:
        cur = conn.execute(
            "INSERT INTO posts (user_id, text, entities, created_at, status) "
            "VALUES (?, ?, ?, ?, 'draft')",
            (user_id, text, entities, datetime.utcnow().isoformat()),
        )
        post_id = cur.lastrowid
        for i, file_id in enumerate(images):
            conn.execute(
                "INSERT INTO post_images (post_id, file_id, position) VALUES (?, ?, ?)",
                (post_id, file_id, i),
            )
        for idx, btn in enumerate(buttons):
            conn.execute(
                "INSERT INTO inline_buttons (post_id, label, url, style, row, position) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (post_id, btn["label"], btn["url"], btn.get("style"), btn.get("row", 0), idx),
            )
        conn.execute(
            "UPDATE users SET posts_count = posts_count + 1 WHERE user_id = ?",
            (user_id,),
        )
        return post_id


def update_post_status(post_id: int, status: str) -> None:
    with db_conn() as conn:
        conn.execute(
            "UPDATE posts SET status = ? WHERE id = ?", (status, post_id)
        )


def get_user_posts(user_id: int, limit: int = 20, offset: int = 0) -> List[sqlite3.Row]:
    with db_conn() as conn:
        return conn.execute(
            "SELECT * FROM posts WHERE user_id = ? ORDER BY created_at DESC LIMIT ? OFFSET ?",
            (user_id, limit, offset),
        ).fetchall()


def get_post_images(post_id: int) -> List[str]:
    with db_conn() as conn:
        rows = conn.execute(
            "SELECT file_id FROM post_images WHERE post_id = ? ORDER BY position",
            (post_id,),
        ).fetchall()
        return [r["file_id"] for r in rows]


def get_post_buttons(post_id: int) -> List[sqlite3.Row]:
    with db_conn() as conn:
        return conn.execute(
            "SELECT * FROM inline_buttons WHERE post_id = ? ORDER BY row, position",
            (post_id,),
        ).fetchall()


def log_publishing(post_id: int, user_id: int, dest_id: int, dest_type: str,
                   dest_name: str, status: str, error: Optional[str] = None) -> None:
    with db_conn() as conn:
        conn.execute(
            "INSERT INTO publishing_logs (post_id, user_id, destination_id, destination_type, "
            "destination_name, status, error_message, published_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (post_id, user_id, dest_id, dest_type, dest_name, status, error,
             datetime.utcnow().isoformat()),
        )


def add_notification(user_id: Optional[int], ntype: str, title: str, body: str) -> None:
    with db_conn() as conn:
        conn.execute(
            "INSERT INTO notifications (user_id, type, title, body, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (user_id, ntype, title, body, datetime.utcnow().isoformat()),
        )


def log_activity(user_id: Optional[int], action: str, detail: str = "", icon: str = "📌") -> None:
    """Record an event for Admin Panel › Activity Logs (never raises)."""
    try:
        with db_conn() as conn:
            conn.execute(
                "INSERT INTO activity_logs (user_id, action, detail, icon, created_at) VALUES (?,?,?,?,?)",
                (user_id, action, (detail or "")[:200], icon, datetime.utcnow().isoformat()),
            )
            conn.execute(
                "DELETE FROM activity_logs WHERE id <= (SELECT MAX(id) FROM activity_logs) - 500")
    except sqlite3.Error as e:
        logger.warning("log_activity failed: %s", e)


def get_user_notifications(user_id: int, limit: int = 10) -> List[sqlite3.Row]:
    with db_conn() as conn:
        return conn.execute(
            "SELECT * FROM notifications WHERE user_id = ? OR user_id IS NULL "
            "ORDER BY created_at DESC LIMIT ?",
            (user_id, limit),
        ).fetchall()


def get_all_user_ids(include_banned: bool = False) -> List[int]:
    with db_conn() as conn:
        if include_banned:
            rows = conn.execute("SELECT user_id FROM users").fetchall()
        else:
            rows = conn.execute(
                "SELECT user_id FROM users WHERE is_banned = 0"
            ).fetchall()
        return [r["user_id"] for r in rows]


def get_user_stats(user_id: int) -> Dict[str, int]:
    with db_conn() as conn:
        u = conn.execute("SELECT * FROM users WHERE user_id = ?", (user_id,)).fetchone()
        if not u:
            return {"posts": 0, "channels": 0, "groups": 0}
        return {
            "posts": u["posts_count"],
            "channels": u["channels_count"],
            "groups": u["groups_count"],
        }


def get_global_stats() -> Dict[str, int]:
    with db_conn() as conn:
        users = conn.execute("SELECT COUNT(*) AS c FROM users").fetchone()["c"]
        banned = conn.execute("SELECT COUNT(*) AS c FROM banned_users").fetchone()["c"]
        channels = conn.execute("SELECT COUNT(*) AS c FROM channels").fetchone()["c"]
        groups = conn.execute("SELECT COUNT(*) AS c FROM groups").fetchone()["c"]
        posts = conn.execute("SELECT COUNT(*) AS c FROM posts").fetchone()["c"]
        published = conn.execute(
            "SELECT COUNT(*) AS c FROM posts WHERE status = 'published'"
        ).fetchone()["c"]
        logs = conn.execute("SELECT COUNT(*) AS c FROM publishing_logs").fetchone()["c"]
        return {
            "users": users, "banned": banned, "channels": channels,
            "groups": groups, "posts": posts, "published": published, "logs": logs,
        }


# ---------------------------------------------------------------------------
# UI helpers
# ---------------------------------------------------------------------------
def main_menu_keyboard(is_admin: bool = False) -> InlineKeyboardMarkup:
    buttons = [
        [InlineKeyboardButton("✍️ Create Post", callback_data="create_post")],
        [
            InlineKeyboardButton("📢 My Channels", callback_data="my_channels"),
            InlineKeyboardButton("👥 My Groups", callback_data="my_groups"),
        ],
        [
            InlineKeyboardButton("📋 My Posts", callback_data="my_posts"),
            InlineKeyboardButton("📊 Statistics", callback_data="stats"),
        ],
        [
            InlineKeyboardButton("⚙️ Settings", callback_data="settings"),
            InlineKeyboardButton("🆘 Support", callback_data="support"),
        ],
    ]
    if is_admin:
        buttons.append([InlineKeyboardButton("🔧 Admin Panel", callback_data="admin_panel")])
    return InlineKeyboardMarkup(buttons)


def back_button(target: str = "main_menu", text: str = "🔙 Back") -> InlineKeyboardButton:
    return InlineKeyboardButton(text, callback_data=target)


def cancel_button() -> InlineKeyboardButton:
    return InlineKeyboardButton("❌ Cancel", callback_data="cancel")


# Button colours (Telegram Bot API 9.4+ `style` field). None = default grey.
BUTTON_COLORS: Dict[str, Tuple[str, Optional[str]]] = {
    "default": ("⚪ Default", None),
    "primary": ("🔵 Blue", "primary"),
    "success": ("🟢 Green", "success"),
    "danger":  ("🔴 Red", "danger"),
}
COLOR_DOT = {None: "⚪", "primary": "🔵", "success": "🟢", "danger": "🔴"}
TOTAL_STEPS = 7


def apply_button_layout(draft: Dict[str, Any]) -> None:
    """Arrange the post's inline buttons in 1 or 2 columns (draft['layout'])."""
    cols = 2 if draft.get("layout") == 2 else 1
    for i, b in enumerate(draft.get("buttons", [])):
        b["row"] = i // cols


def build_inline_keyboard(buttons: List[Dict[str, Any]]) -> InlineKeyboardMarkup:
    """Build inline keyboard from saved buttons, grouping by row."""
    if not buttons:
        return None
    rows: Dict[int, List[InlineKeyboardButton]] = {}
    for b in buttons:
        row = b["row"] if "row" in b.keys() else 0
        style = b["style"] if "style" in b.keys() else None
        kwargs = {"api_kwargs": {"style": style}} if style else {}
        rows.setdefault(row, []).append(
            InlineKeyboardButton(text=b["label"], url=b["url"], **kwargs)
        )
    return InlineKeyboardMarkup(list(rows.values()))


def entities_to_json(entities: Optional[List[MessageEntity]]) -> Optional[str]:
    if not entities:
        return None
    out = []
    for e in entities:
        d = {
            "type": e.type,
            "offset": e.offset,
            "length": e.length,
        }
        if e.url:
            d["url"] = e.url
        if e.language:
            d["language"] = e.language
        if e.custom_emoji_id:
            d["custom_emoji_id"] = e.custom_emoji_id
        out.append(d)
    return json.dumps(out)


def json_to_entities(data: Optional[str]) -> Optional[List[MessageEntity]]:
    if not data:
        return None
    try:
        items = json.loads(data)
    except json.JSONDecodeError:
        return None
    return [
        MessageEntity(
            type=it["type"], offset=it["offset"], length=it["length"],
            url=it.get("url"), language=it.get("language"),
            custom_emoji_id=it.get("custom_emoji_id"),
        )
        for it in items
    ]


def is_valid_url(url: str) -> bool:
    return bool(re.match(r"^https?://[^\s]+$", url, re.IGNORECASE))


def md_escape(text: str) -> str:
    """Escape special characters for Telegram MarkdownV2 parse mode."""
    if not text:
        return ""
    return re.sub(r"([_*\[\]()~`>#+\-=|{}.!\\])", r"\\\1", text)


def md_safe(text: str) -> str:
    """Escape only the truly problematic chars (for less strict MarkdownV1 use)."""
    if not text:
        return ""
    return text.replace("*", "\\*").replace("_", "\\_").replace("`", "\\`")



def chunk_list(lst: List[Any], size: int) -> List[List[Any]]:
    return [lst[i:i + size] for i in range(0, len(lst), size)]


def paginate_keyboard(items: List[Tuple[str, str]], page: int, per_page: int,
                      prefix: str, back_data: str = "main_menu") -> InlineKeyboardMarkup:
    total = len(items)
    pages = max(1, (total + per_page - 1) // per_page)
    page = max(1, min(page, pages))
    start = (page - 1) * per_page
    end = start + per_page
    slice_items = items[start:end]
    buttons = []
    for label, data in slice_items:
        buttons.append([InlineKeyboardButton(label, callback_data=data)])
    nav = []
    if page > 1:
        nav.append(InlineKeyboardButton("⬅️", callback_data=f"{prefix}_p{page - 1}"))
    nav.append(InlineKeyboardButton(f"{page}/{pages}", callback_data="noop"))
    if page < pages:
        nav.append(InlineKeyboardButton("➡️", callback_data=f"{prefix}_p{page + 1}"))
    if nav:
        buttons.append(nav)
    buttons.append([back_button(back_data)])
    return InlineKeyboardMarkup(buttons)


# ---------------------------------------------------------------------------
# Notification sender
# ---------------------------------------------------------------------------
async def notify_user(context: ContextTypes.DEFAULT_TYPE, user_id: int,
                      title: str, body: str) -> bool:
    try:
        text = f"*{title}*\n\n{body}" if title else body
        await context.bot.send_message(
            chat_id=user_id, text=text,
            parse_mode=ParseMode.MARKDOWN, disable_web_page_preview=True,
        )
        return True
    except TelegramError as e:
        logger.warning("notify_user failed for %s: %s", user_id, e)
        return False


async def notify_admins(context: ContextTypes.DEFAULT_TYPE, title: str, body: str) -> None:
    with db_conn() as conn:
        ids = [r["user_id"] for r in conn.execute("SELECT user_id FROM admins").fetchall()]
    ids = list(set(ids) | ADMIN_IDS)
    for uid in ids:
        await notify_user(context, uid, title, body)


# ---------------------------------------------------------------------------
# Publishing
# ---------------------------------------------------------------------------
def _tg_len(s: Optional[str]) -> int:
    """Telegram length (UTF-16 code units, like entity offsets)."""
    return len((s or "").encode("utf-16-le")) // 2


async def deliver_post(
    bot,
    chat_id: int,
    text: Optional[str],
    entities: Optional[List[MessageEntity]],
    images: List[str],
    buttons: List[Dict[str, Any]],
):
    """Send a post exactly as it will be published.

    Handles Telegram limits: photo captions max 1024, text messages max 4096,
    media groups cannot carry inline keyboards.
    """
    keyboard = build_inline_keyboard(buttons) if buttons else None
    text = text or ""
    ents = entities if (entities and text) else None
    short = _tg_len(text) <= 1024

    if not images:
        await bot.send_message(
            chat_id=chat_id, text=text or " ", entities=ents,
            parse_mode=None, reply_markup=keyboard,
            disable_web_page_preview=True,
        )
        return

    if len(images) == 1:
        if short:
            await bot.send_photo(
                chat_id=chat_id, photo=images[0], caption=text or None,
                caption_entities=ents, reply_markup=keyboard,
            )
        else:
            # Caption too long -> photo first, then full text + buttons
            await bot.send_photo(chat_id=chat_id, photo=images[0])
            await bot.send_message(
                chat_id=chat_id, text=text, entities=ents,
                parse_mode=None, reply_markup=keyboard,
                disable_web_page_preview=True,
            )
        return

    media = [InputMediaPhoto(media=fid) for fid in images[:10]]
    if text and short:
        media[0] = InputMediaPhoto(
            media=images[0], caption=text, caption_entities=ents
        )
    await bot.send_media_group(chat_id=chat_id, media=media)
    if text and not short:
        await bot.send_message(
            chat_id=chat_id, text=text, entities=ents, parse_mode=None,
            reply_markup=keyboard, disable_web_page_preview=True,
        )
    elif keyboard:
        await bot.send_message(
            chat_id=chat_id, text="🔗 Quick links", reply_markup=keyboard,
            disable_web_page_preview=True,
        )


async def publish_post_to_destination(
    context: ContextTypes.DEFAULT_TYPE,
    user_id: int,
    post_id: int,
    text: Optional[str],
    entities: Optional[List[MessageEntity]],
    images: List[str],
    buttons: List[Dict[str, Any]],
    dest_id: int,
    dest_type: str,
    dest_name: str,
) -> Tuple[bool, Optional[str]]:
    """Publish a constructed post to a single destination. Returns (ok, error)."""
    try:
        await deliver_post(context.bot, dest_id, text, entities, images, buttons)
        return True, None

    except RetryAfter as e:
        logger.warning("Rate limited, retrying in %ss", e.retry_after)
        await asyncio.sleep(e.retry_after + 1)
        return await publish_post_to_destination(
            context, user_id, post_id, text, entities, images, buttons,
            dest_id, dest_type, dest_name,
        )
    except Forbidden as e:
        return False, f"Forbidden: {e}"
    except BadRequest as e:
        return False, f"BadRequest: {e}"
    except (NetworkError, TelegramError) as e:
        return False, f"TelegramError: {e}"
    except Exception as e:  # noqa: BLE001
        logger.exception("Unexpected publish error")
        return False, f"Unexpected: {e}"


# ---------------------------------------------------------------------------
# Handlers — entry & navigation
# ---------------------------------------------------------------------------
async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    msg = update.effective_message
    if not user or not msg:
        return
    if is_banned(user.id):
        await msg.reply_text(L_text("blocked"))
        return
    upsert_user(user)
    add_notification(
        user.id, "system", "Welcome",
        f"User {user.full_name} (ID {user.id}) started the bot.",
    )
    log_activity(user.id, "Started bot", "User opened the bot", "🚀")
    if lang_prompt_on() and user_lang_chosen(user.id) is None:
        await msg.reply_text(L_text("lang_prompt"), reply_markup=_lang_pick_keyboard())
        return
    await _send_main_menu(context, msg.chat_id, user)


async def menu_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    await q.answer()
    user = update.effective_user
    if not user:
        return
    if is_banned(user.id):
        await q.edit_message_text(L_text("blocked"))
        return
    upsert_user(user)
    try:
        await q.edit_message_text(L_text("main_menu", name=user.first_name or "there"))
    except BadRequest:
        pass  # message identical


async def leave_conv(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    targets = {
        "main_menu": menu_callback,
        "admin_panel": admin_panel_callback,
        "admin_users": admin_users_callback,
        "my_channels": my_channels_callback,
        "my_groups": my_groups_callback,
    }
    context.user_data.clear()
    await targets[update.callback_query.data](update, context)
    return ConversationHandler.END


async def noop_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.callback_query.answer()


async def cancel_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    q = update.callback_query
    msg = update.effective_message
    if q:
        await q.answer()
        target = q.message
    else:
        target = msg
    context.user_data.clear()
    if target:
        try:
            await target.edit_text(L_text("cancelled"))
        except BadRequest:
            await target.reply_text(
                L_text("cancelled"),
                reply_markup=bottom_menu_keyboard(is_admin(update.effective_user.id)),
            )
    return ConversationHandler.END


# ---------------------------------------------------------------------------
# User screens — shared look: quoted title, short summary, quoted details, italic hint
# ---------------------------------------------------------------------------
def _ui_title(icon: str, title: str) -> str:
    return f"<blockquote>{icon} <b>{_html.escape(title)}</b></blockquote>\n"


def _ui_ts(iso: Optional[str]) -> str:
    try:
        return datetime.fromisoformat(iso or "").strftime("%d %b %Y · %H:%M")
    except ValueError:
        return (iso or "—")[:16]


def _step_head(n: int, title: str, label: Optional[str] = None) -> str:
    """Create-post header: quoted title + progress bar + step line."""
    return (_ui_title("✍️", "CREATE POST")
            + f"{'▰' * n}{'▱' * (7 - n)} <b>Step {label or n} of 7 · {_html.escape(title)}</b>\n\n")


_POST_ICON = {"published": "✅", "failed": "❌", "draft": "📝"}


QUOTE_EM = 18.0  # target width of a quote block in "em"; raise it if quotes stop short of the right edge


def _est_em(visible: str) -> float:
    """Very rough text width in em (emoji ~1.25, narrow ASCII ~0.55)."""
    w = 0.0
    for ch in visible:
        o = ord(ch)
        if o in (0xFE0F, 0x200D) or 0x0300 <= o <= 0x036F:
            continue
        if o >= 0x1F000 or 0x2600 <= o <= 0x27BF or 0x2B00 <= o <= 0x2BFF:
            w += 1.25
        elif ch == " ":
            w += 0.28
        elif o < 128:
            w += 0.58
        else:
            w += 0.65
    return w


def _widen_quotes(text: str) -> str:
    """Pad the first line of every <blockquote> with invisible characters so the quote's
    background reaches the full width of the message instead of hugging its text."""
    def fix(m: "re.Match[str]") -> str:
        tag, inner = (m.group(1) or ""), m.group(2)
        first, sep, rest = inner.partition("\n")
        visible = _html.unescape(re.sub(r"<[^>]+>", "", first))
        pad = int(round(QUOTE_EM - _est_em(visible)))
        if pad > 0:
            first += "\u3164" * pad
        return f"<blockquote{tag}>{first}{sep}{rest}</blockquote>"
    return re.sub(r"<blockquote( expandable)?>(.*?)</blockquote>", fix, text, flags=re.S)


async def _ui_show(q, text: str, kb: InlineKeyboardMarkup) -> None:
    text = _widen_quotes(text) + "\n" + WIDE_PAD  # invisible padding -> full-width quotes + bubble
    try:
        await q.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=kb, disable_web_page_preview=True)
    except BadRequest as e:
        if "not modified" not in str(e).lower():
            await q.message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=kb, disable_web_page_preview=True)


async def support_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    await q.answer()
    text = (
        _ui_title("🆘", "SUPPORT") +
        "<i>Quick answers to the most common questions.</i>\n\n"
        "🚀 <b>Get started</b>\n"
        "<blockquote>"
        "1️⃣ Add the bot as <b>admin</b> in your channel or group\n"
        "2️⃣ Open <b>📢 My Channels</b> or <b>👥 My Groups</b> and tap ➕ Add\n"
        "3️⃣ Tap <b>✍️ Create Post</b> and follow the steps\n"
        "4️⃣ Choose where to publish"
        "</blockquote>\n"
        "🛡 <b>Required permissions</b>\n"
        "<blockquote>Channels › <b>Post Messages</b>\nGroups › <b>Administrator</b></blockquote>\n\n"
        "💬 <i>Still stuck? Contact the bot owner.</i>"
    )
    kb = InlineKeyboardMarkup([[back_button("main_menu")]])
    await _ui_show(q, text, kb)


async def stats_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    await q.answer()
    user = update.effective_user
    stats = get_user_stats(user.id)
    with db_conn() as conn:
        by = {r["status"]: r["c"] for r in conn.execute(
            "SELECT status, COUNT(*) AS c FROM posts WHERE user_id=? GROUP BY status", (user.id,)).fetchall()}
        last = conn.execute("SELECT created_at FROM posts WHERE user_id=? ORDER BY id DESC LIMIT 1", (user.id,)).fetchone()
    published, failed = by.get("published", 0), by.get("failed", 0)
    rate = f"{published * 100 // (published + failed)}%" if (published + failed) else "—"
    text = (
        _ui_title("📊", "YOUR STATISTICS") +
        "<i>A quick look at your activity.</i>\n\n"
        "📝 <b>Posts</b>\n"
        "<blockquote>"
        f"Created › <b>{stats['posts']}</b>\n"
        f"✅ Published › {published}\n"
        f"❌ Failed › {failed}\n"
        f"🎯 Success rate › {rate}"
        "</blockquote>\n"
        "🔗 <b>Destinations</b>\n"
        "<blockquote>"
        f"📢 Channels › <b>{stats['channels']}</b>\n"
        f"👥 Groups › <b>{stats['groups']}</b>"
        "</blockquote>\n"
        f"🕒 <i>Last post › {_ui_ts(last['created_at']) if last else 'none yet'}</i>"
    )
    kb = InlineKeyboardMarkup([[back_button("main_menu")]])
    await _ui_show(q, text, kb)


async def settings_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    await q.answer()
    user = update.effective_user
    with db_conn() as conn:
        row = conn.execute(
            "SELECT * FROM user_settings WHERE user_id = ?", (user.id,)
        ).fetchone()
    notif = bool(row and row["notifications_enabled"])
    notif_label = "🔔 Notifications: ON" if notif else "🔕 Notifications: OFF"
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton(notif_label, callback_data="toggle_notif", api_kwargs={"style": "success" if notif else "danger"})],
        [InlineKeyboardButton("🌐 Language", callback_data="lg_open")],
        [back_button("main_menu")],
    ])
    text = (
        _ui_title("⚙️", "SETTINGS") +
        "<i>Manage your account and preferences.</i>\n\n"
        "👤 <b>Account</b>\n"
        "<blockquote>"
        f"🆔 ID › <code>{user.id}</code>\n"
        f"🔗 Username › {('@' + _html.escape(user.username)) if user.username else '—'}\n"
        f"🌐 Language › {_html.escape(lang_title(user_lang(user.id)))}"
        "</blockquote>\n"
        "🔔 <b>Preferences</b>\n"
        f"<blockquote>Notifications › <b>{'ON ✅' if notif else 'OFF ⏸'}</b></blockquote>"
    )
    await _ui_show(q, text, kb)


async def toggle_notif_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    await q.answer()
    user = update.effective_user
    with db_conn() as conn:
        row = conn.execute(
            "SELECT notifications_enabled FROM user_settings WHERE user_id = ?",
            (user.id,),
        ).fetchone()
        cur = bool(row and row["notifications_enabled"])
        conn.execute(
            "UPDATE user_settings SET notifications_enabled = ? WHERE user_id = ?",
            (0 if cur else 1, user.id),
        )
    await settings_callback(update, context)


# ---------------------------------------------------------------------------
# Channel & Group management
# ---------------------------------------------------------------------------
def channels_keyboard(user_id: int) -> InlineKeyboardMarkup:
    chans = get_user_channels(user_id)
    buttons = [[InlineKeyboardButton("➕ Add Channel", callback_data="add_channel")]]
    for c in chans:
        title = c["channel_title"] or f"ID {c['channel_id']}"
        buttons.append([
            InlineKeyboardButton(f"📢 {title}", callback_data=f"view_channel_{c['channel_id']}"),
            InlineKeyboardButton("🗑", callback_data=f"del_channel_{c['channel_id']}"),
        ])
    buttons.append([back_button("main_menu")])
    return InlineKeyboardMarkup(buttons)


def groups_keyboard(user_id: int) -> InlineKeyboardMarkup:
    grps = get_user_groups(user_id)
    buttons = [[InlineKeyboardButton("➕ Add Group", callback_data="add_group")]]
    for g in grps:
        title = g["group_title"] or f"ID {g['group_id']}"
        buttons.append([
            InlineKeyboardButton(f"👥 {title}", callback_data=f"view_group_{g['group_id']}"),
            InlineKeyboardButton("🗑", callback_data=f"del_group_{g['group_id']}"),
        ])
    buttons.append([back_button("main_menu")])
    return InlineKeyboardMarkup(buttons)


async def my_channels_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    await q.answer()
    user = update.effective_user
    chans = get_user_channels(user_id=user.id)
    body = (f"Connected › <b>{len(chans)}</b>\n\n" if chans else "<blockquote><i>No channels connected yet.</i></blockquote>\n\n")
    text = (
        _ui_title("📢", "MY CHANNELS") + body +
        "➕ Tap <b>Add Channel</b> to connect a new one.\n"
        "🗑 Tap the bin to remove one.\n\n"
        "💡 <i>The bot must be an admin with Post Messages permission.</i>"
    )
    await _ui_show(q, text, channels_keyboard(user.id))


async def my_groups_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    await q.answer()
    user = update.effective_user
    grps = get_user_groups(user_id=user.id)
    body = (f"Connected › <b>{len(grps)}</b>\n\n" if grps else "<blockquote><i>No groups connected yet.</i></blockquote>\n\n")
    text = (
        _ui_title("👥", "MY GROUPS") + body +
        "➕ Tap <b>Add Group</b> to connect a new one.\n"
        "🗑 Tap the bin to remove one.\n\n"
        "💡 <i>The bot must be an administrator in the group.</i>"
    )
    await _ui_show(q, text, groups_keyboard(user.id))


async def add_channel_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    q = update.callback_query
    await q.answer()
    text = (
        "📢 *Add a Channel*\n\n"
        "To connect a channel:\n\n"
        "1\\. Make sure this bot is an *administrator* in the channel with "
        "*Post Messages* permission\\.\n"
        "2\\. *Forward* a message from that channel to me here\\.\n\n"
        "Or send the channel username \\(e\\.g\\. `@mychannel`\\)\\.\\\n"
        "Or send the channel ID \\(starts with `\\-100`\\)\\.\n\n"
        "Press *Cancel* to abort\\."
    )
    kb = InlineKeyboardMarkup([[cancel_button()]])
    try:
        await q.edit_message_text(
            text, parse_mode=ParseMode.MARKDOWN_V2, reply_markup=kb
        )
    except BadRequest:
        await q.message.reply_text(
            "📢 Add a Channel\n\nForward a message from the channel, or send its @username or ID.",
            reply_markup=kb,
        )
    return ADD_CHANNEL_WAIT


async def resolve_chat(context: ContextTypes.DEFAULT_TYPE, msg) -> Tuple[Optional[Any], Optional[str]]:
    """Resolve a chat from a forwarded message, @username or numeric ID."""
    try:
        fo = getattr(msg, "forward_origin", None)
        if fo is not None:
            fchat = getattr(fo, "chat", None) or getattr(fo, "sender_chat", None)
            if fchat is None:
                return None, "That forwarded message has no visible source chat. Send the @username or ID instead."
            return await context.bot.get_chat(fchat.id), None
        text = (msg.text or "").strip()
        if text.startswith("@"):
            return await context.bot.get_chat(text), None
        if text.lstrip("-").isdigit():
            return await context.bot.get_chat(int(text)), None
        return None, "Send a forwarded message, the @username, or the numeric ID."
    except TelegramError as e:
        return None, f"Cannot access that chat: {e}"


async def add_channel_wait(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    user = update.effective_user
    msg = update.effective_message

    chat, error = await resolve_chat(context, msg)

    if not chat:
        await msg.reply_text(
            f"❌ {error or 'Could not identify that channel. Please try again.'}\n\n"
            "Forward a message from the channel, or send its @username or numeric ID.",
            reply_markup=InlineKeyboardMarkup([[cancel_button()]]),
        )
        return ADD_CHANNEL_WAIT

    if chat.type != ChatType.CHANNEL:
        await msg.reply_text(
            f"❌ That chat ({chat.type}) is not a channel.",
            reply_markup=InlineKeyboardMarkup([[cancel_button()]]),
        )
        return ADD_CHANNEL_WAIT

    # Verify bot is admin there
    try:
        member = await context.bot.get_chat_member(chat.id, context.bot.id)
        if member.status != ChatMemberStatus.ADMINISTRATOR:
            await msg.reply_text(
                "❌ I'm not an administrator in that channel. "
                "Please add me as admin with *Post Messages* permission and try again.",
                parse_mode=ParseMode.MARKDOWN,
                reply_markup=InlineKeyboardMarkup([[cancel_button()]]),
            )
            return ADD_CHANNEL_WAIT
        if not member.can_post_messages:
            await msg.reply_text(
                "❌ I don't have *Post Messages* permission in that channel.",
                parse_mode=ParseMode.MARKDOWN,
                reply_markup=InlineKeyboardMarkup([[cancel_button()]]),
            )
            return ADD_CHANNEL_WAIT
    except (Forbidden, BadRequest) as e:
        await msg.reply_text(
            f"❌ Cannot verify permissions: {e}",
            reply_markup=InlineKeyboardMarkup([[cancel_button()]]),
        )
        return ADD_CHANNEL_WAIT

    add_channel(
        user_id=user.id,
        channel_id=chat.id,
        title=chat.title,
        username=chat.username,
    )
    add_notification(
        user.id, "channel_connected", "New channel connected",
        f"Channel '{chat.title}' (ID {chat.id}) connected by {user.full_name}.",
    )
    await notify_admins(
        context, "📢 New channel connected",
        f"User {user.full_name} (ID `{user.id}`) connected channel *{chat.title}* "
        f"(ID `{chat.id}`).",
    )
    await msg.reply_text(
        f"✅ Channel *{chat.title}* connected successfully!",
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=channels_keyboard(user.id),
    )
    return ConversationHandler.END


async def add_group_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    q = update.callback_query
    await q.answer()
    text = (
        "👥 *Add a Group*\n\n"
        "To connect a group:\n\n"
        "1\\. Make sure this bot is an *administrator* in the group with *Post Messages* "
        "permission\\.\n"
        "2\\. *Forward* a message from that group to me here\\.\n\n"
        "Or send the group username \\(e\\.g\\. `@mygroup`\\)\\.\n"
        "Or send the group ID \\(starts with `\\-100`\\)\\.\n\n"
        "Press *Cancel* to abort\\."
    )
    kb = InlineKeyboardMarkup([[cancel_button()]])
    try:
        await q.edit_message_text(text, parse_mode=ParseMode.MARKDOWN_V2, reply_markup=kb)
    except BadRequest:
        await q.message.reply_text(
            "👥 Add a Group\n\nForward a message from the group, or send its @username or ID.",
            reply_markup=kb,
        )
    return ADD_GROUP_WAIT


async def add_group_wait(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    user = update.effective_user
    msg = update.effective_message

    chat, error = await resolve_chat(context, msg)

    if not chat:
        await msg.reply_text(
            f"❌ {error or 'Could not identify that group. Please try again.'}",
            reply_markup=InlineKeyboardMarkup([[cancel_button()]]),
        )
        return ADD_GROUP_WAIT

    if chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        await msg.reply_text(
            f"❌ That chat ({chat.type}) is not a group.",
            reply_markup=InlineKeyboardMarkup([[cancel_button()]]),
        )
        return ADD_GROUP_WAIT

    try:
        member = await context.bot.get_chat_member(chat.id, context.bot.id)
        if member.status != ChatMemberStatus.ADMINISTRATOR:
            await msg.reply_text(
                "❌ I'm not an administrator in that group.",
                reply_markup=InlineKeyboardMarkup([[cancel_button()]]),
            )
            return ADD_GROUP_WAIT
    except (Forbidden, BadRequest) as e:
        await msg.reply_text(
            f"❌ Cannot verify permissions: {e}",
            reply_markup=InlineKeyboardMarkup([[cancel_button()]]),
        )
        return ADD_GROUP_WAIT

    add_group(
        user_id=user.id, group_id=chat.id, title=chat.title, username=chat.username,
    )
    add_notification(
        user.id, "group_connected", "New group connected",
        f"Group '{chat.title}' (ID {chat.id}) connected by {user.full_name}.",
    )
    await notify_admins(
        context, "👥 New group connected",
        f"User {user.full_name} (ID `{user.id}`) connected group *{chat.title}* "
        f"(ID `{chat.id}`).",
    )
    await msg.reply_text(
        f"✅ Group *{chat.title}* connected successfully!",
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=groups_keyboard(user.id),
    )
    return ConversationHandler.END


async def del_channel_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    await q.answer()
    user = update.effective_user
    channel_id = int(q.data.split("_")[-1])
    with db_conn() as conn:
        row = conn.execute(
            "SELECT * FROM channels WHERE user_id = ? AND channel_id = ?",
            (user.id, channel_id),
        ).fetchone()
        title = row["channel_title"] if row else "Unknown"
    remove_channel(user.id, channel_id)
    await q.edit_message_text(
        f"🗑 Removed channel *{md_safe(title)}*.",
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=channels_keyboard(user.id),
    )


async def del_group_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    await q.answer()
    user = update.effective_user
    group_id = int(q.data.split("_")[-1])
    with db_conn() as conn:
        row = conn.execute(
            "SELECT * FROM groups WHERE user_id = ? AND group_id = ?",
            (user.id, group_id),
        ).fetchone()
        title = row["group_title"] if row else "Unknown"
    remove_group(user.id, group_id)
    await q.edit_message_text(
        f"🗑 Removed group *{md_safe(title)}*.",
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=groups_keyboard(user.id),
    )


async def view_channel_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    await q.answer()
    user = update.effective_user
    channel_id = int(q.data.split("_")[-1])
    with db_conn() as conn:
        row = conn.execute(
            "SELECT * FROM channels WHERE user_id = ? AND channel_id = ?",
            (user.id, channel_id),
        ).fetchone()
    if not row:
        await q.answer("Channel not found.", show_alert=True)
        return
    uname = row["username"]
    text = (
        _ui_title("📢", "CHANNEL DETAILS") +
        "<blockquote>"
        f"🏷 Title › <b>{_html.escape(row['channel_title'] or '—')}</b>\n"
        f"🆔 ID › <code>{row['channel_id']}</code>\n"
        f"🔗 Username › {('@' + _html.escape(uname)) if uname else '—'}\n"
        f"📅 Added › {_ui_ts(row['added_at'])}"
        "</blockquote>"
    )
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("🗑 Remove", callback_data=f"del_channel_{channel_id}")],
        [back_button("my_channels")],
    ])
    await _ui_show(q, text, kb)


async def view_group_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    await q.answer()
    user = update.effective_user
    group_id = int(q.data.split("_")[-1])
    with db_conn() as conn:
        row = conn.execute(
            "SELECT * FROM groups WHERE user_id = ? AND group_id = ?",
            (user.id, group_id),
        ).fetchone()
    if not row:
        await q.answer("Group not found.", show_alert=True)
        return
    uname = row["username"]
    text = (
        _ui_title("👥", "GROUP DETAILS") +
        "<blockquote>"
        f"🏷 Title › <b>{_html.escape(row['group_title'] or '—')}</b>\n"
        f"🆔 ID › <code>{row['group_id']}</code>\n"
        f"🔗 Username › {('@' + _html.escape(uname)) if uname else '—'}\n"
        f"📅 Added › {_ui_ts(row['added_at'])}"
        "</blockquote>"
    )
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("🗑 Remove", callback_data=f"del_group_{group_id}")],
        [back_button("my_groups")],
    ])
    await _ui_show(q, text, kb)


# ---------------------------------------------------------------------------
# Post creation flow
# ---------------------------------------------------------------------------
async def create_post_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    q = update.callback_query
    await q.answer()
    user = update.effective_user
    context.user_data["draft"] = {
        "images": [],
        "text": None,
        "entities": None,
        "buttons": [],
        "current_row": 0,
    }
    text = (
        _step_head(1, "Images") +
        "🖼 <b>Add your photos</b>\n"
        "<blockquote>"
        "📤 Send photos to add them — as many as you like\n"
        "👁 Preview shows what you collected\n"
        "🗑 Remove deletes a specific one\n"
        "⏭ Skip for a text-only post"
        "</blockquote>\n"
        "<i>1️⃣ Images · 2️⃣ Text · 3️⃣ Button name · 4️⃣ URL · 5️⃣ Colour · 6️⃣ Preview · 7️⃣ Destination</i>"
    )
    kb = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("👁 Preview images", callback_data="preview_images"),
            InlineKeyboardButton("🗑 Remove image", callback_data="remove_image_menu"),
        ],
        [
            InlineKeyboardButton("⏭ Skip", callback_data="skip_images"),
            InlineKeyboardButton("Next ➡️", callback_data="next_to_text"),
        ],
        [cancel_button()],
    ])
    try:
        await q.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=kb)
    except BadRequest:
        await q.message.reply_text(
            "✍️ Create Post — Step 1: Add Images.\nSend photos, then tap Next.",
            reply_markup=kb,
        )
    return POST_IMAGES


async def post_images_photo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    user = update.effective_user
    msg = update.effective_message
    if msg.photo:
        # Take largest size
        file_id = msg.photo[-1].file_id
        context.user_data["draft"]["images"].append(file_id)
        count = len(context.user_data["draft"]["images"])
        kb = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("👁 Preview images", callback_data="preview_images"),
                InlineKeyboardButton("🗑 Remove image", callback_data="remove_image_menu"),
            ],
            [
                InlineKeyboardButton("⏭ Skip", callback_data="skip_images"),
                InlineKeyboardButton("Next ➡️", callback_data="next_to_text"),
            ],
            [cancel_button()],
        ])
        await msg.reply_text(
            f"✅ <b>Image #{count} added</b>\n"
            f"<blockquote>🖼 Total › <b>{count}</b></blockquote>\n"
            "<i>Send more photos, or tap Next ➡️ to continue.</i>",
            parse_mode=ParseMode.HTML,
            reply_markup=kb,
        )
    return POST_IMAGES


async def preview_images_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    await q.answer()
    images = context.user_data["draft"]["images"]
    if not images:
        await q.answer("No images yet.", show_alert=True)
        return
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("🗑 Remove image", callback_data="remove_image_menu")],
        [InlineKeyboardButton("Next ➡️", callback_data="next_to_text")],
        [cancel_button()],
    ])
    if len(images) == 1:
        await q.message.reply_photo(
            photo=images[0],
            caption=f"👁 Preview — 1 image",
            reply_markup=kb,
        )
    else:
        media = [InputMediaPhoto(media=fid) for fid in images[:10]]
        await q.message.reply_media_group(media=media)
        await q.message.reply_text(
            f"👁 Preview — {len(images)} images", reply_markup=kb
        )


async def remove_image_menu_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    q = update.callback_query
    await q.answer()
    images = context.user_data["draft"]["images"]
    if not images:
        await q.answer("No images to remove.", show_alert=True)
        return POST_IMAGES
    buttons = []
    for i in range(len(images)):
        buttons.append([
            InlineKeyboardButton(
                f"🗑 Remove #{i + 1}", callback_data=f"remove_img_{i}"
            )
        ])
    buttons.append([back_button("back_to_images", "🔙 Back")])
    kb = InlineKeyboardMarkup(buttons)
    text = (_step_head(1, "Images") +
            "🗑 <b>Remove an image</b>\n"
            f"<blockquote>🖼 Collected › <b>{len(images)}</b></blockquote>\n"
            "👇 <i>Tap the image number to delete it.</i>")
    try:
        await q.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=kb)
    except BadRequest:
        await q.message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=kb)
    return POST_IMAGES


async def remove_img_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    q = update.callback_query
    await q.answer()
    idx = int(q.data.split("_")[-1])
    images = context.user_data["draft"]["images"]
    if 0 <= idx < len(images):
        images.pop(idx)
    await q.edit_message_text(
        f"🗑 <b>Image #{idx + 1} removed</b>\n"
        f"<blockquote>🖼 Remaining › <b>{len(images)}</b></blockquote>",
        parse_mode=ParseMode.HTML,
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("👁 Preview", callback_data="preview_images")],
            [
                InlineKeyboardButton("🗑 Remove more", callback_data="remove_image_menu"),
                InlineKeyboardButton("Next ➡️", callback_data="next_to_text"),
            ],
            [cancel_button()],
        ]),
    )
    return POST_IMAGES


async def back_to_images_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    q = update.callback_query
    await q.answer()
    count = len(context.user_data["draft"]["images"])
    text = (
        _step_head(1, "Images") +
        "🖼 <b>Your photos</b>\n"
        f"<blockquote>Collected › <b>{count}</b></blockquote>\n"
        "<i>Send more photos, or tap Next ➡️ to continue.</i>"
    )
    kb = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("👁 Preview", callback_data="preview_images"),
            InlineKeyboardButton("🗑 Remove image", callback_data="remove_image_menu"),
        ],
        [
            InlineKeyboardButton("⏭ Skip", callback_data="skip_images"),
            InlineKeyboardButton("Next ➡️", callback_data="next_to_text"),
        ],
        [cancel_button()],
    ])
    try:
        await q.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=kb)
    except BadRequest:
        pass
    return POST_IMAGES


async def skip_images_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    q = update.callback_query
    await q.answer()
    context.user_data["draft"]["images"] = []
    return await next_to_text_callback(update, context)


async def next_to_text_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    q = update.callback_query
    await q.answer()
    text = (
        _step_head(2, "Text") +
        "📝 <b>Write your post</b>\n"
        "<blockquote>"
        "Send the text of your post.\n"
        "<b>Bold</b>, <i>italic</i>, <u>underline</u>, <s>strike</s>, spoilers, links and "
        "Premium custom emoji are all kept exactly as you send them."
        "</blockquote>\n"
        "<i>Tap Skip if you only want images and buttons.</i>"
    )
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("⏭ Skip", callback_data="skip_text")],
        [InlineKeyboardButton("🔙 Back", callback_data="back_to_images")],
        [cancel_button()],
    ])
    try:
        await q.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=kb)
    except BadRequest:
        await q.message.reply_text(
            "Step 2: Send your post text. Formatting will be preserved.",
            reply_markup=kb,
        )
    return POST_TEXT


async def post_text_received(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    msg = update.effective_message
    text = msg.text or msg.caption
    entities = msg.entities or msg.caption_entities
    if not text:
        await msg.reply_text(
            "❌ Please send text (or tap Skip).",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("⏭ Skip", callback_data="skip_text")],
                [cancel_button()],
            ]),
        )
        return POST_TEXT
    context.user_data["draft"]["text"] = text
    context.user_data["draft"]["entities"] = entities_to_json(entities) if entities else None
    return await enter_buttons_menu(update, context, first_entry=True)


async def skip_text_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    q = update.callback_query
    await q.answer()
    context.user_data["draft"]["text"] = None
    context.user_data["draft"]["entities"] = None
    return await enter_buttons_menu(update, context, first_entry=True)


async def enter_buttons_menu(update: Update, context: ContextTypes.DEFAULT_TYPE,
                             first_entry: bool = False) -> int:
    q = update.callback_query
    if q:
        await q.answer()
    draft = context.user_data["draft"]
    apply_button_layout(draft)
    buttons = draft["buttons"]
    layout = 2 if draft.get("layout") == 2 else 1
    if buttons:
        listing = "\n".join(
            f"{i + 1}. {COLOR_DOT.get(b.get('style'))} <b>{_html.escape(b['label'])}</b> → {_html.escape(b['url'])}"
            for i, b in enumerate(buttons))
        listing = f"<blockquote expandable>{listing}</blockquote>"
    else:
        listing = "<blockquote><i>No buttons added yet.</i></blockquote>"
    body = (
        _step_head(3, "Buttons", "3–5") +
        f"🔗 <b>Inline buttons</b> · {len(buttons)}\n" + listing + "\n"
        f"📐 Layout › <b>{layout} column{'s' if layout == 2 else ''}</b> per row\n\n"
        "<blockquote>"
        "➕ Add as many buttons as you like (up to 100)\n"
        "✏️ Edit label · 🗑 Delete · 🎨 Colour all\n"
        "➡️ Next to preview, or ⏭ skip buttons"
        "</blockquote>"
    )
    kb_buttons = []
    if buttons:
        kb_buttons.append([
            InlineKeyboardButton("✏️ Edit label", callback_data="edit_button_menu"),
            InlineKeyboardButton("🗑 Delete button", callback_data="delete_button_menu"),
        ])
        kb_buttons.append([InlineKeyboardButton("🎨 Colour all buttons", callback_data="color_all_menu")])
        kb_buttons.append([
            InlineKeyboardButton(("✅ " if layout == 1 else "") + "▭ 1 column", callback_data="btn_layout_1"),
            InlineKeyboardButton(("✅ " if layout == 2 else "") + "▦ 2 columns", callback_data="btn_layout_2"),
        ])
    kb_buttons.append([InlineKeyboardButton("➕ Add Button", callback_data="add_button")])
    kb_buttons.append([
        InlineKeyboardButton("⏭ Skip buttons", callback_data="skip_buttons"),
        InlineKeyboardButton("➡️ Next: Preview", callback_data="next_to_preview"),
    ])
    kb_buttons.append([InlineKeyboardButton("🔙 Back", callback_data="back_to_text")])
    kb_buttons.append([cancel_button()])
    kb = InlineKeyboardMarkup(kb_buttons)
    if q:
        try:
            await q.edit_message_text(body, parse_mode=ParseMode.HTML, reply_markup=kb)
        except BadRequest:
            await q.message.reply_text(body, parse_mode=ParseMode.HTML, reply_markup=kb)
    else:
        await update.effective_message.reply_text(
            body, parse_mode=ParseMode.HTML, reply_markup=kb
        )
    return POST_BUTTONS_MENU


async def edit_button_label_received(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    msg = update.effective_message
    buttons = context.user_data["draft"]["buttons"]
    m = re.match(r"^\s*(\d+)\s*:\s*(.+)$", msg.text or "")
    if not m or not (1 <= int(m.group(1)) <= len(buttons)) or len(m.group(2).strip()) > 64:
        await msg.reply_text("❌ Use the format  1: New Label  (label up to 64 characters).")
        return POST_BUTTONS_MENU
    buttons[int(m.group(1)) - 1]["label"] = m.group(2).strip()
    return await enter_buttons_menu(update, context)


async def back_to_text_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    q = update.callback_query
    await q.answer()
    text = (
        _step_head(2, "Text") +
        "📝 <b>Write your post</b>\n"
        "<blockquote>"
        "Send the text of your post.\n"
        "<b>Bold</b>, <i>italic</i>, <u>underline</u>, <s>strike</s>, spoilers, links and "
        "Premium custom emoji are all kept exactly as you send them."
        "</blockquote>\n"
        "<i>Tap Skip if you only want images and buttons.</i>"
    )
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("⏭ Skip", callback_data="skip_text")],
        [InlineKeyboardButton("🔙 Back", callback_data="back_to_images")],
        [cancel_button()],
    ])
    try:
        await q.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=kb)
    except BadRequest:
        pass
    return POST_TEXT


async def add_button_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    q = update.callback_query
    await q.answer()
    text = (
        _step_head(3, "Button name") +
        "🏷 <b>Name your button</b>\n"
        "<blockquote>Send the text that appears on the button.\n"
        "Examples › <code>Visit Website</code> · <code>Join Channel</code> · <code>Buy Now</code></blockquote>\n"
        "<i>Max 64 characters.</i>"
    )
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("🔙 Back to buttons", callback_data="back_to_buttons")],
        [cancel_button()],
    ])
    try:
        await q.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=kb)
    except BadRequest:
        await q.message.reply_text("Send the button label:", reply_markup=kb)
    return POST_BUTTON_NAME


async def back_to_buttons_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    return await enter_buttons_menu(update, context)


async def button_name_received(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    msg = update.effective_message
    label = msg.text.strip()
    if not label or len(label) > 64:
        await msg.reply_text(
            "❌ Label must be 1–64 characters. Try again:",
            reply_markup=InlineKeyboardMarkup([[cancel_button()]]),
        )
        return POST_BUTTON_NAME
    context.user_data["draft"]["pending_button_label"] = label
    text = (
        _step_head(4, "Button URL") +
        f"🏷 Label › <b>{_html.escape(label)}</b>\n\n"
        "🔗 <b>Send the link</b>\n"
        "<blockquote>It must start with <code>http://</code> or <code>https://</code></blockquote>"
    )
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("🔙 Back to buttons", callback_data="back_to_buttons")],
        [cancel_button()],
    ])
    await msg.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=kb, disable_web_page_preview=True)
    return POST_BUTTON_URL


async def button_url_received(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    msg = update.effective_message
    url = msg.text.strip()
    if not is_valid_url(url):
        await msg.reply_text(
            "❌ Invalid URL. Must start with http:// or https://. Try again:",
            reply_markup=InlineKeyboardMarkup([[cancel_button()]]),
        )
        return POST_BUTTON_URL
    context.user_data["draft"]["pending_button_url"] = url
    label = context.user_data["draft"].get("pending_button_label", "")
    text = (
        _step_head(5, "Button colour") +
        f"🏷 Label › <b>{_html.escape(label)}</b>\n"
        f"🔗 Link › {_html.escape(url[:60])}\n\n"
        "🎨 <b>Pick a colour</b>\n"
        "<i>Choose how this button looks in your post.</i>"
    )
    kb = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🔵 Blue", callback_data="btn_color_primary"),
            InlineKeyboardButton("🟢 Green", callback_data="btn_color_success"),
        ],
        [
            InlineKeyboardButton("🔴 Red", callback_data="btn_color_danger"),
            InlineKeyboardButton("⚪ Default", callback_data="btn_color_default"),
        ],
        [InlineKeyboardButton("🔙 Back to buttons", callback_data="back_to_buttons")],
        [cancel_button()],
    ])
    await msg.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=kb, disable_web_page_preview=True)
    return POST_BUTTON_COLOR


async def button_color_chosen(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    q = update.callback_query
    await q.answer()
    key = q.data.replace("btn_color_", "")
    if key not in BUTTON_COLORS:
        key = "default"
    draft = context.user_data["draft"]
    label = draft.pop("pending_button_label", None)
    url = draft.pop("pending_button_url", None)
    if not label or not url:
        return await enter_buttons_menu(update, context)
    buttons = draft["buttons"]
    buttons.append({
        "label": label, "url": url,
        "style": BUTTON_COLORS[key][1], "row": len(buttons),
    })
    return await enter_buttons_menu(update, context)


async def skip_buttons_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    q = update.callback_query
    await q.answer()
    context.user_data["draft"]["buttons"] = []
    return await enter_preview(update, context)


async def next_to_preview_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    q = update.callback_query
    await q.answer()
    return await enter_preview(update, context)


async def enter_preview(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    q = update.callback_query
    if q:
        await q.answer()
    draft = context.user_data["draft"]
    images = draft["images"]
    text = draft["text"]
    entities_json = draft["entities"]
    entities = json_to_entities(entities_json)
    apply_button_layout(draft)
    buttons = draft["buttons"]

    # Show summary text
    snippet = ""
    if text:
        snippet = " ".join(text.split())
        snippet = snippet if len(snippet) <= 200 else snippet[:200] + "…"
    summary = (
        _step_head(6, "Preview") +
        "📦 <b>Your post</b>\n"
        "<blockquote>"
        f"🖼 Images › <b>{len(images)}</b>\n"
        f"📝 Text › {_html.escape(snippet) if snippet else '<i>none</i>'}\n"
        f"🔗 Buttons › <b>{len(buttons)}</b>"
        "</blockquote>\n"
        "👇 <i>The message below is exactly what will be published.</i>"
    )
    kb_buttons = [
        [InlineKeyboardButton("👁 Preview full post", callback_data="show_full_preview")],
        [
            InlineKeyboardButton("🖼 Edit images", callback_data="edit_images"),
            InlineKeyboardButton("📝 Edit text", callback_data="edit_text"),
        ],
        [
            InlineKeyboardButton("🔗 Edit buttons", callback_data="edit_buttons"),
            InlineKeyboardButton("✅ Publish", callback_data="go_destination"),
        ],
        [cancel_button()],
    ]
    kb = InlineKeyboardMarkup(kb_buttons)
    try:
        await q.edit_message_text(
            summary, parse_mode=ParseMode.HTML, reply_markup=kb
        )
    except BadRequest:
        await q.message.reply_text(
            summary, parse_mode=ParseMode.HTML, reply_markup=kb
        )

    # Also send a live preview (rendered message with buttons)
    try:
        await deliver_post(
            context.bot, q.message.chat_id, text, entities, images, buttons
        )
    except RetryAfter as e:
        await asyncio.sleep(e.retry_after + 1)
        await deliver_post(
            context.bot, q.message.chat_id, text, entities, images, buttons
        )
    except (BadRequest, TelegramError) as e:
        logger.error("Preview failed: %s", e, exc_info=e)
        await q.message.reply_text(f"⚠️ Preview could not be rendered: {e}")
    return POST_PREVIEW


async def show_full_preview_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    q = update.callback_query
    await q.answer("See the rendered preview below.", show_alert=False)
    return POST_PREVIEW


async def edit_images_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    q = update.callback_query
    await q.answer()
    count = len(context.user_data["draft"]["images"])
    text = (
        _step_head(1, "Edit images") +
        f"<blockquote>🖼 Collected › <b>{count}</b></blockquote>\n"
        "<i>Send more photos to add, or use the buttons to manage them.</i>"
    )
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("🗑 Remove image", callback_data="remove_image_menu")],
        [InlineKeyboardButton("⏭ Done editing", callback_data="done_edit_images")],
        [cancel_button()],
    ])
    try:
        await q.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=kb)
    except BadRequest:
        pass
    return POST_IMAGES


async def done_edit_images_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    q = update.callback_query
    await q.answer()
    return await enter_preview(update, context)


async def edit_text_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    q = update.callback_query
    await q.answer()
    text = (_step_head(2, "Edit text") +
            "📝 <b>Send the new text</b> for your post.\n"
            "<i>Formatting and custom emoji are kept.</i>")
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("⏭ Skip", callback_data="skip_text_edit")],
        [cancel_button()],
    ])
    try:
        await q.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=kb)
    except BadRequest:
        pass
    return POST_TEXT


async def skip_text_edit_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    q = update.callback_query
    await q.answer()
    return await enter_preview(update, context)


async def edit_buttons_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    q = update.callback_query
    await q.answer()
    return await enter_buttons_menu(update, context)


async def edit_button_menu_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    q = update.callback_query
    await q.answer()
    buttons = context.user_data["draft"]["buttons"]
    if not buttons:
        await q.answer("No buttons yet.", show_alert=True)
        return POST_BUTTONS_MENU
    rows = []
    for i, b in enumerate(buttons):
        rows.append([InlineKeyboardButton(
            f"{i + 1}. {b['label']} → {b['url'][:40]}",
            callback_data=f"noop"
        )])
    rows.append([back_button("back_to_buttons", "🔙 Back")])
    kb = InlineKeyboardMarkup(rows)
    await q.edit_message_text("Select a button to edit (label only):", reply_markup=kb)
    # Use a simple approach: ask user to type the button index and new label
    text = "Type the button number and new label separated by a colon\\.\nExample: `1: New Label`"
    await q.message.reply_text(text, parse_mode=ParseMode.MARKDOWN_V2)
    return POST_BUTTONS_MENU


async def btn_layout_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    q = update.callback_query
    await q.answer()
    context.user_data["draft"]["layout"] = 2 if q.data.endswith("_2") else 1
    return await enter_buttons_menu(update, context)


async def color_all_menu_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    q = update.callback_query
    await q.answer()
    kb = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🔵 Blue", callback_data="all_color_primary"),
            InlineKeyboardButton("🟢 Green", callback_data="all_color_success"),
        ],
        [
            InlineKeyboardButton("🔴 Red", callback_data="all_color_danger"),
            InlineKeyboardButton("⚪ Default", callback_data="all_color_default"),
        ],
        [back_button("back_to_buttons", "🔙 Back")],
    ])
    try:
        await q.edit_message_text("🎨 Choose one colour to apply to ALL buttons:", reply_markup=kb)
    except BadRequest:
        pass
    return POST_BUTTONS_MENU


async def color_all_apply_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    q = update.callback_query
    key = q.data.replace("all_color_", "")
    style = BUTTON_COLORS.get(key, BUTTON_COLORS["default"])[1]
    for b in context.user_data["draft"]["buttons"]:
        b["style"] = style
    await q.answer("Colour applied to all buttons ✅")
    return await enter_buttons_menu(update, context)


async def delete_button_menu_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    q = update.callback_query
    await q.answer()
    buttons = context.user_data["draft"]["buttons"]
    if not buttons:
        await q.answer("No buttons to delete.", show_alert=True)
        return POST_BUTTONS_MENU
    rows = []
    for i, b in enumerate(buttons):
        rows.append([InlineKeyboardButton(
            f"🗑 {i + 1}. {b['label']}",
            callback_data=f"delete_btn_{i}"
        )])
    rows.append([back_button("back_to_buttons", "🔙 Back")])
    kb = InlineKeyboardMarkup(rows)
    try:
        await q.edit_message_text("Select a button to delete:", reply_markup=kb)
    except BadRequest:
        pass
    return POST_BUTTONS_MENU


async def delete_btn_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    q = update.callback_query
    await q.answer()
    idx = int(q.data.split("_")[-1])
    buttons = context.user_data["draft"]["buttons"]
    if 0 <= idx < len(buttons):
        buttons.pop(idx)
    return await enter_buttons_menu(update, context)


# ---------------------------------------------------------------------------
# Destination selection & publish
# ---------------------------------------------------------------------------
async def go_destination_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    q = update.callback_query
    await q.answer()
    user = update.effective_user
    chans = get_user_channels(user.id)
    grps = get_user_groups(user.id)
    if not chans and not grps:
        await q.edit_message_text(
            "❌ You have no channels or groups connected yet. "
            "Go to *My Channels* / *My Groups* and add one first.",
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("📢 Add Channel", callback_data="add_channel")],
                [InlineKeyboardButton("👥 Add Group", callback_data="add_group")],
                [back_button("main_menu")],
            ]),
        )
        return ConversationHandler.END

    # Initialize selected destinations set
    context.user_data["draft"]["selected"] = set()
    return await render_destination_menu(update, context)


async def render_destination_menu(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    q = update.callback_query
    if q:
        await q.answer()
    user = update.effective_user
    chans = get_user_channels(user.id)
    grps = get_user_groups(user.id)
    selected: Set[str] = context.user_data["draft"].get("selected", set())

    rows = []
    for c in chans:
        key = f"c_{c['channel_id']}"
        title = c["channel_title"] or f"ID {c['channel_id']}"
        mark = "✅ " if key in selected else ""
        rows.append([InlineKeyboardButton(
            f"{mark}📢 {title}", callback_data=f"toggle_dest_{key}"
        )])
    for g in grps:
        key = f"g_{g['group_id']}"
        title = g["group_title"] or f"ID {g['group_id']}"
        mark = "✅ " if key in selected else ""
        rows.append([InlineKeyboardButton(
            f"{mark}👥 {title}", callback_data=f"toggle_dest_{key}"
        )])
    rows.append([
        InlineKeyboardButton("✅ Publish now", callback_data="publish_now"),
        InlineKeyboardButton("🔙 Back", callback_data="back_to_preview"),
    ])
    rows.append([cancel_button()])
    kb = InlineKeyboardMarkup(rows)
    text = (
        _step_head(7, "Destination") +
        "🎯 <b>Where should it go?</b>\n"
        f"<blockquote>Selected › <b>{len(selected)}</b> of {len(chans) + len(grps)}</blockquote>\n"
        "<i>Tap destinations to toggle them, then tap Publish now.</i>"
    )
    try:
        await q.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=kb)
    except BadRequest:
        await q.message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=kb)
    return POST_DESTINATION


async def toggle_dest_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    q = update.callback_query
    await q.answer()
    key = q.data.replace("toggle_dest_", "")
    selected: Set[str] = context.user_data["draft"].setdefault("selected", set())
    if key in selected:
        selected.discard(key)
    else:
        selected.add(key)
    return await render_destination_menu(update, context)


async def back_to_preview_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    q = update.callback_query
    await q.answer()
    return await enter_preview(update, context)


async def publish_now_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    q = update.callback_query
    await q.answer("Publishing...", show_alert=False)
    user = update.effective_user
    draft = context.user_data["draft"]
    selected: Set[str] = draft.get("selected", set())
    if not selected:
        await q.answer("Select at least one destination.", show_alert=True)
        return POST_DESTINATION

    images = draft["images"]
    text = draft["text"]
    entities = json_to_entities(draft["entities"])
    apply_button_layout(draft)
    buttons = draft["buttons"]

    # Persist post
    post_id = save_post(
        user_id=user.id,
        text=text or "",
        entities=draft["entities"],
        images=images,
        buttons=buttons,
    )

    # Loading message
    status_msg = await q.message.reply_text(
        f"📤 Publishing post #{post_id} to {len(selected)} destination(s)..."
    )

    # Publish to each destination
    success: List[str] = []
    failures: List[Tuple[str, str]] = []
    for key in selected:
        kind, dest_id_str = key.split("_", 1)
        dest_id = int(dest_id_str)
        if kind == "c":
            with db_conn() as conn:
                row = conn.execute(
                    "SELECT * FROM channels WHERE user_id = ? AND channel_id = ?",
                    (user.id, dest_id),
                ).fetchone()
            dest_type = "channel"
            dest_name = row["channel_title"] if row else f"channel {dest_id}"
        else:
            with db_conn() as conn:
                row = conn.execute(
                    "SELECT * FROM groups WHERE user_id = ? AND group_id = ?",
                    (user.id, dest_id),
                ).fetchone()
            dest_type = "group"
            dest_name = row["group_title"] if row else f"group {dest_id}"

        ok, err = await publish_post_to_destination(
            context=context,
            user_id=user.id,
            post_id=post_id,
            text=text, entities=entities, images=images, buttons=buttons,
            dest_id=dest_id, dest_type=dest_type, dest_name=dest_name,
        )
        if ok:
            success.append(dest_name)
            log_publishing(post_id, user.id, dest_id, dest_type, dest_name, "success", None)
        else:
            failures.append((dest_name, err or "Unknown error"))
            log_publishing(post_id, user.id, dest_id, dest_type, dest_name, "failed",
                           err or "Unknown error")

    update_post_status(post_id, "published" if success else "failed")
    log_activity(user.id, "Post published", f"Post #{post_id}: {len(success)} ok, {len(failures)} failed", "📤")

    # Build report
    report_lines = [f"📋 *Publishing Report — Post #{post_id}*", ""]
    if success:
        report_lines.append(f"✅ *Success ({len(success)}):*")
        for n in success:
            report_lines.append(f"  • {n}")
    if failures:
        report_lines.append("")
        report_lines.append(f"❌ *Failed ({len(failures)}):*")
        for n, e in failures:
            report_lines.append(f"  • {n} — {e}")
    report_lines.append("")
    report_lines.append(f"Total: {len(success)} succeeded, {len(failures)} failed.")

    await status_msg.edit_text(
        "\n".join(report_lines).replace("*", ""),
    )

    # Notification to user
    if success:
        await notify_user(
            context, user.id,
            "✅ Post published",
            f"Post #{post_id} was published to {len(success)} destination(s).",
        )
    if failures:
        await notify_user(
            context, user.id,
            "❌ Publishing failed",
            f"Post #{post_id} failed in {len(failures)} destination(s). "
            "See the report for details.",
        )

    # Notification to admins
    await notify_admins(
        context,
        "📤 Post published",
        f"User {user.full_name} (ID `{user.id}`) published post #{post_id} "
        f"to {len(success)} destinations, {len(failures)} failures.",
    )

    add_notification(
        user.id, "post_published", "Post published",
        f"Post #{post_id}: {len(success)} ok, {len(failures)} failed.",
    )

    # Clear draft
    context.user_data.clear()

    await q.message.reply_text(
        "What would you like to do next?",
        reply_markup=bottom_menu_keyboard(is_admin(user.id)),
    )
    return ConversationHandler.END


# ---------------------------------------------------------------------------
# My posts
# ---------------------------------------------------------------------------
async def my_posts_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    await q.answer()
    user = update.effective_user
    posts = get_user_posts(user.id, limit=20, offset=0)
    if not posts:
        text = (_ui_title("📋", "MY POSTS") +
                "<blockquote><i>You haven't created any posts yet.</i></blockquote>\n\n"
                "✍️ <i>Tap Create Post in the menu to make your first one.</i>")
        await _ui_show(q, text, InlineKeyboardMarkup([[back_button("main_menu")]]))
        return
    rows = []
    for p in posts[:20]:
        snippet = " ".join((p["text"] or "(no text)").split())[:28]
        rows.append([InlineKeyboardButton(
            f"{_POST_ICON.get(p['status'], '•')} #{p['id']} · {p['created_at'][5:10]} · {snippet}",
            callback_data=f"view_post_{p['id']}",
        )])
    rows.append([back_button("main_menu")])
    text = (_ui_title("📋", "MY POSTS") +
            f"Showing <b>{len(posts)}</b> latest · <i>newest first</i>\n\n"
            "👇 <i>Tap a post to see its details.</i>")
    await _ui_show(q, text, InlineKeyboardMarkup(rows))


async def view_post_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    await q.answer()
    user = update.effective_user
    post_id = int(q.data.split("_")[-1])
    with db_conn() as conn:
        post = conn.execute(
            "SELECT * FROM posts WHERE id = ? AND user_id = ?",
            (post_id, user.id),
        ).fetchone()
        n_img = conn.execute("SELECT COUNT(*) FROM post_images WHERE post_id = ?", (post_id,)).fetchone()[0]
        n_btn = conn.execute("SELECT COUNT(*) FROM inline_buttons WHERE post_id = ?", (post_id,)).fetchone()[0]
    if not post:
        await q.answer("Post not found.", show_alert=True)
        return
    body = _html.escape(post["text"][:600]) + ("…" if len(post["text"] or "") > 600 else "") if post["text"] else "<i>(no text)</i>"
    text = (
        _ui_title("📋", f"POST #{post['id']}") +
        "<blockquote>"
        f"{_POST_ICON.get(post['status'], '•')} Status › <b>{_html.escape(post['status'].capitalize())}</b>\n"
        f"📅 Created › {_ui_ts(post['created_at'])}\n"
        f"🖼 Images › {n_img}\n"
        f"🔗 Buttons › {n_btn}"
        "</blockquote>\n"
        "📝 <b>Text</b>\n"
        f"<blockquote expandable>{body}</blockquote>"
    )
    await _ui_show(q, text, InlineKeyboardMarkup([[back_button("my_posts")]]))


# ---------------------------------------------------------------------------
# Admin panel
# ---------------------------------------------------------------------------
def admin_panel_keyboard() -> InlineKeyboardMarkup:
    B = InlineKeyboardButton
    rows = [
        [B("📊 Dashboard", callback_data="admin_dashboard"), B("📈 Statistics", callback_data="admin_bot_stats")],
        [B("👥 Users", callback_data="admin_users"), B("👮 Admins", callback_data="admin_manage")],
        [B("📢 Channels", callback_data="admin_channels"), B("👥 Groups", callback_data="admin_groups")],
        [B("📝 Posts", callback_data="admin_posts"), B("📋 Logs", callback_data="admin_logs")],
        [B("📣 Broadcast", callback_data="bc_open"), B("🔔 Notify", callback_data="admin_notify_start")],
        [B("🚫 Ban User", callback_data="admin_ban_start"), B("✅ Unban User", callback_data="admin_unban_start")],
        [B("🎛 Menu Buttons", callback_data="admin_menu_buttons"), B("🎨 Colours", callback_data="admin_allcolor")],
        [B("🔗 Join Buttons", callback_data="admin_join_buttons"), B("🌐 Language", callback_data="admin_lang")],
        [B("⚙️ Settings", callback_data="admin_settings"), B("🛠 Maintenance", callback_data="admin_maint")],
        [B("📁 Backup / Restore", callback_data="admin_backup")],
        [back_button("main_menu")],
    ]
    return InlineKeyboardMarkup(rows)


# Inline buttons are exactly as wide as the message bubble. A line of invisible characters
# stretches the bubble, so the buttons fill the full chat width. Lower/raise the number to tune.
WIDE_PAD = "\u3164" * 20


def admin_panel_text(name: str = "") -> str:
    with db_conn() as conn:
        users = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        posts = conn.execute("SELECT COUNT(*) FROM posts").fetchone()[0]
    force = mb_get_setting("force_sub", "0") == "1"
    return _widen_quotes(
        "<blockquote>🔧 <b>ADMIN PANEL</b></blockquote>\n"
        + (f"👋 Welcome, <b>{_html.escape(name)}</b>.\n\n" if name else "\n")
        + "<blockquote>"
        f"👥 Users › <b>{users}</b>  ·  📝 Posts › <b>{posts}</b>\n"
        f"🛠 Maintenance › {'<b>ON</b> 🔴' if mt_on() else '<b>OFF</b> 🟢'}\n"
        f"🔔 Force Join › {'<b>ON</b> ✅' if force else '<b>OFF</b> ⏸'}"
        "</blockquote>\n"
        "👇 <i>Choose an action below.</i>\n"
        + WIDE_PAD
    )


async def admin_panel_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    await q.answer()
    user = update.effective_user
    if not is_admin(user.id):
        await q.answer("⛔ Access denied. Admins only.", show_alert=True)
        return
    try:
        await q.edit_message_text(
            admin_panel_text(user.first_name or ""), parse_mode=ParseMode.HTML,
            reply_markup=admin_panel_keyboard(),
        )
    except BadRequest as e:
        if "not modified" not in str(e).lower():
            await q.message.reply_text(admin_panel_text(user.first_name or ""), parse_mode=ParseMode.HTML,
                                       reply_markup=admin_panel_keyboard())


def _dash_view(context: ContextTypes.DEFAULT_TYPE) -> Tuple[str, InlineKeyboardMarkup]:
    from datetime import timedelta
    now = datetime.utcnow()
    week = (now - timedelta(days=7)).isoformat()
    today = now.strftime("%Y-%m-%d")
    with db_conn() as conn:
        users = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        active = conn.execute("SELECT COUNT(*) FROM users WHERE last_activity >= ?", (week,)).fetchone()[0]
        new_today = conn.execute("SELECT COUNT(*) FROM users WHERE joined_at LIKE ?", (today + "%",)).fetchone()[0]
        blocked = conn.execute(
            "SELECT COUNT(*) FROM users WHERE is_banned=1 OR user_id IN (SELECT user_id FROM banned_users)").fetchone()[0]
        admin_ids = {r[0] for r in conn.execute("SELECT user_id FROM admins").fetchall()} | ADMIN_IDS
        posts = conn.execute("SELECT COUNT(*) FROM posts").fetchone()[0]
        published = conn.execute("SELECT COUNT(*) FROM posts WHERE status='published'").fetchone()[0]
        chans = conn.execute("SELECT COUNT(*) FROM channels").fetchone()[0]
        grps = conn.execute("SELECT COUNT(*) FROM groups").fetchone()[0]
    pct = f"{active * 100 / users:.0f}%" if users else "0%"
    force = mb_get_setting("force_sub", "0") == "1"
    up = int(_t2.time() - _START_TS)
    d, r = divmod(up, 86400)
    h, r = divmod(r, 3600)
    uptime = f"{d}d {h}h {r // 60}m"
    uname = getattr(context.bot, "username", None)
    brand = f"@{_e(uname)}" if uname else _e(context.bot.first_name or "Bot")
    text = (
        "<blockquote>📊 <b>ADMIN DASHBOARD</b></blockquote>\n"
        f"🤖 {brand}  ·  🕒 <i>{now.strftime('%Y-%m-%d %H:%M:%S')} UTC</i>\n\n"
        "👥 <b>Users</b>\n"
        "<blockquote>"
        f"Total › {users}\n"
        f"🟢 Active (7d) › {active}  ·  {pct}\n"
        f"🆕 New today › {new_today}\n"
        f"🚫 Blocked › {blocked}\n"
        f"👮 Admins › {len(admin_ids)}"
        "</blockquote>\n"
        "🔄 <b>Activity</b>\n"
        "<blockquote>"
        f"Total posts › {posts}  ·  ✅ {published} published\n"
        f"📢 Channels › {chans}  ·  👥 Groups › {grps}"
        "</blockquote>\n\n"
        "🛡 <b>System</b>\n"
        "<blockquote>"
        f"🔔 Force Join › {'<b>ON</b> ✅' if force else '<b>OFF</b> ⏸'}\n"
        f"🛠 Maintenance › {'<b>ON</b> 🔴' if mt_on() else '<b>OFF</b> 🟢'}\n"
        f"⏱ Uptime › <b>{uptime}</b>"
        "</blockquote>"
    )
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("📈 Statistics", callback_data="admin_bot_stats", api_kwargs={"style": "primary"}),
         InlineKeyboardButton("👥 Manage Users", callback_data="admin_users", api_kwargs={"style": "primary"})],
        [InlineKeyboardButton("🔄 Refresh", callback_data="admin_dashboard", api_kwargs={"style": "success"}),
         InlineKeyboardButton("⚙️ Settings", callback_data="admin_settings", api_kwargs={"style": "primary"})],
        [InlineKeyboardButton("↩️ Back to Admin Panel", callback_data="admin_panel", api_kwargs={"style": "primary"})],
    ])
    return text, kb


async def admin_dashboard_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    if not is_admin(update.effective_user.id):
        await q.answer("⛔ Access denied. Admins only.", show_alert=True)
        return
    await q.answer("🔄 Refreshed")
    await _mb_show(q, *_dash_view(context))


async def admin_search_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    q = update.callback_query
    await q.answer()
    if not is_admin(update.effective_user.id):
        await q.answer("⛔ Access denied.", show_alert=True)
        return ConversationHandler.END
    await q.edit_message_text(
        "🔍 *Search User*\n\nSend the Telegram user ID:",
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=InlineKeyboardMarkup([[back_button("admin_users")]]),
    )
    return ADMIN_SEARCH_WAIT


async def admin_search_received(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    msg = update.effective_message
    text = (msg.text or "").strip()
    if not text.lstrip("-").isdigit():
        await msg.reply_text(
            "❌ Please send a numeric user ID.",
            reply_markup=InlineKeyboardMarkup([[back_button("admin_panel")]]),
        )
        return ADMIN_SEARCH_WAIT
    uid = int(text)
    with db_conn() as conn:
        row = conn.execute("SELECT * FROM users WHERE user_id = ?", (uid,)).fetchone()
        banned = conn.execute(
            "SELECT * FROM banned_users WHERE user_id = ?", (uid,)
        ).fetchone()
        channels = conn.execute(
            "SELECT COUNT(*) AS c FROM channels WHERE user_id = ?", (uid,)
        ).fetchone()["c"]
        groups = conn.execute(
            "SELECT COUNT(*) AS c FROM groups WHERE user_id = ?", (uid,)
        ).fetchone()["c"]
        posts = conn.execute(
            "SELECT COUNT(*) AS c FROM posts WHERE user_id = ?", (uid,)
        ).fetchone()["c"]
    if not row:
        await msg.reply_text(
            f"❌ User `{uid}` not found.",
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=InlineKeyboardMarkup([[back_button("admin_users")]]),
        )
        return ConversationHandler.END
    lines = [
        f"👤 *User {uid}*", "",
        f"Name: {md_safe(row['first_name'] or '—')}",
        f"Username: @{md_safe(row['username'] or '—')}",
        f"Joined: {row['joined_at']}",
        f"Banned: {'Yes' if banned else 'No'}",
        f"Posts: {posts}",
        f"Channels: {channels}",
        f"Groups: {groups}",
    ]
    kb_rows = []
    if banned:
        kb_rows.append([InlineKeyboardButton("✅ Unban", callback_data=f"admin_quick_unban_{uid}")])
    else:
        kb_rows.append([InlineKeyboardButton("🚫 Ban", callback_data=f"admin_quick_ban_{uid}")])
    kb_rows.append([back_button("admin_users")])
    await msg.reply_text(
        "\n".join(lines), parse_mode=ParseMode.MARKDOWN,
        reply_markup=InlineKeyboardMarkup(kb_rows),
    )
    return ConversationHandler.END


async def admin_quick_ban(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    await q.answer()
    if not is_admin(update.effective_user.id):
        await q.answer("Access denied.", show_alert=True)
        return
    uid = int(q.data.split("_")[-1])
    ban_user(uid, "banned by admin")
    log_activity(update.effective_user.id, "User banned", f"user {uid}", "🚫")
    await q.edit_message_text(
        f"🚫 User {uid} banned.",
        reply_markup=InlineKeyboardMarkup([[back_button("admin_users")]]),
    )


async def admin_quick_unban(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    await q.answer()
    if not is_admin(update.effective_user.id):
        await q.answer("Access denied.", show_alert=True)
        return
    uid = int(q.data.split("_")[-1])
    unban_user(uid)
    log_activity(update.effective_user.id, "User unbanned", f"user {uid}", "✅")
    await q.edit_message_text(
        f"✅ User {uid} unbanned.",
        reply_markup=InlineKeyboardMarkup([[back_button("admin_users")]]),
    )


async def admin_channels_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    await q.answer()
    if not is_admin(update.effective_user.id):
        await q.answer("Access denied.", show_alert=True)
        return
    with db_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM channels ORDER BY added_at DESC LIMIT 50"
        ).fetchall()
    lines = [f"📢 *All Channels* ({len(rows)})", ""]
    for r in rows:
        lines.append(f"• {md_safe(r['channel_title'])} (`{r['channel_id']}`) — by `{r['user_id']}`")
    kb = InlineKeyboardMarkup([[back_button("admin_panel")]])
    try:
        await q.edit_message_text(
            "\n".join(lines), parse_mode=ParseMode.MARKDOWN, reply_markup=kb,
            disable_web_page_preview=True,
        )
    except BadRequest:
        pass


async def admin_groups_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    await q.answer()
    if not is_admin(update.effective_user.id):
        await q.answer("Access denied.", show_alert=True)
        return
    with db_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM groups ORDER BY added_at DESC LIMIT 50"
        ).fetchall()
    lines = [f"👥 *All Groups* ({len(rows)})", ""]
    for r in rows:
        lines.append(f"• {md_safe(r['group_title'])} (`{r['group_id']}`) — by `{r['user_id']}`")
    kb = InlineKeyboardMarkup([[back_button("admin_panel")]])
    try:
        await q.edit_message_text(
            "\n".join(lines), parse_mode=ParseMode.MARKDOWN, reply_markup=kb,
            disable_web_page_preview=True,
        )
    except BadRequest:
        pass


async def admin_posts_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    await q.answer()
    if not is_admin(update.effective_user.id):
        await q.answer("Access denied.", show_alert=True)
        return
    with db_conn() as conn:
        rows = conn.execute(
            "SELECT id, user_id, status, created_at FROM posts ORDER BY created_at DESC LIMIT 30"
        ).fetchall()
    lines = [f"📝 *All Posts* ({len(rows)} latest)", ""]
    for r in rows:
        lines.append(f"• #{r['id']} by `{r['user_id']}` — {r['status']} — {r['created_at'][:16]}")
    kb = InlineKeyboardMarkup([[back_button("admin_panel")]])
    try:
        await q.edit_message_text(
            "\n".join(lines), parse_mode=ParseMode.MARKDOWN, reply_markup=kb,
            disable_web_page_preview=True,
        )
    except BadRequest:
        pass


async def admin_broadcast_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    q = update.callback_query
    await q.answer()
    if not is_admin(update.effective_user.id):
        await q.answer("Access denied.", show_alert=True)
        return ConversationHandler.END
    await q.edit_message_text(
        "📣 *Broadcast Message*\n\nSend the message you want to broadcast to all users\\.",
        parse_mode=ParseMode.MARKDOWN_V2,
        reply_markup=InlineKeyboardMarkup([[back_button("admin_panel")]]),
    )
    return ADMIN_BROADCAST_WAIT


async def admin_broadcast_received(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    msg = update.effective_message
    admin = update.effective_user
    text = msg.text or msg.caption
    entities = msg.entities or msg.caption_entities
    if not text:
        await msg.reply_text("❌ Send a text message.")
        return ADMIN_BROADCAST_WAIT
    user_ids = get_all_user_ids(include_banned=False)
    sent = 0
    failed = 0
    status = await msg.reply_text(
        f"📤 Broadcasting to {len(user_ids)} users... (0/{len(user_ids)})"
    )
    for uid in user_ids:
        try:
            await context.bot.send_message(
                chat_id=uid, text=text, entities=entities,
                parse_mode=None if entities else None,
                disable_web_page_preview=True,
            )
            sent += 1
            add_notification(uid, "broadcast", "📣 Broadcast", text[:200])
        except (Forbidden, BadRequest, NetworkError) as e:
            failed += 1
            logger.warning("Broadcast failed for %s: %s", uid, e)
        if (sent + failed) % 10 == 0:
            try:
                await status.edit_text(
                    f"📤 Broadcasting... {sent + failed}/{len(user_ids)} (sent: {sent})"
                )
            except BadRequest:
                pass
        await asyncio.sleep(0.05)  # avoid flood
    await status.edit_text(
        f"✅ Broadcast complete.\nSent: {sent}\nFailed: {failed}\nTotal: {len(user_ids)}"
    )
    add_notification(
        admin.id, "broadcast_sent", "Broadcast sent",
        f"Admin {admin.id} broadcast to {sent} users, {failed} failed.",
    )
    await msg.reply_text(
        "Back to admin panel.",
        reply_markup=admin_panel_keyboard(),
    )
    return ConversationHandler.END


async def admin_notify_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    q = update.callback_query
    await q.answer()
    if not is_admin(update.effective_user.id):
        await q.answer("Access denied.", show_alert=True)
        return ConversationHandler.END
    await q.edit_message_text(
        "🔔 *Send Notification*\n\nSend the notification text:",
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=InlineKeyboardMarkup([[back_button("admin_panel")]]),
    )
    return ADMIN_NOTIFY_WAIT


async def admin_notify_received(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    msg = update.effective_message
    admin = update.effective_user
    text = msg.text or ""
    if not text:
        await msg.reply_text("❌ Send text.")
        return ADMIN_NOTIFY_WAIT
    user_ids = get_all_user_ids(include_banned=False)
    sent = 0
    for uid in user_ids:
        ok = await notify_user(context, uid, "🔔 Notification from admin", text)
        if ok:
            sent += 1
            add_notification(uid, "admin_notify", "Admin notification", text[:200])
    await msg.reply_text(
        f"✅ Notification sent to {sent} users.",
        reply_markup=admin_panel_keyboard(),
    )
    add_notification(
        admin.id, "admin_notify_sent", "Notification sent",
        f"Admin {admin.id} notified {sent} users.",
    )
    return ConversationHandler.END


async def admin_ban_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    q = update.callback_query
    await q.answer()
    if not is_admin(update.effective_user.id):
        await q.answer("Access denied.", show_alert=True)
        return ConversationHandler.END
    await q.edit_message_text(
        "🚫 *Ban User*\n\nSend the Telegram user ID to ban:",
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=InlineKeyboardMarkup([[back_button("admin_panel")]]),
    )
    return ADMIN_BAN_WAIT


async def admin_ban_received(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    msg = update.effective_message
    text = (msg.text or "").strip()
    if not text.lstrip("-").isdigit():
        await msg.reply_text("❌ Send a numeric user ID.")
        return ADMIN_BAN_WAIT
    uid = int(text)
    if uid in ADMIN_IDS or is_admin(uid) or uid == update.effective_user.id:
        await msg.reply_text("⛔ You cannot ban an owner/admin or yourself.")
        return ADMIN_BAN_WAIT
    ban_user(uid, "banned by admin")
    log_activity(update.effective_user.id, "User banned", f"user {uid}", "🚫")
    await notify_user(context, uid, "🚫 Banned",
                     "You have been banned from using this bot.")
    await msg.reply_text(
        f"🚫 User {uid} banned.",
        reply_markup=admin_panel_keyboard(),
    )
    return ConversationHandler.END


async def admin_unban_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    q = update.callback_query
    await q.answer()
    if not is_admin(update.effective_user.id):
        await q.answer("Access denied.", show_alert=True)
        return ConversationHandler.END
    await q.edit_message_text(
        "✅ *Unban User*\n\nSend the Telegram user ID to unban:",
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=InlineKeyboardMarkup([[back_button("admin_panel")]]),
    )
    return ADMIN_UNBAN_WAIT


async def admin_unban_received(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    msg = update.effective_message
    text = (msg.text or "").strip()
    if not text.lstrip("-").isdigit():
        await msg.reply_text("❌ Send a numeric user ID.")
        return ADMIN_UNBAN_WAIT
    uid = int(text)
    unban_user(uid)
    log_activity(update.effective_user.id, "User unbanned", f"user {uid}", "✅")
    await notify_user(context, uid, "✅ Unbanned",
                     "You have been unbanned. You can use the bot again.")
    await msg.reply_text(
        f"✅ User {uid} unbanned.",
        reply_markup=admin_panel_keyboard(),
    )
    return ConversationHandler.END


def _bst_view() -> Tuple[str, InlineKeyboardMarkup]:
    from datetime import timedelta
    now = datetime.utcnow()
    week = (now - timedelta(days=7)).isoformat()
    today = now.strftime("%Y-%m-%d")
    with db_conn() as conn:
        users = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        active = conn.execute("SELECT COUNT(*) FROM users WHERE last_activity >= ?", (week,)).fetchone()[0]
        new_today = conn.execute("SELECT COUNT(*) FROM users WHERE joined_at LIKE ?", (today + "%",)).fetchone()[0]
        blocked = conn.execute(
            "SELECT COUNT(*) FROM users WHERE is_banned=1 OR user_id IN (SELECT user_id FROM banned_users)").fetchone()[0]
        posts = conn.execute("SELECT COUNT(*) FROM posts").fetchone()[0]
        by_status = conn.execute("SELECT status, COUNT(*) AS c FROM posts GROUP BY status ORDER BY c DESC").fetchall()
        top = conn.execute(
            "SELECT user_id, first_name, username, posts_count FROM users WHERE posts_count > 0 "
            "ORDER BY posts_count DESC, user_id LIMIT 5").fetchall()
    pct = f"{active * 100 / users:.0f}%" if users else "0%"
    per_user = f"{posts / users:.1f}" if users else "0.0"
    icons = {"published": "✅", "failed": "❌", "draft": "📝"}
    if by_status:
        status_txt = "\n".join(f"{icons.get(r['status'], '•')} {_e(str(r['status']).capitalize())} › {r['c']}" for r in by_status)
    else:
        status_txt = "<i>No posts recorded yet.</i>"
    if top:
        medals = ["🥇", "🥈", "🥉", "4.", "5."]
        top_txt = "\n".join(
            f"{medals[i]} {_e((r['first_name'] or r['username'] or str(r['user_id'])).strip())} › {r['posts_count']}"
            for i, r in enumerate(top))
    else:
        top_txt = "<i>No activity yet.</i>"
    text = (
        "<blockquote>📈 <b>BOT STATISTICS</b></blockquote>\n"
        f"🕒 <i>{now.strftime('%Y-%m-%d %H:%M:%S')} UTC</i>\n\n"
        "📊 <b>Overview</b>\n"
        "<blockquote>"
        f"👥 Users › {users}\n"
        f"🟢 Active (7d) › {active}  ·  {pct}\n"
        f"🆕 New today › {new_today}\n"
        f"🚫 Blocked › {blocked}\n"
        f"📝 Posts › {posts}  ·  {per_user} per user"
        "</blockquote>\n"
        "🗂 <b>Posts by status</b>\n"
        f"<blockquote>{status_txt}</blockquote>\n\n"
        "🏆 <b>Most active users</b>\n"
        f"<blockquote>{top_txt}</blockquote>"
    )
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("🔄 Refresh", callback_data="admin_bot_stats", api_kwargs={"style": "success"}),
         InlineKeyboardButton("📊 Dashboard", callback_data="admin_dashboard", api_kwargs={"style": "primary"})],
        [InlineKeyboardButton("↩️ Back to Admin Panel", callback_data="admin_panel", api_kwargs={"style": "primary"})],
    ])
    return text, kb


async def admin_bot_stats_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    if not is_admin(update.effective_user.id):
        await q.answer("⛔ Access denied. Admins only.", show_alert=True)
        return
    await q.answer("🔄 Refreshed")
    await _mb_show(q, *_bst_view())


# ---------------------------------------------------------------------------
# Fallback: text in menu (used outside conversation)
# ---------------------------------------------------------------------------
async def text_fallback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    if not user:
        return
    if is_banned(user.id):
        await update.effective_message.reply_text(L_text("blocked"))
        return
    upsert_user(user)
    await update.effective_message.reply_text(
        L_text("unknown_text"),
        reply_markup=bottom_menu_keyboard(is_admin(user.id)),
    )


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    logger.error("Unhandled exception: %s", context.error, exc_info=context.error)
    try:
        chat = update.effective_chat if isinstance(update, Update) else None
        if (isinstance(update, Update) and update.effective_message
                and chat is not None and chat.type == ChatType.PRIVATE):
            uid = update.effective_user.id if update.effective_user else 0
            extra = ""
            try:
                if is_admin(uid):
                    extra = f"\n\n<code>{_html.escape(str(context.error)[:300])}</code>"
            except Exception:  # noqa: BLE001
                pass
            await update.effective_message.reply_text(
                "⚠️ An error occurred. Please try again later." + extra,
                parse_mode=ParseMode.HTML,
            )
    except Exception:  # noqa: BLE001
        pass


# ---------------------------------------------------------------------------
# ChatType alias (kept here for clarity; python-telegram-bot >= 21 has it)
# ---------------------------------------------------------------------------
# ChatType is imported from telegram.constants above.


# ---------------------------------------------------------------------------
# Application setup
# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# Bottom menu — fully managed from  Admin Panel › 🎛 Menu Buttons
# (persistent reply keyboard, coloured with Bot API 9.4 `style`)
# ---------------------------------------------------------------------------
import html as _html

REQ_CHANNEL, REQ_GROUP = 1, 2
PICKERS_ENABLED = True  # switched off automatically if Telegram rejects the picker buttons

# action key -> (default label, callback_data, kind, default style, full width)
#   kind: "cb" opens an existing screen | "pick_channel"/"pick_group" = Telegram chat picker
MENU_ACTIONS: Dict[str, Tuple[str, Optional[str], str, str, int]] = {
    "create_post": ("✍️ Create Post", "create_post", "cb", "success", 1),
    "my_channels": ("📢 My Channels", "my_channels", "cb", "primary", 0),
    "my_groups": ("👥 My Groups", "my_groups", "cb", "primary", 0),
    "pick_channel": ("🛡 Admin Channel", None, "pick_channel", "primary", 0),
    "pick_group": ("🛡 Admin Group", None, "pick_group", "primary", 0),
    "my_posts": ("📋 My Posts", "my_posts", "cb", "primary", 0),
    "stats": ("📊 Statistics", "stats", "cb", "primary", 0),
    "settings": ("⚙️ Settings", "settings", "cb", "primary", 0),
    "support": ("🆘 Support", "support", "cb", "primary", 0),
    "admin_panel": ("🔧 Admin Panel", "admin_panel", "cb", "danger", 1),
}
MENU_STYLE_DOT = {"primary": "🔵", "success": "🟢", "danger": "🔴"}
MENU_STYLE_NAME = {"primary": "Blue", "success": "Green", "danger": "Red"}
_MB_LABELS: Dict[str, Dict[str, Any]] = {}  # label -> row (cache of visible buttons)


def mb_init() -> None:
    """Create the menu-button tables and seed the default buttons once."""
    with db_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS menu_buttons (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                action TEXT NOT NULL,
                label TEXT NOT NULL,
                style TEXT DEFAULT 'primary',
                enabled INTEGER DEFAULT 1,
                full INTEGER DEFAULT 0,
                position INTEGER DEFAULT 0,
                deleted INTEGER DEFAULT 0,
                payload TEXT
            );
            CREATE TABLE IF NOT EXISTS app_settings (
                key TEXT PRIMARY KEY,
                value TEXT
            );
            """
        )
        # One-time fix: keep the bottom menu open after a button tap (no phone keyboard pop-up)
        if not conn.execute("SELECT 1 FROM app_settings WHERE key='kb_onetime_fix_v1'").fetchone():
            conn.execute("INSERT OR REPLACE INTO app_settings (key,value) VALUES ('kb_onetime','0')")
            conn.execute("INSERT OR REPLACE INTO app_settings (key,value) VALUES ('kb_persistent','1')")
            conn.execute("INSERT OR REPLACE INTO app_settings (key,value) VALUES ('kb_onetime_fix_v1','1')")
        if conn.execute("SELECT COUNT(*) FROM menu_buttons").fetchone()[0] == 0:
            for pos, (action, (label, _cb, _kind, style, full)) in enumerate(MENU_ACTIONS.items(), 1):
                conn.execute(
                    "INSERT INTO menu_buttons (action,label,style,enabled,full,position) VALUES (?,?,?,?,?,?)",
                    (action, label, style, 1, full, pos),
                )
    mb_refresh()
    global _THEME
    _THEME = mb_get_setting("theme", "mix")


def mb_refresh() -> None:
    _MB_LABELS.clear()
    with db_conn() as conn:
        rows = [dict(r) for r in conn.execute("SELECT * FROM menu_buttons WHERE deleted=0").fetchall()]
    for r in rows:
        _MB_LABELS[r["label"]] = r
    lang_cache_refresh()
    for r in rows:  # taps on the translated labels must work too
        for code in LANGS:
            _MB_LABELS.setdefault(lang_button_label(r, code), r)


def mb_all(include_deleted: bool = False) -> List[Dict[str, Any]]:
    q = "SELECT * FROM menu_buttons" + ("" if include_deleted else " WHERE deleted=0") + " ORDER BY position, id"
    with db_conn() as conn:
        return [dict(r) for r in conn.execute(q).fetchall()]


def mb_get(bid: int) -> Optional[Dict[str, Any]]:
    with db_conn() as conn:
        r = conn.execute("SELECT * FROM menu_buttons WHERE id=?", (bid,)).fetchone()
    return dict(r) if r else None


def mb_set(bid: int, **fields: Any) -> None:
    if not fields:
        return
    cols = ", ".join(f"{k}=?" for k in fields)
    with db_conn() as conn:
        conn.execute(f"UPDATE menu_buttons SET {cols} WHERE id=?", (*fields.values(), bid))
    mb_refresh()


def mb_renumber() -> None:
    with db_conn() as conn:
        rows = conn.execute("SELECT id FROM menu_buttons WHERE deleted=0 ORDER BY position, id").fetchall()
        for i, r in enumerate(rows, 1):
            conn.execute("UPDATE menu_buttons SET position=? WHERE id=?", (i, r["id"]))


def mb_move(bid: int, delta: int) -> None:
    mb_renumber()
    items = mb_all()
    idx = next((i for i, b in enumerate(items) if b["id"] == bid), None)
    if idx is None:
        return
    j = idx + delta
    if 0 <= j < len(items):
        with db_conn() as conn:
            conn.execute("UPDATE menu_buttons SET position=? WHERE id=?", (items[j]["position"], items[idx]["id"]))
            conn.execute("UPDATE menu_buttons SET position=? WHERE id=?", (items[idx]["position"], items[j]["id"]))
    mb_refresh()


def mb_get_setting(key: str, default: str = "") -> str:
    with db_conn() as conn:
        r = conn.execute("SELECT value FROM app_settings WHERE key=?", (key,)).fetchone()
    return r["value"] if r else default


def mb_put_setting(key: str, value: str) -> None:
    with db_conn() as conn:
        conn.execute("INSERT OR REPLACE INTO app_settings (key,value) VALUES (?,?)", (key, value))


def _rights(**kw) -> ChatAdministratorRights:
    base = dict(
        is_anonymous=False, can_manage_chat=False, can_delete_messages=False,
        can_manage_video_chats=False, can_restrict_members=False,
        can_promote_members=False, can_change_info=False, can_invite_users=False,
        can_post_stories=False, can_edit_stories=False, can_delete_stories=False,
    )
    base.update(kw)
    return ChatAdministratorRights(**base)


def _style_kwargs(style: Optional[str]) -> Optional[Dict[str, str]]:
    return {"style": style} if (style and AUTO_BUTTON_COLORS) else None


def _menu_button(b: Dict[str, Any], lang: Optional[str] = None) -> KeyboardButton:
    label = lang_button_label(b, lang) if lang else b["label"]
    action = b["action"]
    kind = MENU_ACTIONS[action][2] if action in MENU_ACTIONS else "text"
    style = _THEME if _THEME in ("primary", "success", "danger") else b.get("style")
    kw = _style_kwargs(style)
    if kind in ("pick_channel", "pick_group"):
        channel = kind == "pick_channel"
        # Telegram requires bot_administrator_rights to be a subset of user_administrator_rights.
        rights = _rights(can_manage_chat=True, can_post_messages=True) if channel else _rights(can_manage_chat=True)
        req = KeyboardButtonRequestChat(
            request_id=REQ_CHANNEL if channel else REQ_GROUP,
            chat_is_channel=channel,
            user_administrator_rights=rights,
            bot_administrator_rights=rights,
        )
        return KeyboardButton(label, request_chat=req, api_kwargs=kw)
    return KeyboardButton(label, api_kwargs=kw)


def bottom_menu_keyboard(is_admin_user: bool = False, lang: Optional[str] = None):
    """Build the user's bottom menu from the buttons the admin configured."""
    lang = lang or _cur_lang()
    rows: List[List[KeyboardButton]] = []
    pending: List[KeyboardButton] = []
    for b in mb_all():
        if not b["enabled"]:
            continue
        if b["action"] == "admin_panel" and not is_admin_user:
            continue
        if b["action"] in ("pick_channel", "pick_group") and not PICKERS_ENABLED:
            continue
        btn = _menu_button(b, lang)
        if b["full"]:
            if pending:
                rows.append(pending)
                pending = []
            rows.append([btn])
        else:
            pending.append(btn)
            if len(pending) == 2:
                rows.append(pending)
                pending = []
    if pending:
        rows.append(pending)
    if not rows:
        return ReplyKeyboardRemove()
    onetime = mb_get_setting("kb_onetime", "0") == "1"   # menu closes after a button is tapped
    return ReplyKeyboardMarkup(
        rows,
        resize_keyboard=True,
        one_time_keyboard=onetime,
        is_persistent=(mb_get_setting("kb_persistent", "1") == "1") and not onetime,
        input_field_placeholder=L_text("menu_prompt", lang)[:64],
    )


async def chat_shared_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle a chat picked with the 🛡 Admin Channel / 🛡 Admin Group buttons."""
    msg = update.effective_message
    user = update.effective_user
    shared = getattr(msg, "chat_shared", None)
    if not msg or not user or not shared:
        return
    if is_banned(user.id):
        raise ApplicationHandlerStop
    upsert_user(user)
    is_channel = shared.request_id == REQ_CHANNEL
    kind = "channel" if is_channel else "group"
    keyboard = bottom_menu_keyboard(is_admin(user.id))
    try:
        chat = await context.bot.get_chat(shared.chat_id)
        member = await context.bot.get_chat_member(chat.id, context.bot.id)
    except TelegramError as e:
        await msg.reply_text(
            f"❌ I can't access that {kind} yet: {e}\n\nAdd me as an administrator there and try again.",
            reply_markup=keyboard,
        )
        raise ApplicationHandlerStop
    if member.status != ChatMemberStatus.ADMINISTRATOR:
        await msg.reply_text(f"❌ I'm not an administrator in that {kind}. Add me as admin and try again.",
                             reply_markup=keyboard)
        raise ApplicationHandlerStop
    if is_channel and not getattr(member, "can_post_messages", False):
        await msg.reply_text("❌ I need the *Post Messages* permission in that channel.",
                             parse_mode=ParseMode.MARKDOWN, reply_markup=keyboard)
        raise ApplicationHandlerStop
    if is_channel:
        add_channel(user_id=user.id, channel_id=chat.id, title=chat.title, username=chat.username)
    else:
        add_group(user_id=user.id, group_id=chat.id, title=chat.title, username=chat.username)
    add_notification(user.id, f"{kind}_connected", f"New {kind} connected",
                     f"{kind.title()} '{chat.title}' (ID {chat.id}) connected by {user.full_name}.")
    await notify_admins(context, f"New {kind} connected",
                        f"User {user.full_name} (ID `{user.id}`) connected {kind} *{md_safe(chat.title)}* (ID `{chat.id}`).")
    await msg.reply_text(
        f"✅ {kind.title()} *{md_safe(chat.title)}* connected successfully!",
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=keyboard,
    )
    raise ApplicationHandlerStop


class _VirtualQuery(CallbackQuery):
    """A callback query created from a bottom-menu tap (nothing to answer)."""

    async def answer(self, *args, **kwargs) -> bool:  # type: ignore[override]
        return True


class _MenuLabelFilter(filters.MessageFilter):
    """Matches text that equals the label of a (non-deleted) menu button."""

    def filter(self, message) -> bool:  # type: ignore[override]
        return bool(message.text) and message.text in _MB_LABELS


async def bottom_menu_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Turn a bottom-menu tap into the matching action."""
    msg = update.effective_message
    user = update.effective_user
    if not msg or not user:
        return
    context.user_data.pop("mb_await", None)
    context.user_data.pop("jb_await", None)
    context.user_data.pop("lc_await", None)
    context.user_data.pop("mt_await", None)
    context.user_data.pop("bk_await", None)
    context.user_data.pop("um_await", None)
    context.user_data.pop("bc_await", None)
    context.user_data.pop("ma_await", None)
    context.user_data.pop("wm_await", None)
    if is_banned(user.id):
        await msg.reply_text(L_text("blocked"))
        raise ApplicationHandlerStop
    b = _MB_LABELS.get(msg.text or "")
    if not b:
        return
    upsert_user(user)
    if not b["enabled"]:
        await msg.reply_text("⚠️ This option is not available right now.",
                             reply_markup=bottom_menu_keyboard(is_admin(user.id)))
        raise ApplicationHandlerStop
    if b["action"] == "admin_panel" and not is_admin(user.id):
        await msg.reply_text("⛔ Admins only.")
        raise ApplicationHandlerStop
    if b["action"] not in MENU_ACTIONS:  # custom text button
        await msg.reply_text(b.get("payload") or "…", disable_web_page_preview=True)
        raise ApplicationHandlerStop
    data = MENU_ACTIONS[b["action"]][1]
    if not data:
        raise ApplicationHandlerStop
    placeholder = await msg.reply_text("⏳")
    vq = _VirtualQuery(
        id="bottom-menu", from_user=user, chat_instance="bottom-menu",
        message=placeholder, data=data,
    )
    vq.set_bot(context.bot)
    await context.application.process_update(
        Update(update_id=update.update_id, callback_query=vq)
    )
    raise ApplicationHandlerStop  # keep conversations from reading the tap as input


async def admin_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/admin — open the Admin Panel without needing the bottom button."""
    user = update.effective_user
    msg = update.effective_message
    if not user or not msg or not is_admin(user.id):
        return
    await msg.reply_text(
        admin_panel_text(user.first_name or ""),
        parse_mode=ParseMode.HTML, reply_markup=admin_panel_keyboard(),
    )


# ---------------------------------------------------------------------------
# Admin Panel › 🎛 Menu Buttons
# ---------------------------------------------------------------------------
def _e(t: Any) -> str:
    return _html.escape(str(t or ""))


def _mb_list_view() -> Tuple[str, InlineKeyboardMarkup]:
    allb = mb_all(include_deleted=True)
    live = [b for b in allb if not b["deleted"]]
    on = sum(1 for b in live if b["enabled"])
    deleted = sum(1 for b in allb if b["deleted"])
    persistent = mb_get_setting("kb_persistent", "1") == "1"
    onetime = mb_get_setting("kb_onetime", "0") == "1"
    text = (
        "🎛 <b>USER MENU BUTTONS</b>\n\n"
        f"⚪ Buttons {len(live)}   🟢 {on} on   🔴 {len(live) - on} off   🗑 {deleted} deleted\n\n"
        f"⌨️ Keyboard › {'🟢 Always open' if persistent else '🟡 Collapsible'}\n"
        f"👆 Button click › {'🔴 Keyboard NOT open (closes)' if onetime else '🟢 Keyboard open (stays)'}\n\n"
        "👇 <b>Tap a button to manage it:</b>\n\n"
        "ℹ️ <i>Users get changes the next time they open the bot (/start) "
        "or tap a switched-off button.</i>"
    )
    rows = []
    for b in live:
        dot = "🟢" if b["enabled"] else "🔴"
        rows.append([InlineKeyboardButton(f"{dot} {b['label']}", callback_data=f"mb_open_{b['id']}",
                                          api_kwargs={"style": b.get("style") or "primary"})])
    rows.append([InlineKeyboardButton("➕ Add Button", callback_data="mb_add", api_kwargs={"style": "success"})])
    rows.append([InlineKeyboardButton(
        f"⌨️ Keyboard: {'🟢 Always open' if (persistent and not onetime) else '🟡 Can collapse'} — tap to switch",
        callback_data="mb_kbmode", api_kwargs={"style": "primary"})])
    rows.append([InlineKeyboardButton(f"👆 Button click: keyboard {'NOT open' if onetime else 'OPEN'}", callback_data="mb_kbclose",
                                      api_kwargs={"style": "danger" if onetime else "success"})])
    rows.append([
        InlineKeyboardButton("🎨 Colour Pages", callback_data="mb_colorall", api_kwargs={"style": "primary"}),
        InlineKeyboardButton("👁 Preview", callback_data="mb_preview", api_kwargs={"style": "primary"}),
    ])
    rows.append([InlineKeyboardButton("↩️ Return to Admin Panel", callback_data="admin_panel", api_kwargs={"style": "primary"})])
    return text, InlineKeyboardMarkup(rows)


def _mb_detail_view(b: Dict[str, Any]) -> Tuple[str, InlineKeyboardMarkup]:
    live = mb_all()
    pos = next((i for i, x in enumerate(live, 1) if x["id"] == b["id"]), 0)
    action_txt = {
        "pick_channel": "Opens Telegram's channel picker (admin channels)",
        "pick_group": "Opens Telegram's group picker (admin groups)",
    }.get(b["action"])
    if action_txt is None:
        if b["action"] in MENU_ACTIONS:
            action_txt = f"Opens {_e(MENU_ACTIONS[b['action']][0].split(' ', 1)[-1])}"
        else:
            action_txt = f"Replies: {_e((b.get('payload') or '')[:80])}"
    style = b.get("style") or "primary"
    text = (
        f"🎛 <b>{_e(b['label'])}</b>\n"
        "──────────────────────\n\n"
        "<blockquote>"
        f"🏷 Label › <b>{_e(b['label'])}</b>\n"
        f"🎨 Colour › {MENU_STYLE_DOT[style]} {MENU_STYLE_NAME[style]}\n"
        f"👁 Status › {'🟢 ON (visible to users)' if b['enabled'] else '🔴 OFF (hidden)'}\n"
        f"📐 Width › {'1 column (full row)' if b['full'] else '2 columns (half row)'}\n"
        f"📍 Position › {pos} of {len(live)}\n"
        f"⚙️ Action › {action_txt}"
        "</blockquote>\n\n"
        "👇 <b>Choose what you want to do:</b>"
    )
    bid = b["id"]
    protected = b["action"] == "admin_panel"
    rows = []
    first = []
    if not protected:
        first.append(InlineKeyboardButton("🔴 Turn OFF" if b["enabled"] else "🟢 Turn ON",
                                          callback_data=f"mb_toggle_{bid}",
                                          api_kwargs={"style": "danger" if b["enabled"] else "success"}))
    first.append(InlineKeyboardButton("✏️ Edit Label", callback_data=f"mb_edit_{bid}", api_kwargs={"style": "primary"}))
    rows.append(first)
    rows.append([
        InlineKeyboardButton("🎨 Colour", callback_data=f"mb_color_{bid}", api_kwargs={"style": "primary"}),
        InlineKeyboardButton("⬆️", callback_data=f"mb_up_{bid}", api_kwargs={"style": "primary"}),
        InlineKeyboardButton("⬇️", callback_data=f"mb_down_{bid}", api_kwargs={"style": "primary"}),
    ])
    rows.append([InlineKeyboardButton(
        "📐 Width: 1 column ➜ 2 columns" if b["full"] else "📐 Width: 2 columns ➜ 1 column",
        callback_data=f"mb_width_{bid}", api_kwargs={"style": "primary"})])
    last = []
    if not protected:
        last.append(InlineKeyboardButton("🗑 Delete", callback_data=f"mb_del_{bid}", api_kwargs={"style": "danger"}))
    last.append(InlineKeyboardButton("⬅️ Back", callback_data="mb_list", api_kwargs={"style": "success"}))
    rows.append(last)
    return text, InlineKeyboardMarkup(rows)


def _mb_color_view(bid: Optional[int]) -> Tuple[str, InlineKeyboardMarkup]:
    cur = None
    if bid is not None:
        b = mb_get(bid)
        cur = (b or {}).get("style")
        text = f"🎨 <b>Colour — {_e((b or {}).get('label'))}</b>\n\nPick the colour of this button:"
        prefix, back = f"mb_setcolor_{bid}_", f"mb_open_{bid}"
    else:
        text = "🎨 <b>Colour Pages</b>\n\nPick one colour for <b>all</b> menu buttons:"
        prefix, back = "mb_setall_", "mb_list"
    rows = []
    for key in ("primary", "success", "danger"):
        mark = "✅ " if key == cur else ""
        rows.append([InlineKeyboardButton(f"{mark}{MENU_STYLE_DOT[key]} {MENU_STYLE_NAME[key]}",
                                          callback_data=prefix + key, api_kwargs={"style": key})])
    rows.append([InlineKeyboardButton("⬅️ Back", callback_data=back, api_kwargs={"style": "primary"})])
    return text, InlineKeyboardMarkup(rows)


def _mb_add_view() -> Tuple[str, InlineKeyboardMarkup]:
    have = {b["action"] for b in mb_all()}
    rows = []
    for action, (label, _cb, kind, style, _full) in MENU_ACTIONS.items():
        if action not in have:
            rows.append([InlineKeyboardButton(f"➕ {label}", callback_data=f"mb_addact_{action}",
                                              api_kwargs={"style": style})])
    rows.append([InlineKeyboardButton("✨ Custom text button", callback_data="mb_addcustom", api_kwargs={"style": "success"})])
    rows.append([InlineKeyboardButton("⬅️ Back", callback_data="mb_list", api_kwargs={"style": "primary"})])
    text = (
        "➕ <b>Add Button</b>\n\n"
        "Restore a built-in button, or create a <b>custom text button</b> "
        "that replies with a message you choose."
    )
    return text, InlineKeyboardMarkup(rows)


async def _mb_show(q, text: str, kb: InlineKeyboardMarkup) -> None:
    try:
        await q.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=kb)
    except BadRequest as e:
        if "not modified" not in str(e).lower():
            await q.message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=kb)


async def menu_buttons_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    user = update.effective_user
    if not user or not is_admin(user.id):
        await q.answer("⛔ Access denied. Admins only.", show_alert=True)
        return
    data = q.data
    context.user_data.pop("mb_await", None)
    await q.answer()

    if data in ("mb_list", "admin_menu_buttons"):
        await _mb_show(q, *_mb_list_view())
        return
    if data == "mb_kbmode":
        was_open = (mb_get_setting("kb_persistent", "1") == "1"
                    and mb_get_setting("kb_onetime", "0") != "1")
        if was_open:
            mb_put_setting("kb_persistent", "0")          # -> collapsible
        else:
            mb_put_setting("kb_persistent", "1")          # -> always open
            mb_put_setting("kb_onetime", "0")             # one-time mode would override it
        now_open = not was_open
        await _mb_show(q, *_mb_list_view())
        # a reply keyboard only changes when a new one is sent -> push it to the admin now
        await q.message.reply_text(
            "⌨️ Keyboard › " + ("🟢 <b>Always open</b> — it stays visible." if now_open
                                else "🟡 <b>Can collapse</b> — users can hide/show it with the ⌨️ icon.")
            + "\n<i>Other users get it the next time they send /start.</i>",
            parse_mode=ParseMode.HTML, reply_markup=bottom_menu_keyboard(True))
        return
    if data == "mb_kbclose":
        now_closed = mb_get_setting("kb_onetime", "0") != "1"
        mb_put_setting("kb_onetime", "1" if now_closed else "0")
        await _mb_show(q, *_mb_list_view())
        # push a fresh keyboard to the admin so the new behaviour applies to them right away
        await q.message.reply_text(
            "👆 Button click › " + ("🔴 Keyboard will <b>close</b> after a tap." if now_closed
                                    else "🟢 Keyboard will <b>stay open</b> after a tap.")
            + "\n<i>Other users get it the next time they send /start.</i>",
            parse_mode=ParseMode.HTML, reply_markup=bottom_menu_keyboard(True))
        return
    if data == "mb_colorall":
        await _mb_show(q, *_mb_color_view(None))
        return
    if data.startswith("mb_setall_"):
        style = data.rsplit("_", 1)[-1]
        if style in MENU_STYLE_DOT:
            with db_conn() as conn:
                conn.execute("UPDATE menu_buttons SET style=? WHERE deleted=0", (style,))
            mb_refresh()
        await _mb_show(q, *_mb_list_view())
        return
    if data == "mb_preview":
        await q.message.reply_text(
            "👁 <b>Preview</b> — this is the menu your users see "
            "(the Admin button is only shown to admins).",
            parse_mode=ParseMode.HTML,
            reply_markup=bottom_menu_keyboard(True),
        )
        return
    if data == "mb_add":
        await _mb_show(q, *_mb_add_view())
        return
    if data.startswith("mb_addact_"):
        action = data[len("mb_addact_"):]
        if action in MENU_ACTIONS:
            label, _cb, _kind, style, full = MENU_ACTIONS[action]
            with db_conn() as conn:
                row = conn.execute("SELECT id FROM menu_buttons WHERE action=? ORDER BY id DESC LIMIT 1", (action,)).fetchone()
                pos = conn.execute("SELECT COALESCE(MAX(position),0)+1 FROM menu_buttons").fetchone()[0]
                if row:
                    conn.execute("UPDATE menu_buttons SET deleted=0, enabled=1, position=? WHERE id=?", (pos, row["id"]))
                    new_id = row["id"]
                else:
                    cur = conn.execute(
                        "INSERT INTO menu_buttons (action,label,style,enabled,full,position) VALUES (?,?,?,?,?,?)",
                        (action, label, style, 1, full, pos))
                    new_id = cur.lastrowid
            mb_refresh()
            b = mb_get(new_id)
            if b and b["label"] in [x["label"] for x in mb_all() if x["id"] != new_id]:
                mb_set(new_id, label=f"{b['label']} ")  # keep labels unique
            await _mb_show(q, *_mb_detail_view(mb_get(new_id)))
        return
    if data == "mb_addcustom":
        context.user_data["mb_await"] = {"mode": "custom_label"}
        await _mb_show(q, "✨ <b>Custom text button</b>\n\nSend the <b>label</b> for the new button (max 30 characters).",
                       InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cancel", callback_data="mb_list")]]))
        return

    m = re.match(r"^mb_(open|toggle|edit|color|up|down|del|delok|width)_(\d+)$", data)
    if m:
        act, bid = m.group(1), int(m.group(2))
        b = mb_get(bid)
        if not b or b["deleted"]:
            await _mb_show(q, *_mb_list_view())
            return
        protected = b["action"] == "admin_panel"
        if act == "toggle" and not protected:
            mb_set(bid, enabled=0 if b["enabled"] else 1)
        elif act == "up":
            mb_move(bid, -1)
        elif act == "down":
            mb_move(bid, 1)
        elif act == "width":
            mb_set(bid, full=0 if b["full"] else 1)
        elif act == "edit":
            context.user_data["mb_await"] = {"mode": "edit_label", "id": bid}
            await _mb_show(q, f"✏️ <b>Edit label</b>\n\nCurrent: <b>{_e(b['label'])}</b>\n\nSend the new label (max 30 characters).",
                           InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cancel", callback_data=f"mb_open_{bid}")]]))
            return
        elif act == "color":
            await _mb_show(q, *_mb_color_view(bid))
            return
        elif act == "del" and not protected:
            await _mb_show(
                q, f"🗑 <b>Delete “{_e(b['label'])}”?</b>\n\nIt disappears from the menu. You can restore it later from ➕ Add Button.",
                InlineKeyboardMarkup([[
                    InlineKeyboardButton("🗑 Yes, delete", callback_data=f"mb_delok_{bid}", api_kwargs={"style": "danger"}),
                    InlineKeyboardButton("⬅️ Back", callback_data=f"mb_open_{bid}", api_kwargs={"style": "primary"}),
                ]]))
            return
        elif act == "delok" and not protected:
            mb_set(bid, deleted=1, enabled=0)
            mb_renumber()
            await _mb_show(q, *_mb_list_view())
            return
        await _mb_show(q, *_mb_detail_view(mb_get(bid)))
        return

    m = re.match(r"^mb_setcolor_(\d+)_(primary|success|danger)$", data)
    if m:
        bid = int(m.group(1))
        mb_set(bid, style=m.group(2))
        await _mb_show(q, *_mb_detail_view(mb_get(bid)))


# ---------------------------------------------------------------------------
# Admin Panel › 🎨 All Colour  (one colour for every button in the bot)
# ---------------------------------------------------------------------------
THEME_LABELS = {
    "mix": ("🔀", "Default mix", "Blue · Green · Red (per button)", "🟦🟩🟥🟦🟩🟥"),
    "primary": ("🔵", "All Blue", "Blue everywhere", "🟦🟦🟦🟦🟦🟦"),
    "success": ("🟢", "All Green", "Green everywhere", "🟩🟩🟩🟩🟩🟩"),
    "danger": ("🔴", "All Red", "Red everywhere", "🟥🟥🟥🟥🟥🟥"),
}


def _allcolor_view() -> Tuple[str, InlineKeyboardMarkup]:
    icon, name, colour, preview = THEME_LABELS[_THEME]
    text = (
        "🎨 <b>ALL BUTTON COLOUR</b>\n"
        "<i>One colour for every button in the bot.</i>\n\n"
        "🎛 <b>Current Theme</b>\n"
        "<blockquote>"
        f"Mode › {icon} <b>{name}</b>\n"
        f"Colour › {colour}\n"
        f"Preview › {preview}"
        "</blockquote>\n\n"
        "📍 <b>Applies To</b>\n"
        "<blockquote>"
        "Inline buttons › Panels, cards, menus\n"
        "Menu keyboard › Bottom reply buttons\n"
        "This screen › Keeps its own colours\n"
        "Post buttons › Keep the colour chosen per post"
        "</blockquote>\n\n"
        "👇 <b>Tap a colour below to apply it instantly.</b>\n"
        "ℹ️ <i>Reply-keyboard users see the change the next time they open /start.</i>"
    )
    def mark(mode: str) -> str:
        return "✅ " if _THEME == mode else ""
    rows = [
        [
            InlineKeyboardButton(f"{mark('primary')}🔵 Blue", callback_data="ac_set_primary", api_kwargs={"style": "primary"}),
            InlineKeyboardButton(f"{mark('success')}🟢 Green", callback_data="ac_set_success", api_kwargs={"style": "success"}),
            InlineKeyboardButton(f"{mark('danger')}🔴 Red", callback_data="ac_set_danger", api_kwargs={"style": "danger"}),
        ],
        [InlineKeyboardButton(f"{mark('mix')}🔀 Default Mix", callback_data="ac_set_mix", api_kwargs={"style": "primary"})],
        [InlineKeyboardButton("↩️ Return to Admin Panel", callback_data="admin_panel", api_kwargs={"style": "success"})],
    ]
    return text, InlineKeyboardMarkup(rows)


async def all_colour_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    global _THEME
    q = update.callback_query
    user = update.effective_user
    if not user or not is_admin(user.id):
        await q.answer("⛔ Access denied. Admins only.", show_alert=True)
        return
    data = q.data
    if data.startswith("ac_set_"):
        mode = data[len("ac_set_"):]
        if mode in THEME_LABELS:
            _THEME = mode
            mb_put_setting("theme", mode)
            await q.answer(f"{THEME_LABELS[mode][1]} applied ✅")
        else:
            await q.answer()
    else:
        await q.answer()
    await _mb_show(q, *_allcolor_view())


async def menu_buttons_text_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Receives the label / reply text the admin types while adding or editing a button."""
    state = context.user_data.get("mb_await")
    msg = update.effective_message
    user = update.effective_user
    if not state or not msg or not user or not is_admin(user.id):
        return
    text = (msg.text or "").strip()
    if text in _MB_LABELS:  # admin tapped a bottom-menu button instead of typing
        context.user_data.pop("mb_await", None)
        return
    mode = state["mode"]
    if mode in ("custom_label", "edit_label"):
        if not text or len(text) > 30:
            await msg.reply_text("❌ The label must be 1–30 characters. Try again.")
            raise ApplicationHandlerStop
        taken = text in _MB_LABELS and not (mode == "edit_label" and _MB_LABELS[text]["id"] == state.get("id"))
        if taken:
            await msg.reply_text("❌ Another button already uses that label. Send a different one.")
            raise ApplicationHandlerStop
        if mode == "edit_label":
            mb_set(state["id"], label=text)
            context.user_data.pop("mb_await", None)
            b = mb_get(state["id"])
            t, kb = _mb_detail_view(b)
            await msg.reply_text("✅ Label updated.\n\n" + t, parse_mode=ParseMode.HTML, reply_markup=kb)
        else:
            context.user_data["mb_await"] = {"mode": "custom_text", "label": text}
            await msg.reply_text(
                f"✅ Label: <b>{_e(text)}</b>\n\nNow send the <b>message</b> users will receive when they tap it.",
                parse_mode=ParseMode.HTML,
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cancel", callback_data="mb_list")]]),
            )
        raise ApplicationHandlerStop
    if mode == "custom_text":
        with db_conn() as conn:
            pos = conn.execute("SELECT COALESCE(MAX(position),0)+1 FROM menu_buttons").fetchone()[0]
            cur = conn.execute(
                "INSERT INTO menu_buttons (action,label,style,enabled,full,position,payload) VALUES (?,?,?,?,?,?,?)",
                ("text", state["label"], "primary", 1, 0, pos, text),
            )
        mb_refresh()
        context.user_data.pop("mb_await", None)
        t, kb = _mb_detail_view(mb_get(cur.lastrowid))
        await msg.reply_text("✅ Button created.\n\n" + t, parse_mode=ParseMode.HTML, reply_markup=kb)
        raise ApplicationHandlerStop


# ---------------------------------------------------------------------------
# Admin Panel › 🔗 Join Buttons  (force-subscribe gate)
# ---------------------------------------------------------------------------
import time as _time

CIRC = "①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱⑲⑳"
GATE_DEFAULT_TITLE = "🔒 ACCESS LOCKED"
GATE_DEFAULT_BODY = "join our channels to unlock the bot."


def jb_init() -> None:
    with db_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS join_buttons (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                label TEXT NOT NULL,
                chat_id INTEGER,
                url TEXT NOT NULL,
                title TEXT,
                verified INTEGER DEFAULT 0,
                position INTEGER DEFAULT 0
            );
            """
        )


def jb_all() -> List[Dict[str, Any]]:
    with db_conn() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM join_buttons ORDER BY position, id").fetchall()]


def _themed(style: str) -> Dict[str, str]:
    return {"style": _THEME if _THEME in ("primary", "success", "danger") else style}


def _jb_list_view() -> Tuple[str, InlineKeyboardMarkup]:
    rows_db = jb_all()
    on = mb_get_setting("force_sub", "0") == "1"
    ver = sum(1 for r in rows_db if r["verified"])
    custom = bool(mb_get_setting("gate_message", ""))
    text = (
        "🔗 <b>JOIN BUTTONS</b>\n"
        "──────────────────────\n"
        f"🛡 Force Subscribe  <b>{'ON ✅' if on else 'OFF ⛔'}</b>\n"
        f"⚪ Buttons  {len(rows_db)}   ✅ {ver}   ⚠️ {len(rows_db) - ver}\n"
        f"✏️ Gate message › <b>{'Custom' if custom else 'Default'}</b>\n"
        "──────────────────────\n\n"
    )
    if rows_db:
        for i, r in enumerate(rows_db, 1):
            text += f"{i}. {'✅' if r['verified'] else '⚠️'} <b>{_e(r['label'])}</b> — {_e(r['title'] or r['url'])}\n"
        text += "\n⚠️ <i>= the bot is not an admin there, so membership can't be checked (skipped).</i>"
    else:
        text += "No join buttons yet — tap ➕ Add Join Button.\n\n"
        text += "💡 <i>Use a public @channel and make the bot an admin there to enable verification.</i>"
    rows = [[InlineKeyboardButton("➕ Add Join Button", callback_data="jb_add", api_kwargs={"style": "success"})]]
    dels = [InlineKeyboardButton(f"🗑 {i}", callback_data=f"jb_del_{r['id']}", api_kwargs={"style": "danger"})
            for i, r in enumerate(rows_db, 1)]
    for i in range(0, len(dels), 4):
        rows.append(dels[i:i + 4])
    rows.append([
        InlineKeyboardButton("✏️ Edit Gate Message", callback_data="jb_edit", api_kwargs={"style": "primary"}),
        InlineKeyboardButton("👁 Preview", callback_data="jb_preview", api_kwargs={"style": "primary"}),
    ])
    rows.append([InlineKeyboardButton(f"Force Subscribe: {'ON ✅' if on else 'OFF ⛔'}", callback_data="jb_toggle",
                                      api_kwargs={"style": "success" if on else "danger"})])
    rows.append([InlineKeyboardButton("↩️ Back to Admin Panel", callback_data="admin_panel", api_kwargs={"style": "primary"})])
    return text, InlineKeyboardMarkup(rows)


def _gate_view(name: str) -> Tuple[str, InlineKeyboardMarkup]:
    rows_db = jb_all()
    chans = "\n".join(f"{CIRC[min(i, len(CIRC) - 1)]} {_e(r['label'])}" for i, r in enumerate(rows_db)) or "—"
    custom = mb_get_setting("gate_message", "")
    if custom:
        lines = custom.split("\n")
        title, body = lines[0].strip(), "\n".join(lines[1:]).strip()
    else:
        title, body = GATE_DEFAULT_TITLE, GATE_DEFAULT_BODY
    if "{name}" in custom or "{channels}" in custom:
        text = f"<b>{_e(title)}</b>\n\n" + _e(body).replace("{name}", _e(name)).replace("{channels}", chans)
    else:
        text = (
            f"<b>{_e(title)}</b>\n\n"
            f"👋 Hi <b>{_e(name)}</b>, {_e(body)}\n\n"
            f"📯 <b>Required channels</b>\n<blockquote>{chans}</blockquote>\n\n"
            "🪜 <b>How to unlock</b>\n<blockquote>1️⃣ Tap each button below to join\n"
            "2️⃣ Press ✅ Continue to unlock</blockquote>\n\n"
            "🛡 <i>Access opens the moment you are verified.</i>"
        )
    kb = [[InlineKeyboardButton(r["label"], url=r["url"], api_kwargs=_themed("danger"))] for r in rows_db]
    kb.append([InlineKeyboardButton("✅ Continue", callback_data="gate_continue", api_kwargs=_themed("success"))])
    return text, InlineKeyboardMarkup(kb)


async def _is_joined(context: ContextTypes.DEFAULT_TYPE, user_id: int) -> bool:
    """True if the user is in every *verified* required chat (errors are skipped, never lock users out)."""
    for r in jb_all():
        if not r["verified"] or not r["chat_id"]:
            continue
        try:
            m = await context.bot.get_chat_member(r["chat_id"], user_id)
        except TelegramError:
            continue
        if m.status in (ChatMemberStatus.LEFT, ChatMemberStatus.BANNED):
            return False
        if m.status == ChatMemberStatus.RESTRICTED and not getattr(m, "is_member", True):
            return False
    return True


async def gate_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Runs before every other handler; locks the bot until the user joined the required chats."""
    user = update.effective_user
    q = update.callback_query
    if not user:
        return
    try:
        _CUR_LANG.set(user_lang(user.id))
    except Exception:  # noqa: BLE001
        pass
    if q is not None:
        for _k in ("um_await", "lc_await", "mt_await", "bk_await", "bc_await", "ma_await", "wm_await"):
            context.user_data.pop(_k, None)
    if q is not None and q.data == "gate_continue":
        if is_admin(user.id):
            await q.answer("Preview only — admins are never locked.", show_alert=True)
        elif await _is_joined(context, user.id):
            context.user_data["gate_ok"] = _time.time()
            await q.answer("✅ Verified!")
            try:
                await q.message.delete()
            except TelegramError:
                pass
            await context.bot.send_message(user.id, "✅ <b>Access unlocked!</b> Use the menu below 👇",
                                           parse_mode=ParseMode.HTML,
                                           reply_markup=bottom_menu_keyboard(False))
        else:
            await q.answer("❌ You haven't joined all the channels yet.", show_alert=True)
        raise ApplicationHandlerStop
    if is_admin(user.id) or mb_get_setting("force_sub", "0") != "1":
        return
    if not any(r["verified"] for r in jb_all()):
        return
    if _time.time() - context.user_data.get("gate_ok", 0) < 120:
        return
    if await _is_joined(context, user.id):
        context.user_data["gate_ok"] = _time.time()
        return
    text, kb = _gate_view(user.first_name or "there")
    target = q.message if q is not None else update.effective_message
    if q is not None:
        await q.answer()
    if target:
        await target.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=kb, disable_web_page_preview=True)
    raise ApplicationHandlerStop


async def _jb_resolve(context: ContextTypes.DEFAULT_TYPE, ref: str) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    ref = ref.strip()
    if re.search(r"t\.me/(\+|joinchat/)", ref):  # private invite link: usable as a button, can't be verified
        return {"chat_id": None, "url": ref if ref.startswith("http") else "https://" + ref,
                "title": "Invite link", "verified": 0}, None
    m = re.match(r"^(?:https?://)?t\.me/([A-Za-z0-9_]{4,})/?.*$", ref)
    if m:
        ref = "@" + m.group(1)
    if not (ref.startswith("@") or re.match(r"^-?\d{5,}$", ref)):
        return None, "Send a public @username, a https://t.me/… link, or a numeric Chat ID (-100…)."
    try:
        chat = await context.bot.get_chat(int(ref) if not ref.startswith("@") else ref)
    except TelegramError as e:
        return None, f"Can't find that chat ({e}). Check the name, or add the bot there first."
    if chat.type not in (ChatType.CHANNEL, ChatType.GROUP, ChatType.SUPERGROUP):
        return None, "That is not a channel or group."
    verified = 0
    try:
        mem = await context.bot.get_chat_member(chat.id, context.bot.id)
        verified = 1 if mem.status in (ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.OWNER) else 0
    except TelegramError:
        pass
    url = f"https://t.me/{chat.username}" if chat.username else None
    if not url and verified:
        try:
            url = await context.bot.export_chat_invite_link(chat.id)
        except TelegramError:
            url = None
    if not url:
        return None, "That chat is private — make the bot an admin there (so it can create an invite link) or send a t.me/+ invite link."
    return {"chat_id": chat.id, "url": url, "title": chat.title, "verified": verified}, None


async def join_buttons_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    user = update.effective_user
    if not user or not is_admin(user.id):
        await q.answer("⛔ Access denied. Admins only.", show_alert=True)
        return
    data = q.data
    context.user_data.pop("jb_await", None)
    context.user_data.pop("mb_await", None)
    if data == "jb_toggle":
        on = mb_get_setting("force_sub", "0") == "1"
        if not on and not any(r["verified"] for r in jb_all()):
            await q.answer("Add at least one verified ✅ join button first (the bot must be admin there).", show_alert=True)
            return
        mb_put_setting("force_sub", "0" if on else "1")
        log_activity(user.id, "Force Join toggled", "disabled" if on else "enabled", "🔔")
        await q.answer("Force Subscribe " + ("OFF" if on else "ON"))
    elif data == "jb_add":
        context.user_data["jb_await"] = {"mode": "label"}
        await q.answer()
        await _mb_show(q, "➕ <b>Add Join Button</b>\n\nStep 1/2 — Send the button label (e.g. 🔔 Join Channel):",
                       InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cancel", callback_data="jb_list", api_kwargs={"style": "danger"})]]))
        return
    elif data == "jb_edit":
        context.user_data["jb_await"] = {"mode": "gate"}
        await q.answer()
        await _mb_show(
            q,
            "✏️ <b>Edit Gate Message</b>\n\nSend the new message. Format:\n• Line 1 = title\n• Remaining lines = message text\n\n"
            "<b>Short text</b> → the bot adds the greeting, channel list, steps and footer around it.\n"
            "<b>Full layout</b> → put <code>{name}</code> and/or <code>{channels}</code> in your text and it is sent "
            "exactly as written; <code>{name}</code> = user's name, <code>{channels}</code> = the numbered channel list.\n\n"
            "Send <code>default</code> to restore the original text.",
            InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cancel", callback_data="jb_list", api_kwargs={"style": "danger"})]]))
        return
    elif data == "jb_preview":
        await q.answer()
        text, kb = _gate_view(user.first_name or "there")
        await q.message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=kb, disable_web_page_preview=True)
        return
    elif data.startswith("jb_del_"):
        with db_conn() as conn:
            conn.execute("DELETE FROM join_buttons WHERE id=?", (int(data.rsplit("_", 1)[-1]),))
        if not any(r["verified"] for r in jb_all()):
            mb_put_setting("force_sub", "0")
        log_activity(user.id, "Force Join removed", f"row #{data.rsplit('_', 1)[-1]}", "➖")
        await q.answer("Deleted 🗑")
    else:
        await q.answer()
    await _mb_show(q, *_jb_list_view())


async def join_buttons_text_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    state = context.user_data.get("jb_await")
    msg = update.effective_message
    user = update.effective_user
    if not state or not msg or not user or not is_admin(user.id):
        return
    text = (msg.text or "").strip()
    if text in _MB_LABELS:  # admin tapped a bottom-menu button instead of typing
        context.user_data.pop("jb_await", None)
        return
    cancel = InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cancel", callback_data="jb_list", api_kwargs={"style": "danger"})]])
    mode = state["mode"]
    if mode == "label":
        if not text or len(text) > 32:
            await msg.reply_text("❌ The label must be 1–32 characters. Try again.", reply_markup=cancel)
            raise ApplicationHandlerStop
        context.user_data["jb_await"] = {"mode": "chat", "label": text}
        await msg.reply_text(
            f"➕ <b>Add Join Button</b>\n\nLabel: <b>{_e(text)}</b>\n\nStep 2/2 — Send the channel or group:\n"
            "• @username\n• https://t.me/username\n• numeric Chat ID (-100…)\n\n"
            "⚠️ The bot must already be in it (admin = verified ✅).",
            parse_mode=ParseMode.HTML, reply_markup=cancel, disable_web_page_preview=True)
    elif mode == "chat":
        info, err = await _jb_resolve(context, text)
        if err or not info:
            await msg.reply_text(f"❌ {err}\n\nTry again:", reply_markup=cancel)
            raise ApplicationHandlerStop
        with db_conn() as conn:
            pos = conn.execute("SELECT COALESCE(MAX(position),0)+1 FROM join_buttons").fetchone()[0]
            conn.execute(
                "INSERT INTO join_buttons (label,chat_id,url,title,verified,position) VALUES (?,?,?,?,?,?)",
                (state["label"], info["chat_id"], info["url"], info["title"], info["verified"], pos))
        context.user_data.pop("jb_await", None)
        t, kb = _jb_list_view()
        log_activity(user.id, "Force Join added", f"{state['label']} ({info['title'] or 'link'})", "➕")
        note = "✅ Added and verified." if info["verified"] else "⚠️ Added, but the bot is not an admin there — membership can't be checked."
        await msg.reply_text(note + "\n\n" + t, parse_mode=ParseMode.HTML, reply_markup=kb)
    elif mode == "gate":
        mb_put_setting("gate_message", "" if text.lower() == "default" else text)
        context.user_data.pop("jb_await", None)
        t, kb = _jb_list_view()
        await msg.reply_text("✅ Gate message " + ("restored to default." if text.lower() == "default" else "saved.") + "\n\n" + t,
                             parse_mode=ParseMode.HTML, reply_markup=kb)
    raise ApplicationHandlerStop


# ---------------------------------------------------------------------------
# Language system  +  Admin Panel › 🌐 Language Control
# ---------------------------------------------------------------------------
import contextvars as _contextvars

LANGS: Dict[str, Tuple[str, str]] = {
    "en": ("🇬🇧", "English"),
    "bn": ("🇧🇩", "বাংলা"),
    "hi": ("🇮🇳", "हिन्दी"),
}
LANG_DIV = "━━━━━━━━━━━━━━"
LC_PAGE = 8
_CUR_LANG: "_contextvars.ContextVar[Optional[str]]" = _contextvars.ContextVar("cur_lang", default=None)
_LCACHE: Dict[str, str] = {}   # app_settings cache: ltxt:<lang>:<key>, lang_default, lang_prompt

# key -> {lang: default text}.  Placeholders: {name} {lang} {div}
TEXT_DEFAULTS: Dict[str, Dict[str, str]] = {
    "lang_prompt": {
        "en": "🌐 Select your preferred language:",
        "bn": "🌐 আপনার পছন্দের ভাষা নির্বাচন করুন:",
        "hi": "🌐 अपनी पसंदीदा भाषा चुनें:",
    },
    "lang_saved": {
        "en": "✅ Language saved: {lang}",
        "bn": "✅ ভাষা সংরক্ষিত হয়েছে: {lang}",
        "hi": "✅ भाषा सहेजी गई: {lang}",
    },
    "lang_hint": {
        "en": "💡 You can change it anytime with /lang",
        "bn": "💡 আপনি যেকোনো সময় /lang দিয়ে এটি পরিবর্তন করতে পারেন",
        "hi": "💡 आप इसे कभी भी /lang से बदल सकते हैं",
    },
    "menu_prompt": {
        "en": "Select an option below according to your need",
        "bn": "আপনার প্রয়োজন অনুযায়ী নিচের একটি অপশন বেছে নিন",
        "hi": "अपनी आवश्यकता के अनुसार नीचे से एक विकल्प चुनें",
    },
    "main_menu": {
        "en": "🏠 MAIN MENU\n{div}\n👇 Choose what you want to do, {name}.",
        "bn": "🏠 প্রধান মেনু\n{div}\n👇 আপনি কী করতে চান বেছে নিন, {name}।",
        "hi": "🏠 मुख्य मेनू\n{div}\n👇 चुनें कि आप क्या करना चाहते हैं, {name}।",
    },
    "unknown_text": {
        "en": "🤔 I didn't recognise that.\nPlease tap /start or use the menu buttons below 👇",
        "bn": "🤔 আমি এটি বুঝতে পারিনি।\nঅনুগ্রহ করে /start চাপুন বা নিচের মেনু বাটন ব্যবহার করুন 👇",
        "hi": "🤔 मैं इसे समझ नहीं पाया।\nकृपया /start दबाएँ या नीचे दिए गए मेनू बटन इस्तेमाल करें 👇",
    },
    "cancelled": {
        "en": "❌ Cancelled. Back to the main menu.",
        "bn": "❌ বাতিল করা হয়েছে। প্রধান মেনুতে ফিরে এসেছেন।",
        "hi": "❌ रद्द किया गया। मुख्य मेनू पर वापस।",
    },
    "blocked": {
        "en": "🚫 ACCESS RESTRICTED\n{div}\nYou have been banned from using this bot.",
        "bn": "🚫 অ্যাক্সেস সীমাবদ্ধ\n{div}\nআপনাকে এই বট ব্যবহার করা থেকে নিষিদ্ধ করা হয়েছে।",
        "hi": "🚫 पहुँच प्रतिबंधित\n{div}\nआपको इस बॉट का उपयोग करने से प्रतिबंधित किया गया है।",
    },
}
TEXT_KEYS = list(TEXT_DEFAULTS)

BTN_DEFAULTS: Dict[str, Dict[str, str]] = {
    "btn_create_post":  {"en": "✍️ Create Post",    "bn": "✍️ পোস্ট তৈরি করুন", "hi": "✍️ पोस्ट बनाएं"},
    "btn_my_channels":  {"en": "📢 My Channels",    "bn": "📢 আমার চ্যানেল",     "hi": "📢 मेरे चैनल"},
    "btn_my_groups":    {"en": "👥 My Groups",      "bn": "👥 আমার গ্রুপ",       "hi": "👥 मेरे ग्रुप"},
    "btn_pick_channel": {"en": "🛡 Admin Channel",  "bn": "🛡 অ্যাডমিন চ্যানেল", "hi": "🛡 एडमिन चैनल"},
    "btn_pick_group":   {"en": "🛡 Admin Group",    "bn": "🛡 অ্যাডমিন গ্রুপ",   "hi": "🛡 एडमिन ग्रुप"},
    "btn_my_posts":     {"en": "📋 My Posts",       "bn": "📋 আমার পোস্ট",       "hi": "📋 मेरी पोस्ट"},
    "btn_stats":        {"en": "📊 Statistics",     "bn": "📊 পরিসংখ্যান",       "hi": "📊 आँकड़े"},
    "btn_settings":     {"en": "⚙️ Settings",       "bn": "⚙️ সেটিংস",           "hi": "⚙️ सेटिंग्स"},
    "btn_support":      {"en": "🆘 Support",        "bn": "🆘 সহায়তা",          "hi": "🆘 सहायता"},
    "btn_admin_panel":  {"en": "🔧 Admin Panel",    "bn": "🔧 অ্যাডমিন প্যানেল", "hi": "🔧 एडमिन पैनल"},
    "btn_back":         {"en": "🔙 Back",           "bn": "🔙 পিছনে",            "hi": "🔙 वापस"},
    "btn_cancel":       {"en": "❌ Cancel",         "bn": "❌ বাতিল",            "hi": "❌ रद्द करें"},
    "btn_continue":     {"en": "✅ Continue",       "bn": "✅ চালিয়ে যান",       "hi": "✅ जारी रखें"},
    "btn_language":     {"en": "🌐 Language",       "bn": "🌐 ভাষা",             "hi": "🌐 भाषा"},
}
BTN_KEYS = list(BTN_DEFAULTS)
BTN_FOR_ACTION = {
    "create_post": "btn_create_post", "my_channels": "btn_my_channels", "my_groups": "btn_my_groups",
    "pick_channel": "btn_pick_channel", "pick_group": "btn_pick_group", "my_posts": "btn_my_posts",
    "stats": "btn_stats", "settings": "btn_settings", "support": "btn_support", "admin_panel": "btn_admin_panel",
}
# English literals used all over the bot -> translatable key (applied inside InlineKeyboardButton)
_BTN_LITERALS = {"🔙 Back": "btn_back", "❌ Cancel": "btn_cancel", "✅ Continue": "btn_continue", "🌐 Language": "btn_language"}


# --- storage / cache -------------------------------------------------------
def lang_cache_refresh() -> None:
    _LCACHE.clear()
    try:
        with db_conn() as conn:
            for r in conn.execute(
                "SELECT key, value FROM app_settings WHERE key LIKE 'ltxt:%' OR key IN ('lang_default','lang_prompt')"
            ).fetchall():
                _LCACHE[r["key"]] = r["value"] or ""
    except sqlite3.Error:
        pass


def _lcfg_put(key: str, value: str) -> None:
    mb_put_setting(key, value)
    if key.startswith("ltxt:"):
        mb_refresh()          # rebuilds the cache and the bottom-menu label index
    else:
        _LCACHE[key] = value


def default_lang() -> str:
    code = _LCACHE.get("lang_default") or "en"
    return code if code in LANGS else "en"


def lang_prompt_on() -> bool:
    return _LCACHE.get("lang_prompt", "1") == "1"


def user_lang_chosen(uid: int) -> Optional[str]:
    with db_conn() as conn:
        r = conn.execute("SELECT lang FROM user_lang WHERE user_id=?", (uid,)).fetchone()
    return r["lang"] if r and r["lang"] in LANGS else None


def user_lang(uid: int) -> str:
    return user_lang_chosen(uid) or default_lang()


def set_user_lang(uid: int, code: str) -> None:
    with db_conn() as conn:
        conn.execute("INSERT OR REPLACE INTO user_lang (user_id, lang) VALUES (?,?)", (uid, code))


def _cur_lang() -> str:
    code = _CUR_LANG.get()
    return code if code in LANGS else default_lang()


def lang_title(code: str) -> str:
    flag, name = LANGS[code]
    return f"{flag} {name}"


# --- text lookup -----------------------------------------------------------
def L_raw(key: str, lang: Optional[str] = None) -> str:
    lang = lang if lang in LANGS else _cur_lang()
    ov = _LCACHE.get(f"ltxt:{lang}:{key}")
    if ov:
        return ov
    table = TEXT_DEFAULTS.get(key) or BTN_DEFAULTS.get(key) or {}
    return table.get(lang) or table.get("en") or key


def L_text(key: str, lang: Optional[str] = None, **vars: Any) -> str:
    lang = lang if lang in LANGS else _cur_lang()
    raw = L_raw(key, lang)
    vars.setdefault("div", LANG_DIV)
    vars.setdefault("name", "there")
    vars.setdefault("lang", lang_title(lang))
    for k, v in vars.items():
        raw = raw.replace("{" + k + "}", str(v))
    return raw


def lang_button_label(b: Dict[str, Any], lang: str) -> str:
    """Bottom-menu label of button `b` in `lang` (custom text > admin's own label for English > default)."""
    key = BTN_FOR_ACTION.get(b["action"])
    if not key:
        return b["label"]
    ov = _LCACHE.get(f"ltxt:{lang}:{key}")
    if ov:
        return ov
    if lang == "en":
        return b["label"]
    return BTN_DEFAULTS[key][lang]


def _localize_literal(text: Any) -> Any:
    key = _BTN_LITERALS.get(text) if isinstance(text, str) else None
    if not key:
        return text
    try:
        return L_raw(key, _cur_lang())
    except Exception:  # noqa: BLE001
        return text


# --- user-facing screens ---------------------------------------------------
def _lang_pick_keyboard(back: Optional[str] = None) -> InlineKeyboardMarkup:
    # 2 buttons per row; colours cycle blue -> green -> red (or the admin's single "All Colour" theme)
    cycle = ("primary", "success", "danger")
    btns = [
        InlineKeyboardButton(
            lang_title(c), callback_data=f"lg_pick_{c}",
            api_kwargs={"style": _THEME if _THEME in cycle else cycle[i % 3]})
        for i, c in enumerate(LANGS)
    ]
    rows = chunk_list(btns, 2)
    if back:
        rows.append([back_button(back)])
    return InlineKeyboardMarkup(rows)


async def _send_main_menu(context: ContextTypes.DEFAULT_TYPE, chat_id: int, user: TGUser) -> None:
    global PICKERS_ENABLED
    text = welcome_for(user)
    try:
        await context.bot.send_message(chat_id, text, reply_markup=bottom_menu_keyboard(is_admin(user.id)))
    except BadRequest as e:
        logger.error("Menu keyboard rejected (%s); retrying without picker buttons", e)
        PICKERS_ENABLED = False
        await context.bot.send_message(chat_id, text, reply_markup=bottom_menu_keyboard(is_admin(user.id)))


async def lang_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    msg = update.effective_message
    if not user or not msg:
        return
    if is_banned(user.id):
        await msg.reply_text(L_text("blocked"))
        return
    upsert_user(user)
    await msg.reply_text(L_text("lang_prompt"), reply_markup=_lang_pick_keyboard())


async def lang_pick_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    user = update.effective_user
    if not user:
        return
    if is_banned(user.id):
        await q.answer()
        await q.message.reply_text(L_text("blocked"))
        return
    if q.data == "lg_open":
        await q.answer()
        try:
            await q.edit_message_text(L_text("lang_prompt"), reply_markup=_lang_pick_keyboard("settings"))
        except BadRequest:
            pass
        return
    code = q.data.rsplit("_", 1)[-1]
    if code not in LANGS:
        await q.answer()
        return
    upsert_user(user)
    set_user_lang(user.id, code)
    _CUR_LANG.set(code)
    await q.answer("✅")
    try:
        await q.edit_message_text(L_text("lang_saved", code) + "\n" + L_text("lang_hint", code))
    except BadRequest:
        pass
    await _send_main_menu(context, q.message.chat_id, user)


# --- Admin: Language Control -----------------------------------------------
def _lc_keys(kind: str) -> List[str]:
    return TEXT_KEYS if kind == "t" else BTN_KEYS


def _lc_custom(key: str) -> bool:
    return any(_LCACHE.get(f"ltxt:{c}:{key}") for c in LANGS)


def _lc_one_line(s: str, n: int = 26) -> str:
    s = " ".join(s.split())
    return s if len(s) <= n else s[: n - 1] + "…"


def _lc_panel_view() -> Tuple[str, InlineKeyboardMarkup]:
    with db_conn() as conn:
        total = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        per = {r["lang"]: r["c"] for r in conn.execute("SELECT lang, COUNT(*) AS c FROM user_lang GROUP BY lang").fetchall()}
    chosen = sum(per.get(c, 0) for c in LANGS)
    dflt = default_lang()
    on = lang_prompt_on()
    lines = [f"👥 Users › {total}"] + [f"{lang_title(c)} › {per.get(c, 0)}" for c in LANGS]
    lines.append(f"❓ Default only › {max(total - chosen, 0)}")
    text = (
        "🌐 <b>LANGUAGE CONTROL</b>\n"
        f"<blockquote>{_e(chr(10).join(lines))}</blockquote>\n"
        f"⭐ <b>Default language › {_e(lang_title(dflt))}</b>\n"
        f"🔤 <b>Ask language on /start › {'ON ✅' if on else 'OFF ❌'}</b>\n\n"
        "⭐ <i>Tap a language below to make it the default (✅ = current default).</i>\n"
        "💡 <i>Tap 📝 All Texts to edit every bot message, or ⚪ Button Texts for all button labels only.</i>"
    )
    lang_btns = [
        InlineKeyboardButton(lang_title(c) + (" ✅" if c == dflt else ""), callback_data=f"lc_d_{c}") for c in LANGS
    ]
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("📝 All Texts", callback_data="lc_t_0"),
         InlineKeyboardButton("⚪ Button Texts", callback_data="lc_b_0")],
        lang_btns[:2],
        [lang_btns[2], InlineKeyboardButton(f"🔤 Prompt: {'ON ✅' if on else 'OFF ❌'}", callback_data="lc_p")],
        [InlineKeyboardButton("⬅️ Admin Menu", callback_data="admin_panel")],
    ])
    return text, kb


def _lc_list_view(kind: str, page: int) -> Tuple[str, InlineKeyboardMarkup]:
    keys = _lc_keys(kind)
    pages = max(1, -(-len(keys) // LC_PAGE))
    page = min(max(page, 0), pages - 1)
    title = "📝 ALL TEXTS" if kind == "t" else "⚪ ALL BUTTON TEXTS"
    text = (
        f"<b>{title}</b> · {len(keys)} keys · 📄 Page {page + 1}/{pages}\n\n"
        "Tap a key to edit its English / বাংলা / हिन्दी text.\n"
        "✏️ = customised by you (♻️ inside restores the default)."
    )
    rows: List[List[InlineKeyboardButton]] = []
    for idx in range(page * LC_PAGE, min(len(keys), (page + 1) * LC_PAGE)):
        key = keys[idx]
        mark = "✏️ " if _lc_custom(key) else ""
        rows.append([InlineKeyboardButton(
            f"{mark}{key} — {_lc_one_line(L_raw(key, default_lang()))}", callback_data=f"lc_k_{kind}_{idx}")])
    nav: List[InlineKeyboardButton] = []
    if page > 0:
        nav.append(InlineKeyboardButton("⬅️ Prev", callback_data=f"lc_{kind}_{page - 1}"))
    if page < pages - 1:
        nav.append(InlineKeyboardButton("Next ➡️", callback_data=f"lc_{kind}_{page + 1}"))
    if nav:
        rows.append(nav)
    other = ("⚪ Button Texts", "lc_b_0") if kind == "t" else ("📝 All Texts", "lc_t_0")
    rows.append([InlineKeyboardButton(other[0], callback_data=other[1]),
                 InlineKeyboardButton("⬅️ Language Panel", callback_data="admin_lang")])
    return text, InlineKeyboardMarkup(rows)


def _lc_detail_view(kind: str, idx: int) -> Tuple[str, InlineKeyboardMarkup]:
    key = _lc_keys(kind)[idx]
    lines = [f"{'✏️' if _lc_custom(key) else '📌'} <b>{_e(key)}</b>"]
    if kind == "t":
        lines.append("Placeholders: <code>{name}</code> <code>{lang}</code> <code>{div}</code>")
    for c in LANGS:
        mark = " ✏️" if _LCACHE.get(f"ltxt:{c}:{key}") else ""
        lines.append(f"\n{lang_title(c)}{mark}\n<pre>{_e(L_raw(key, c))}</pre>")
    rows = [
        [InlineKeyboardButton(f"✏️ {LANGS[c][1]}", callback_data=f"lc_e_{kind}_{idx}_{c}") for c in list(LANGS)[:2]],
        [InlineKeyboardButton(f"✏️ {LANGS['hi'][1]}", callback_data=f"lc_e_{kind}_{idx}_hi"),
         InlineKeyboardButton("♻️ Restore default", callback_data=f"lc_r_{kind}_{idx}")],
        [InlineKeyboardButton("⬅️ Back", callback_data=f"lc_{kind}_{idx // LC_PAGE}")],
    ]
    return "\n".join(lines), InlineKeyboardMarkup(rows)


async def lang_control_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    user = update.effective_user
    if not user or not is_admin(user.id):
        await q.answer("⛔ Access denied. Admins only.", show_alert=True)
        return
    context.user_data.pop("lc_await", None)
    data = q.data
    parts = data.split("_")
    toast: Optional[str] = None
    try:
        if data == "admin_lang":
            view = _lc_panel_view()
        elif data.startswith("lc_d_") and parts[2] in LANGS:
            _lcfg_put("lang_default", parts[2])
            toast = f"⭐ Default: {lang_title(parts[2])}"
            view = _lc_panel_view()
        elif data == "lc_p":
            _lcfg_put("lang_prompt", "0" if lang_prompt_on() else "1")
            toast = "🔤 Prompt " + ("ON ✅" if lang_prompt_on() else "OFF ❌")
            view = _lc_panel_view()
        elif parts[1] in ("t", "b"):
            view = _lc_list_view(parts[1], int(parts[2]))
        elif parts[1] == "k":
            view = _lc_detail_view(parts[2], int(parts[3]))
        elif parts[1] == "r":
            key = _lc_keys(parts[2])[int(parts[3])]
            for c in LANGS:
                if _LCACHE.get(f"ltxt:{c}:{key}"):
                    _lcfg_put(f"ltxt:{c}:{key}", "")
            toast = "♻️ Default restored"
            view = _lc_detail_view(parts[2], int(parts[3]))
        elif parts[1] == "e" and parts[4] in LANGS:
            kind, idx, code = parts[2], int(parts[3]), parts[4]
            key = _lc_keys(kind)[idx]
            context.user_data["lc_await"] = {"kind": kind, "key": key, "lang": code}
            limit = "max 40 characters" if kind == "b" else "max 1000 characters"
            extra = "\nPlaceholders: <code>{name}</code> <code>{lang}</code> <code>{div}</code>" if kind == "t" else ""
            text = (
                f"✏️ <b>{_e(key)}</b> · {_e(lang_title(code))}\n\nCurrent:\n<pre>{_e(L_raw(key, code))}</pre>\n"
                f"Send the new text ({limit}), or send <code>default</code> to restore the original.{extra}"
            )
            view = (text, InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cancel", callback_data=f"lc_k_{kind}_{idx}")]]))
        else:
            view = _lc_panel_view()
    except (IndexError, ValueError):
        view = _lc_panel_view()
    await q.answer(toast) if toast else await q.answer()
    await _mb_show(q, *view)


async def lang_control_text_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    state = context.user_data.get("lc_await")
    msg = update.effective_message
    user = update.effective_user
    if not state or not msg or not user or not is_admin(user.id):
        return
    text = (msg.text or "").strip()
    if text in _MB_LABELS:  # admin tapped a bottom-menu button instead of typing
        context.user_data.pop("lc_await", None)
        return
    kind, key, code = state["kind"], state["key"], state["lang"]
    limit = 40 if kind == "b" else 1000
    reset = text.lower() == "default"
    if not reset and (not text or len(text) > limit):
        await msg.reply_text(f"❌ Send 1–{limit} characters (or “default”). Try again.")
        raise ApplicationHandlerStop
    _lcfg_put(f"ltxt:{code}:{key}", "" if reset else text)
    context.user_data.pop("lc_await", None)
    t, kb = _lc_detail_view(kind, _lc_keys(kind).index(key))
    await msg.reply_text(("♻️ Restored default.\n\n" if reset else "✅ Saved.\n\n") + t,
                         parse_mode=ParseMode.HTML, reply_markup=kb)
    raise ApplicationHandlerStop


# ---------------------------------------------------------------------------
# Admin Panel › 🛠 Maintenance  (customers see a maintenance page, admins keep full access)
# ---------------------------------------------------------------------------
import time as _t2
import platform as _platform

_START_TS = _t2.time()
MT_LINE = "━━━━━━━━━━━━━━━━━━━━━━"
MT_DEFAULTS = {
    "mt_title": "SYSTEM MAINTENANCE",
    "mt_message": ("This bot is temporarily undergoing scheduled maintenance to upgrade security and servers.\n\n"
                   "Please check back in a few minutes!"),
    "mt_back_at": "",
}
_MT_FIELDS = {"title": ("mt_title", "🏷 Title", 60), "message": ("mt_message", "💬 Message", 1000),
              "backat": ("mt_back_at", "⏱ Back at", 40)}


def mt_on() -> bool:
    return mb_get_setting("mt_on", "0") == "1"


def mt_get(key: str) -> str:
    return mb_get_setting(key, "") or MT_DEFAULTS[key]


def _mt_brand(context: ContextTypes.DEFAULT_TYPE) -> str:
    try:
        return context.bot.first_name or ""
    except Exception:  # noqa: BLE001
        return ""


def _mt_customer_text(context: ContextTypes.DEFAULT_TYPE) -> str:
    back = mb_get_setting("mt_back_at", "")
    brand = _mt_brand(context)
    out = [f"🛠 <b>{_e(mt_get('mt_title'))}</b>", MT_LINE,
           f"<blockquote>{_e(mt_get('mt_message'))}</blockquote>"]
    if back:
        out.append(f"⏱ <b>Back at</b> › {_e(back)}")
    out.append("🔒 <b>Store</b> › Temporarily closed")
    out.append("\n💙 <i>Thank you for your patience" + (f" — {_e(brand)}" if brand else "") + "</i>")
    return "\n".join(out)


def _mt_check_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[InlineKeyboardButton("🔄 Check Again", callback_data="mt_check")]])


def _mt_panel_view() -> Tuple[str, InlineKeyboardMarkup]:
    on = mt_on()
    msg = mt_get("mt_message")
    text = (
        "🛠 <b>MAINTENANCE MODE</b>\n" + MT_LINE + "\n"
        "<blockquote>"
        f"📡 Status › {'🔴 <b>ENABLED</b>' if on else '🟢 <b>DISABLED</b>'}\n"
        f"🤖 Bot › {'Closed to customers' if on else 'Open &amp; running'}\n"
        "👑 Admins › ✅ Full access</blockquote>\n"
        "💬 <b>Message shown to customers</b>\n"
        f"<blockquote expandable>{_e(msg)}</blockquote>\n"
        "🔴 <b>ENABLED</b> › <i>customers see the maintenance message</i>\n"
        "🟢 <b>DISABLED</b> › <i>bot runs normally</i>\n\n"
        "💡 <i>Tap a state below to apply it instantly (✅ = current).</i>"
    )
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("🔴 ENABLED" + (" ✅" if on else ""), callback_data="mt_on", api_kwargs={"style": "danger"}),
         InlineKeyboardButton("🟢 DISABLED" + ("" if on else " ✅"), callback_data="mt_off", api_kwargs={"style": "success"})],
        [InlineKeyboardButton("🎨 Custom Page", callback_data="mt_page"),
         InlineKeyboardButton("👁 Preview", callback_data="mt_preview")],
        [InlineKeyboardButton("🖥 Host Status", callback_data="mt_host"),
         InlineKeyboardButton("⬅️ Admin Menu", callback_data="admin_panel")],
    ])
    return text, kb


def _mt_page_view() -> Tuple[str, InlineKeyboardMarkup]:
    msg = " ".join(mt_get("mt_message").split())
    msg = msg if len(msg) <= 80 else msg[:79] + "…"
    back = mb_get_setting("mt_back_at", "") or "—"
    text = (
        "🎨 <b>CUSTOM MAINTENANCE PAGE</b>\n" + MT_LINE + "\n"
        "<blockquote>"
        f"🏷 Title › {_e(mt_get('mt_title'))}\n💬 Message › {_e(msg)}\n⏱ Back at › {_e(back)}</blockquote>\n"
        "💡 <i>Tap a field to edit it. Customers see this page while maintenance is ENABLED.</i>"
    )
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("🏷 Title", callback_data="mt_edit_title"),
         InlineKeyboardButton("💬 Message", callback_data="mt_edit_message")],
        [InlineKeyboardButton("⏱ Back at", callback_data="mt_edit_backat"),
         InlineKeyboardButton("👁 Preview", callback_data="mt_preview", api_kwargs={"style": "success"})],
        [InlineKeyboardButton("♻️ Reset to Default", callback_data="mt_reset", api_kwargs={"style": "danger"})],
        [InlineKeyboardButton("⬅️ Maintenance", callback_data="admin_maint")],
    ])
    return text, kb


def _fmt_dur(sec: float) -> str:
    sec = int(sec)
    d, r = divmod(sec, 86400)
    h, r = divmod(r, 3600)
    m = r // 60
    return (f"{d}d " if d else "") + f"{h}h {m}m"


async def _mt_host_view(context: ContextTypes.DEFAULT_TYPE) -> Tuple[str, InlineKeyboardMarkup]:
    rows = [f"⏱ Uptime › {_fmt_dur(_t2.time() - _START_TS)}",
            f"🐍 Python › {_platform.python_version()}",
            f"💻 System › {_platform.system()} {_platform.machine()}"]
    try:
        info = {}
        with open("/proc/meminfo") as f:
            for line in f:
                k, v = line.split(":", 1)
                info[k] = int(v.split()[0])
        total, avail = info["MemTotal"] // 1024, info["MemAvailable"] // 1024
        rows.append(f"🧠 Memory › {total - avail} / {total} MB ({(total - avail) * 100 // total}%)")
    except Exception:  # noqa: BLE001
        pass
    try:
        du = shutil.disk_usage(BASE_DIR)
        rows.append(f"💽 Disk › {du.free // 2**30} GB free of {du.total // 2**30} GB")
    except Exception:  # noqa: BLE001
        pass
    try:
        rows.append("📊 Load › " + " ".join(f"{x:.2f}" for x in os.getloadavg()))
    except Exception:  # noqa: BLE001
        pass
    try:
        rows.append(f"🗄 Database › {os.path.getsize(DB_PATH) / 1024:.0f} KB")
        with db_conn() as conn:
            rows.append(f"👥 Users › {conn.execute('SELECT COUNT(*) FROM users').fetchone()[0]}")
    except Exception:  # noqa: BLE001
        pass
    try:
        t0 = _t2.perf_counter()
        await context.bot.get_me()
        rows.append(f"📡 Telegram ping › {(_t2.perf_counter() - t0) * 1000:.0f} ms")
    except Exception:  # noqa: BLE001
        rows.append("📡 Telegram ping › unreachable")
    text = "🖥 <b>HOST STATUS</b>\n" + MT_LINE + "\n<blockquote>" + _e("\n".join(rows)) + "</blockquote>"
    kb = InlineKeyboardMarkup([[InlineKeyboardButton("🔄 Refresh", callback_data="mt_host"),
                                InlineKeyboardButton("⬅️ Maintenance", callback_data="admin_maint")]])
    return text, kb


async def maintenance_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Runs before everything else: while maintenance is ENABLED customers only see the maintenance page."""
    user = update.effective_user
    chat = update.effective_chat
    if not user or is_admin(user.id) or not mt_on():
        return
    if chat is not None and chat.type != ChatType.PRIVATE:
        return
    q = update.callback_query
    if q is not None:
        await q.answer("🛠 Still under maintenance — please try again soon.", show_alert=True)
    elif update.effective_message is not None:
        await update.effective_message.reply_text(
            _mt_customer_text(context), parse_mode=ParseMode.HTML, reply_markup=_mt_check_kb())
    raise ApplicationHandlerStop


async def mt_check_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """🔄 Check Again — only reached when maintenance is OFF (customers) or by admins."""
    q = update.callback_query
    user = update.effective_user
    if mt_on():
        await q.answer("🛠 Still under maintenance — please try again soon.", show_alert=True)
        return
    await q.answer("✅ We're back!")
    try:
        await q.message.delete()
    except TelegramError:
        pass
    await context.bot.send_message(user.id, "✅ <b>Maintenance finished!</b> Use the menu below 👇",
                                   parse_mode=ParseMode.HTML,
                                   reply_markup=bottom_menu_keyboard(is_admin(user.id)))


async def maintenance_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    user = update.effective_user
    if not user or not is_admin(user.id):
        await q.answer("⛔ Access denied. Admins only.", show_alert=True)
        return
    context.user_data.pop("mt_await", None)
    data = q.data
    toast: Optional[str] = None
    if data == "mt_preview":
        await q.answer()
        await q.message.reply_text(
            "👁 <b>Customer preview</b>\n\n" + _mt_customer_text(context),
            parse_mode=ParseMode.HTML, reply_markup=_mt_check_kb())
        return
    if data == "mt_host":
        await q.answer("🔄")
        await _mb_show(q, *(await _mt_host_view(context)))
        return
    if data in ("mt_on", "mt_off"):
        want = "1" if data == "mt_on" else "0"
        if mb_get_setting("mt_on", "0") == want:
            toast = "Already " + ("ENABLED" if want == "1" else "DISABLED")
        else:
            mb_put_setting("mt_on", want)
            log_activity(user.id, "Maintenance toggled", "enabled" if want == "1" else "disabled", "🛠")
            toast = "🔴 Maintenance ENABLED" if want == "1" else "🟢 Maintenance DISABLED"
        view = _mt_panel_view()
    elif data == "mt_page":
        view = _mt_page_view()
    elif data == "mt_reset":
        for key in MT_DEFAULTS:
            mb_put_setting(key, "")
        toast = "♻️ Restored default"
        view = _mt_page_view()
    elif data.startswith("mt_edit_") and data[len("mt_edit_"):] in _MT_FIELDS:
        field = data[len("mt_edit_"):]
        key, label, limit = _MT_FIELDS[field]
        context.user_data["mt_await"] = field
        cur = mb_get_setting(key, "") or MT_DEFAULTS[key] or "—"
        text = (f"✏️ <b>{label}</b>\n\nCurrent:\n<pre>{_e(cur)}</pre>\n"
                f"Send the new text (max {limit} characters), or send <code>default</code> to "
                + ("clear it." if field == "backat" else "restore the original."))
        view = (text, InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cancel", callback_data="mt_page")]]))
    else:
        view = _mt_panel_view()
    await q.answer(toast) if toast else await q.answer()
    await _mb_show(q, *view)


async def maintenance_text_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    field = context.user_data.get("mt_await")
    msg = update.effective_message
    user = update.effective_user
    if not field or not msg or not user or not is_admin(user.id):
        return
    text = (msg.text or "").strip()
    if text in _MB_LABELS:  # admin tapped a bottom-menu button instead of typing
        context.user_data.pop("mt_await", None)
        return
    key, label, limit = _MT_FIELDS[field]
    reset = text.lower() == "default"
    if not reset and (not text or len(text) > limit):
        await msg.reply_text(f"❌ Send 1–{limit} characters (or “default”). Try again.")
        raise ApplicationHandlerStop
    mb_put_setting(key, "" if reset else text)
    context.user_data.pop("mt_await", None)
    t, kb = _mt_page_view()
    await msg.reply_text(("♻️ Restored.\n\n" if reset else "✅ Saved.\n\n") + t,
                         parse_mode=ParseMode.HTML, reply_markup=kb)
    raise ApplicationHandlerStop


# ---------------------------------------------------------------------------
# Admin Panel › 📁 Backup / Restore
#   📥 Download Data File · 📤 Import Old Data (merge) · 🗑 Reset All Data (2-step, auto-backup first)
# ---------------------------------------------------------------------------
import tempfile as _tempfile
import glob as _glob

BK_LINE = "━━━━━━━━━━━━━━━━━━━━━━"
BK_MAX_IMPORT = 20 * 1024 * 1024  # Bot API download limit
_IMP_IGNORE = ["users", "admins", "banned_users", "user_settings", "user_lang", "app_settings"]
_IMP_DEDUPE = ["channels", "groups", "notifications", "join_buttons"]
_WIPE_TABLES = ["users", "admins", "channels", "groups", "posts", "post_images", "inline_buttons",
                "publishing_logs", "notifications", "user_settings", "user_lang", "banned_users",
                "app_settings", "join_buttons", "activity_logs"]


def _fmt_size(n: int) -> str:
    return f"{n / 1024:.1f} KB" if n < 1024 * 1024 else f"{n / 1024 / 1024:.1f} MB"


def backup_snapshot(tag: str = "database") -> str:
    """Consistent copy of the live database (safe with WAL) into BACKUP_DIR; returns its path."""
    os.makedirs(BACKUP_DIR, exist_ok=True)
    path = os.path.join(BACKUP_DIR, f"{tag}_{datetime.utcnow().strftime('%Y%m%d_%H%M%S')}.db")
    with db_conn() as src:
        dst = sqlite3.connect(path)
        try:
            src.backup(dst)
        finally:
            dst.close()
    for old in sorted(_glob.glob(os.path.join(BACKUP_DIR, "*.db")), key=os.path.getmtime)[:-20]:
        try:
            os.remove(old)
        except OSError:
            pass
    return path


def backup_stats() -> Dict[str, Any]:
    with db_conn() as conn:
        names = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name").fetchall()]
        counts = {n: conn.execute(f'SELECT COUNT(*) FROM "{n}"').fetchone()[0] for n in names}
    size = os.path.getsize(DB_PATH) if os.path.exists(DB_PATH) else 0
    return {"counts": counts, "rows": sum(counts.values()), "size": size}


def _bk_panel_view() -> Tuple[str, InlineKeyboardMarkup]:
    s = backup_stats()
    c = s["counts"]
    lines = "\n".join(f"• {_e(n)} — {v}" for n, v in c.items())
    text = (
        "📁 <b>BACKUP / RESTORE</b>\n" + BK_LINE + "\n\n"
        f"🗄 Database: <code>{_e(os.path.basename(DB_PATH))}</code>\n\n{lines}\n\n"
        f"👥 Users: {c.get('users', 0)} · 📝 Posts: {c.get('posts', 0)} · 🗂 Tables: {len(c)}\n"
        f"🧾 Total rows: {s['rows']}\n"
        f"💾 Backup size: {_fmt_size(s['size'])}\n\n"
        "📥 <b>Download Data File</b> — all data in one file\n"
        "📤 <b>Import Old Data</b> — send an old file and its data is added here"
    )
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("📥 Download Data File", callback_data="bk_dl", api_kwargs={"style": "success"})],
        [InlineKeyboardButton("📤 Import Old Data", callback_data="bk_import")],
        [InlineKeyboardButton("🗑 Reset All Data", callback_data="bk_reset1", api_kwargs={"style": "danger"})],
        [InlineKeyboardButton("♻️ Refresh", callback_data="admin_backup"),
         InlineKeyboardButton("⬅️ Back", callback_data="admin_panel", api_kwargs={"style": "danger"})],
    ])
    return text, kb


def backup_merge(path: str) -> Tuple[Dict[str, int], Dict[str, str]]:
    """Add the data of an old database file into the live one. Existing rows are never changed or deleted."""
    added: Dict[str, int] = {}
    skipped: Dict[str, str] = {}
    with db_conn() as conn:
        conn.execute("ATTACH DATABASE ? AS old", (path,))
        try:
            old_t = {r[0] for r in conn.execute("SELECT name FROM old.sqlite_master WHERE type='table'") if re.fullmatch(r'[A-Za-z0-9_]+', r[0] or '')}
            main_t = {r[0] for r in conn.execute("SELECT name FROM main.sqlite_master WHERE type='table'")}

            def common(t: str, drop_id: bool = False) -> List[str]:
                oc = [r[1] for r in conn.execute(f'PRAGMA old.table_info("{t}")')]
                mc = {r[1] for r in conn.execute(f'PRAGMA main.table_info("{t}")')}
                return [c for c in oc if c in mc and not (drop_id and c == "id")]

            def insert_unique(t: str, cols: List[str], vals: tuple) -> Optional[int]:
                where = " AND ".join(f'"{c}" IS ?' for c in cols)
                if conn.execute(f'SELECT 1 FROM main."{t}" WHERE {where}', vals).fetchone():
                    return None
                names = ", ".join(f'"{c}"' for c in cols)
                cur = conn.execute(f'INSERT OR IGNORE INTO main."{t}" ({names}) VALUES ({", ".join("?" * len(cols))})', vals)
                return cur.lastrowid if cur.rowcount else None

            def do_ignore(t: str) -> None:
                cols = common(t)
                if cols:
                    n = ", ".join(f'"{c}"' for c in cols)
                    conn.execute(f'INSERT OR IGNORE INTO main."{t}" ({n}) SELECT {n} FROM old."{t}"')

            def do_dedupe(t: str) -> None:
                cols = common(t, True)
                for row in conn.execute(f'SELECT {", ".join(chr(34) + c + chr(34) for c in cols)} FROM old."{t}"').fetchall():
                    insert_unique(t, cols, tuple(row))

            def do_posts(t: str) -> int:
                cols = common("posts", True)
                pmap: Dict[Any, int] = {}
                n = 0
                sel = ", ".join(f'"{c}"' for c in ["id"] + cols)
                for row in conn.execute(f'SELECT {sel} FROM old."posts"').fetchall():
                    row = tuple(row)
                    where = " AND ".join(f'"{c}" IS ?' for c in cols)
                    ex = conn.execute(f'SELECT id FROM main."posts" WHERE {where}', row[1:]).fetchone()
                    if ex:
                        pmap[row[0]] = ex[0]
                        continue
                    names = ", ".join(f'"{c}"' for c in cols)
                    cur = conn.execute(f'INSERT INTO main."posts" ({names}) VALUES ({", ".join("?" * len(cols))})', row[1:])
                    pmap[row[0]] = cur.lastrowid
                    n += 1
                for child in ("post_images", "inline_buttons", "publishing_logs"):
                    if child not in old_t or child not in main_t:
                        continue
                    ccols = common(child, True)
                    if "post_id" not in ccols:
                        continue
                    k = 0
                    for crow in conn.execute(f'SELECT {", ".join(chr(34) + c + chr(34) for c in ccols)} FROM old."{child}"').fetchall():
                        d = dict(zip(ccols, tuple(crow)))
                        if d["post_id"] not in pmap:
                            continue
                        d["post_id"] = pmap[d["post_id"]]
                        if insert_unique(child, ccols, tuple(d[c] for c in ccols)) is not None:
                            k += 1
                    if k:
                        added[child] = k
                return n

            def run(t: str, fn) -> None:
                if t not in old_t or t not in main_t:
                    return
                conn.execute("SAVEPOINT imp")
                before = conn.total_changes
                try:
                    ret = fn(t)
                    conn.execute("RELEASE imp")
                    added[t] = ret if ret is not None else conn.total_changes - before
                except sqlite3.Error as e:
                    conn.execute("ROLLBACK TO imp")
                    conn.execute("RELEASE imp")
                    skipped[t] = str(e)[:70]

            for t in _IMP_IGNORE:
                run(t, do_ignore)
            for t in ("channels", "groups"):
                run(t, do_dedupe)
            run("posts", do_posts)
            for t in ("notifications", "join_buttons"):
                run(t, do_dedupe)
        finally:
            conn.execute("DETACH DATABASE old")
    return added, skipped


def backup_wipe(keep_admin: int) -> None:
    with db_conn() as conn:
        have = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        conn.execute("BEGIN")
        try:
            for t in _WIPE_TABLES:
                if t in have:
                    conn.execute(f'DELETE FROM "{t}"')
            if "sqlite_sequence" in have:
                conn.execute("DELETE FROM sqlite_sequence")
            for aid in set(ADMIN_IDS) | {keep_admin}:
                conn.execute("INSERT OR IGNORE INTO admins (user_id, added_at, added_by) VALUES (?,?,?)",
                             (aid, datetime.utcnow().isoformat(), 0))
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        conn.execute("VACUUM")


def _bk_reload_caches() -> None:
    global _THEME
    mb_refresh()
    _THEME = mb_get_setting("theme", "mix")


async def backup_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    user = update.effective_user
    if not user or not is_admin(user.id):
        await q.answer("⛔ Access denied. Admins only.", show_alert=True)
        return
    data = q.data
    context.user_data.pop("bk_await", None)
    if data == "bk_dl":
        await q.answer("⏳ Preparing…")
        try:
            path = await asyncio.to_thread(backup_snapshot)
            s = await asyncio.to_thread(backup_stats)
            with open(path, "rb") as f:
                await context.bot.send_document(
                    q.message.chat_id, f, filename=os.path.basename(path),
                    caption=f"📥 Data file · {len(s['counts'])} tables · {s['rows']} rows · {_fmt_size(os.path.getsize(path))}\n"
                            "Keep it safe — use 📤 Import Old Data to restore it.")
        except (TelegramError, OSError, sqlite3.Error) as e:
            await q.message.reply_text(f"❌ Could not create the data file: {e}")
        return
    if data == "bk_import":
        context.user_data["bk_await"] = "import"
        await q.answer()
        await _mb_show(q, (
            "📤 <b>IMPORT OLD DATA</b>\n" + BK_LINE + "\n\n"
            "Send me the data file (<code>.db</code>) you downloaded before.\n\n"
            "• Its data is <b>added</b> here — nothing existing is deleted or overwritten.\n"
            "• A safety backup of the current data is made first.\n"
            "• Max file size: 20 MB."),
            InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cancel", callback_data="admin_backup")]]))
        return
    if data == "bk_reset1":
        context.user_data["bk_reset"] = _t2.time()
        await q.answer()
        await _mb_show(q, (
            "⚠️ <b>RESET ALL DATA</b>\n" + BK_LINE + "\n\n"
            "This will erase <b>everything</b>:\n"
            "• All users and selection history\n"
            "• Blocked users and extra admins\n"
            "• Join buttons, gate message and maintenance page\n"
            "• Bot settings and activity logs\n\n"
            "👉 <b>Step 1/2</b> — tap the button below to continue."),
            InlineKeyboardMarkup([
                [InlineKeyboardButton("⚠️ Continue (1/2)", callback_data="bk_reset2", api_kwargs={"style": "danger"})],
                [InlineKeyboardButton("❌ Cancel", callback_data="admin_backup")]]))
        return
    if data == "bk_reset2":
        if _t2.time() - context.user_data.get("bk_reset", 0) > 300:
            await q.answer("⌛ Session expired — start again.", show_alert=True)
            context.user_data.pop("bk_reset", None)
            await _mb_show(q, *_bk_panel_view())
            return
        context.user_data["bk_reset_ok"] = _t2.time()
        keep = sorted(set(ADMIN_IDS) | {user.id})
        who = f"Only you (<code>{user.id}</code>) will remain admin." if keep == [user.id] else \
            "Only you and the configured admins (" + ", ".join(f"<code>{i}</code>" for i in keep) + ") will remain admin."
        await q.answer()
        await _mb_show(q, (
            "⚠️ <b>RESET ALL DATA</b>\n" + BK_LINE + "\n\n"
            "This will erase <b>everything</b>.\n\n"
            f"🔒 {who}\n"
            "💾 A backup file is sent to you automatically before wiping — restore it later with <b>Import Old Data</b>.\n\n"
            "👉 <b>Step 2/2</b> — final confirmation. Pressing the button wipes the data."),
            InlineKeyboardMarkup([
                [InlineKeyboardButton("🗑 CONFIRM — DELETE EVERYTHING (2/2)", callback_data="bk_reset3", api_kwargs={"style": "danger"})],
                [InlineKeyboardButton("❌ Cancel", callback_data="admin_backup")]]))
        return
    if data == "bk_reset3":
        if _t2.time() - context.user_data.get("bk_reset_ok", 0) > 300:
            await q.answer("⌛ Session expired — start again.", show_alert=True)
            await _mb_show(q, *_bk_panel_view())
            return
        context.user_data.pop("bk_reset", None)
        context.user_data.pop("bk_reset_ok", None)
        await q.answer("⏳ Backing up…")
        try:  # the wipe only happens once the backup file has reached the admin
            path = await asyncio.to_thread(backup_snapshot, "before_reset")
            with open(path, "rb") as f:
                await context.bot.send_document(
                    q.message.chat_id, f, filename=os.path.basename(path),
                    caption="💾 Backup made before the reset. Restore it with 📤 Import Old Data.")
        except (TelegramError, OSError, sqlite3.Error) as e:
            await q.message.reply_text(f"❌ Reset cancelled — the backup could not be sent: {e}")
            return
        try:
            await asyncio.to_thread(backup_wipe, user.id)
            _bk_reload_caches()
        except sqlite3.Error as e:
            await q.message.reply_text(f"❌ Reset failed, nothing was changed: {e}")
            return
        await q.message.reply_text("🗑 <b>All data erased.</b> The bot is clean again.", parse_mode=ParseMode.HTML)
        await _mb_show(q, *_bk_panel_view())
        return
    await q.answer("♻️" if data == "admin_backup" else None)
    await _mb_show(q, *_bk_panel_view())


async def backup_import_received(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    user = update.effective_user
    if context.user_data.get("bk_await") != "import" or not msg or not msg.document or not user or not is_admin(user.id):
        return
    cancel = InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cancel", callback_data="admin_backup")]])
    doc = msg.document
    if doc.file_size and doc.file_size > BK_MAX_IMPORT:
        await msg.reply_text("❌ That file is larger than 20 MB. Send a smaller one.", reply_markup=cancel)
        raise ApplicationHandlerStop
    tmpdir = _tempfile.mkdtemp(prefix="bkimp_")
    tmp = os.path.join(tmpdir, "old.db")
    try:
        status = await msg.reply_text("⏳ Reading the file…")
        tg_file = await doc.get_file()
        await tg_file.download_to_drive(custom_path=tmp)
        with open(tmp, "rb") as f:
            head = f.read(16)
        if head != b"SQLite format 3\x00":
            await status.edit_text("❌ That is not a valid data file. Send the <code>.db</code> file from Download Data File.",
                                   parse_mode=ParseMode.HTML, reply_markup=cancel)
            raise ApplicationHandlerStop
        try:
            chk = sqlite3.connect(tmp)
            ok = chk.execute("PRAGMA quick_check").fetchone()[0] == "ok"
            chk.close()
        except sqlite3.Error:
            ok = False
        if not ok:
            await status.edit_text("❌ The file looks damaged and was not imported.", reply_markup=cancel)
            raise ApplicationHandlerStop
        await asyncio.to_thread(backup_snapshot, "before_import")
        added, skipped = await asyncio.to_thread(backup_merge, tmp)
        _bk_reload_caches()
        context.user_data.pop("bk_await", None)
        new = {t: n for t, n in added.items() if n}
        lines = ["✅ <b>Import finished</b>", ""]
        if new:
            lines += [f"• {_e(t)} — +{n}" for t, n in new.items()]
        else:
            lines.append("Nothing new — everything in that file was already here.")
        if skipped:
            lines += ["", "⚠️ Skipped: " + ", ".join(f"{_e(t)} ({_e(r)})" for t, r in skipped.items())]
        if not added and not skipped:
            lines = ["❌ No matching tables were found in that file."]
        await status.edit_text("\n".join(lines), parse_mode=ParseMode.HTML)
        t, kb = _bk_panel_view()
        await msg.reply_text(t, parse_mode=ParseMode.HTML, reply_markup=kb)
    except (TelegramError, OSError, sqlite3.Error) as e:
        logger.error("Import failed: %s", e)
        await msg.reply_text(f"❌ Import failed, nothing was changed: {e}", reply_markup=cancel)
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    raise ApplicationHandlerStop


# ---------------------------------------------------------------------------
# Admin Panel › 👥 Users  (User Management: list, search by ID/@username, profile, block, delete)
# ---------------------------------------------------------------------------
UM_PAGE = 8


def _um_name(r: Any) -> str:
    return (r["first_name"] or r["username"] or str(r["user_id"])).strip()


def _um_ts(s: Optional[str]) -> str:
    return (s or "—")[:19].replace("T", " ")


def um_page_data(page: int) -> Tuple[List[sqlite3.Row], int, int]:
    with db_conn() as conn:
        total = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        pages = max(1, -(-total // UM_PAGE))
        page = min(max(page, 1), pages)
        rows = conn.execute(
            "SELECT user_id, username, first_name, is_banned FROM users ORDER BY joined_at DESC, user_id LIMIT ? OFFSET ?",
            (UM_PAGE, (page - 1) * UM_PAGE)).fetchall()
    return rows, total, page


def _um_list_view(page: int) -> Tuple[str, InlineKeyboardMarkup, int]:
    rows, total, page = um_page_data(page)
    pages = max(1, -(-total // UM_PAGE))
    lines = [
        "👥 <b>User Management</b>\n",
        f"📊 Total users: {total} · 📄 Page {page}/{pages}\n",
        "Send the user's <b>Telegram ID</b> (or @username) to open their profile.\n",
    ]
    kb_rows: List[List[InlineKeyboardButton]] = []
    for i, r in enumerate(rows, (page - 1) * UM_PAGE + 1):
        lines.append(f"{i}. {_e(_um_name(r))} — <code>{r['user_id']}</code>")
        mark = "🚫" if r["is_banned"] else "👤"
        kb_rows.append([InlineKeyboardButton(f"{mark} {_um_name(r)}"[:60], callback_data=f"um_u_{r['user_id']}")])
    if not rows:
        lines.append("No users registered yet.")
    kb_rows.append([InlineKeyboardButton("⬅️ Prev", callback_data=f"um_l_{max(page - 1, 1)}"),
                    InlineKeyboardButton("Next ➡️", callback_data=f"um_l_{min(page + 1, pages)}")])
    kb_rows.append([InlineKeyboardButton("⬅️ Return to Admin Panel", callback_data="admin_panel")])
    return "\n".join(lines), InlineKeyboardMarkup(kb_rows), page


def _um_profile_view(uid: int, with_open: bool = True) -> Optional[Tuple[str, InlineKeyboardMarkup]]:
    with db_conn() as conn:
        r = conn.execute("SELECT * FROM users WHERE user_id=?", (uid,)).fetchone()
        if not r:
            return None
        posts = conn.execute("SELECT COUNT(*) FROM posts WHERE user_id=?", (uid,)).fetchone()[0]
        chans = conn.execute("SELECT COUNT(*) FROM channels WHERE user_id=?", (uid,)).fetchone()[0]
        grps = conn.execute("SELECT COUNT(*) FROM groups WHERE user_id=?", (uid,)).fetchone()[0]
    banned = is_banned(uid)
    admin = is_admin(uid)
    uname = r["username"]
    prem = r["is_premium"] if "is_premium" in r.keys() else None
    prem_txt = "❓ Unknown" if prem is None else ("✅ Yes" if prem else "❌ No")
    status = ("🔴 Blocked" if banned else "🟢 Active") + (" · 👑 Admin" if admin else "")
    first = [f"🆔 ID › <code>{uid}</code>", f"🔗 Username › {('@' + _e(uname)) if uname else '—'}"]
    if uname:
        first.append(f'🌐 Profile › <a href="https://t.me/{_e(uname)}">t.me/{_e(uname)}</a>')
    first.append(f"🚦 Status › {status}")
    second = [
        f"💎 Premium › {prem_txt}",
        f"📝 Posts › {posts}",
        f"📢 Channels › {chans} · 👥 Groups › {grps}",
        f"📅 Joined › {_um_ts(r['joined_at'])}",
        f"🕒 Last Active › {_um_ts(r['last_activity'])}",
    ]
    text = (
        "👤 <b>USER PROFILE</b>\n\n"
        f"✨ <b>{_e(_um_name(r))}</b>\n\n"
        f"<blockquote>{chr(10).join(first)}</blockquote>\n"
        f"<blockquote>{chr(10).join(second)}</blockquote>"
    )
    rows: List[List[InlineKeyboardButton]] = []
    if with_open:
        url = f"https://t.me/{uname}" if uname else f"tg://user?id={uid}"
        rows.append([InlineKeyboardButton("👤 Open Profile", url=url)])
    if not admin:
        rows.append([
            InlineKeyboardButton("✅ Unblock" if banned else "🚫 Block", callback_data=f"um_{'ub' if banned else 'b'}_{uid}"),
            InlineKeyboardButton("🗑 Delete User", callback_data=f"um_d_{uid}", api_kwargs={"style": "danger"}),
        ])
    rows.append([InlineKeyboardButton("🔎 Search Another User", callback_data="um_s", api_kwargs={"style": "success"})])
    rows.append([InlineKeyboardButton("📄 Back to List", callback_data="um_l_0")])
    rows.append([InlineKeyboardButton("⬅️ Return to Admin Panel", callback_data="admin_panel")])
    return text, InlineKeyboardMarkup(rows)


def um_delete_user(uid: int) -> None:
    with db_conn() as conn:
        conn.execute("BEGIN")
        try:
            for (pid,) in [tuple(x) for x in conn.execute("SELECT id FROM posts WHERE user_id=?", (uid,)).fetchall()]:
                for t in ("post_images", "inline_buttons", "publishing_logs"):
                    conn.execute(f"DELETE FROM {t} WHERE post_id=?", (pid,))
            conn.execute("DELETE FROM publishing_logs WHERE user_id=?", (uid,))
            for t in ("posts", "channels", "groups", "notifications", "user_settings", "user_lang", "users"):
                conn.execute(f"DELETE FROM {t} WHERE user_id=?", (uid,))
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise


def _um_strip_url(kb: InlineKeyboardMarkup) -> InlineKeyboardMarkup:
    rows = [[b for b in row if not getattr(b, "url", None)] for row in kb.inline_keyboard]
    return InlineKeyboardMarkup([r for r in rows if r])


async def _um_render(q_or_msg: Any, text: str, kb: InlineKeyboardMarkup, edit: bool) -> None:
    async def send(markup: InlineKeyboardMarkup) -> None:
        if edit:
            await q_or_msg.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=markup)
        else:
            await q_or_msg.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=markup)
    try:
        await send(kb)
    except BadRequest as e:
        if "not modified" in str(e).lower():
            return
        try:  # e.g. Telegram refuses a tg://user link because of the user's privacy settings
            await send(_um_strip_url(kb))
        except BadRequest:
            target = q_or_msg.message if edit else q_or_msg
            await target.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=_um_strip_url(kb))


async def admin_users_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Entry point of 👥 Users (also used by leave_conv)."""
    q = update.callback_query
    user = update.effective_user
    if not user or not is_admin(user.id):
        await q.answer("⛔ Access denied. Admins only.", show_alert=True)
        return
    await q.answer()
    context.user_data["um_await"] = "search"
    text, kb, page = _um_list_view(context.user_data.get("um_page", 1))
    context.user_data["um_page"] = page
    await _um_render(q, text, kb, edit=True)


async def um_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    user = update.effective_user
    if not user or not is_admin(user.id):
        await q.answer("⛔ Access denied. Admins only.", show_alert=True)
        return
    parts = q.data.split("_")
    op = parts[1]
    arg = int(parts[2]) if len(parts) > 2 else 0
    toast: Optional[str] = None
    context.user_data["um_await"] = "search"

    def profile_or_list(uid: int):
        v = _um_profile_view(uid)
        if v:
            return v
        t, k, _ = _um_list_view(context.user_data.get("um_page", 1))
        return t, k

    if op == "l":
        t, k, page = _um_list_view(arg or context.user_data.get("um_page", 1))
        if arg and page == context.user_data.get("um_page") and arg != page:
            toast = "No more pages"
        context.user_data["um_page"] = page
        view = (t, k)
    elif op == "u":
        view = profile_or_list(arg)
    elif op == "b":
        if is_admin(arg):
            await q.answer("⛔ You can't block an admin.", show_alert=True)
            return
        ban_user(arg, "banned by admin")
        log_activity(update.effective_user.id, "User banned", f"user {arg}", "🚫")
        await notify_user(context, arg, "🚫 Banned", "You have been banned from using this bot.")
        toast = "🚫 User blocked"
        view = profile_or_list(arg)
    elif op == "ub":
        unban_user(arg)
        log_activity(update.effective_user.id, "User unbanned", f"user {arg}", "✅")
        await notify_user(context, arg, "✅ Unbanned", "You have been unbanned. You can use the bot again.")
        toast = "✅ User unblocked"
        view = profile_or_list(arg)
    elif op == "d":
        if is_admin(arg):
            await q.answer("⛔ You can't delete an admin.", show_alert=True)
            return
        view = (
            f"🗑 <b>Delete user <code>{arg}</code>?</b>\n\n"
            "This removes the user and their channels, groups, posts and settings from the bot's database.\n"
            "If they were blocked, the block stays. They can return by sending /start.",
            InlineKeyboardMarkup([
                [InlineKeyboardButton("🗑 Yes, delete", callback_data=f"um_dc_{arg}", api_kwargs={"style": "danger"})],
                [InlineKeyboardButton("❌ Cancel", callback_data=f"um_u_{arg}")]]))
    elif op == "dc":
        if is_admin(arg):
            await q.answer("⛔ You can't delete an admin.", show_alert=True)
            return
        await asyncio.to_thread(um_delete_user, arg)
        toast = "🗑 User deleted"
        t, k, page = _um_list_view(context.user_data.get("um_page", 1))
        context.user_data["um_page"] = page
        view = (t, k)
    elif op == "s":
        view = ("🔎 <b>Search User</b>\n\nSend the user's <b>Telegram ID</b> or <b>@username</b>.\n"
                "<i>They must have started this bot before.</i>",
                InlineKeyboardMarkup([[InlineKeyboardButton("📄 Back to List", callback_data="um_l_0")]]))
    else:
        view = profile_or_list(0)
    await q.answer(toast) if toast else await q.answer()
    await _um_render(q, view[0], view[1], edit=True)


async def um_text_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    user = update.effective_user
    if context.user_data.get("um_await") != "search" or not msg or not user or not is_admin(user.id):
        return
    text = (msg.text or "").strip()
    if not text or text in _MB_LABELS:  # admin tapped a bottom-menu button instead of typing
        context.user_data.pop("um_await", None)
        return
    ref = re.sub(r"^(https?://)?t\.me/", "", text).lstrip("@").strip("/ ")
    with db_conn() as conn:
        if ref.isdigit():
            row = conn.execute("SELECT user_id FROM users WHERE user_id=?", (int(ref),)).fetchone()
        else:
            row = conn.execute("SELECT user_id FROM users WHERE LOWER(username)=LOWER(?)", (ref,)).fetchone()
    view = _um_profile_view(row["user_id"]) if row else None
    if not view:
        await msg.reply_text(
            "❌ User not found. Send a Telegram ID or @username of someone who has started this bot.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("📄 Back to List", callback_data="um_l_0")]]))
        raise ApplicationHandlerStop
    await _um_render(msg, view[0], view[1], edit=False)
    raise ApplicationHandlerStop


# ---------------------------------------------------------------------------
# Admin Panel › 📢 Broadcast  (Broadcast Studio: audience → type → content → buttons → send)
# ---------------------------------------------------------------------------
BC_LINE = ""
BC_STEPS = {1: "Audience", 2: "Type", 3: "Content", 4: "Buttons", 5: "Review"}
BC_COLORS = {"blue": "primary", "green": "success", "red": "danger", "plain": None, "auto": "auto"}
BC_TYPE_ICON = {"text": "📝", "image": "🖼", "video": "🎬"}
BC_MAX_BUTTONS = 10
_BC_RUNNING = False
_BC_TASKS: Set[Any] = set()


def _bc_head(step: int) -> str:
    return f"📢 <b>BROADCAST STUDIO</b>\n{'▰' * step}{'▱' * (5 - step)} <b>Step {step} of 5 · {BC_STEPS[step]}</b>\n"


def _bc_aud_label(d: Dict[str, Any]) -> str:
    return "All active users" if d.get("aud") == "all" else f"{_e(d.get('uname') or '')} (<code>{d.get('uid')}</code>)"


def _bc_summary(d: Dict[str, Any], with_type: bool = False) -> str:
    s = f"🎯 To › {_bc_aud_label(d)}"
    if with_type and d.get("type"):
        s += f"\n{BC_TYPE_ICON[d['type']]} Type › {d['type'].capitalize()}"
    return f"<blockquote>{s}</blockquote>\n"


def _bc_cancel_row() -> List[InlineKeyboardButton]:
    return [InlineKeyboardButton("❌ Cancel", callback_data="bc_cancel")]


def _bc_recipients(d: Dict[str, Any]) -> List[int]:
    return get_all_user_ids(include_banned=False) if d["aud"] == "all" else [d["uid"]]


def _bc_style(name: Optional[str], label: str) -> Optional[str]:
    if name in (None, "plain"):
        return None
    if name == "auto":
        return _auto_style(label, None)
    return BC_COLORS.get(name)


def _bc_markup(d: Dict[str, Any]) -> Optional[InlineKeyboardMarkup]:
    rows = []
    for row in d.get("buttons") or []:
        r = []
        for b in row:
            style = _bc_style(b["color"], b["label"])
            r.append(_BaseInlineKeyboardButton(b["label"], url=b["url"], api_kwargs={"style": style} if style else None))
        rows.append(r)
    return InlineKeyboardMarkup(rows) if rows else None


def bc_parse_buttons(text: str, default_color: str) -> Tuple[Optional[List[List[Dict[str, str]]]], Optional[str]]:
    rows: List[List[Dict[str, str]]] = []
    total = 0
    for ln in text.splitlines():
        ln = ln.strip()
        if not ln:
            continue
        row = []
        for part in ln.split("&&"):
            bits = [b.strip() for b in part.split("|")]
            if len(bits) < 2 or not bits[0]:
                return None, f"“{ln}” — use the format  Text | https://link"
            label, url = bits[0], bits[1]
            if len(label) > 60:
                return None, f"“{label[:20]}…” — button text is too long (max 60)."
            if re.match(r"^t\.me/", url, re.IGNORECASE):
                url = "https://" + url
            if not is_valid_url(url):
                return None, f"“{url[:40]}” is not a valid link (it must start with https://)."
            colour = bits[2].lower() if len(bits) > 2 and bits[2] else default_color
            if colour not in BC_COLORS:
                return None, f"“{colour}” is not a colour — use blue, green, red, auto or plain."
            row.append({"label": label, "url": url, "color": colour})
            total += 1
        if len(row) > 3:
            return None, "Max 3 buttons in one row."
        rows.append(row)
    if total == 0:
        return None, "No buttons found."
    if total > BC_MAX_BUTTONS:
        return None, f"Max {BC_MAX_BUTTONS} buttons ({total} sent)."
    return rows, None


async def _bc_send(bot: Any, chat_id: int, d: Dict[str, Any]) -> None:
    kb = _bc_markup(d)
    ents = json_to_entities(d.get("entities"))
    if d["type"] == "text":
        await bot.send_message(chat_id, d["text"], entities=ents, reply_markup=kb, disable_web_page_preview=True)
    elif d["type"] == "image":
        await bot.send_photo(chat_id, d["file_id"], caption=d.get("text") or None, caption_entities=ents, reply_markup=kb)
    else:
        await bot.send_video(chat_id, d["file_id"], caption=d.get("text") or None, caption_entities=ents, reply_markup=kb)


# --- screens -----------------------------------------------------------------
def _bc_view_audience() -> Tuple[str, InlineKeyboardMarkup]:
    return (_bc_head(1) + "\n👥 <b>Who should receive this message?</b>\n<i>Choose everyone, or one specific person.</i>",
            InlineKeyboardMarkup([[InlineKeyboardButton("👥 All Users", callback_data="bc_all"),
                                   InlineKeyboardButton("👤 Single User", callback_data="bc_single", api_kwargs={"style": "success"})],
                                  _bc_cancel_row()]))


def _bc_view_single() -> Tuple[str, InlineKeyboardMarkup]:
    return (_bc_head(1) + "\n👤 <b>Single user</b>\nSend the user's <b>Telegram ID</b> or <b>@username</b>.\n"
            "<i>They must have started this bot before.</i>",
            InlineKeyboardMarkup([_bc_cancel_row()]))


def _bc_view_type(d: Dict[str, Any]) -> Tuple[str, InlineKeyboardMarkup]:
    return (_bc_head(2) + "\n" + _bc_summary(d) + "\n🧩 <b>What do you want to send?</b>\n<i>Pick the format of your broadcast.</i>",
            InlineKeyboardMarkup([[InlineKeyboardButton("📝 Text", callback_data="bc_t_text"),
                                   InlineKeyboardButton("🖼 Image", callback_data="bc_t_image", api_kwargs={"style": "success"})],
                                  [InlineKeyboardButton("🎬 Video", callback_data="bc_t_video", api_kwargs={"style": "success"})],
                                  _bc_cancel_row()]))


def _bc_view_content(d: Dict[str, Any]) -> Tuple[str, InlineKeyboardMarkup]:
    ask = {"text": "Send the <b>message text</b>. Bold, links and emoji are kept.",
           "image": "Send the <b>photo</b>. Add a caption if you want one.",
           "video": "Send the <b>video</b>. Add a caption if you want one."}[d["type"]]
    return (_bc_head(3) + "\n" + _bc_summary(d, True) + f"\n✍️ <b>Your content</b>\n{ask}",
            InlineKeyboardMarkup([_bc_cancel_row()]))


def _bc_view_buttons(d: Dict[str, Any]) -> Tuple[str, InlineKeyboardMarkup]:
    cur = d.get("color", "auto")
    text = (
        _bc_head(4) + "\n" + _bc_summary(d, True) + "\n"
        "🔗 <b>Add Buttons</b> <i>(optional)</i>\n\n"
        "1️⃣ <b>One button per line</b>\n<pre>Shop | https://t.me/yourbot</pre>\n"
        "2️⃣ <b>Two in a row</b> (join with &amp;&amp;)\n<pre>News | https://t.me/news &amp;&amp; Help | https://t.me/help</pre>\n"
        "3️⃣ <b>Custom colour</b> (add at the end)\n<pre>Shop | https://t.me/yourbot | green</pre>\n"
        "<i>Colours: blue · green · red · auto · plain</i>\n\n"
        f"🎯 <b>Default colour</b> › {cur.capitalize()}\n"
        f"<i>Pick a colour below, then send your buttons (max {BC_MAX_BUTTONS}) or tap Skip.</i>"
    )

    def cb(name: str, label: str, style: Optional[str]) -> InlineKeyboardButton:
        kw = {"api_kwargs": {"style": style}} if style else {}
        return InlineKeyboardButton(("✅ " if cur == name else "") + label, callback_data=f"bc_c_{name}", **kw)

    kb = InlineKeyboardMarkup([
        [cb("blue", "Blue", "primary"), cb("green", "Green", "success"), cb("red", "Red", "danger")],
        [cb("auto", "Auto", None), cb("plain", "⚪ Plain", None)],
        [InlineKeyboardButton("⏭ Skip Buttons", callback_data="bc_skip"), InlineKeyboardButton("❌ Cancel", callback_data="bc_cancel")],
    ])
    return text, kb


def _bc_view_review(d: Dict[str, Any]) -> Tuple[str, InlineKeyboardMarkup]:
    n = len(_bc_recipients(d))
    nb = sum(len(r) for r in d.get("buttons") or [])
    text = (_bc_head(5) + "\n" + _bc_summary(d, True) +
            f"\n👥 Recipients › <b>{n}</b>\n🔗 Buttons › <b>{nb}</b>\n\n"
            "👆 <i>That is exactly what they will receive.</i>\n"
            "🚀 Tap <b>Send Broadcast</b> to deliver it now.")
    return text, InlineKeyboardMarkup([
        [InlineKeyboardButton("🚀 Send Broadcast", callback_data="bc_send", api_kwargs={"style": "success"})],
        [InlineKeyboardButton("🔗 Edit Buttons", callback_data="bc_edit"), InlineKeyboardButton("❌ Cancel", callback_data="bc_cancel")],
    ])


async def _bc_show(q: Any, view: Tuple[str, InlineKeyboardMarkup]) -> None:
    await _mb_show(q, *view)


async def _bc_goto_buttons(context: ContextTypes.DEFAULT_TYPE, q: Any, d: Dict[str, Any]) -> None:
    d["step"] = "buttons"
    context.user_data["bc_await"] = "buttons"
    await _bc_show(q, _bc_view_buttons(d))


async def _bc_goto_review(context: ContextTypes.DEFAULT_TYPE, chat_id: int, d: Dict[str, Any]) -> None:
    d["step"] = "review"
    context.user_data.pop("bc_await", None)
    try:
        await _bc_send(context.bot, chat_id, d)
    except TelegramError as e:
        await context.bot.send_message(chat_id, f"⚠️ Preview failed: {e}")
    t, kb = _bc_view_review(d)
    await context.bot.send_message(chat_id, t, parse_mode=ParseMode.HTML, reply_markup=kb)


async def _bc_run(bot: Any, chat_id: int, status_id: int, recipients: List[int], d: Dict[str, Any]) -> None:
    global _BC_RUNNING
    sent = blocked = failed = 0
    t0 = _t2.time()
    total = len(recipients)

    async def status(done: bool = False) -> None:
        head = "📢 <b>BROADCAST FINISHED</b>" if done else "📤 <b>Broadcasting…</b>"
        txt = (f"{head}\n\n✅ Delivered › {sent}\n🚫 Blocked the bot › {blocked}\n❌ Failed › {failed}\n"
               f"📊 Progress › {sent + blocked + failed}/{total}\n⏱ Time › {int(_t2.time() - t0)}s")
        try:
            await bot.edit_message_text(txt, chat_id=chat_id, message_id=status_id, parse_mode=ParseMode.HTML)
        except TelegramError:
            pass

    try:
        for i, uid in enumerate(recipients, 1):
            try:
                await _bc_send(bot, uid, d)
                sent += 1
            except RetryAfter as e:
                ra = e.retry_after
                await asyncio.sleep((ra.total_seconds() if hasattr(ra, "total_seconds") else float(ra)) + 1)
                try:
                    await _bc_send(bot, uid, d)
                    sent += 1
                except TelegramError:
                    failed += 1
            except Forbidden:
                blocked += 1
            except TelegramError as e:
                failed += 1
                logger.warning("Broadcast to %s failed: %s", uid, e)
            if i % 20 == 0:
                await status()
            await asyncio.sleep(0.05)
    finally:
        _BC_RUNNING = False
    await status(done=True)
    logger.info("Broadcast done: sent=%s blocked=%s failed=%s", sent, blocked, failed)


async def bc_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    global _BC_RUNNING
    q = update.callback_query
    user = update.effective_user
    if not user or not is_admin(user.id):
        await q.answer("⛔ Access denied. Admins only.", show_alert=True)
        return
    op = q.data[len("bc_"):]
    d: Dict[str, Any] = context.user_data.get("bc") or {}
    if op == "open":
        context.user_data["bc"] = {"step": "audience", "color": "auto"}
        context.user_data.pop("bc_await", None)
        await q.answer()
        await _bc_show(q, _bc_view_audience())
        return
    if op == "cancel":
        context.user_data.pop("bc", None)
        context.user_data.pop("bc_await", None)
        await q.answer("❌ Cancelled")
        await _bc_show(q, (admin_panel_text(user.first_name or "") + "\n\n❌ <i>Broadcast cancelled.</i>", admin_panel_keyboard()))
        return
    if not d:
        await q.answer("⌛ Session expired — open 📢 Broadcast again.", show_alert=True)
        return
    if op == "all":
        d.update(aud="all", step="type")
        await q.answer()
        await _bc_show(q, _bc_view_type(d))
    elif op == "single":
        d["step"] = "uid"
        context.user_data["bc_await"] = "uid"
        await q.answer()
        await _bc_show(q, _bc_view_single())
    elif op.startswith("t_") and op[2:] in BC_TYPE_ICON:
        if not d.get("aud"):
            await q.answer("Choose an audience first.", show_alert=True)
            return
        d.update(type=op[2:], step="content")
        for k in ("text", "entities", "file_id"):
            d.pop(k, None)
        context.user_data["bc_await"] = "content"
        await q.answer()
        await _bc_show(q, _bc_view_content(d))
    elif op.startswith("c_") and op[2:] in BC_COLORS:
        d["color"] = op[2:]
        context.user_data["bc_await"] = "buttons"
        await q.answer(f"🎯 Default colour: {op[2:].capitalize()}")
        await _bc_show(q, _bc_view_buttons(d))
    elif op == "skip":
        d["buttons"] = []
        await q.answer()
        await _bc_goto_review(context, q.message.chat_id, d)
    elif op == "edit":
        await q.answer()
        await _bc_goto_buttons(context, q, d)
    elif op == "send":
        if d.get("step") != "review" or not d.get("type"):
            await q.answer("⌛ Session expired — open 📢 Broadcast again.", show_alert=True)
            return
        if _BC_RUNNING:
            await q.answer("⏳ Another broadcast is still running.", show_alert=True)
            return
        recipients = _bc_recipients(d)
        if not recipients:
            await q.answer("No recipients.", show_alert=True)
            return
        await q.answer("🚀 Sending…")
        log_activity(user.id, "Broadcast sent", f"{len(recipients)} recipients · {d.get('type')}", "📣")
        snapshot = dict(d)
        context.user_data.pop("bc", None)
        context.user_data.pop("bc_await", None)
        try:
            await q.edit_message_reply_markup(reply_markup=None)
        except TelegramError:
            pass
        status = await context.bot.send_message(q.message.chat_id, f"📤 <b>Broadcasting…</b>\n\n0/{len(recipients)}", parse_mode=ParseMode.HTML)
        _BC_RUNNING = True
        task = asyncio.create_task(_bc_run(context.bot, q.message.chat_id, status.message_id, recipients, snapshot))
        _BC_TASKS.add(task)
        task.add_done_callback(_BC_TASKS.discard)
    else:
        await q.answer()


async def bc_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    state = context.user_data.get("bc_await")
    msg = update.effective_message
    user = update.effective_user
    d: Dict[str, Any] = context.user_data.get("bc") or {}
    if not state or not d or not msg or not user or not is_admin(user.id):
        return
    chat_id = msg.chat_id
    cancel = InlineKeyboardMarkup([_bc_cancel_row()])
    if msg.text and msg.text in _MB_LABELS:  # admin tapped a bottom-menu button instead
        context.user_data.pop("bc_await", None)
        return
    if state == "uid":
        if not msg.text:
            return
        ref = re.sub(r"^(https?://)?t\.me/", "", msg.text.strip()).lstrip("@").strip("/ ")
        with db_conn() as conn:
            row = (conn.execute("SELECT user_id, first_name, username FROM users WHERE user_id=?", (int(ref),)).fetchone()
                   if ref.isdigit() else
                   conn.execute("SELECT user_id, first_name, username FROM users WHERE LOWER(username)=LOWER(?)", (ref,)).fetchone())
        if not row:
            await msg.reply_text("❌ User not found. Send a Telegram ID or @username of someone who started this bot.", reply_markup=cancel)
            raise ApplicationHandlerStop
        d.update(aud="single", uid=row["user_id"], uname=row["first_name"] or row["username"] or str(row["user_id"]), step="type")
        context.user_data.pop("bc_await", None)
        t, kb = _bc_view_type(d)
        await msg.reply_text(t, parse_mode=ParseMode.HTML, reply_markup=kb)
        raise ApplicationHandlerStop
    if state == "content":
        kind = d.get("type")
        if kind == "text":
            if not msg.text:
                await msg.reply_text("❌ Please send text for this broadcast.", reply_markup=cancel)
                raise ApplicationHandlerStop
            if len(msg.text) > 4096:
                await msg.reply_text("❌ Too long (max 4096 characters).", reply_markup=cancel)
                raise ApplicationHandlerStop
            d.update(text=msg.text, entities=entities_to_json(msg.entities))
        else:
            media = (msg.photo[-1] if msg.photo else None) if kind == "image" else msg.video
            if not media:
                await msg.reply_text(f"❌ Please send a {'photo' if kind == 'image' else 'video'}.", reply_markup=cancel)
                raise ApplicationHandlerStop
            cap = msg.caption or ""
            if len(cap) > 1024:
                await msg.reply_text("❌ Caption too long (max 1024 characters).", reply_markup=cancel)
                raise ApplicationHandlerStop
            d.update(file_id=media.file_id, text=cap, entities=entities_to_json(msg.caption_entities))
        d["step"] = "buttons"
        context.user_data["bc_await"] = "buttons"
        t, kb = _bc_view_buttons(d)
        await msg.reply_text(t, parse_mode=ParseMode.HTML, reply_markup=kb)
        raise ApplicationHandlerStop
    if state == "buttons":
        if not msg.text:
            return
        rows, err = bc_parse_buttons(msg.text, d.get("color", "auto"))
        if err:
            await msg.reply_text(f"❌ {err}\n\nTry again, or tap Skip Buttons.", reply_markup=cancel)
            raise ApplicationHandlerStop
        d["buttons"] = rows
        await _bc_goto_review(context, chat_id, d)
        raise ApplicationHandlerStop


# ---------------------------------------------------------------------------
# Admin Panel › 👮 Manage Admins  (owner = ADMIN_IDS; only the owner can add / remove admins)
# ---------------------------------------------------------------------------
def is_owner(user_id: int) -> bool:
    return user_id in ADMIN_IDS


def ma_extra_admins() -> List[Dict[str, Any]]:
    with db_conn() as conn:
        rows = conn.execute(
            "SELECT a.user_id, a.added_at, u.first_name, u.username FROM admins a "
            "LEFT JOIN users u ON u.user_id = a.user_id ORDER BY a.added_at, a.user_id").fetchall()
    return [dict(r) for r in rows if r["user_id"] not in ADMIN_IDS]


def _ma_label(r: Dict[str, Any]) -> str:
    return (r.get("first_name") or (("@" + r["username"]) if r.get("username") else "") or str(r["user_id"])).strip()


def _ma_view(owner_view: bool) -> Tuple[str, InlineKeyboardMarkup]:
    extras = ma_extra_admins()
    owners = ", ".join(f"<code>{i}</code>" for i in sorted(ADMIN_IDS)) or "—"
    lines = [
        "<blockquote>👮 <b>MANAGE ADMINS</b></blockquote>\n",
        f"👑 <b>Owner</b> › {owners}",
        f"👥 <b>Extra Admins</b> › {len(extras)}  <i>(no limit)</i>\n",
    ]
    if extras:
        for i, r in enumerate(extras, 1):
            uname = f" · @{_e(r['username'])}" if r.get("username") else ""
            lines.append(f"{i}. {_e(_ma_label(r))}{uname} — <code>{r['user_id']}</code>")
        lines.append("")
    else:
        lines.append("<i>No extra admins yet. Tap ➕ Add Admin to add one.</i>\n")
    lines.append("ℹ️ <i>Admins get the full control panel. Only you (the owner) can add or remove admins.</i>")
    rows: List[List[InlineKeyboardButton]] = []
    if owner_view:
        for r in extras:
            rows.append([InlineKeyboardButton(f"🗑 Remove {_ma_label(r)}"[:60], callback_data=f"ma_rm_{r['user_id']}",
                                              api_kwargs={"style": "danger"})])
        rows.append([InlineKeyboardButton("➕ Add Admin", callback_data="ma_add", api_kwargs={"style": "success"})])
    rows.append([InlineKeyboardButton("↩️ Return to Admin Panel", callback_data="admin_panel", api_kwargs={"style": "success"})])
    return "\n".join(lines), InlineKeyboardMarkup(rows)


async def manage_admins_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    user = update.effective_user
    if not user or not is_admin(user.id):
        await q.answer("⛔ Access denied. Admins only.", show_alert=True)
        return
    owner = is_owner(user.id)
    data = q.data
    context.user_data.pop("ma_await", None)
    toast: Optional[str] = None
    if data == "admin_manage":
        view = _ma_view(owner)
    elif not owner:
        await q.answer("⛔ Only the owner can change admins.", show_alert=True)
        return
    elif data == "ma_add":
        context.user_data["ma_await"] = "add"
        await q.answer()
        await _mb_show(q,
            "➕ <b>Add Admin</b>\n\nSend the new admin's <b>Telegram ID</b> or <b>@username</b>.\n"
            "<i>An @username only works if that person has started this bot. A numeric ID always works.</i>",
            InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cancel", callback_data="admin_manage", api_kwargs={"style": "danger"})]]))
        return
    elif data.startswith("ma_rmok_"):
        uid = int(data.rsplit("_", 1)[-1])
        if uid in ADMIN_IDS:
            await q.answer("⛔ The owner can't be removed.", show_alert=True)
            return
        with db_conn() as conn:
            conn.execute("DELETE FROM admins WHERE user_id=?", (uid,))
        log_activity(user.id, "Admin removed", f"user {uid}", "👮")
        await notify_user(context, uid, "👮 Admin removed", "You are no longer an admin of this bot.")
        toast = "🗑 Admin removed"
        view = _ma_view(owner)
    elif data.startswith("ma_rm_"):
        uid = int(data.rsplit("_", 1)[-1])
        view = (f"🗑 <b>Remove admin <code>{uid}</code>?</b>\n\nThey will lose access to the Admin Panel immediately.",
                InlineKeyboardMarkup([
                    [InlineKeyboardButton("🗑 Yes, remove", callback_data=f"ma_rmok_{uid}", api_kwargs={"style": "danger"})],
                    [InlineKeyboardButton("⬅️ Back", callback_data="admin_manage", api_kwargs={"style": "primary"})]]))
    else:
        view = _ma_view(owner)
    await q.answer(toast) if toast else await q.answer()
    await _mb_show(q, *view)


async def manage_admins_text_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    user = update.effective_user
    if context.user_data.get("ma_await") != "add" or not msg or not user or not is_owner(user.id):
        return
    text = (msg.text or "").strip()
    if not text or text in _MB_LABELS:  # owner tapped a bottom-menu button instead of typing
        context.user_data.pop("ma_await", None)
        return
    cancel = InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cancel", callback_data="admin_manage", api_kwargs={"style": "danger"})]])
    ref = re.sub(r"^(https?://)?t\.me/", "", text).lstrip("@").strip("/ ")
    uid: Optional[int] = None
    if ref.isdigit():
        uid = int(ref)
    else:
        with db_conn() as conn:
            row = conn.execute("SELECT user_id FROM users WHERE LOWER(username)=LOWER(?)", (ref,)).fetchone()
        uid = row["user_id"] if row else None
    if uid is None:
        await msg.reply_text("❌ User not found. Send a numeric Telegram ID, or the @username of someone who has started this bot.",
                             reply_markup=cancel)
        raise ApplicationHandlerStop
    if uid in ADMIN_IDS:
        await msg.reply_text("ℹ️ That is the owner — already has full access.", reply_markup=cancel)
        raise ApplicationHandlerStop
    with db_conn() as conn:
        exists = conn.execute("SELECT 1 FROM admins WHERE user_id=?", (uid,)).fetchone()
        if not exists:
            conn.execute("INSERT INTO admins (user_id, added_at, added_by) VALUES (?,?,?)",
                         (uid, datetime.utcnow().isoformat(), user.id))
    if is_banned(uid):
        unban_user(uid)
        log_activity(update.effective_user.id, "User unbanned", f"user {uid}", "✅")
    context.user_data.pop("ma_await", None)
    if not exists:
        log_activity(user.id, "Admin added", f"user {uid}", "👮")
        await notify_user(context, uid, "👮 You are now an admin",
                          "You have been added as an admin. Send /admin to open the control panel.")
    t, kb = _ma_view(True)
    await msg.reply_text(("ℹ️ Already an admin.\n\n" if exists else "✅ Admin added.\n\n") + t,
                         parse_mode=ParseMode.HTML, reply_markup=kb)
    raise ApplicationHandlerStop


# ---------------------------------------------------------------------------
# Admin Panel › ⚙️ Bot Settings  (status overview, welcome message, force join, maintenance)
# ---------------------------------------------------------------------------
WM_PLACEHOLDERS = "{name} {id} {username} {div}"
WM_MAX = 1000


def welcome_raw() -> str:
    """The welcome template: the admin's custom text, or the built-in main-menu text."""
    return mb_get_setting("welcome_msg", "") or L_raw("main_menu", default_lang())


def _wm_render(template: str, user: TGUser) -> str:
    out = template
    for k, v in {"name": user.first_name or "there", "id": str(user.id),
                 "username": ("@" + user.username) if user.username else "—", "div": LANG_DIV}.items():
        out = out.replace("{" + k + "}", v)
    return out


def welcome_for(user: TGUser) -> str:
    custom = mb_get_setting("welcome_msg", "")
    if custom:
        return _wm_render(custom, user)
    return L_text("main_menu", name=user.first_name or "there")


def _bs_view() -> Tuple[str, InlineKeyboardMarkup]:
    force = mb_get_setting("force_sub", "0") == "1"
    maint = mt_on()
    chans = len(jb_all())
    preview = welcome_raw()
    preview = preview if len(preview) <= 300 else preview[:299] + "…"
    text = (
        "<blockquote>⚙️ <b>BOT SETTINGS</b></blockquote>\n"
        "<i>Tap a button below to change a setting.</i>\n\n"
        "🎛 <b>Status</b>\n"
        "<blockquote>"
        f"🔔 Force Join › {'<b>ON</b> ✅' if force else '<b>OFF</b> ⏸'}\n"
        f"🔗 Channels › {chans}\n"
        f"🛠 Maintenance › {'<b>ON</b> 🔴' if maint else '<b>OFF</b> 🟢'}\n"
        "💎 Emoji › <b>Unicode</b>"
        "</blockquote>\n"
        "👋 <b>Welcome message</b>\n"
        f"<blockquote expandable><i>{_e(preview)}</i></blockquote>\n\n"
        "🧩 <b>Placeholders</b>\n"
        f"<code>{{name}}</code> <code>{{id}}</code> <code>{{username}}</code> <code>{{div}}</code>\n"
        "<i>Tap a placeholder to copy it.</i>"
    )
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("✏️ Welcome Message", callback_data="bs_welcome", api_kwargs={"style": "primary"}),
         InlineKeyboardButton("🔗 Channels", callback_data="admin_join_buttons", api_kwargs={"style": "primary"})],
        [InlineKeyboardButton(f"🔔 Turn Force Join {'OFF' if force else 'ON'}", callback_data="bs_force",
                              api_kwargs={"style": "danger" if force else "success"})],
        [InlineKeyboardButton("🛠 Maintenance Mode", callback_data="admin_maint", api_kwargs={"style": "primary"})],
        [InlineKeyboardButton("↩️ Back to Admin Panel", callback_data="admin_panel", api_kwargs={"style": "primary"})],
    ])
    return text, kb


def _wm_edit_view() -> Tuple[str, InlineKeyboardMarkup]:
    cur = welcome_raw()
    cur = cur if len(cur) <= 600 else cur[:599] + "…"
    text = (
        "<blockquote>✏️ <b>EDIT WELCOME</b></blockquote>\n"
        "📌 <b>Current message</b>\n"
        f"<blockquote expandable>{_e(cur)}</blockquote>\n\n"
        "🧩 <b>Placeholders</b>\n"
        "<code>{name}</code> <code>{id}</code> <code>{username}</code> <code>{div}</code>\n"
        "<i>Tap a placeholder to copy it.</i>\n\n"
        f"📩 <b>Send the new welcome message now</b> <i>(plain text, max {WM_MAX} characters)</i>.\n"
        "Send <code>default</code> to restore the original.\n"
        "Use /cancel to abort."
    )
    kb = InlineKeyboardMarkup([[InlineKeyboardButton("↩️ Back to Settings", callback_data="admin_settings", api_kwargs={"style": "primary"})]])
    return text, kb


async def admin_settings_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    user = update.effective_user
    if not user or not is_admin(user.id):
        await q.answer("⛔ Access denied. Admins only.", show_alert=True)
        return
    data = q.data
    context.user_data.pop("wm_await", None)
    toast: Optional[str] = None
    if data == "bs_welcome":
        context.user_data["wm_await"] = True
        view = _wm_edit_view()
    elif data == "bs_force":
        on = mb_get_setting("force_sub", "0") == "1"
        if not on and not any(r["verified"] for r in jb_all()):
            await q.answer("Add at least one verified ✅ join channel first (Channels button — the bot must be admin there).",
                           show_alert=True)
            return
        mb_put_setting("force_sub", "0" if on else "1")
        log_activity(user.id, "Force Join toggled", "disabled" if on else "enabled", "🔔")
        toast = "Force Join " + ("OFF" if on else "ON")
        view = _bs_view()
    else:
        view = _bs_view()
    await q.answer(toast) if toast else await q.answer()
    await _mb_show(q, *view)


async def welcome_text_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    user = update.effective_user
    if not context.user_data.get("wm_await") or not msg or not user or not is_admin(user.id):
        return
    text = (msg.text or "").strip()
    if not text or text in _MB_LABELS:  # admin tapped a bottom-menu button instead of typing
        context.user_data.pop("wm_await", None)
        return
    reset = text.lower() == "default"
    if not reset and len(text) > WM_MAX:
        await msg.reply_text(f"❌ Too long — max {WM_MAX} characters. Try again, or /cancel.")
        raise ApplicationHandlerStop
    mb_put_setting("welcome_msg", "" if reset else text)
    log_activity(user.id, "Welcome message", "restored default" if reset else "updated", "✏️")
    context.user_data.pop("wm_await", None)
    t, kb = _bs_view()
    await msg.reply_text(("♻️ Welcome message restored.\n\n" if reset else "✅ Welcome message saved.\n\n") + t,
                         parse_mode=ParseMode.HTML, reply_markup=kb)
    raise ApplicationHandlerStop


# ---------------------------------------------------------------------------
# Admin Panel › 📋 Activity Logs  (newest first, 10 per page)
# ---------------------------------------------------------------------------
AL_PAGE = 10


def _al_view(page: int) -> Tuple[str, InlineKeyboardMarkup, int]:
    with db_conn() as conn:
        total = conn.execute("SELECT COUNT(*) FROM activity_logs").fetchone()[0]
        pages = max(1, -(-total // AL_PAGE))
        page = min(max(page, 1), pages)
        rows = conn.execute("SELECT * FROM activity_logs ORDER BY id DESC LIMIT ? OFFSET ?",
                            (AL_PAGE, (page - 1) * AL_PAGE)).fetchall()
    out = [
        "<blockquote>📋 <b>ACTIVITY LOGS</b></blockquote>",
        f"📄 <b>Page {page}/{pages}</b>  ·  <i>{len(rows)} entries  ·  newest first</i>\n",
    ]
    if not rows:
        out.append("<blockquote><i>No activity recorded yet.</i></blockquote>")
    for r in rows:
        try:
            when = datetime.fromisoformat(r["created_at"]).strftime("%d %b · %H:%M")
        except ValueError:
            when = (r["created_at"] or "")[:16]
        who = f"  ·  👤 {r['user_id']}" if r["user_id"] else ""
        detail = f"\n📄 {_e(r['detail'])}" if r["detail"] else ""
        out.append(f"<blockquote>{_e(r['icon'] or '📌')} <b>{_e(r['action'])}</b>  <i>#{r['id']}</i>\n"
                   f"🕒 {when}{who}{detail}</blockquote>")
    nav: List[InlineKeyboardButton] = []
    if page > 1:
        nav.append(InlineKeyboardButton("⬅️ Newer", callback_data=f"al_{page - 1}", api_kwargs={"style": "primary"}))
    if page < pages:
        nav.append(InlineKeyboardButton("Older ➡️", callback_data=f"al_{page + 1}", api_kwargs={"style": "primary"}))
    kb_rows = [nav] if nav else []
    kb_rows.append([InlineKeyboardButton("🔄 Refresh", callback_data=f"al_{page}", api_kwargs={"style": "success"}),
                    InlineKeyboardButton("↩️ Admin Panel", callback_data="admin_panel", api_kwargs={"style": "primary"})])
    return "\n".join(out), InlineKeyboardMarkup(kb_rows), page


async def activity_logs_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    user = update.effective_user
    if not user or not is_admin(user.id):
        await q.answer("⛔ Access denied. Admins only.", show_alert=True)
        return
    m = re.match(r"^al_(\d+)$", q.data)
    page = int(m.group(1)) if m else 1
    text, kb, _ = _al_view(page)
    await q.answer("🔄" if m else None)
    await _mb_show(q, text, kb)


async def ignore_non_private(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Never react to channel posts or group messages (the bot only works in private chat).
    Posts the bot publishes, and anything typed in a channel/group it admins, are ignored."""
    if update.channel_post or update.edited_channel_post:
        raise ApplicationHandlerStop
    msg = update.message or update.edited_message
    if msg and msg.chat and msg.chat.type != ChatType.PRIVATE:
        raise ApplicationHandlerStop


# ---------------------------------------------------------------------------
# Security gates (run before every other handler)
# ---------------------------------------------------------------------------
_FLOOD_WINDOW = 10.0      # seconds
_FLOOD_MAX = 20           # updates allowed per window
_FLOOD_PENALTY = 30.0     # seconds of silence after tripping
_flood_hits: Dict[int, Any] = {}
_flood_block: Dict[int, float] = {}


async def security_gate(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Global ban gate + anti-flood. Owners/admins are never throttled or banned."""
    import time as _time
    from collections import deque
    user = update.effective_user
    if user is None or user.is_bot:
        return
    uid = user.id
    if uid in ADMIN_IDS:
        return

    # Ban gate: banned users get nothing, from any handler
    try:
        banned = is_banned(uid)
    except Exception:  # noqa: BLE001
        banned = False
    if banned and not is_admin(uid):
        try:
            if update.callback_query:
                await update.callback_query.answer("🚫 You are blocked.", show_alert=True)
        except Exception:  # noqa: BLE001
            pass
        raise ApplicationHandlerStop

    # Anti-flood
    now = _time.monotonic()
    until = _flood_block.get(uid, 0.0)
    if until > now:
        try:
            if update.callback_query:
                await update.callback_query.answer("⏳ Slow down.", show_alert=False)
        except Exception:  # noqa: BLE001
            pass
        raise ApplicationHandlerStop
    dq = _flood_hits.setdefault(uid, deque())
    dq.append(now)
    while dq and now - dq[0] > _FLOOD_WINDOW:
        dq.popleft()
    if len(dq) > _FLOOD_MAX:
        _flood_block[uid] = now + _FLOOD_PENALTY
        dq.clear()
        logger.warning("Flood-blocked user %s for %ss", uid, _FLOOD_PENALTY)
        try:
            if update.effective_message:
                await update.effective_message.reply_text(
                    "⏳ Too many requests. Please wait 30 seconds."
                )
        except Exception:  # noqa: BLE001
            pass
        raise ApplicationHandlerStop
    if len(_flood_hits) > 5000:  # memory cap
        _flood_hits.clear()
        _flood_block.clear()


def _harden_files() -> None:
    """Owner-only permissions on the database, backups and log."""
    for path in (DB_PATH, os.path.join(BASE_DIR, "bot.log")):
        try:
            if os.path.exists(path):
                os.chmod(path, 0o600)
        except OSError:
            pass
    try:
        os.makedirs(BACKUP_DIR, exist_ok=True)
        os.chmod(BACKUP_DIR, 0o700)
    except OSError:
        pass


def build_application() -> Application:
    app = Application.builder().token(BOT_TOKEN).build()
    app.add_handler(TypeHandler(Update, ignore_non_private), group=-100)
    app.add_handler(TypeHandler(Update, security_gate), group=-99)

    # Command handlers
    app.add_handler(CommandHandler("start", start_command))
    app.add_handler(CommandHandler("menu", start_command))
    app.add_handler(CommandHandler("cancel", cancel_command))
    app.add_handler(MessageHandler(filters.StatusUpdate.CHAT_SHARED, chat_shared_handler), group=-1)
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, menu_buttons_text_input), group=-2)
    app.add_handler(MessageHandler(filters.TEXT & _MenuLabelFilter(), bottom_menu_handler), group=-1)
    app.add_handler(CommandHandler("admin", admin_command))
    app.add_handler(MessageHandler((filters.TEXT & ~filters.COMMAND) | filters.PHOTO | filters.VIDEO, bc_input), group=-10)
    app.add_handler(CallbackQueryHandler(bc_callback, pattern=r"^bc_(open|cancel|all|single|t_(text|image|video)|c_(blue|green|red|auto|plain)|skip|edit|send)$"))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, um_text_input), group=-9)
    app.add_handler(CallbackQueryHandler(um_callback, pattern=r"^um_(l|u|b|ub|d|dc|s)(_\d+)?$"))
    app.add_handler(TypeHandler(Update, maintenance_handler), group=-6)
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, maintenance_text_input), group=-8)
    app.add_handler(CallbackQueryHandler(mt_check_callback, pattern=r"^mt_check$"))
    app.add_handler(CallbackQueryHandler(maintenance_callback, pattern=r"^(admin_maint|mt_(on|off|page|preview|host|reset|edit_(title|message|backat)))$"))
    app.add_handler(CommandHandler("lang", lang_command))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, lang_control_text_input), group=-3)
    app.add_handler(CallbackQueryHandler(lang_control_callback, pattern=r"^(admin_lang|lc_.+)$"))
    app.add_handler(CallbackQueryHandler(lang_pick_callback, pattern=r"^(lg_pick_(en|bn|hi)|lg_open)$"))
    app.add_handler(TypeHandler(Update, gate_handler), group=-5)
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, join_buttons_text_input), group=-4)
    app.add_handler(CallbackQueryHandler(join_buttons_callback, pattern=r"^(admin_join_buttons|jb_(list|toggle|add|edit|preview|del_\d+))$"))
    app.add_handler(CallbackQueryHandler(all_colour_callback, pattern=r"^(admin_allcolor|ac_set_(mix|primary|success|danger))$"))
    app.add_handler(CallbackQueryHandler(menu_buttons_callback, pattern=r"^(mb_.+|admin_menu_buttons)$"))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, manage_admins_text_input), group=-11)
    app.add_handler(CallbackQueryHandler(manage_admins_callback, pattern=r"^(admin_manage|ma_(add|rm_\d+|rmok_\d+))$"))

    # Conversation: post creation
    post_conv = ConversationHandler(
        entry_points=[CallbackQueryHandler(create_post_start, pattern=r"^create_post$")],
        states={
            POST_IMAGES: [
                MessageHandler(filters.PHOTO, post_images_photo),
                CallbackQueryHandler(preview_images_callback, pattern=r"^preview_images$"),
                CallbackQueryHandler(remove_image_menu_callback, pattern=r"^remove_image_menu$"),
                CallbackQueryHandler(remove_img_callback, pattern=r"^remove_img_\d+$"),
                CallbackQueryHandler(skip_images_callback, pattern=r"^skip_images$"),
                CallbackQueryHandler(next_to_text_callback, pattern=r"^next_to_text$"),
                CallbackQueryHandler(back_to_images_callback, pattern=r"^back_to_images$"),
                CallbackQueryHandler(done_edit_images_callback, pattern=r"^done_edit_images$"),
            ],
            POST_TEXT: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, post_text_received),
                CallbackQueryHandler(skip_text_callback, pattern=r"^skip_text$"),
                CallbackQueryHandler(skip_text_edit_callback, pattern=r"^skip_text_edit$"),
                CallbackQueryHandler(back_to_images_callback, pattern=r"^back_to_images$"),
            ],
            POST_BUTTONS_MENU: [
                CallbackQueryHandler(add_button_start, pattern=r"^add_button$"),
                CallbackQueryHandler(back_to_buttons_callback, pattern=r"^back_to_buttons$"),
                CallbackQueryHandler(back_to_text_callback, pattern=r"^back_to_text$"),
                CallbackQueryHandler(skip_buttons_callback, pattern=r"^skip_buttons$"),
                CallbackQueryHandler(next_to_preview_callback, pattern=r"^next_to_preview$"),
                CallbackQueryHandler(edit_button_menu_callback, pattern=r"^edit_button_menu$"),
                CallbackQueryHandler(delete_button_menu_callback, pattern=r"^delete_button_menu$"),
                CallbackQueryHandler(color_all_menu_callback, pattern=r"^color_all_menu$"),
                CallbackQueryHandler(btn_layout_callback, pattern=r"^btn_layout_(1|2)$"),
                CallbackQueryHandler(color_all_apply_callback, pattern=r"^all_color_(primary|success|danger|default)$"),
                CallbackQueryHandler(delete_btn_callback, pattern=r"^delete_btn_\d+$"),
                MessageHandler(filters.TEXT & ~filters.COMMAND, edit_button_label_received),
            ],
            POST_BUTTON_NAME: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, button_name_received),
                CallbackQueryHandler(back_to_buttons_callback, pattern=r"^back_to_buttons$"),
            ],
            POST_BUTTON_URL: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, button_url_received),
                CallbackQueryHandler(back_to_buttons_callback, pattern=r"^back_to_buttons$"),
            ],
            POST_BUTTON_COLOR: [
                CallbackQueryHandler(button_color_chosen, pattern=r"^btn_color_(primary|success|danger|default)$"),
                CallbackQueryHandler(back_to_buttons_callback, pattern=r"^back_to_buttons$"),
            ],
            POST_PREVIEW: [
                CallbackQueryHandler(show_full_preview_callback, pattern=r"^show_full_preview$"),
                CallbackQueryHandler(edit_images_callback, pattern=r"^edit_images$"),
                CallbackQueryHandler(done_edit_images_callback, pattern=r"^done_edit_images$"),
                CallbackQueryHandler(edit_text_callback, pattern=r"^edit_text$"),
                CallbackQueryHandler(edit_buttons_callback, pattern=r"^edit_buttons$"),
                CallbackQueryHandler(go_destination_callback, pattern=r"^go_destination$"),
            ],
            POST_DESTINATION: [
                CallbackQueryHandler(toggle_dest_callback, pattern=r"^toggle_dest_"),
                CallbackQueryHandler(publish_now_callback, pattern=r"^publish_now$"),
                CallbackQueryHandler(back_to_preview_callback, pattern=r"^back_to_preview$"),
            ],
        },
        fallbacks=[
            CommandHandler("cancel", cancel_command),
            CallbackQueryHandler(cancel_command, pattern=r"^cancel$"),
            CallbackQueryHandler(
                leave_conv, pattern=r"^(main_menu|admin_panel|admin_users|my_channels|my_groups)$"
            ),
        ],
        allow_reentry=True,
        name="post_conv",
    )
    app.add_handler(post_conv)

    # Conversation: add channel / group
    add_dest_conv = ConversationHandler(
        entry_points=[
            CallbackQueryHandler(add_channel_start, pattern=r"^add_channel$"),
            CallbackQueryHandler(add_group_start, pattern=r"^add_group$"),
        ],
        states={
            ADD_CHANNEL_WAIT: [
                MessageHandler(
                    ~filters.COMMAND,
                    add_channel_wait,
                ),
            ],
            ADD_GROUP_WAIT: [
                MessageHandler(
                    ~filters.COMMAND,
                    add_group_wait,
                ),
            ],
        },
        fallbacks=[
            CommandHandler("cancel", cancel_command),
            CallbackQueryHandler(cancel_command, pattern=r"^cancel$"),
            CallbackQueryHandler(
                leave_conv, pattern=r"^(main_menu|admin_panel|admin_users|my_channels|my_groups)$"
            ),
        ],
        allow_reentry=True,
        name="add_dest_conv",
    )
    app.add_handler(add_dest_conv)

    # Conversation: admin broadcasts / searches
    admin_conv = ConversationHandler(
        entry_points=[
            CallbackQueryHandler(admin_broadcast_start, pattern=r"^admin_broadcast_start$"),
            CallbackQueryHandler(admin_notify_start, pattern=r"^admin_notify_start$"),
            CallbackQueryHandler(admin_search_start, pattern=r"^admin_search_start$"),
            CallbackQueryHandler(admin_ban_start, pattern=r"^admin_ban_start$"),
            CallbackQueryHandler(admin_unban_start, pattern=r"^admin_unban_start$"),
        ],
        states={
            ADMIN_BROADCAST_WAIT: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, admin_broadcast_received),
                MessageHandler(filters.PHOTO, admin_broadcast_received),
            ],
            ADMIN_NOTIFY_WAIT: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, admin_notify_received),
            ],
            ADMIN_SEARCH_WAIT: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, admin_search_received),
            ],
            ADMIN_BAN_WAIT: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, admin_ban_received),
            ],
            ADMIN_UNBAN_WAIT: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, admin_unban_received),
            ],
        },
        fallbacks=[
            CommandHandler("cancel", cancel_command),
            CallbackQueryHandler(cancel_command, pattern=r"^cancel$"),
            CallbackQueryHandler(
                leave_conv, pattern=r"^(main_menu|admin_panel|admin_users|my_channels|my_groups)$"
            ),
        ],
        allow_reentry=True,
        name="admin_conv",
    )
    app.add_handler(admin_conv)

    # Plain callback handlers (non-conversation)
    app.add_handler(CallbackQueryHandler(menu_callback, pattern=r"^main_menu$"))
    app.add_handler(CallbackQueryHandler(support_callback, pattern=r"^support$"))
    app.add_handler(CallbackQueryHandler(stats_callback, pattern=r"^stats$"))
    app.add_handler(CallbackQueryHandler(settings_callback, pattern=r"^settings$"))
    app.add_handler(CallbackQueryHandler(toggle_notif_callback, pattern=r"^toggle_notif$"))
    app.add_handler(CallbackQueryHandler(my_channels_callback, pattern=r"^my_channels$"))
    app.add_handler(CallbackQueryHandler(my_groups_callback, pattern=r"^my_groups$"))
    app.add_handler(CallbackQueryHandler(view_channel_callback, pattern=r"^view_channel_"))
    app.add_handler(CallbackQueryHandler(del_channel_callback, pattern=r"^del_channel_"))
    app.add_handler(CallbackQueryHandler(view_group_callback, pattern=r"^view_group_"))
    app.add_handler(CallbackQueryHandler(del_group_callback, pattern=r"^del_group_"))
    app.add_handler(CallbackQueryHandler(my_posts_callback, pattern=r"^my_posts$"))
    app.add_handler(CallbackQueryHandler(view_post_callback, pattern=r"^view_post_"))

    # Admin callbacks
    app.add_handler(CallbackQueryHandler(admin_panel_callback, pattern=r"^admin_panel$"))
    app.add_handler(CallbackQueryHandler(admin_dashboard_callback, pattern=r"^admin_dashboard$"))
    app.add_handler(CallbackQueryHandler(admin_users_callback, pattern=r"^admin_users$"))
    app.add_handler(CallbackQueryHandler(admin_channels_callback, pattern=r"^admin_channels$"))
    app.add_handler(CallbackQueryHandler(admin_groups_callback, pattern=r"^admin_groups$"))
    app.add_handler(CallbackQueryHandler(admin_posts_callback, pattern=r"^admin_posts$"))
    app.add_handler(CallbackQueryHandler(admin_bot_stats_callback, pattern=r"^admin_bot_stats$"))
    app.add_handler(CallbackQueryHandler(activity_logs_callback, pattern=r"^(admin_logs|al_\d+)$"))
    app.add_handler(CallbackQueryHandler(admin_settings_callback, pattern=r"^(admin_settings|bs_(welcome|force))$"))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, welcome_text_input), group=-12)
    app.add_handler(CallbackQueryHandler(backup_callback, pattern=r"^(admin_backup|bk_(dl|import|reset1|reset2|reset3))$"))
    app.add_handler(MessageHandler(filters.Document.ALL, backup_import_received), group=-7)
    app.add_handler(CallbackQueryHandler(admin_quick_ban, pattern=r"^admin_quick_ban_"))
    app.add_handler(CallbackQueryHandler(admin_quick_unban, pattern=r"^admin_quick_unban_"))

    # Fallback for plain text when not in a conversation
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, text_fallback))

    # Noop for placeholder buttons
    app.add_handler(CallbackQueryHandler(noop_callback, pattern=r"^noop$"))

    # Error handler
    app.add_error_handler(error_handler)

    return app


async def post_init(app: Application) -> None:
    await app.bot.set_my_commands([
        BotCommand("start", "Open the main menu"),
        BotCommand("menu", "Reopen the menu"),
        BotCommand("lang", "Change language"),
        BotCommand("cancel", "Cancel current operation"),
    ])


def main() -> None:
    init_db()
    logger.info("Starting bot...")
    _harden_files()
    app = build_application()
    app.post_init = post_init

    # Graceful shutdown
    import signal

    def shutdown(signum, frame):
        logger.info("Received signal %s, shutting down...", signum)
        # The asyncio loop will be stopped by python-telegram-bot
    try:
        for s in (signal.SIGINT, signal.SIGTERM):
            signal.signal(s, shutdown)
    except (ValueError, RuntimeError):
        pass  # not in main thread

    app.run_polling(
        allowed_updates=Update.ALL_TYPES,
        drop_pending_updates=False,
    )


if __name__ == "__main__":
    main()
