import os
import json
import time
import asyncio
import threading
from collections import deque
from flask import Flask
from pyrogram import Client, filters
from pyrogram.types import InlineKeyboardMarkup, InlineKeyboardButton
from telethon import TelegramClient
from telethon.sessions import StringSession
from telethon.tl.functions.channels import (
    JoinChannelRequest,
    LeaveChannelRequest,
    GetFullChannelRequest,
)
from telethon.tl.functions.messages import (
    ImportChatInviteRequest,
    SendReactionRequest,
    GetMessagesViewsRequest,
    SendVoteRequest,
    GetPollResultsRequest,
    GetFullChatRequest,
)
from telethon.tl.functions.phone import (
    JoinGroupCallRequest,
    EditGroupCallParticipantRequest,
    LeaveGroupCallRequest,
)
from telethon.tl.functions.account import UpdateStatusRequest
from telethon.tl.types import (
    ReactionEmoji,
    InputGroupCall,
    DataJSON,
    PeerChannel,
)
from telethon.errors import (
    SessionPasswordNeededError,
    InviteRequestSentError,
    UserAlreadyParticipantError,
)

# ================= [ 𝗖𝗢𝗡𝗙𝗜𝗚𝗨𝗥𝗔𝗧𝗜𝗢𝗡 ] =================
API_ID = 32947209  # 𝗘𝗡𝗧𝗘𝗥 𝗬𝗢𝗨𝗥 𝗔𝗣𝗜_𝗜𝗗
API_HASH = "e2015a5e5bbdaa2845df967791da2d45"
BOT_TOKEN = "9255980479:AAFypFK7YhcOihgXXOZZjnJsthBjKAPJeOI"
OWNER_ID = [8959877587, 8923985884]  # 𝗘𝗡𝗧𝗘𝗥 𝗬𝗢𝗨𝗥 𝗧𝗘𝗟𝗘𝗚𝗥𝗔𝗠 𝗨𝗦𝗘𝗥 𝗜𝗗
DB_FILE = "dharuv_shivam_database.json"
START_TIME = time.time()

# ================= [ 24/7 𝗞𝗘𝗘𝗣 𝗔𝗟𝗜𝗩𝗘 𝗦𝗘𝗥𝗩𝗘𝗥 ] =================
app_web = Flask(__name__)


@app_web.route("/")
def home():
    return "𝗗𝗛𝗔𝗥𝗨𝗩 𝗫 𝗦𝗛𝗜𝗩𝗔𝗠 𝗠𝟮𝗠 𝗕𝗢𝗧 𝗜𝗦 𝗢𝗡𝗟𝗜𝗡𝗘 24/7!"


def run_web():
    port = int(os.environ.get("PORT", 8080))
    app_web.run(host="0.0.0.0", port=port, use_reloader=False)


threading.Thread(target=run_web, daemon=True).start()


# ================= [ 𝗗𝗔𝗧𝗔𝗕𝗔𝗦𝗘 𝗛𝗔𝗡𝗗𝗟𝗘𝗥 ] =================
def is_owner(uid: int) -> bool:
    if isinstance(OWNER_ID, (list, tuple, set)):
        return uid in OWNER_ID
    return uid == OWNER_ID


def get_owner_list() -> list:
    if isinstance(OWNER_ID, (list, tuple, set)):
        return list(OWNER_ID)
    return [OWNER_ID]


def save_db(data: dict):
    tmp_file = f"{DB_FILE}.tmp"
    with open(tmp_file, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=4)
    os.replace(tmp_file, DB_FILE)


def load_db() -> dict:
    default_owners = get_owner_list()
    if not os.path.exists(DB_FILE):
        data = {
            "approved": list(default_owners),
            "sessions": {},
            "locked_sessions": [],
            "users": {},
            "user_logs": {},
            "stats": {"joins_votes": 0, "vc_active": 0},
        }
        save_db(data)
        return data

    try:
        with open(DB_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        data = {}

    data.setdefault("approved", [])
    data.setdefault("sessions", {})
    data.setdefault("locked_sessions", [])
    data.setdefault("users", {})
    data.setdefault("user_logs", {})
    data.setdefault("stats", {"joins_votes": 0, "vc_active": 0})
    data["stats"].setdefault("joins_votes", 0)
    data["stats"].setdefault("vc_active", 0)

    for oid in default_owners:
        if oid not in data["approved"]:
            data["approved"].append(oid)

    save_db(data)
    return data


db = load_db()
user_states = {}
temp_clients = {}
active_vc_sessions = []  # List of dicts: {"client": tc, "call": call_obj, "peer": me_peer, "phone": phone}
vc_loop_task = None
online_keepalive_tasks = {}  # phone -> asyncio.Task (1 hour online status)
broadcast_albums = {}  # media_group_id -> list of messages
processed_msg_keys = deque(maxlen=500)


def is_duplicate_message(message) -> bool:
    key = (message.chat.id, message.id)
    if key in processed_msg_keys:
        return True
    processed_msg_keys.append(key)
    return False


def has_panel_access(uid: int) -> bool:
    return is_owner(uid) or uid in db["approved"]


def record_user_info(user):
    if not user:
        return
    uid_str = str(user.id)
    uname = user.first_name or "User"
    username = f"@{user.username}" if user.username else "No Username"
    info = db["users"].setdefault(uid_str, {})
    info["name"] = uname
    info["username"] = username
    info["last_seen"] = int(time.time())
    info.setdefault("starts", 0)
    log = db["user_logs"].setdefault(
        uid_str,
        {
            "name": uname,
            "username": username,
            "accounts_added": [],
            "requests_sent": 0,
            "bot_uses": 0,
            "last_target": "None",
            "last_active": int(time.time()),
        },
    )
    log["name"] = uname
    log["username"] = username
    log["last_active"] = int(time.time())


def log_user_activity(
    user,
    added_phone: str = None,
    req_count: int = 0,
    use_inc: int = 1,
    target: str = None,
):
    if not user:
        return
    record_user_info(user)
    uid_str = str(user.id)
    log = db["user_logs"][uid_str]
    if added_phone and added_phone not in log["accounts_added"]:
        log["accounts_added"].append(added_phone)
    if req_count > 0:
        log["requests_sent"] = log.get("requests_sent", 0) + req_count
    if use_inc > 0:
        log["bot_uses"] = log.get("bot_uses", 0) + use_inc
    if target:
        log["last_target"] = target
    log["last_active"] = int(time.time())
    save_db(db)


# ================= [ 𝗕𝗢𝗧 𝗖𝗟𝗜𝗘𝗡𝗧 ] =================
bot = Client(
    "dharuv_x_shivam_m2m_bot",
    api_id=API_ID,
    api_hash=API_HASH,
    bot_token=BOT_TOKEN,
)


def get_uptime() -> str:
    diff = max(0, int(time.time() - START_TIME))
    hours, rem = divmod(diff, 3600)
    minutes, _ = divmod(rem, 60)
    return f"**{hours}𝗛 {minutes}𝗠**"


def main_keyboard(uid: int) -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton("➕ **𝗔𝗗𝗗 𝗔𝗖𝗖𝗢𝗨𝗡𝗧**", callback_data="add_acc")],
        [
            InlineKeyboardButton("🚀 **𝗝𝗢𝗜𝗡 / 𝗥𝗘𝗤𝗨𝗘𝗦𝗧**", callback_data="join_ch"),
            InlineKeyboardButton("📥 **𝗟𝗘𝗔𝗩𝗘 𝗖𝗛𝗔𝗧**", callback_data="leave_ch"),
        ],
        [
            InlineKeyboardButton("🎙️ **𝗝𝗢𝗜𝗡 𝗩𝗖**", callback_data="join_vc"),
            InlineKeyboardButton("🔴 **𝗟𝗘𝗔𝗩𝗘 𝗩𝗖**", callback_data="leave_vc"),
        ],
        [
            InlineKeyboardButton("✋ **𝗛𝗔𝗡𝗗 𝗨𝗣 𝗩𝗖**", callback_data="hand_up_vc"),
            InlineKeyboardButton("📋 **𝗔𝗖𝗖𝗢𝗨𝗡𝗧𝗦 𝗟𝗜𝗦𝗧**", callback_data="acc_list"),
        ],
        [
            InlineKeyboardButton("⚡ **𝗥𝗘𝗔𝗖𝗧 + 𝗩𝗜𝗘𝗪**", callback_data="react_view"),
            InlineKeyboardButton("💥 **𝗠𝗨𝗟𝗧𝗜 𝗥𝗘𝗔𝗖𝗧**", callback_data="multi_react"),
        ],
        [InlineKeyboardButton("🗳️ **𝗔𝗨𝗧𝗢 𝗣𝗢𝗟𝗟 𝗩𝗢𝗧𝗘**", callback_data="poll_vote")],
        [InlineKeyboardButton("🎯 **𝗧𝗔𝗥𝗚𝗘𝗧 𝗠𝗦𝗚**", callback_data="target_msg")],
        [InlineKeyboardButton("👁️ **𝗩𝗜𝗘𝗪𝗦 𝗠𝗘𝗡𝗨**", callback_data="views_menu")],
    ]
    # 𝗦𝗜𝗥𝗙 𝗢𝗪𝗡𝗘𝗥_𝗜𝗗 𝗞𝗢 𝗛𝗜 𝗙𝗨𝗟𝗟 𝗖𝗢𝗡𝗧𝗥𝗢𝗟 & 𝗘𝗫𝗧𝗥𝗔 𝗕𝗨𝗧𝗧𝗢𝗡𝗦 𝗗𝗜𝗞𝗛𝗘𝗡𝗚𝗘
    if is_owner(uid):
        rows.append(
            [
                InlineKeyboardButton("📊 **𝗥𝗘𝗙𝗥𝗘𝗦𝗛 𝗣𝗔𝗡𝗘𝗟**", callback_data="refresh_panel"),
                InlineKeyboardButton("🧹 **𝗖𝗟𝗘𝗔𝗥 𝗔𝗖𝗖𝗦**", callback_data="clear_accs_btn"),
            ]
        )
        rows.append(
            [
                InlineKeyboardButton("🧪 **𝗧𝗘𝗦𝗧 𝗔𝗖𝗖𝗦**", callback_data="test_accs_btn"),
                InlineKeyboardButton("📈 **𝗦𝗧𝗔𝗧𝗦 𝗥𝗘𝗦𝗘𝗧**", callback_data="reset_stats_btn"),
            ]
        )
        rows.append(
            [
                InlineKeyboardButton("💾 **𝗕𝗔𝗖𝗞𝗨𝗣 𝗗𝗕**", callback_data="backup_db_btn"),
                InlineKeyboardButton("🗑️ **𝗥𝗘𝗠𝗢𝗩𝗘 𝗗𝗘𝗔𝗗**", callback_data="remove_dead_btn"),
            ]
        )
        rows.append(
            [
                InlineKeyboardButton("📢 **𝗕𝗥𝗢𝗔𝗗𝗖𝗔𝗦𝗧 𝗔𝗟𝗟**", callback_data="broadcast_btn"),
                InlineKeyboardButton("📜 **𝗨𝗦𝗘𝗥 𝗥𝗘𝗣𝗢𝗥𝗧**", callback_data="user_report_btn"),
            ]
        )
        rows.append(
            [InlineKeyboardButton("👑 **𝗔𝗗𝗠𝗜𝗡 𝗔𝗖𝗖𝗘𝗦𝗦**", callback_data="admin_menu")]
        )
    return InlineKeyboardMarkup(rows)


def free_access_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    "➕ **𝗔𝗗𝗗 𝗔𝗖𝗖𝗢𝗨𝗡𝗧 (𝗙𝗥𝗘𝗘 𝗔𝗖𝗖𝗘𝗦𝗦)**", callback_data="add_acc"
                )
            ]
        ]
    )


def get_dashboard_text(is_owner_user: bool = False) -> str:
    total_acc = len(db["sessions"])
    today_jv = db["stats"]["joins_votes"]
    vc_count = len(active_vc_sessions)
    header = (
        "**🙏 𝗡𝗔𝗠𝗔𝗦𝗧𝗘 𝗗𝗛𝗔𝗥𝗨𝗩 𝗫 𝗦𝗛𝗜𝗩𝗔𝗠!**\n"
        "**🫡 𝗛𝗔𝗔𝗡 𝗝𝗜 𝗦𝗜𝗥, 𝗠𝗔𝗜𝗡 𝗦𝗧𝗔𝗥𝗧 𝗛𝗢 𝗖𝗛𝗨𝗞𝗔 𝗛𝗨𝗡!**\n\n"
        if is_owner_user
        else ""
    )
    return (
        f"{header}"
        f"**🔥 𝗗𝗛𝗔𝗥𝗨𝗩 𝗫 𝗦𝗛𝗜𝗩𝗔𝗠 𝗠𝟮𝗠 𝗣𝗔𝗡𝗘𝗟 🔥**\n"
        f"**━━━━━━━━━━━━━━━━━━━━━━**\n"
        f"**💀 𝗧𝗢𝗧𝗔𝗟 𝗔𝗖𝗖𝗢𝗨𝗡𝗧𝗦 : `{total_acc}`**\n"
        f"**⚡ 𝗧𝗢𝗗𝗔𝗬 𝗝𝗢𝗜𝗡𝗦/𝗩𝗢𝗧𝗘𝗦 : `{today_jv}`**\n"
        f"**🎙️ 𝗩𝗢𝗜𝗖𝗘 𝗖𝗛𝗔𝗧𝗦 : `{vc_count}`**\n"
        f"**⏱️ 𝗨𝗣𝗧𝗜𝗠𝗘 : {get_uptime()}**\n"
        f"**🔴 𝗦𝗬𝗦𝗧𝗘𝗠 𝗦𝗧𝗔𝗧𝗨𝗦 : `𝗢𝗡𝗟𝗜𝗡𝗘 (𝗗𝗔𝗥𝗞 𝗠𝗢𝗗𝗘)`**\n"
        f"**🛡️ 𝗔𝗗𝗠𝗜𝗡 𝗦𝗛𝗜𝗘𝗟𝗗 : `𝗔𝗖𝗧𝗜𝗩𝗘` 🔒**\n"
        f"**━━━━━━━━━━━━━━━━━━━━━━**"
    )


def build_user_activity_report() -> str:
    if not db.get("user_logs"):
        return "**📜 𝗔𝗕𝗛𝗜 𝗧𝗔𝗞 𝗞𝗢𝗜 𝗨𝗦𝗘𝗥 𝗔𝗖𝗧𝗜𝗩𝗜𝗧𝗬 𝗥𝗘𝗖𝗢𝗥𝗗 𝗡𝗔𝗛𝗜 𝗛𝗔𝗜!**"

    lines = [
        "**📊 𝗨𝗦𝗘𝗥𝗦 𝗔𝗖𝗧𝗜𝗩𝗜𝗧𝗬 & 𝗔𝗖𝗖𝗘𝗦𝗦 𝗥𝗘𝗣𝗢𝗥𝗧**",
        "**━━━━━━━━━━━━━━━━━━━━━━**",
    ]
    for uid_str, log in db["user_logs"].items():
        uid_int = int(uid_str)
        access_badge = (
            "👑 **𝗢𝗪𝗡𝗘𝗥**"
            if is_owner(uid_int)
            else ("✅ **𝗛𝗔𝗜 (𝗔𝗖𝗖𝗘𝗦𝗦)**" if uid_int in db["approved"] else "❌ **𝗡𝗔𝗛𝗜 𝗛𝗔𝗜**")
        )
        accs = log.get("accounts_added", [])
        acc_count = len(accs)
        acc_nums = ", ".join(accs) if accs else "𝗡𝗢𝗡𝗘"
        reqs = log.get("requests_sent", 0)
        uses = log.get("bot_uses", 0)
        last_t = log.get("last_target", "None")
        uname = log.get("name", "User")
        username = log.get("username", "No Username")

        lines.append(
            f"**👤 {uname} ({username})**\n"
            f"**🆔 𝗜𝗗 : `{uid_str}` | 🔑 𝗔𝗖𝗖𝗘𝗦𝗦 : {access_badge}**\n"
            f"**📱 𝗔𝗖𝗖𝗢𝗨𝗡𝗧𝗦 𝗔𝗗𝗗𝗘𝗗 (`{acc_count}`) : `{acc_nums}`**\n"
            f"**🚀 𝗖𝗛𝗔𝗡𝗡𝗘𝗟 𝗥𝗘𝗤𝗨𝗘𝗦𝗧𝗦 𝗦𝗘𝗡𝗧 : `{reqs}`**\n"
            f"**⚡ 𝗕𝗢𝗧 𝗨𝗦𝗘 𝗖𝗢𝗨𝗡𝗧 : `{uses}`**\n"
            f"**🎯 𝗟𝗔𝗦𝗧 𝗧𝗔𝗥𝗚𝗘𝗧 : `{last_t}`**\n"
            f"**━━━━━━━━━━━━━━━━━━━━━━**"
        )
    report = "\n".join(lines)
    if len(report) > 3900:
        report = report[:3850] + "\n**... (𝗧𝗥𝗨𝗡𝗖𝗔𝗧𝗘𝗗)**"
    return report


async def periodic_owner_report_loop():
    """Har 1.5 ghante mein owner ko automatic activity report bhejne ka loop."""
    while True:
        await asyncio.sleep(5400)  # 1.5 hours (90 minutes)
        report_text = build_user_activity_report()
        for oid in get_owner_list():
            try:
                await bot.send_message(
                    oid,
                    f"**⏰ 𝗔𝗨𝗧𝗢 𝟭.𝟱 𝗛𝗢𝗨𝗥 𝗨𝗦𝗘𝗥 𝗥𝗘𝗣𝗢𝗥𝗧:**\n\n{report_text}",
                )
            except Exception:
                pass


async def keep_account_online_1hr(phone: str, s_str: str):
    """Channel join/request ke baad 1 ghante tak account ko Telegram par ONLINE rakhne ka task."""
    end_time = time.time() + 3600  # 1 Hour = 3600 seconds
    tc = TelegramClient(StringSession(s_str), API_ID, API_HASH)
    try:
        await tc.connect()
        if not await tc.is_user_authorized():
            return
        while time.time() < end_time:
            try:
                if not tc.is_connected():
                    await tc.connect()
                await tc(UpdateStatusRequest(offline=False))
            except Exception:
                pass
            await asyncio.sleep(45)
        try:
            await tc(UpdateStatusRequest(offline=True))
        except Exception:
            pass
    except Exception:
        pass
    finally:
        try:
            await tc.disconnect()
        except Exception:
            pass
        online_keepalive_tasks.pop(phone, None)


def schedule_1hr_online(phone: str, s_str: str):
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    old_task = online_keepalive_tasks.get(phone)
    if old_task and not old_task.done():
        old_task.cancel()
    online_keepalive_tasks[phone] = loop.create_task(
        keep_account_online_1hr(phone, s_str)
    )


async def send_admin_panel_msg(client, chat_id: int):
    approved_lines = []
    for u in db["approved"]:
        u_info = db["users"].get(str(u), {})
        u_name = u_info.get("name", "User")
        approved_lines.append(f"**• `{u}` ({u_name}) — ✅ 𝗔𝗖𝗖𝗘𝗦𝗦 𝗛𝗔𝗜**")
    approved_list = "\n".join(approved_lines) or "**• 𝗡𝗢𝗡𝗘**"

    no_access_lines = []
    for uid_str, u_info in db["users"].items():
        uid_int = int(uid_str)
        if not is_owner(uid_int) and uid_int not in db["approved"]:
            u_name = u_info.get("name", "User")
            no_access_lines.append(f"**• `{uid_str}` ({u_name}) — ❌ 𝗡𝗢 𝗔𝗖𝗖𝗘𝗦𝗦**")
    no_access_list = "\n".join(no_access_lines) or "**• 𝗡𝗢𝗡𝗘**"

    kb = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    "➕ **𝗚𝗥𝗔𝗡𝗧 𝗔𝗖𝗖𝗘𝗦𝗦**", callback_data="grant_access_btn"
                ),
                InlineKeyboardButton(
                    "🗑️ **𝗥𝗘𝗩𝗢𝗞𝗘 𝗔𝗖𝗖𝗘𝗦𝗦**", callback_data="revoke_access_btn"
                ),
            ],
            [
                InlineKeyboardButton(
                    "📜 **𝗙𝗨𝗟𝗟 𝗨𝗦𝗘𝗥 𝗥𝗘𝗣𝗢𝗥𝗧**", callback_data="user_report_btn"
                )
            ],
        ]
    )
    await client.send_message(
        chat_id,
        f"**👑 𝗗𝗛𝗔𝗥𝗨𝗩 𝗫 𝗦𝗛𝗜𝗩𝗔𝗠 𝗔𝗗𝗠𝗜𝗡 𝗣𝗔𝗡𝗘𝗟**\n"
        f"**━━━━━━━━━━━━━━━━━━━━━━**\n"
        f"**✅ 𝗔𝗣𝗣𝗥𝗢𝗩𝗘𝗗 𝗨𝗦𝗘𝗥𝗦 (𝗔𝗖𝗖𝗘𝗦𝗦 𝗛𝗔𝗜):**\n{approved_list}\n\n"
        f"**⛔ 𝗨𝗡𝗔𝗣𝗣𝗥𝗢𝗩𝗘𝗗 𝗨𝗦𝗘𝗥𝗦 (𝗔𝗖𝗖𝗘𝗦𝗦 𝗡𝗔𝗛𝗜 𝗛𝗔𝗜):**\n{no_access_list}\n\n"
        f"**📌 𝗖𝗢𝗠𝗠𝗔𝗡𝗗𝗦:**\n"
        f"**• `/approve user_id`**\n"
        f"**• `/remove user_id`**\n"
        f"**• `/report` (Full Activity List)**\n"
        f"**• `/broadcast` (Send to All Users)**\n"
        f"**• `/handup` (VC Hand Up)**",
        reply_markup=kb,
    )


async def notify_owners_user_started(
    client, uid: int, uname: str, username: str, access_status_text: str
):
    for oid in get_owner_list():
        try:
            await client.send_message(
                oid,
                f"**🔔 𝗨𝗦𝗘𝗥 𝗦𝗧𝗔𝗥𝗧𝗘𝗗 𝗕𝗢𝗧!**\n"
                f"**━━━━━━━━━━━━━━━━━━━━━━**\n"
                f"**👤 𝗡𝗔𝗠𝗘 : {uname}**\n"
                f"**🆔 𝗨𝗦𝗘𝗥 𝗜𝗗 : `{uid}`**\n"
                f"**🔗 𝗨𝗦𝗘𝗥𝗡𝗔𝗠𝗘 : {username}**\n"
                f"**🔑 𝗔𝗖𝗖𝗘𝗦𝗦 𝗦𝗧𝗔𝗧𝗨𝗦 : {access_status_text}**\n"
                f"**━━━━━━━━━━━━━━━━━━━━━━**\n"
                f"**👉 𝗚𝗥𝗔𝗡𝗧 : `/approve {uid}`**\n"
                f"**👉 𝗥𝗘𝗠𝗢𝗩𝗘 : `/remove {uid}`**",
            )
        except Exception:
            pass


async def send_access_denied_flow(client, message, uid: int, uname: str, username: str):
    await message.reply_text(
        "**⛔ 𝗔𝗔𝗣𝗞𝗘 𝗣𝗔𝗔𝗦 𝗔𝗖𝗖𝗘𝗦𝗦 𝗡𝗔𝗛𝗜 𝗛𝗔𝗜!**\n"
        "**𝗖𝗢𝗡𝗧𝗔𝗖𝗧 𝗢𝗪𝗡𝗘𝗥 𝗧𝗢 𝗚𝗘𝗧 𝗔𝗣𝗣𝗥𝗢𝗩𝗘𝗗.**\n\n"
        "**🎁 𝗔𝗚𝗔𝗥 𝗔𝗔𝗣𝗞𝗢 𝗙𝗥𝗘𝗘 𝗠𝗘𝗜𝗡 𝗔𝗖𝗖𝗘𝗦𝗦 𝗖𝗛𝗔𝗛𝗜𝗬𝗘 𝗧𝗢 𝗔𝗖𝗖𝗢𝗨𝗡𝗧 𝗔𝗗𝗗 𝗞𝗔𝗥𝗘𝗜𝗡!**\n"
        "**👇 𝗡𝗜𝗖𝗛𝗘 𝗗𝗜𝗬𝗘 𝗚𝗔𝗬𝗘 𝗕𝗨𝗧𝗧𝗢𝗡 𝗦𝗘 𝗔𝗖𝗖𝗢𝗨𝗡𝗧 𝗔𝗗𝗗 𝗞𝗔𝗥𝗘𝗜𝗡!**",
        reply_markup=free_access_keyboard(),
    )


def parse_tg_link(link: str):
    cleaned = link.strip().replace("https://", "").replace("http://", "")
    if cleaned.startswith("t.me/"):
        cleaned = cleaned[5:]
    if cleaned.startswith("joinchat/") or cleaned.startswith("+"):
        invite_hash = cleaned.replace("joinchat/", "").lstrip("+").split("?")[0]
        return ("invite", invite_hash, None)

    parts = [p for p in cleaned.split("/") if p]
    if not parts:
        return ("public", "", None)

    if parts[0] == "c" and len(parts) >= 2 and parts[1].isdigit():
        chan_peer = PeerChannel(int(parts[1]))
        msg_id = (
            int(parts[2].split("?")[0])
            if len(parts) >= 3 and parts[2].split("?")[0].isdigit()
            else None
        )
        return ("private_channel", chan_peer, msg_id)

    chat = parts[0].lstrip("@")
    msg_id = (
        int(parts[1].split("?")[0])
        if len(parts) >= 2 and parts[1].split("?")[0].isdigit()
        else None
    )
    return ("public", chat, msg_id)


async def join_target_with_client(tc: TelegramClient, parsed):
    kind, target, _ = parsed
    try:
        if kind == "invite":
            await tc(ImportChatInviteRequest(hash=target))
        elif kind == "private_channel":
            ent = await tc.get_entity(target)
            await tc(JoinChannelRequest(channel=ent))
        else:
            await tc(JoinChannelRequest(channel=target))
    except (InviteRequestSentError, UserAlreadyParticipantError):
        pass


async def resolve_peer_safely(tc: TelegramClient, parsed):
    kind, target, _ = parsed
    if kind == "private_channel":
        try:
            return await tc.get_input_entity(target)
        except Exception:
            await tc.get_dialogs(limit=30)
            return await tc.get_input_entity(target)
    if kind == "invite":
        try:
            await tc(ImportChatInviteRequest(hash=target))
        except (InviteRequestSentError, UserAlreadyParticipantError):
            pass
        dialogs = await tc.get_dialogs(limit=25)
        for d in dialogs:
            if d.is_channel or d.is_group:
                return d.input_entity
        raise ValueError("Invite chat not accessible")

    try:
        return await tc.get_input_entity(target)
    except Exception:
        try:
            await tc(JoinChannelRequest(channel=target))
        except (InviteRequestSentError, UserAlreadyParticipantError):
            pass
        return await tc.get_input_entity(target)


async def get_group_call_obj(tc: TelegramClient, parsed):
    kind, target, _ = parsed
    if kind == "invite":
        try:
            await tc(ImportChatInviteRequest(hash=target))
        except (InviteRequestSentError, UserAlreadyParticipantError):
            pass
        dialogs = await tc.get_dialogs(limit=25)
        entity = None
        for d in dialogs:
            if d.is_channel or d.is_group:
                entity = d.entity
                break
        if entity is None:
            raise ValueError("Invite chat entity not found")
    else:
        try:
            await tc(JoinChannelRequest(channel=target))
        except (InviteRequestSentError, UserAlreadyParticipantError):
            pass
        try:
            entity = await tc.get_entity(target)
        except Exception:
            await tc.get_dialogs(limit=30)
            entity = await tc.get_entity(target)

    if (
        isinstance(entity, PeerChannel)
        or getattr(entity, "megagroup", False)
        or getattr(entity, "broadcast", False)
    ):
        full = await tc(GetFullChannelRequest(channel=entity))
        call = getattr(full.full_chat, "call", None)
    else:
        chat_id = getattr(entity, "id", entity)
        full = await tc(GetFullChatRequest(chat_id=chat_id))
        call = getattr(full.full_chat, "call", None)

    if not call:
        raise RuntimeError("Active VC not found in chat")

    return InputGroupCall(id=call.id, access_hash=call.access_hash)


async def raise_hand_for_session(entry: dict) -> bool:
    tc = entry["client"]
    call_obj = entry["call"]
    me_peer = entry["peer"]
    try:
        if not tc.is_connected():
            await tc.connect()
        await tc(
            EditGroupCallParticipantRequest(
                call=call_obj,
                participant=me_peer,
                raise_hand=True,
                muted=False,
            )
        )
        return True
    except Exception:
        return False


async def trigger_handup_all() -> tuple[int, int]:
    ok = 0
    fail = 0
    for entry in list(active_vc_sessions):
        if await raise_hand_for_session(entry):
            ok += 1
        else:
            fail += 1
    return ok, fail


async def vc_hold_and_handup_loop():
    """VC mein sabhi accounts ko online + tik ke baithe rakhne aur hand up maintain rakhne ka loop."""
    while True:
        await asyncio.sleep(6)
        if not active_vc_sessions:
            continue
        for idx, entry in enumerate(list(active_vc_sessions), start=1):
            tc = entry["client"]
            call_obj = entry["call"]
            me_peer = entry["peer"]
            try:
                if not tc.is_connected():
                    await tc.connect()
                await tc(UpdateStatusRequest(offline=False))
                await tc(
                    EditGroupCallParticipantRequest(
                        call=call_obj,
                        participant=me_peer,
                        raise_hand=True,
                        muted=False,
                    )
                )
            except Exception:
                try:
                    ssrc_val = 200000 + (idx * 7919) + (int(time.time()) % 9000)
                    rejoin_params = DataJSON(
                        data=json.dumps({"ufrag": f"u{idx}x{ssrc_val}", "pwd": f"p{ssrc_val}abc", "ssrc": ssrc_val})
                    )
                    await tc(
                        JoinGroupCallRequest(
                            call=call_obj,
                            join_as=me_peer,
                            params=rejoin_params,
                            muted=False,
                            video_stopped=True,
                        )
                    )
                    await tc(
                        EditGroupCallParticipantRequest(
                            call=call_obj,
                            participant=me_peer,
                            raise_hand=True,
                            muted=False,
                        )
                    )
                except Exception:
                    pass


def ensure_vc_loop_running():
    global vc_loop_task
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    if vc_loop_task is None or vc_loop_task.done():
        vc_loop_task = loop.create_task(vc_hold_and_handup_loop())


async def run_with_sessions(
    coro_factory,
    limit: int = None,
    delay_sec: float = 0.0,
    progress_msg=None,
    task_title: str = "𝗣𝗥𝗢𝗖𝗘𝗦𝗦𝗜𝗡𝗚",
    keep_online_after: bool = False,
):
    results = {"ok": 0, "fail": 0}
    items = list(db["sessions"].items())
    if limit is not None:
        items = items[:limit]
    total = len(items)

    for idx, (phone, s_str) in enumerate(items, start=1):
        if idx > 1 and delay_sec > 0:
            await asyncio.sleep(delay_sec)
        tc = TelegramClient(StringSession(s_str), API_ID, API_HASH)
        try:
            await tc.connect()
            if not await tc.is_user_authorized():
                results["fail"] += 1
            else:
                await coro_factory(tc, phone)
                results["ok"] += 1
                if keep_online_after:
                    schedule_1hr_online(phone, s_str)
        except Exception:
            results["fail"] += 1
        finally:
            try:
                await tc.disconnect()
            except Exception:
                pass

        if progress_msg is not None and (idx % 2 == 0 or idx == total):
            pct = int((idx / max(1, total)) * 100)
            bar_filled = int(pct / 10)
            bar = "█" * bar_filled + "░" * (10 - bar_filled)
            try:
                await progress_msg.edit_text(
                    f"**⏳ {task_title}... ({pct}%)**\n"
                    f"**`[{bar}]` `{idx}/{total}`**\n"
                    f"**━━━━━━━━━━━━━━━━━━━━━━**\n"
                    f"**✅ 𝗣𝗔𝗦𝗦 : `{results['ok']}`**\n"
                    f"**❌ 𝗙𝗔𝗜𝗟 : `{results['fail']}`**\n"
                    f"**━━━━━━━━━━━━━━━━━━━━━━**"
                )
            except Exception:
                pass

    return results


# ================= [ /start & 𝗔𝗖𝗖𝗘𝗦𝗦 𝗖𝗛𝗘𝗖𝗞 ] =================
@bot.on_message(filters.command("start") & filters.private)
async def start_cmd(client, message):
    if is_duplicate_message(message):
        return

    uid = message.from_user.id
    uname = message.from_user.first_name or "User"
    username = (
        f"@{message.from_user.username}"
        if message.from_user.username
        else "**𝗡𝗢 𝗨𝗦𝗘𝗥𝗡𝗔𝗠𝗘**"
    )

    record_user_info(message.from_user)
    db["users"][str(uid)]["starts"] = db["users"][str(uid)].get("starts", 0) + 1
    log_user_activity(message.from_user, use_inc=1)

    if is_owner(uid):
        await message.reply_text(
            get_dashboard_text(is_owner_user=True),
            reply_markup=main_keyboard(uid),
        )
        return

    has_acc = has_panel_access(uid)
    access_label = (
        "✅ **𝗔𝗖𝗖𝗘𝗦𝗦 𝗛𝗔𝗜 (𝗔𝗣𝗣𝗥𝗢𝗩𝗘𝗗)**"
        if has_acc
        else "❌ **𝗔𝗖𝗖𝗘𝗦𝗦 𝗡𝗔𝗛𝗜 𝗛𝗔𝗜 (𝗡𝗢 𝗔𝗖𝗖𝗘𝗦𝗦)**"
    )
    await notify_owners_user_started(client, uid, uname, username, access_label)

    if not has_acc:
        await send_access_denied_flow(client, message, uid, uname, username)
        return

    await message.reply_text(get_dashboard_text(), reply_markup=main_keyboard(uid))


@bot.on_message(filters.command("handup") & filters.private)
async def handup_cmd(client, message):
    if is_duplicate_message(message):
        return
    uid = message.from_user.id
    if not has_panel_access(uid):
        return await message.reply_text("**⛔ 𝗔𝗔𝗣𝗞𝗘 𝗣𝗔𝗔𝗦 𝗔𝗖𝗖𝗘𝗦𝗦 𝗡𝗔𝗛𝗜 𝗛𝗔𝗜!**")
    if not active_vc_sessions:
        return await message.reply_text("**⚠️ 𝗩𝗖 𝗠𝗘𝗜𝗡 𝗞𝗢𝗜 𝗔𝗖𝗖𝗢𝗨𝗡𝗧 𝗔𝗖𝗧𝗜𝗩𝗘 𝗡𝗔𝗛𝗜 𝗛𝗔𝗜!**")
    log_user_activity(message.from_user, use_inc=1)
    ok, fail = await trigger_handup_all()
    ensure_vc_loop_running()
    await message.reply_text(
        f"**✋ 𝗛𝗔𝗡𝗗 𝗨𝗣 𝗖𝗢𝗡𝗙𝗜𝗥𝗠 𝗔𝗖𝗧𝗜𝗩𝗘 (𝗩𝗖 𝗠𝗘𝗜𝗡 𝗧𝗜𝗞𝗘 𝗥𝗔𝗛𝗘𝗡𝗚𝗘)!**\n"
        f"**✅ 𝗛𝗔𝗡𝗗 𝗨𝗣 : `{ok}` | ❌ 𝗙𝗔𝗜𝗟 : `{fail}`**"
    )


# ================= [ 𝗢𝗪𝗡𝗘𝗥-𝗢𝗡𝗟𝗬 𝗖𝗢𝗡𝗧𝗥𝗢𝗟 𝗖𝗢𝗠𝗠𝗔𝗡𝗗𝗦 ] =================
@bot.on_message(filters.command("admin") & filters.private)
async def admin_panel(client, message):
    if is_duplicate_message(message):
        return
    uid = message.from_user.id
    if not is_owner(uid):
        return await message.reply_text("**⛔ 𝗔𝗔𝗣𝗞𝗘 𝗣𝗔𝗔𝗦 𝗔𝗖𝗖𝗘𝗦𝗦 𝗡𝗔𝗛𝗜 𝗛𝗔𝗜!**")
    await send_admin_panel_msg(client, message.chat.id)


@bot.on_message(filters.command("report") & filters.private)
async def report_cmd(client, message):
    if is_duplicate_message(message):
        return
    uid = message.from_user.id
    if not is_owner(uid):
        return await message.reply_text("**⛔ 𝗔𝗔𝗣𝗞𝗘 𝗣𝗔𝗔𝗦 𝗔𝗖𝗖𝗘𝗦𝗦 𝗡𝗔𝗛𝗜 𝗛𝗔𝗜!**")
    await message.reply_text(build_user_activity_report())


@bot.on_message(filters.command("broadcast") & filters.private)
async def broadcast_cmd(client, message):
    if is_duplicate_message(message):
        return
    uid = message.from_user.id
    if not is_owner(uid):
        return await message.reply_text("**⛔ 𝗔𝗔𝗣𝗞𝗘 𝗣𝗔𝗔𝗦 𝗔𝗖𝗖𝗘𝗦𝗦 𝗡𝗔𝗛𝗜 𝗛𝗔𝗜!**")
    user_states[uid] = {"step": "broadcast_wait"}
    await message.reply_text(
        "**📢 𝗕𝗥𝗢𝗔𝗗𝗖𝗔𝗦𝗧 𝗠𝗢𝗗𝗘 𝗔𝗖𝗧𝗜𝗩𝗘!**\n"
        "**📸 𝗔𝗕 𝗔𝗔𝗣 𝗝𝗢 𝗕𝗛𝗜 𝗧𝗘𝗫𝗧, 𝗣𝗛𝗢𝗧𝗢, 𝟭𝟬 𝗣𝗛𝗢𝗧𝗢𝗦 𝗔𝗟𝗕𝗨𝗠, 𝗩𝗜𝗗𝗘𝗢 𝗬𝗔 𝗙𝗜𝗟𝗘 𝗕𝗛𝗘𝗝𝗘𝗡𝗚𝗘 — 𝗪𝗢𝗛 𝗦𝗜𝗗𝗛𝗔 𝗦𝗔𝗕𝗛𝗜 𝗨𝗦𝗘𝗥𝗦 𝗞𝗢 𝗗𝗜𝗞𝗛𝗔𝗜 𝗗𝗘𝗚𝗔 (𝗔𝗔𝗣𝗞𝗘 𝗡𝗔𝗔𝗠/𝗙𝗢𝗥𝗪𝗔𝗥𝗗 𝗧𝗔𝗚 𝗞𝗘 𝗕𝗜𝗡𝗔) 𝗔𝗨𝗥 𝗞𝗜𝗧𝗡𝗘 𝗨𝗦𝗘𝗥𝗦 𝗡𝗘 𝗗𝗘𝗞𝗛𝗔 𝗨𝗦𝗞𝗔 𝗥𝗘𝗣𝗢𝗥𝗧 𝗕𝗛𝗜 𝗠𝗜𝗟𝗘𝗚𝗔!**"
    )


@bot.on_message(filters.command("approve") & filters.private)
async def approve_user(client, message):
    if is_duplicate_message(message):
        return
    uid = message.from_user.id
    if not is_owner(uid):
        return await message.reply_text("**⛔ 𝗔𝗔𝗣𝗞𝗘 𝗣𝗔𝗔𝗦 𝗔𝗖𝗖𝗘𝗦𝗦 𝗡𝗔𝗛𝗜 𝗛𝗔𝗜!**")
    try:
        target_id = int(message.command[1])
        if target_id not in db["approved"]:
            db["approved"].append(target_id)
        save_db(db)

        await message.reply_text(
            f"**✅ 𝗨𝗦𝗘𝗥 `{target_id}` 𝗞𝗢 𝗔𝗖𝗖𝗘𝗦𝗦 𝗠𝗜𝗟 𝗚𝗔𝗬𝗔!**"
        )
        try:
            await client.send_message(
                target_id,
                "**🎉 𝗔𝗣𝗞𝗢 𝗢𝗪𝗡𝗘𝗥 𝗞𝗜 𝗧𝗔𝗥𝗙 𝗦𝗘 𝗔𝗖𝗖𝗘𝗦𝗦 𝗠𝗜𝗟 𝗖𝗛𝗨𝗞𝗔 𝗛𝗔𝗜! `/start` 𝗗𝗔𝗕𝗔𝗘𝗜𝗡!**",
            )
        except Exception:
            pass
    except Exception:
        await message.reply_text(
            "**❌ 𝗜𝗡𝗩𝗔𝗟𝗜𝗗 𝗨𝗦𝗘𝗥 𝗜𝗗! 𝗨𝗦𝗔𝗚𝗘: `/approve 123456789`**"
        )


@bot.on_message(filters.command("remove") & filters.private)
async def remove_user(client, message):
    if is_duplicate_message(message):
        return
    uid = message.from_user.id
    if not is_owner(uid):
        return await message.reply_text("**⛔ 𝗔𝗔𝗣𝗞𝗘 𝗣𝗔𝗔𝗦 𝗔𝗖𝗖𝗘𝗦𝗦 𝗡𝗔𝗛𝗜 𝗛𝗔𝗜!**")
    try:
        target_id = int(message.command[1])
        if is_owner(target_id):
            return await message.reply_text("**❌ 𝗖𝗔𝗡𝗡𝗢𝗧 𝗥𝗘𝗠𝗢𝗩𝗘 𝗢𝗪𝗡𝗘𝗥!**")
        if target_id in db["approved"]:
            db["approved"].remove(target_id)
            save_db(db)
            await message.reply_text(
                f"**🗑️ 𝗨𝗦𝗘𝗥 `{target_id}` 𝗞𝗔 𝗔𝗖𝗖𝗘𝗦𝗦 𝗛𝗔𝗧𝗔 𝗗𝗜𝗬𝗔 𝗚𝗔𝗬𝗔!**"
            )
            try:
                await client.send_message(
                    target_id,
                    "**⛔ 𝗔𝗔𝗣𝗞𝗘 𝗣𝗔𝗔𝗦 𝗔𝗖𝗖𝗘𝗦𝗦 𝗡𝗔𝗛𝗜 𝗛𝗔𝗜!**",
                )
            except Exception:
                pass
        else:
            await message.reply_text("**⚠️ 𝗨𝗦𝗘𝗥 𝗡𝗢𝗧 𝗙𝗢𝗨𝗡𝗗!**")
    except Exception:
        await message.reply_text(
            "**❌ 𝗜𝗡𝗩𝗔𝗟𝗜𝗗 𝗨𝗦𝗘𝗥 𝗜𝗗! 𝗨𝗦𝗔𝗚𝗘: `/remove 123456789`**"
        )


# ================= [ 𝗖𝗔𝗟𝗟𝗕𝗔𝗖𝗞 𝗕𝗨𝗧𝗧𝗢𝗡 𝗛𝗔𝗡𝗗𝗟𝗘𝗥𝗦 ] =================
@bot.on_callback_query()
async def handle_callbacks(client, query):
    uid = query.from_user.id
    data = query.data
    await query.answer()

    record_user_info(query.from_user)

    if data == "add_acc":
        user_states[uid] = {"step": "ask_phone"}
        return await query.message.reply_text("**📱 𝗦𝗘𝗡𝗗 𝗡𝗨𝗠𝗕𝗘𝗥**")

    if not has_panel_access(uid):
        uname = query.from_user.first_name or "User"
        username = (
            f"@{query.from_user.username}"
            if query.from_user.username
            else "**𝗡𝗢 𝗨𝗦𝗘𝗥𝗡𝗔𝗠𝗘**"
        )
        return await send_access_denied_flow(client, query.message, uid, uname, username)

    owner_only_callbacks = {
        "refresh_panel",
        "clear_accs_btn",
        "test_accs_btn",
        "reset_stats_btn",
        "backup_db_btn",
        "remove_dead_btn",
        "broadcast_btn",
        "user_report_btn",
        "admin_menu",
        "grant_access_btn",
        "revoke_access_btn",
    }
    if data in owner_only_callbacks and not is_owner(uid):
        return await query.message.reply_text("**⛔ 𝗔𝗔𝗣𝗞𝗘 𝗣𝗔𝗔𝗦 𝗔𝗖𝗖𝗘𝗦𝗦 𝗡𝗔𝗛𝗜 𝗛𝗔𝗜!**")

    if data == "refresh_panel":
        try:
            await query.message.edit_text(
                get_dashboard_text(is_owner_user=is_owner(uid)),
                reply_markup=main_keyboard(uid),
            )
        except Exception:
            await query.message.reply_text(
                get_dashboard_text(is_owner_user=is_owner(uid)),
                reply_markup=main_keyboard(uid),
            )

    elif data == "user_report_btn":
        await query.message.reply_text(build_user_activity_report())

    elif data == "broadcast_btn":
        user_states[uid] = {"step": "broadcast_wait"}
        await query.message.reply_text(
            "**📢 𝗕𝗥𝗢𝗔𝗗𝗖𝗔𝗦𝗧 𝗠𝗢𝗗𝗘 𝗔𝗖𝗧𝗜𝗩𝗘!**\n"
            "**📸 𝗔𝗕 𝗔𝗔𝗣 𝗝𝗢 𝗕𝗛𝗜 𝗧𝗘𝗫𝗧, 𝗣𝗛𝗢𝗧𝗢, 𝟭𝟬 𝗣𝗛𝗢𝗧𝗢𝗦 𝗔𝗟𝗕𝗨𝗠, 𝗩𝗜𝗗𝗘𝗢 𝗬𝗔 𝗙𝗜𝗟𝗘 𝗕𝗛𝗘𝗝𝗘𝗡𝗚𝗘 — 𝗪𝗢𝗛 𝗦𝗜𝗗𝗛𝗔 𝗦𝗔𝗕𝗛𝗜 𝗨𝗦𝗘𝗥𝗦 𝗞𝗢 𝗗𝗜𝗞𝗛𝗔𝗜 𝗗𝗘𝗚𝗔 (𝗔𝗔𝗣𝗞𝗘 𝗡𝗔𝗔𝗠/𝗙𝗢𝗥𝗪𝗔𝗥𝗗 𝗧𝗔𝗚 𝗞𝗘 𝗕𝗜𝗡𝗔) 𝗔𝗨𝗥 𝗞𝗜𝗧𝗡𝗘 𝗨𝗦𝗘𝗥𝗦 𝗡𝗘 𝗗𝗘𝗞𝗛𝗔 𝗨𝗦𝗞𝗔 𝗥𝗘𝗣𝗢𝗥𝗧 𝗕𝗛𝗜 𝗠𝗜𝗟𝗘𝗚𝗔!**"
        )

    elif data == "clear_accs_btn":
        locked = set(db.get("locked_sessions", []))
        db["sessions"] = {
            k: v for k, v in db["sessions"].items() if k in locked
        }
        save_db(db)
        await query.message.reply_text(
            "**🛡️ 𝗟𝗢𝗖𝗞𝗘𝗗 𝗔𝗖𝗖𝗢𝗨𝗡𝗧𝗦 𝗦𝗔𝗙𝗘 𝗛𝗔𝗜! 𝗕𝗔𝗔𝗞𝗜 𝗖𝗟𝗘𝗔𝗥 𝗛𝗢 𝗚𝗔𝗬𝗘!**",
            reply_markup=main_keyboard(uid),
        )

    elif data == "test_accs_btn":
        if not db["sessions"]:
            return await query.message.reply_text("**📭 𝗡𝗢 𝗔𝗖𝗖𝗢𝗨𝗡𝗧𝗦 𝗧𝗢 𝗧𝗘𝗦𝗧!**")
        status_msg = await query.message.reply_text("**🧪 𝗧𝗘𝗦𝗧𝗜𝗡𝗚 𝗔𝗟𝗟 𝗔𝗖𝗖𝗢𝗨𝗡𝗧𝗦...**")

        async def _check_alive(tc, _phone):
            await tc.get_me()

        res = await run_with_sessions(
            _check_alive, progress_msg=status_msg, task_title="𝗧𝗘𝗦𝗧𝗜𝗡𝗚 𝗔𝗖𝗖𝗦"
        )
        await status_msg.edit_text(
            f"**🧪 𝗔𝗖𝗖𝗢𝗨𝗡𝗧𝗦 𝗧𝗘𝗦𝗧 𝗖𝗢𝗠𝗣𝗟𝗘𝗧𝗘!**\n"
            f"**✅ 𝗔𝗟𝗜𝗩𝗘 : `{res['ok']}` | ❌ 𝗗𝗘𝗔𝗗/𝗘𝗫𝗣𝗜𝗥𝗘𝗗 : `{res['fail']}`**"
        )

    elif data == "backup_db_btn":
        save_db(db)
        if os.path.exists(DB_FILE):
            await query.message.reply_document(
                document=DB_FILE,
                caption=f"**💾 𝗗𝗔𝗧𝗔𝗕𝗔𝗦𝗘 𝗕𝗔𝗖𝗞𝗨𝗣 𝗙𝗜𝗟𝗘!**\n**💀 𝗧𝗢𝗧𝗔𝗟 𝗔𝗖𝗖𝗢𝗨𝗡𝗧𝗦 : `{len(db['sessions'])}`**",
            )
        else:
            await query.message.reply_text("**⚠️ 𝗗𝗔𝗧𝗔𝗕𝗔𝗦𝗘 𝗙𝗜𝗟𝗘 𝗡𝗢𝗧 𝗙𝗢𝗨𝗡𝗗!**")

    elif data == "remove_dead_btn":
        if not db["sessions"]:
            return await query.message.reply_text("**📭 𝗡𝗢 𝗔𝗖𝗖𝗢𝗨𝗡𝗧𝗦 𝗧𝗢 𝗖𝗛𝗘𝗖𝗞!**")
        status_msg = await query.message.reply_text("**🗑️ 𝗖𝗛𝗘𝗖𝗞𝗜𝗡𝗚 & 𝗥𝗘𝗠𝗢𝗩𝗜𝗡𝗚 𝗗𝗘𝗔𝗗 𝗔𝗖𝗖𝗦...**")
        dead_phones = []
        alive_cnt = 0

        for phone, s_str in list(db["sessions"].items()):
            tc = TelegramClient(StringSession(s_str), API_ID, API_HASH)
            try:
                await tc.connect()
                if not await tc.is_user_authorized():
                    dead_phones.append(phone)
                else:
                    await tc.get_me()
                    alive_cnt += 1
            except Exception:
                dead_phones.append(phone)
            finally:
                try:
                    await tc.disconnect()
                except Exception:
                    pass

        for dp in dead_phones:
            db["sessions"].pop(dp, None)
            if dp in db["locked_sessions"]:
                db["locked_sessions"].remove(dp)
        save_db(db)

        await status_msg.edit_text(
            f"**🗑️ 𝗗𝗘𝗔𝗗 𝗔𝗖𝗖𝗢𝗨𝗡𝗧𝗦 𝗖𝗟𝗘𝗔𝗡𝗨𝗣 𝗗𝗢𝗡𝗘!**\n"
            f"**✅ 𝗔𝗟𝗜𝗩𝗘 : `{alive_cnt}` | ❌ 𝗥𝗘𝗠𝗢𝗩𝗘𝗗 : `{len(dead_phones)}`**"
        )

    elif data == "reset_stats_btn":
        db["stats"] = {"joins_votes": 0, "vc_active": len(active_vc_sessions)}
        save_db(db)
        await query.message.reply_text(
            "**📈 𝗦𝗧𝗔𝗧𝗦 𝗥𝗘𝗦𝗘𝗧 𝗗𝗢𝗡𝗘!**",
            reply_markup=main_keyboard(uid),
        )

    elif data == "admin_menu":
        return await send_admin_panel_msg(client, query.message.chat.id)

    elif data == "grant_access_btn":
        user_states[uid] = {"step": "grant_access_id"}
        await query.message.reply_text(
            "**🆔 𝗝𝗜𝗦 𝗨𝗦𝗘𝗥 𝗞𝗢 𝗔𝗖𝗖𝗘𝗦𝗦 𝗗𝗘𝗡𝗔 𝗛𝗔𝗜, 𝗨𝗦𝗞𝗜 𝗨𝗦𝗘𝗥 𝗜𝗗 𝗕𝗛𝗘𝗝𝗘𝗜𝗡 :**"
        )

    elif data == "revoke_access_btn":
        user_states[uid] = {"step": "revoke_access_id"}
        await query.message.reply_text(
            "**🗑️ 𝗝𝗜𝗦 𝗨𝗦𝗘𝗥 𝗞𝗔 𝗔𝗖𝗖𝗘𝗦𝗦 𝗛𝗔𝗧𝗔𝗡𝗔 𝗛𝗔𝗜, 𝗨𝗦𝗞𝗜 𝗨𝗦𝗘𝗥 𝗜𝗗 𝗕𝗛𝗘𝗝𝗘𝗜𝗡 :**"
        )

    elif data == "acc_list":
        if not db["sessions"]:
            return await query.message.reply_text("**📭 𝗡𝗢 𝗔𝗖𝗖𝗢𝗨𝗡𝗧𝗦 𝗔𝗗𝗗𝗘𝗗!**")
        accs = "\n".join(
            [f"**🔹 `{num}` — 𝗔𝗖𝗧𝗜𝗩𝗘 & 𝗟𝗢𝗖𝗞𝗘𝗗 🔒**" for num in db["sessions"].keys()]
        )
        await query.message.reply_text(
            f"**📋 𝗦𝗔𝗩𝗘𝗗 𝗔𝗖𝗖𝗢𝗨𝗡𝗧𝗦 ({len(db['sessions'])}):**\n\n{accs}"
        )

    elif data == "join_ch":
        if not db["sessions"]:
            return await query.message.reply_text("**❌ 𝗡𝗢 𝗔𝗖𝗖𝗢𝗨𝗡𝗧𝗦 𝗙𝗢𝗨𝗡𝗗!**")
        user_states[uid] = {"step": "join_ask_link"}
        await query.message.reply_text(
            "**🔗 𝗖𝗛𝗔𝗡𝗡𝗘𝗟 / 𝗚𝗥𝗢𝗨𝗣 𝗞𝗔 𝗟𝗜𝗡𝗞 𝗕𝗛𝗘𝗝𝗘𝗜𝗡 :**"
        )

    elif data == "leave_ch":
        if not db["sessions"]:
            return await query.message.reply_text("**❌ 𝗡𝗢 𝗔𝗖𝗖𝗢𝗨𝗡𝗧𝗦 𝗙𝗢𝗨𝗡𝗗!**")
        user_states[uid] = {"step": "leave_link"}
        await query.message.reply_text("**📤 𝗘𝗡𝗧𝗘𝗥 𝗖𝗛𝗔𝗡𝗡𝗘𝗟 / 𝗚𝗥𝗢𝗨𝗣 𝗟𝗜𝗡𝗞 :**")

    elif data == "join_vc":
        if not db["sessions"]:
            return await query.message.reply_text("**❌ 𝗡𝗢 𝗔𝗖𝗖𝗢𝗨𝗡𝗧𝗦 𝗙𝗢𝗨𝗡𝗗!**")
        user_states[uid] = {"step": "vc_join_link"}
        await query.message.reply_text("**🎙️ 𝗘𝗡𝗧𝗘𝗥 𝗩𝗖 𝗖𝗛𝗔𝗡𝗡𝗘𝗟 / 𝗚𝗥𝗢𝗨𝗣 𝗟𝗜𝗡𝗞 :**")

    elif data == "hand_up_vc":
        if not active_vc_sessions:
            return await query.message.reply_text("**⚠️ 𝗩𝗖 𝗠𝗘𝗜𝗡 𝗞𝗢𝗜 𝗔𝗖𝗖𝗢𝗨𝗡𝗧 𝗔𝗖𝗧𝗜𝗩𝗘 𝗡𝗔𝗛𝗜 𝗛𝗔𝗜!**")
        log_user_activity(query.from_user, use_inc=1)
        ok, fail = await trigger_handup_all()
        ensure_vc_loop_running()
        await query.message.reply_text(
            f"**✋ 𝗛𝗔𝗡𝗗 𝗨𝗣 𝗖𝗢𝗡𝗙𝗜𝗥𝗠 𝗖𝗢𝗠𝗣𝗟𝗘𝗧𝗘 (𝗩𝗖 𝗠𝗘𝗜𝗡 𝗧𝗜𝗞𝗘 𝗥𝗔𝗛𝗘𝗡𝗚𝗘)!**\n"
            f"**✅ 𝗛𝗔𝗡𝗗 𝗨𝗣 : `{ok}` | ❌ 𝗙𝗔𝗜𝗟 : `{fail}`**"
        )

    elif data == "leave_vc":
        for entry in list(active_vc_sessions):
            tc = entry["client"]
            call_obj = entry["call"]
            try:
                await tc(LeaveGroupCallRequest(call=call_obj, source=0))
            except Exception:
                pass
            try:
                await tc.disconnect()
            except Exception:
                pass
        active_vc_sessions.clear()
        db["stats"]["vc_active"] = 0
        save_db(db)
        await query.message.reply_text("**🔴 𝗔𝗟𝗟 𝗔𝗖𝗖𝗢𝗨𝗡𝗧𝗦 𝗟𝗘𝗙𝗧 𝗩𝗖!**")

    elif data in ["react_view", "multi_react"]:
        if not db["sessions"]:
            return await query.message.reply_text("**❌ 𝗡𝗢 𝗔𝗖𝗖𝗢𝗨𝗡𝗧𝗦 𝗙𝗢𝗨𝗡𝗗!**")
        user_states[uid] = {"step": "react_link", "mode": data}
        await query.message.reply_text("**⚡ 𝗘𝗡𝗧𝗘𝗥 𝗣𝗢𝗦𝗧 𝗟𝗜𝗡𝗞 :**")

    elif data == "poll_vote":
        if not db["sessions"]:
            return await query.message.reply_text("**❌ 𝗡𝗢 𝗔𝗖𝗖𝗢𝗨𝗡𝗧𝗦 𝗙𝗢𝗨𝗡𝗗!**")
        user_states[uid] = {"step": "poll_link"}
        await query.message.reply_text("**🗳️ 𝗘𝗡𝗧𝗘𝗥 𝗣𝗢𝗟𝗟 𝗣𝗢𝗦𝗧 𝗟𝗜𝗡𝗞 :**")

    elif data == "views_menu":
        if not db["sessions"]:
            return await query.message.reply_text("**❌ 𝗡𝗢 𝗔𝗖𝗖𝗢𝗨𝗡𝗧𝗦 𝗙𝗢𝗨𝗡𝗗!**")
        user_states[uid] = {"step": "views_link"}
        await query.message.reply_text("**👁️ 𝗘𝗡𝗧𝗘𝗥 𝗣𝗢𝗦𝗧 𝗟𝗜𝗡𝗞 :**")

    elif data == "target_msg":
        if not db["sessions"]:
            return await query.message.reply_text("**❌ 𝗡𝗢 𝗔𝗖𝗖𝗢𝗨𝗡𝗧𝗦 𝗙𝗢𝗨𝗡𝗗!**")
        user_states[uid] = {"step": "target_user"}
        await query.message.reply_text("**🎯 𝗘𝗡𝗧𝗘𝗥 𝗧𝗔𝗥𝗚𝗘𝗧 𝗨𝗦𝗘𝗥𝗡𝗔𝗠𝗘 :**")


# ================= [ 𝗢𝗪𝗡𝗘𝗥 𝗕𝗥𝗢𝗔𝗗𝗖𝗔𝗦𝗧 (𝗧𝗘𝗫𝗧 / 𝗣𝗛𝗢𝗧𝗢 / 𝟭𝟬-𝗣𝗛𝗢𝗧𝗢 𝗔𝗟𝗕𝗨𝗠 / 𝗠𝗘𝗗𝗜𝗔) ] =================
def get_all_broadcast_targets(owner_uid: int) -> list:
    targets = set()
    for u in db.get("approved", []):
        targets.add(int(u))
    for u_str in db.get("users", {}).keys():
        if u_str.isdigit():
            targets.add(int(u_str))
    for u_str in db.get("user_logs", {}).keys():
        if u_str.isdigit():
            targets.add(int(u_str))
    for oid in get_owner_list():
        targets.discard(int(oid))
    targets.discard(int(owner_uid))
    return sorted(targets)


async def execute_broadcast_album(client, owner_chat_id: int, owner_uid: int, mg_id: str):
    await asyncio.sleep(1.5)
    msgs = broadcast_albums.pop(mg_id, [])
    if not msgs:
        return
    msgs.sort(key=lambda m: m.id)
    targets = get_all_broadcast_targets(owner_uid)
    if not targets:
        return await client.send_message(
            owner_chat_id, "**⚠️ 𝗕𝗥𝗢𝗔𝗗𝗖𝗔𝗦𝗧 𝗞𝗘 𝗟𝗜𝗬𝗘 𝗞𝗢𝗜 𝗨𝗦𝗘𝗥 𝗡𝗔𝗛𝗜 𝗠𝗜𝗟𝗔!**"
        )

    delivered = 0
    failed = 0
    seen_users = []
    for t_id in targets:
        try:
            await client.copy_media_group(
                chat_id=t_id,
                from_chat_id=owner_chat_id,
                message_id=msgs[0].id,
            )
            delivered += 1
            u_name = db["users"].get(str(t_id), {}).get("name", "User")
            seen_users.append(f"`{t_id}` ({u_name})")
            await asyncio.sleep(0.08)
        except Exception:
            failed += 1

    seen_preview = ", ".join(seen_users[:20]) if seen_users else "𝗡𝗢𝗡𝗘"
    await client.send_message(
        owner_chat_id,
        f"**📢 𝗔𝗟𝗕𝗨𝗠 𝗕𝗥𝗢𝗔𝗗𝗖𝗔𝗦𝗧 𝗖𝗢𝗠𝗣𝗟𝗘𝗧𝗘 (`{len(msgs)}` 𝗣𝗛𝗢𝗧𝗢𝗦/𝗠𝗘𝗗𝗜𝗔)!**\n"
        f"**━━━━━━━━━━━━━━━━━━━━━━**\n"
        f"**👥 𝗧𝗢𝗧𝗔𝗟 𝗨𝗦𝗘𝗥𝗦 : `{len(targets)}`**\n"
        f"**👁️ 𝗗𝗘𝗟𝗜𝗩𝗘𝗥𝗘𝗗 / 𝗦𝗘𝗘𝗡 : `{delivered}`**\n"
        f"**❌ 𝗙𝗔𝗜𝗟 / 𝗕𝗟𝗢𝗖𝗞𝗘𝗗 : `{failed}`**\n"
        f"**📋 𝗥𝗘𝗖𝗘𝗜𝗩𝗘𝗗 𝗕𝗬 : {seen_preview}**\n"
        f"**━━━━━━━━━━━━━━━━━━━━━━**",
    )


@bot.on_message(
    filters.private
    & ~filters.command(["start", "admin", "approve", "remove", "handup", "report", "broadcast"])
)
async def handle_all_inputs(client, message):
    if is_duplicate_message(message):
        return
    uid = message.from_user.id
    record_user_info(message.from_user)

    if uid not in user_states:
        return

    state = user_states[uid]
    step = state.get("step")

    # --- OWNER BROADCAST HANDLER (TEXT, PHOTO, 10 PHOTOS ALBUM, VIDEO, DOC) ---
    if step == "broadcast_wait":
        if not is_owner(uid):
            user_states.pop(uid, None)
            return await message.reply_text("**⛔ 𝗔𝗔𝗣𝗞𝗘 𝗣𝗔𝗔𝗦 𝗔𝗖𝗖𝗘𝗦𝗦 𝗡𝗔𝗛𝗜 𝗛𝗔𝗜!**")

        if message.media_group_id:
            mg_id = str(message.media_group_id)
            if mg_id not in broadcast_albums:
                broadcast_albums[mg_id] = [message]
                asyncio.create_task(
                    execute_broadcast_album(client, message.chat.id, uid, mg_id)
                )
            else:
                broadcast_albums[mg_id].append(message)
            return

        user_states.pop(uid, None)
        targets = get_all_broadcast_targets(uid)
        if not targets:
            return await message.reply_text(
                "**⚠️ 𝗕𝗥𝗢𝗔𝗗𝗖𝗔𝗦𝗧 𝗞𝗘 𝗟𝗜𝗬𝗘 𝗞𝗢𝗜 𝗨𝗦𝗘𝗥 𝗡𝗔𝗛𝗜 𝗠𝗜𝗟𝗔!**"
            )

        delivered = 0
        failed = 0
        seen_users = []
        for t_id in targets:
            try:
                await message.copy(chat_id=t_id)
                delivered += 1
                u_name = db["users"].get(str(t_id), {}).get("name", "User")
                seen_users.append(f"`{t_id}` ({u_name})")
                await asyncio.sleep(0.08)
            except Exception:
                failed += 1

        seen_preview = ", ".join(seen_users[:20]) if seen_users else "𝗡𝗢𝗡𝗘"
        await message.reply_text(
            f"**📢 𝗕𝗥𝗢𝗔𝗗𝗖𝗔𝗦𝗧 𝗖𝗢𝗠𝗣𝗟𝗘𝗧𝗘!**\n"
            f"**━━━━━━━━━━━━━━━━━━━━━━**\n"
            f"**👥 𝗧𝗢𝗧𝗔𝗟 𝗨𝗦𝗘𝗥𝗦 : `{len(targets)}`**\n"
            f"**👁️ 𝗗𝗘𝗟𝗜𝗩𝗘𝗥𝗘𝗗 / 𝗦𝗘𝗘𝗡 : `{delivered}`**\n"
            f"**❌ 𝗙𝗔𝗜𝗟 / 𝗕𝗟𝗢𝗖𝗞𝗘𝗗 : `{failed}`**\n"
            f"**📋 𝗥𝗘𝗖𝗘𝗜𝗩𝗘𝗗 𝗕𝗬 : {seen_preview}**\n"
            f"**━━━━━━━━━━━━━━━━━━━━━━**"
        )
        return

    text = (message.text or "").strip()
    if not text:
        return

    # --- OWNER GRANT / REVOKE ACCESS ---
    if step == "grant_access_id":
        user_states.pop(uid, None)
        if not is_owner(uid):
            return await message.reply_text("**⛔ 𝗔𝗔𝗣𝗞𝗘 𝗣𝗔𝗔𝗦 𝗔𝗖𝗖𝗘𝗦𝗦 𝗡𝗔𝗛𝗜 𝗛𝗔𝗜!**")
        if not text.isdigit():
            return await message.reply_text("**❌ 𝗦𝗜𝗥𝗙 𝗡𝗨𝗠𝗕𝗘𝗥 𝗨𝗦𝗘𝗥 𝗜𝗗 𝗗𝗔𝗟𝗘𝗜𝗡!**")
        target_id = int(text)
        if target_id not in db["approved"]:
            db["approved"].append(target_id)
        save_db(db)
        await message.reply_text(
            f"**✅ 𝗨𝗦𝗘𝗥 `{target_id}` 𝗞𝗢 𝗔𝗖𝗖𝗘𝗦𝗦 𝗠𝗜𝗟 𝗚𝗔𝗬𝗔!**",
            reply_markup=main_keyboard(uid),
        )
        try:
            await client.send_message(
                target_id,
                "**🎉 𝗔𝗣𝗞𝗢 𝗢𝗪𝗡𝗘𝗥 𝗞𝗜 𝗧𝗔𝗥𝗙 𝗦𝗘 𝗔𝗖𝗖𝗘𝗦𝗦 𝗠𝗜𝗟 𝗖𝗛𝗨𝗞𝗔 𝗛𝗔𝗜! `/start` 𝗗𝗔𝗕𝗔𝗘𝗜𝗡!**",
            )
        except Exception:
            pass
        return

    if step == "revoke_access_id":
        user_states.pop(uid, None)
        if not is_owner(uid):
            return await message.reply_text("**⛔ 𝗔𝗔𝗣𝗞𝗘 𝗣𝗔𝗔𝗦 𝗔𝗖𝗖𝗘𝗦𝗦 𝗡𝗔𝗛𝗜 𝗛𝗔𝗜!**")
        if not text.isdigit():
            return await message.reply_text("**❌ 𝗦𝗜𝗥𝗙 𝗡𝗨𝗠𝗕𝗘𝗥 𝗨𝗦𝗘𝗥 𝗜𝗗 𝗗𝗔𝗟𝗘𝗜𝗡!**")
        target_id = int(text)
        if is_owner(target_id):
            return await message.reply_text("**❌ 𝗖𝗔𝗡𝗡𝗢𝗧 𝗥𝗘𝗠𝗢𝗩𝗘 𝗢𝗪𝗡𝗘𝗥!**")
        if target_id in db["approved"]:
            db["approved"].remove(target_id)
            save_db(db)
            await message.reply_text(
                f"**🗑️ 𝗨𝗦𝗘𝗥 `{target_id}` 𝗞𝗔 𝗔𝗖𝗖𝗘𝗦𝗦 𝗛𝗔𝗧𝗔 𝗗𝗜𝗬𝗔 𝗚𝗔𝗬𝗔!**",
                reply_markup=main_keyboard(uid),
            )
            try:
                await client.send_message(
                    target_id, "**⛔ 𝗔𝗔𝗣𝗞𝗘 𝗣𝗔𝗔𝗦 𝗔𝗖𝗖𝗘𝗦𝗦 𝗡𝗔𝗛𝗜 𝗛𝗔𝗜!**"
                )
            except Exception:
                pass
        else:
            await message.reply_text("**⚠️ 𝗨𝗦𝗘𝗥 𝗡𝗢𝗧 𝗙𝗢𝗨𝗡𝗗!**")
        return

    # --- ADD ACCOUNT: PHONE -> SEND OTP -> 2FA -> SAVE & LOCK (NO AUTO ACCESS FOR UNAPPROVED) ---
    if step == "ask_phone":
        phone = text.replace(" ", "")
        if not phone.startswith("+"):
            phone = "+" + phone
        tc = TelegramClient(StringSession(), API_ID, API_HASH)
        try:
            await tc.connect()
            sent = await tc.send_code_request(phone)
            temp_clients[uid] = {
                "client": tc,
                "phone": phone,
                "phone_code_hash": sent.phone_code_hash,
            }
            user_states[uid] = {"step": "ask_otp"}
            await message.reply_text("**📩 𝗦𝗘𝗡𝗗 𝗢𝗧𝗣**")
        except Exception as e:
            try:
                await tc.disconnect()
            except Exception:
                pass
            user_states.pop(uid, None)
            await message.reply_text(f"**❌ 𝗢𝗧𝗣 𝗦𝗘𝗡𝗗 𝗙𝗔𝗜𝗟𝗘𝗗: `{e}`**")
        return

    if step == "ask_otp":
        otp = text.replace(" ", "").replace("-", "")
        session_info = temp_clients.get(uid)
        if not session_info:
            user_states.pop(uid, None)
            return await message.reply_text(
                "**❌ 𝗦𝗘𝗦𝗦𝗜𝗢𝗡 𝗘𝗫𝗣𝗜𝗥𝗘𝗗! 𝗗𝗢𝗕𝗔𝗥𝗔 𝗧𝗥𝗬 𝗞𝗔𝗥𝗘𝗜𝗡.**"
            )
        tc = session_info["client"]
        phone = session_info["phone"]
        p_hash = session_info["phone_code_hash"]
        try:
            await tc.sign_in(phone=phone, code=otp, phone_code_hash=p_hash)
            s_str = tc.session.save()
            db["sessions"][phone] = s_str
            if phone not in db["locked_sessions"]:
                db["locked_sessions"].append(phone)
            log_user_activity(message.from_user, added_phone=phone, use_inc=1)
            await tc.disconnect()
            temp_clients.pop(uid, None)
            user_states.pop(uid, None)

            if has_panel_access(uid):
                await message.reply_text(
                    f"**✅ 𝗔𝗖𝗖𝗢𝗨𝗡𝗧 `{phone}` 𝗔𝗗𝗗 𝗛𝗢 𝗚𝗔𝗬𝗔!**",
                    reply_markup=main_keyboard(uid),
                )
            else:
                await message.reply_text(
                    f"**✅ 𝗔𝗔𝗣𝗞𝗔 𝗔𝗖𝗖𝗢𝗨𝗡𝗧 `{phone}` 𝗔𝗗𝗗 𝗖𝗢𝗠𝗣𝗟𝗘𝗧𝗘 𝗛𝗢 𝗖𝗛𝗨𝗞𝗔 𝗛𝗔𝗜!**\n"
                    f"**👑 𝗔𝗕 𝗔𝗔𝗣 𝗢𝗪𝗡𝗘𝗥 𝗦𝗘 𝗔𝗖𝗖𝗘𝗦𝗦 𝗟𝗘 𝗦𝗔𝗞𝗧𝗘 𝗛𝗔𝗜𝗡!**"
                )
                for oid in get_owner_list():
                    try:
                        await client.send_message(
                            oid,
                            f"**📥 𝗨𝗦𝗘𝗥 𝗡𝗘 𝗔𝗖𝗖𝗢𝗨𝗡𝗧 𝗔𝗗𝗗 𝗞𝗜𝗬𝗔 (𝗔𝗖𝗖𝗘𝗦𝗦 𝗣𝗘𝗡𝗗𝗜𝗡𝗚)!**\n"
                            f"**👤 𝗨𝗦𝗘𝗥 : {message.from_user.first_name or 'User'} (`{uid}`)**\n"
                            f"**📱 𝗔𝗖𝗖𝗢𝗨𝗡𝗧 : `{phone}`**\n"
                            f"**👉 𝗔𝗖𝗖𝗘𝗦𝗦 𝗗𝗘𝗡𝗘 𝗞𝗘 𝗟𝗜𝗬𝗘 : `/approve {uid}`**",
                        )
                    except Exception:
                        pass
        except SessionPasswordNeededError:
            user_states[uid] = {"step": "ask_2fa"}
            await message.reply_text(
                "**🔐 𝟮-𝗦𝗧𝗘𝗣 𝗩𝗘𝗥𝗜𝗙𝗜𝗖𝗔𝗧𝗜𝗢𝗡 (𝗣𝗔𝗦𝗦𝗪𝗢𝗥𝗗) 𝗘𝗡𝗧𝗘𝗥 𝗞𝗔𝗥𝗘𝗜𝗡:**"
            )
        except Exception as e:
            try:
                await tc.disconnect()
            except Exception:
                pass
            temp_clients.pop(uid, None)
            user_states.pop(uid, None)
            await message.reply_text(f"**❌ 𝗟𝗢𝗚𝗜𝗡 𝗙𝗔𝗜𝗟𝗘𝗗: `{e}`**")
        return

    if step == "ask_2fa":
        session_info = temp_clients.get(uid)
        if not session_info:
            user_states.pop(uid, None)
            return await message.reply_text("**❌ 𝗦𝗘𝗦𝗦𝗜𝗢𝗡 𝗘𝗫𝗣𝗜𝗥𝗘𝗗!**")
        tc = session_info["client"]
        phone = session_info["phone"]
        try:
            await tc.sign_in(password=text)
            s_str = tc.session.save()
            db["sessions"][phone] = s_str
            if phone not in db["locked_sessions"]:
                db["locked_sessions"].append(phone)
            log_user_activity(message.from_user, added_phone=phone, use_inc=1)
            await tc.disconnect()
            temp_clients.pop(uid, None)
            user_states.pop(uid, None)

            if has_panel_access(uid):
                await message.reply_text(
                    f"**✅ 𝗔𝗖𝗖𝗢𝗨𝗡𝗧 `{phone}` 𝗔𝗗𝗗 𝗛𝗢 𝗚𝗔𝗬𝗔!**",
                    reply_markup=main_keyboard(uid),
                )
            else:
                await message.reply_text(
                    f"**✅ 𝗔𝗔𝗣𝗞𝗔 𝗔𝗖𝗖𝗢𝗨𝗡𝗧 `{phone}` 𝗔𝗗𝗗 𝗖𝗢𝗠𝗣𝗟𝗘𝗧𝗘 𝗛𝗢 𝗖𝗛𝗨𝗞𝗔 𝗛𝗔𝗜!**\n"
                    f"**👑 𝗔𝗕 𝗔𝗔𝗣 𝗢𝗪𝗡𝗘𝗥 𝗦𝗘 𝗔𝗖𝗖𝗘𝗦𝗦 𝗟𝗘 𝗦𝗔𝗞𝗧𝗘 𝗛𝗔𝗜𝗡!**"
                )
                for oid in get_owner_list():
                    try:
                        await client.send_message(
                            oid,
                            f"**📥 𝗨𝗦𝗘𝗥 𝗡𝗘 𝗔𝗖𝗖𝗢𝗨𝗡𝗧 𝗔𝗗𝗗 𝗞𝗜𝗬𝗔 (𝗔𝗖𝗖𝗘𝗦𝗦 𝗣𝗘𝗡𝗗𝗜𝗡𝗚)!**\n"
                            f"**👤 𝗨𝗦𝗘𝗥 : {message.from_user.first_name or 'User'} (`{uid}`)**\n"
                            f"**📱 𝗔𝗖𝗖𝗢𝗨𝗡𝗧 : `{phone}`**\n"
                            f"**👉 𝗔𝗖𝗖𝗘𝗦𝗦 𝗗𝗘𝗡𝗘 𝗞𝗘 𝗟𝗜𝗬𝗘 : `/approve {uid}`**",
                        )
                    except Exception:
                        pass
        except Exception as e:
            try:
                await tc.disconnect()
            except Exception:
                pass
            temp_clients.pop(uid, None)
            user_states.pop(uid, None)
            await message.reply_text(f"**❌ 𝟮𝗙𝗔 𝗙𝗔𝗜𝗟𝗘𝗗: `{e}`**")
        return

    # --- JOIN / REQUEST CHANNEL + 1 HOUR ONLINE STATUS ---
    if step == "join_ask_link":
        user_states[uid] = {"step": "join_ask_minutes", "link": text}
        return await message.reply_text(
            "**⏱️ 𝗞𝗜𝗧𝗡𝗘 𝗠𝗜𝗡𝗨𝗧𝗘 𝗠𝗘𝗜𝗡 𝗥𝗘𝗤𝗨𝗘𝗦𝗧 / 𝗝𝗢𝗜𝗡 𝗕𝗛𝗘𝗝𝗡𝗔 𝗛𝗔𝗜? (𝗘.𝗚. `1` 𝗬𝗔 `0`):**"
        )

    if step == "join_ask_minutes":
        try:
            minutes_val = max(0.0, float(text))
        except ValueError:
            return await message.reply_text(
                "**❌ 𝗦𝗔𝗛𝗜 𝗠𝗜𝗡𝗨𝗧𝗘 𝗡𝗨𝗠𝗕𝗘𝗥 𝗗𝗔𝗟𝗘𝗜𝗡 (𝗘.𝗚. `0`, `1`, `2`):**"
            )
        state["minutes"] = minutes_val
        state["step"] = "join_ask_count"
        total_avail = len(db["sessions"])
        return await message.reply_text(
            f"**🔢 𝗞𝗜𝗧𝗡𝗔 𝗝𝗢𝗜𝗡𝗜𝗡𝗚 / 𝗥𝗘𝗤𝗨𝗘𝗦𝗧 𝗕𝗛𝗘𝗝𝗡𝗔 𝗛𝗔𝗜? (𝗔𝗩𝗔𝗜𝗟𝗔𝗕𝗟𝗘: `{total_avail}`):**"
        )

    if step == "join_ask_count":
        if not text.isdigit() or int(text) <= 0:
            return await message.reply_text(
                "**❌ 𝟭 𝗬𝗔 𝗨𝗦𝗦𝗘 𝗭𝗬𝗔𝗗𝗔 𝗡𝗨𝗠𝗕𝗘𝗥 𝗗𝗔𝗟𝗘𝗜𝗡!**"
            )
        count = min(int(text), len(db["sessions"]))
        link = state["link"]
        minutes_val = state["minutes"]
        user_states.pop(uid, None)

        total_seconds = minutes_val * 60.0
        delay_sec = round(total_seconds / count, 2) if count > 1 else 0.0
        parsed = parse_tg_link(link)

        status_msg = await message.reply_text(
            f"**⏳ 𝗣𝗥𝗢𝗖𝗘𝗦𝗦𝗜𝗡𝗚 𝗦𝗧𝗔𝗥𝗧𝗘𝗗... (0%)**\n"
            f"**`[░░░░░░░░░░]` `0/{count}`**\n"
            f"**━━━━━━━━━━━━━━━━━━━━━━**\n"
            f"**🔗 𝗟𝗜𝗡𝗞 : `{link}`**\n"
            f"**⏱️ 𝗧𝗜𝗠𝗘 : `{minutes_val} 𝗠𝗜𝗡` (`{delay_sec}s / 𝗔𝗖𝗖`)**\n"
            f"**✅ 𝗣𝗔𝗦𝗦 : `0` | ❌ 𝗙𝗔𝗜𝗟 : `0`**\n"
            f"**━━━━━━━━━━━━━━━━━━━━━━**"
        )

        async def _join_action(tc, _phone):
            await join_target_with_client(tc, parsed)

        res = await run_with_sessions(
            _join_action,
            limit=count,
            delay_sec=delay_sec,
            progress_msg=status_msg,
            task_title="𝗝𝗢𝗜𝗡 / 𝗥𝗘𝗤𝗨𝗘𝗦𝗧 𝗣𝗥𝗢𝗖𝗘𝗦𝗦𝗜𝗡𝗚",
            keep_online_after=True,
        )
        db["stats"]["joins_votes"] += res["ok"]
        log_user_activity(
            message.from_user,
            req_count=res["ok"],
            use_inc=1,
            target=link,
        )

        await status_msg.edit_text(
            f"**✅ 𝗥𝗘𝗤𝗨𝗘𝗦𝗧 / 𝗝𝗢𝗜𝗡 𝗖𝗢𝗠𝗣𝗟𝗘𝗧𝗘 (100%)!**\n"
            f"**`[██████████]` `{count}/{count}`**\n"
            f"**━━━━━━━━━━━━━━━━━━━━━━**\n"
            f"**🟢 𝗣𝗔𝗦𝗦 (𝗦𝗘𝗡𝗧/𝗝𝗢𝗜𝗡𝗘𝗗) : `{res['ok']}`**\n"
            f"**🔴 𝗙𝗔𝗜𝗟 : `{res['fail']}`**\n"
            f"**🟢 𝗢𝗡𝗟𝗜𝗡𝗘 𝗦𝗧𝗔𝗧𝗨𝗦 : `𝟭 𝗛𝗢𝗨𝗥 𝗔𝗖𝗧𝗜𝗩𝗘` 🔥**\n"
            f"**⏱️ 𝗧𝗜𝗠𝗘 : `{minutes_val} 𝗠𝗜𝗡`**\n"
            f"**━━━━━━━━━━━━━━━━━━━━━━**"
        )
        return

    # --- LEAVE CHAT ---
    if step == "leave_link":
        user_states.pop(uid, None)
        parsed = parse_tg_link(text)
        status_msg = await message.reply_text("**⏳ 𝗟𝗘𝗔𝗩𝗜𝗡𝗚 𝗖𝗛𝗔𝗧...**")

        async def _leave(tc, _phone):
            peer = await resolve_peer_safely(tc, parsed)
            await tc(LeaveChannelRequest(channel=peer))

        res = await run_with_sessions(
            _leave, progress_msg=status_msg, task_title="𝗟𝗘𝗔𝗩𝗜𝗡𝗚 𝗖𝗛𝗔𝗧"
        )
        log_user_activity(message.from_user, use_inc=1, target=text)
        await status_msg.edit_text(
            f"**📥 𝗟𝗘𝗔𝗩𝗘 𝗖𝗢𝗠𝗣𝗟𝗘𝗧𝗘!**\n"
            f"**✅ 𝗣𝗔𝗦𝗦 : `{res['ok']}` | ❌ 𝗙𝗔𝗜𝗟 : `{res['fail']}`**"
        )
        return

    # --- JOIN VC (ALL ACCOUNTS JOIN + UNIQUE SOURCE + HAND UP + STAY PUT) ---
    if step == "vc_join_link":
        user_states.pop(uid, None)
        parsed = parse_tg_link(text)
        status_msg = await message.reply_text(
            "**🎙️ 𝗝𝗢𝗜𝗡𝗜𝗡𝗚 𝗩𝗖 + 𝗛𝗔𝗡𝗗 𝗨𝗣 (𝗔𝗟𝗟 𝗔𝗖𝗖𝗦)...**"
        )

        for old_entry in list(active_vc_sessions):
            try:
                await old_entry["client"].disconnect()
            except Exception:
                pass
        active_vc_sessions.clear()

        ok_cnt = 0
        fail_cnt = 0
        hand_ok_cnt = 0

        for idx, (phone, s_str) in enumerate(list(db["sessions"].items()), start=1):
            tc = TelegramClient(StringSession(s_str), API_ID, API_HASH)
            try:
                await tc.connect()
                if not await tc.is_user_authorized():
                    fail_cnt += 1
                    await tc.disconnect()
                    continue

                await tc(UpdateStatusRequest(offline=False))
                call_obj = await get_group_call_obj(tc, parsed)
                me_peer = await tc.get_input_entity("me")

                ssrc_val = 100000 + (idx * 7919) + (int(time.time()) % 9000)
                join_params = DataJSON(
                    data=json.dumps({"ufrag": f"u{idx}x{ssrc_val}", "pwd": f"p{ssrc_val}abc", "ssrc": ssrc_val})
                )

                await tc(
                    JoinGroupCallRequest(
                        call=call_obj,
                        join_as=me_peer,
                        params=join_params,
                        muted=False,
                        video_stopped=True,
                    )
                )
                entry = {
                    "client": tc,
                    "call": call_obj,
                    "peer": me_peer,
                    "phone": phone,
                }
                active_vc_sessions.append(entry)
                ok_cnt += 1

                await asyncio.sleep(0.35)
                if await raise_hand_for_session(entry):
                    hand_ok_cnt += 1

                await asyncio.sleep(0.6)
            except Exception:
                fail_cnt += 1
                try:
                    await tc.disconnect()
                except Exception:
                    pass

        if active_vc_sessions:
            ensure_vc_loop_running()

        db["stats"]["vc_active"] = len(active_vc_sessions)
        save_db(db)
        log_user_activity(message.from_user, use_inc=1, target=text)
        await status_msg.edit_text(
            f"**🎙️ 𝗩𝗖 𝗝𝗢𝗜𝗡 + 𝗛𝗔𝗡𝗗 𝗨𝗣 𝗥𝗘𝗦𝗨𝗟𝗧:**\n"
            f"**✅ 𝗜𝗡 𝗩𝗖 : `{ok_cnt}` | ✋ 𝗛𝗔𝗡𝗗 𝗨𝗣 : `{hand_ok_cnt}` | ❌ 𝗙𝗔𝗜𝗟 : `{fail_cnt}`**\n"
            f"**🔒 𝗦𝗧𝗔𝗧𝗨𝗦 : 𝗦𝗔𝗕𝗛𝗜 𝗔𝗖𝗖𝗢𝗨𝗡𝗧𝗦 𝗩𝗖 𝗠𝗘𝗜𝗡 𝗧𝗜𝗞𝗘 𝗥𝗔𝗛𝗘𝗡𝗚𝗘 & 𝗛𝗔𝗡𝗗 𝗨𝗣 𝗖𝗢𝗡𝗙𝗜𝗥𝗠!**"
        )
        return

    # --- REACT + VIEW / MULTI REACT ---
    if step == "react_link":
        mode = state.get("mode", "react_view")
        user_states.pop(uid, None)
        parsed = parse_tg_link(text)
        _, _, msg_id = parsed
        if not msg_id:
            return await message.reply_text(
                "**❌ 𝗣𝗢𝗦𝗧 𝗟𝗜𝗡𝗞 𝗠𝗘𝗜𝗡 𝗠𝗦𝗚 𝗜𝗗 𝗡𝗔𝗛𝗜 𝗛𝗔𝗜!**"
            )
        status_msg = await message.reply_text("**⚡ 𝗦𝗘𝗡𝗗𝗜𝗡𝗚 𝗥𝗘𝗔𝗖𝗧𝗜𝗢𝗡𝗦...**")
        multi_emojis = ["🔥", "❤️", "⚡", "👍", "🎉"]

        async def _react(tc, _phone):
            peer = await resolve_peer_safely(tc, parsed)
            try:
                await tc(
                    GetMessagesViewsRequest(
                        peer=peer, id=[msg_id], increment=True
                    )
                )
            except Exception:
                pass

            if mode == "multi_react":
                sent_any = False
                for em in multi_emojis:
                    try:
                        await tc(
                            SendReactionRequest(
                                peer=peer,
                                msg_id=msg_id,
                                reaction=[ReactionEmoji(emoticon=em)],
                                big=True,
                            )
                        )
                        sent_any = True
                        await asyncio.sleep(0.25)
                    except Exception:
                        pass
                if not sent_any:
                    await tc(
                        SendReactionRequest(
                            peer=peer,
                            msg_id=msg_id,
                            reaction=[ReactionEmoji(emoticon="🔥")],
                        )
                    )
            else:
                await tc(
                    SendReactionRequest(
                        peer=peer,
                        msg_id=msg_id,
                        reaction=[ReactionEmoji(emoticon="🔥")],
                    )
                )

        res = await run_with_sessions(
            _react,
            progress_msg=status_msg,
            task_title="𝗠𝗨𝗟𝗧𝗜 𝗥𝗘𝗔𝗖𝗧" if mode == "multi_react" else "𝗥𝗘𝗔𝗖𝗧 + 𝗩𝗜𝗘𝗪",
        )
        log_user_activity(message.from_user, use_inc=1, target=text)
        await status_msg.edit_text(
            f"**⚡ 𝗥𝗘𝗔𝗖𝗧𝗜𝗢𝗡 𝗗𝗢𝗡𝗘!**\n"
            f"**✅ 𝗣𝗔𝗦𝗦 : `{res['ok']}` | ❌ 𝗙𝗔𝗜𝗟 : `{res['fail']}`**"
        )
        return

    # --- AUTO POLL VOTE ---
    if step == "poll_link":
        user_states.pop(uid, None)
        parsed = parse_tg_link(text)
        _, _, msg_id = parsed
        if not msg_id:
            return await message.reply_text(
                "**❌ 𝗣𝗢𝗟𝗟 𝗟𝗜𝗡𝗞 𝗠𝗘𝗜𝗡 𝗠𝗦𝗚 𝗜𝗗 𝗡𝗔𝗛𝗜 𝗛𝗔𝗜!**"
            )
        status_msg = await message.reply_text("**🗳️ 𝗩𝗢𝗧𝗜𝗡𝗚 𝗢𝗡 𝗣𝗢𝗟𝗟...**")

        async def _vote(tc, _phone):
            peer = await resolve_peer_safely(tc, parsed)
            res_poll = await tc(GetPollResultsRequest(peer=peer, msg_id=msg_id))
            options = (
                getattr(res_poll.poll, "answers", [])
                if getattr(res_poll, "poll", None)
                else []
            )
            if options:
                await tc(
                    SendVoteRequest(
                        peer=peer, msg_id=msg_id, options=[options[0].option]
                    )
                )

        res = await run_with_sessions(
            _vote, progress_msg=status_msg, task_title="𝗣𝗢𝗟𝗟 𝗩𝗢𝗧𝗜𝗡𝗚"
        )
        db["stats"]["joins_votes"] += res["ok"]
        log_user_activity(message.from_user, use_inc=1, target=text)
        await status_msg.edit_text(
            f"**🗳️ 𝗣𝗢𝗟𝗟 𝗩𝗢𝗧𝗘 𝗗𝗢𝗡𝗘!**\n"
            f"**✅ 𝗣𝗔𝗦𝗦 : `{res['ok']}` | ❌ 𝗙𝗔𝗜𝗟 : `{res['fail']}`**"
        )
        return

    # --- VIEWS MENU ---
    if step == "views_link":
        user_states.pop(uid, None)
        parsed = parse_tg_link(text)
        _, _, msg_id = parsed
        if not msg_id:
            return await message.reply_text(
                "**❌ 𝗣𝗢𝗦𝗧 𝗟𝗜𝗡𝗞 𝗠𝗘𝗜𝗡 𝗠𝗦𝗚 𝗜𝗗 𝗡𝗔𝗛𝗜 𝗛𝗔𝗜!**"
            )
        status_msg = await message.reply_text("**👁️ 𝗦𝗘𝗡𝗗𝗜𝗡𝗚 𝗩𝗜𝗘𝗪𝗦...**")

        async def _views(tc, _phone):
            peer = await resolve_peer_safely(tc, parsed)
            await tc(GetMessagesViewsRequest(peer=peer, id=[msg_id], increment=True))

        res = await run_with_sessions(
            _views, progress_msg=status_msg, task_title="𝗦𝗘𝗡𝗗𝗜𝗡𝗚 𝗩𝗜𝗘𝗪𝗦"
        )
        log_user_activity(message.from_user, use_inc=1, target=text)
        await status_msg.edit_text(
            f"**👁️ 𝗩𝗜𝗘𝗪𝗦 𝗗𝗢𝗡𝗘!**\n"
            f"**✅ 𝗣𝗔𝗦𝗦 : `{res['ok']}` | ❌ 𝗙𝗔𝗜𝗟 : `{res['fail']}`**"
        )
        return

    # --- TARGET MSG ---
    if step == "target_user":
        state["target"] = text.lstrip("@")
        state["step"] = "target_text"
        return await message.reply_text("**✉️ 𝗔𝗕 𝗠𝗘𝗦𝗦𝗔𝗚𝗘 𝗧𝗘𝗫𝗧 𝗕𝗛𝗘𝗝𝗘𝗜𝗡:**")

    if step == "target_text":
        target = state.get("target")
        msg_body = text
        user_states.pop(uid, None)
        status_msg = await message.reply_text("**🎯 𝗦𝗘𝗡𝗗𝗜𝗡𝗚 𝗧𝗔𝗥𝗚𝗘𝗧 𝗠𝗦𝗚...**")

        async def _send_target(tc, _phone):
            await tc.send_message(target, msg_body)

        res = await run_with_sessions(
            _send_target, progress_msg=status_msg, task_title="𝗧𝗔𝗥𝗚𝗘𝗧 𝗠𝗦𝗚"
        )
        log_user_activity(message.from_user, use_inc=1, target=f"@{target}")
        await status_msg.edit_text(
            f"**🎯 𝗧𝗔𝗥𝗚𝗘𝗧 𝗠𝗦𝗚 𝗗𝗢𝗡𝗘!**\n"
            f"**✅ 𝗣𝗔𝗦𝗦 : `{res['ok']}` | ❌ 𝗙𝗔𝗜𝗟 : `{res['fail']}`**"
        )


# ================= [ 𝗥𝗨𝗡 𝗕𝗢𝗧 ] =================
async def _start_bot():
    asyncio.create_task(periodic_owner_report_loop())
    await bot.start()
    print("🔥 𝗗𝗛𝗔𝗥𝗨𝗩 𝗫 𝗦𝗛𝗜𝗩𝗔𝗠 𝗠𝟮𝗠 𝗕𝗢𝗧 𝗜𝗦 𝗥𝗨𝗡𝗡𝗜𝗡𝗚... 🔥")
    await asyncio.Event().wait()


if __name__ == "__main__":
    asyncio.run(_start_bot())
