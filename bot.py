import json
import logging
import os
import re
from datetime import datetime, timedelta, timezone

from telegram import Update, ChatPermissions, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, MessageHandler, CallbackQueryHandler, filters, ContextTypes
from telegram.error import TelegramError

logging.basicConfig(format="%(asctime)s [%(levelname)s] %(message)s", level=logging.INFO)
logger = logging.getLogger(__name__)

BOT_TOKEN  = "8806116529:AAEpsOfVElNn0BoAKF2k4WkvFsxY_ecOPBs"
CREATOR_ID = 8547898258
DATA_FILE  = "data/db.json"

RANK_TITLE = {5:"Создатель",4:"Старший администратор",3:"Администратор",2:"Старший модератор",1:"Модератор"}
RANK_STARS = {5:"⭐⭐⭐⭐⭐",4:"⭐⭐⭐⭐",3:"⭐⭐⭐",2:"⭐⭐",1:"⭐"}
RANK_ICON  = {5:"👑",4:"🛡",3:"🔰",2:"🔸",1:"🔹"}

def load_db():
    if os.path.exists(DATA_FILE):
        with open(DATA_FILE,"r",encoding="utf-8") as f:
            return json.load(f)
    return {"chat_id":None,"admins":{},"warns":{},"members":{},"ban_forms":[]}

def save_db(db):
    os.makedirs("data",exist_ok=True)
    with open(DATA_FILE,"w",encoding="utf-8") as f:
        json.dump(db,f,ensure_ascii=False,indent=2)

def get_rank(db, uid):
    if uid == CREATOR_ID: return 5
    return db["admins"].get(str(uid),{}).get("rank",0)

def can_promote(pr, tr):
    return pr >= 4 and 1 <= tr < pr

async def find_member(context, db, username):
    username = username.lower().lstrip("@")
    chat_id = db.get("chat_id")
    if not chat_id:
        return None

    # 1. Кеш участников
    for uid, info in db.get("members", {}).items():
        if (info.get("username") or "").lower() == username:
            class FU:
                id = int(uid)
                full_name = info.get("name", uid)
                first_name = info.get("name", uid)
                username = info.get("username")
            return FU()

    # 2. get_chat_member по @username
    try:
        member = await context.bot.get_chat_member(chat_id, f"@{username}")
        u = member.user
        db.setdefault("members", {})[str(u.id)] = {"username": u.username, "name": u.full_name}
        save_db(db)
        return u
    except TelegramError as e:
        logger.warning(f"find_member get_chat_member @{username}: {e}")

    # 3. Fallback: get_chat по @username (работает даже если не участник)
    try:
        chat = await context.bot.get_chat(f"@{username}")
        class FC:
            id = chat.id
            full_name = chat.full_name or chat.first_name or username
            first_name = chat.first_name or username
            username = chat.username
        # Кешируем
        db.setdefault("members", {})[str(chat.id)] = {"username": chat.username, "name": FC.full_name}
        save_db(db)
        return FC()
    except TelegramError as e:
        logger.warning(f"find_member get_chat @{username}: {e}")

    return None

def link(user):
    name = getattr(user,"full_name",None) or getattr(user,"first_name",None) or str(user.id)
    return f'<a href="tg://user?id={user.id}">{name}</a>'

def dur_display(td):
    s = int(td.total_seconds())
    if s < 3600:   return f"{s//60} мин."
    if s < 86400:  return f"{s//3600} ч."
    d = td.days
    if d % 7 == 0: return f"{d//7} нед."
    return f"{d} д."

def parse_dur(text):
    t = text.strip().lower()
    pats = [
        (r"(\d+)\s*(мин|минут\w*)",   "minutes"),
        (r"(\d+)\s*(час\w*|ч\.?)",    "hours"),
        (r"(\d+)\s*(ден\w*|дн\w*|д\.?)","days"),
        (r"(\d+)\s*(недел\w*|нед\.?)","weeks"),
    ]
    for p,u in pats:
        m = re.search(p,t)
        if m: return timedelta(**{u:int(m.group(1))})
    m = re.match(r"^(\d+)$",t)
    if m: return timedelta(days=int(m.group(1)))
    return None

MUTE_OFF = ChatPermissions(can_send_messages=False)
MUTE_ON  = ChatPermissions(can_send_messages=True,can_send_polls=True,
                            can_send_other_messages=True,can_add_web_page_previews=True,
                            can_invite_users=True)

def msg_mute(tgt, mod, disp, reason):
    return (f"╔══════════════════╗\n"
            f"       🔇 <b>МУТ</b>\n"
            f"╚══════════════════╝\n\n"
            f"👤 <b>Пользователь:</b> {link(tgt)}\n"
            f"⏱ <b>Срок:</b> {disp}\n"
            f"💬 <b>Причина:</b> {reason}\n"
            f"👮 <b>Модератор:</b> {link(mod)}")

def msg_warn(tgt, mod, count, reason, auto_ban=False):
    bar = "🟥"*count + "⬜"*(3-count)
    ex  = "\n\n🚫 <b>3/3 — автобан на 10 дней!</b>" if auto_ban else ""
    return (f"╔══════════════════╗\n"
            f"    ⚠️ <b>ПРЕДУПРЕЖДЕНИЕ</b>\n"
            f"╚══════════════════╝\n\n"
            f"👤 <b>Пользователь:</b> {link(tgt)}\n"
            f"📊 <b>Варны:</b> {bar} ({count}/3)\n"
            f"💬 <b>Причина:</b> {reason}\n"
            f"👮 <b>Модератор:</b> {link(mod)}{ex}")

def msg_ban(tgt, mod, disp, reason):
    hdr = f"🔴 <b>БАН · {disp}</b>" if disp else "🔴 <b>БАН НАВСЕГДА</b>"
    return (f"╔══════════════════╗\n"
            f"     {hdr}\n"
            f"╚══════════════════╝\n\n"
            f"👤 <b>Пользователь:</b> {link(tgt)}\n"
            f"💬 <b>Причина:</b> {reason}\n"
            f"👮 <b>Модератор:</b> {link(mod)}")

def msg_promote(tgt, rank):
    return (f"╔══════════════════╗\n"
            f"   {RANK_ICON[rank]} <b>НАЗНАЧЕНИЕ</b>\n"
            f"╚══════════════════╝\n\n"
            f"✅ {link(tgt)} назначен(а)\n"
            f"{RANK_STARS[rank]} <b>{RANK_TITLE[rank]}</b>")

def msg_demote(tgt, rank):
    if rank == 0: return f"🔻 {link(tgt)} лишён(а) всех прав"
    return (f"🔻 {link(tgt)} понижен(а) до\n"
            f"{RANK_STARS[rank]} <b>{RANK_TITLE[rank]}</b>")

async def on_group_msg(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    if not chat or chat.type not in ("group","supergroup"): return
    db = load_db()
    if db.get("chat_id") is None:
        db["chat_id"] = chat.id
        logger.info(f"Chat registered: {chat.id}")
    u = update.effective_user
    if u and not u.is_bot:
        db.setdefault("members",{})[str(u.id)] = {"username":u.username,"name":u.full_name}
    if str(CREATOR_ID) not in db["admins"]:
        db["admins"][str(CREATOR_ID)] = {"rank":5,"username":None,"name":"Создатель"}
    save_db(db)
    txt = (update.message.text or "").strip().lower() if update.message else ""
    if txt in ("кто админ","кто адм","кто администратор","список админов","adminlist"):
        await show_admins(update, db)

async def show_admins(update, db):
    if not db["admins"]:
        await update.message.reply_text("Список администраторов пуст."); return
    by_rank = {}
    for uid,info in db["admins"].items():
        by_rank.setdefault(info.get("rank",0),[]).append(info)
    lines = ["<b>👥 Администрация чата</b>\n"]
    for r in sorted(by_rank.keys(),reverse=True):
        lines.append(f"{RANK_STARS[r]} <b>{RANK_TITLE[r]}</b>")
        for info in by_rank[r]:
            lines.append(f"  {RANK_ICON[r]} {info.get('name','—')}")
        lines.append("")
    await update.message.reply_html("\n".join(lines))

PENDING = "pending"

async def on_private_msg(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_chat.type != "private": return
    db   = load_db()
    user = update.effective_user
    rank = get_rank(db, user.id)
    if rank == 0:
        await update.message.reply_text("❌ У вас нет прав администратора."); return

    raw   = update.message.text.strip()
    lines = [l.strip() for l in raw.splitlines() if l.strip()]

    # Ждём @username
    if PENDING in context.user_data and raw.startswith("@"):
        p = context.user_data.pop(PENDING)
        un = raw.lstrip("@")
        if p["type"] == "mute":      await do_mute(update,context,db,user,rank,un,p["dur"],p["reason"])
        elif p["type"] == "warn":    await do_warn(update,context,db,user,rank,un,p["reason"])
        elif p["type"] == "ban":     await do_ban(update,context,db,user,rank,un,p.get("dur"),p["reason"])
        elif p["type"] == "promote": await do_promote(update,context,db,user,rank,un,p["tr"])
        elif p["type"] == "demote":  await do_demote(update,context,db,user,rank,un,p["tr"])
        return

    # Повысить N @username
    m = re.match(r"^повысить\s+(\d)\s+@?(\S+)$", raw, re.I)
    if m:
        await do_promote(update,context,db,user,rank,m.group(2),int(m.group(1))); return

    # Понизить N @username
    m = re.match(r"^понизить\s+(\d)\s+@?(\S+)$", raw, re.I)
    if m:
        await do_demote(update,context,db,user,rank,m.group(2),int(m.group(1))); return

    # Список форм (для старших)
    if raw.lower() == "формы" and rank >= 4:
        await show_forms(update, context, db); return

    # /ban форма — поддерживает "/ban 10 дней, @user, by @вы" и "/ban 10, @user, by @вы"
    m = re.match(r"^/ban\s+(\d+)(?:\s*дн[её]й?|\s*д\.?)?\s*[,\s]+@?(\S+)[,\s]+by\s+@?(\S+)", raw, re.I)
    if m:
        if rank >= 4:
            await update.message.reply_html(
                "ℹ️ У вас достаточно прав — используйте прямой бан:\n"
                "<code>Бан N дней\n@username\nПричина</code>"
            )
            return
        await do_submit(update, context, db, user, int(m.group(1)), m.group(2), m.group(3))
        return

    if len(lines) >= 1:
        action = lines[0].lower()
        tgt, reason = _tr(lines)

        # МУТ
        mm = re.match(r"^мут\s+(.+)$", action)
        if mm:
            dur_s = mm.group(1).split("@")[0].strip()
            if rank < 1: await update.message.reply_text("❌ Нужен Модератор+."); return
            if tgt: await do_mute(update,context,db,user,rank,tgt,dur_s,reason)
            else:
                context.user_data[PENDING]={"type":"mute","dur":dur_s,"reason":reason}
                await update.message.reply_html(f"✏️ Укажите @username:")
            return

        # ВАРН
        if action in ("варн","warn"):
            if rank < 2: await update.message.reply_text("❌ Нужен Старший модератор+."); return
            if tgt: await do_warn(update,context,db,user,rank,tgt,reason)
            else:
                context.user_data[PENDING]={"type":"warn","reason":reason}
                await update.message.reply_text("✏️ Укажите @username:")
            return

        # БАН на срок
        bm = re.match(r"^бан\s+(.+)$", action)
        if bm:
            dur_s = bm.group(1).split("@")[0].strip()
            if rank < 3: await update.message.reply_text("❌ Нужен Администратор+."); return
            if tgt: await do_ban(update,context,db,user,rank,tgt,dur_s,reason)
            else:
                context.user_data[PENDING]={"type":"ban","dur":dur_s,"reason":reason}
                await update.message.reply_html(f"✏️ Укажите @username:")
            return

        # БАН навсегда
        if action == "бан":
            if rank < 3: await update.message.reply_text("❌ Нужен Администратор+."); return
            if tgt: await do_ban(update,context,db,user,rank,tgt,None,reason)
            else:
                context.user_data[PENDING]={"type":"ban","dur":None,"reason":reason}
                await update.message.reply_text("✏️ Укажите @username:")
            return

    await send_help(update)

def _tr(lines):
    tgt = None
    reason = "Не указана"
    all_tokens = []
    for l in lines:
        all_tokens.extend(l.split())
    uname_idx = None
    for i, tok in enumerate(all_tokens):
        if tok.startswith("@"):
            tgt = tok.lstrip("@")
            uname_idx = i
            break
    if tgt and uname_idx is not None:
        rest = all_tokens[uname_idx+1:]
        if rest:
            reason = " ".join(rest)
    return tgt, reason

async def send_help(update):
    await update.message.reply_html(
        "ℹ️ <b>Команды (пишите в ЛС):</b>\n\n"
        "🔇 <b>Мут</b>\n<code>Мут 24 часа\n@username\nПричина</code>\n\n"
        "⚠️ <b>Варн</b> (3 → автобан 10 дней)\n<code>Варн\n@username\nПричина</code>\n\n"
        "🔴 <b>Бан на срок</b>\n<code>Бан 5 дней\n@username\nПричина</code>\n\n"
        "🔴 <b>Бан навсегда</b>\n<code>Бан\n@username\nПричина</code>\n\n"
        "⬆️ <code>Повысить 4 @username</code>\n"
        "⬇️ <code>Понизить 1 @username</code>\n\n"
        "📋 <b>Форма на бан</b> (для Мод/Ст.Мод/Адм):\n"
        "<code>/ban 10 дней, @user, by @вы</code>\n\n"
        "<b>Ранги:</b> 1=Мод · 2=Ст.Мод · 3=Адм · 4=Ст.Адм"
    )

async def do_mute(update,context,db,mod,rank,username,dur_str,reason):
    td = parse_dur(dur_str)
    if not td:
        await update.message.reply_html(f"❌ Не понял срок: <b>{dur_str}</b>\nПример: <code>30 минут · 2 часа · 1 день</code>"); return
    chat_id = db.get("chat_id")
    tgt = await find_member(context,db,username)
    if not tgt:
        await update.message.reply_text(f"❌ @{username} не найден.\nПользователь должен написать в чате хотя бы раз."); return
    until = datetime.now(timezone.utc)+td
    try:
        await context.bot.restrict_chat_member(chat_id=chat_id,user_id=tgt.id,permissions=MUTE_OFF,until_date=until)
    except TelegramError as e:
        await update.message.reply_text(f"❌ Telegram: {e}"); return
    disp = dur_display(td)
    await context.bot.send_message(chat_id=chat_id,text=msg_mute(tgt,mod,disp,reason),parse_mode="HTML")
    await update.message.reply_text(f"✅ Мут на {disp} выдан.")

async def do_warn(update,context,db,mod,rank,username,reason):
    chat_id = db.get("chat_id")
    tgt = await find_member(context,db,username)
    if not tgt:
        await update.message.reply_text(f"❌ @{username} не найден.\nПользователь должен написать в чате хотя бы раз."); return
    uid = str(tgt.id)
    db["warns"][uid] = db["warns"].get(uid,0)+1
    count = db["warns"][uid]; save_db(db)
    ab = count >= 3
    await context.bot.send_message(chat_id=chat_id,text=msg_warn(tgt,mod,count,reason,ab),parse_mode="HTML")
    if ab:
        until = datetime.now(timezone.utc)+timedelta(days=10)
        try:
            await context.bot.ban_chat_member(chat_id=chat_id,user_id=tgt.id,until_date=until)
        except TelegramError as e:
            await update.message.reply_text(f"❌ Не удалось забанить: {e}"); return
        db["warns"][uid]=0; save_db(db)
        await update.message.reply_text("✅ 3 варна — автобан на 10 дней.")
    else:
        await update.message.reply_text(f"✅ Варн {count}/3 выдан.")

async def do_ban(update,context,db,mod,rank,username,dur_str,reason):
    chat_id = db.get("chat_id")
    tgt = await find_member(context,db,username)
    if not tgt:
        await update.message.reply_text(f"❌ @{username} не найден.\nПользователь должен написать в чате хотя бы раз."); return
    if dur_str:
        td = parse_dur(dur_str)
        if not td:
            await update.message.reply_html(f"❌ Не понял срок: <b>{dur_str}</b>"); return
        until = datetime.now(timezone.utc)+td; disp = dur_display(td)
        try: await context.bot.ban_chat_member(chat_id=chat_id,user_id=tgt.id,until_date=until)
        except TelegramError as e:
            await update.message.reply_text(f"❌ Telegram: {e}"); return
    else:
        disp = None
        try: await context.bot.ban_chat_member(chat_id=chat_id,user_id=tgt.id)
        except TelegramError as e:
            await update.message.reply_text(f"❌ Telegram: {e}"); return
    await context.bot.send_message(chat_id=chat_id,text=msg_ban(tgt,mod,disp,reason),parse_mode="HTML")
    await update.message.reply_text(f"✅ Бан {'на '+disp if disp else 'навсегда'} выдан.")

async def do_promote(update,context,db,mod,mod_rank,username,tr):
    if not can_promote(mod_rank,tr):
        await update.message.reply_text(f"❌ Нельзя назначить ранг {tr}. Ваш ранг: {mod_rank}."); return
    chat_id = db.get("chat_id")
    tgt = await find_member(context,db,username)
    if not tgt:
        await update.message.reply_text(f"❌ @{username} не найден.\nПользователь должен написать в чате хотя бы раз."); return
    uid = str(tgt.id)
    name = getattr(tgt,"full_name",None) or getattr(tgt,"first_name",None) or str(uid)
    db["admins"][uid]={"rank":tr,"username":getattr(tgt,"username",None),"name":name}
    save_db(db)
    try:
        await context.bot.promote_chat_member(
            chat_id=chat_id,user_id=tgt.id,
            can_delete_messages=True,can_restrict_members=True,
            can_pin_messages=(tr>=3),can_manage_chat=(tr>=4),can_promote_members=(tr>=4))
        await context.bot.set_chat_administrator_custom_title(chat_id=chat_id,user_id=tgt.id,custom_title=RANK_TITLE[tr])
    except TelegramError as e:
        logger.warning(f"promote TG: {e}")
    await context.bot.send_message(chat_id=chat_id,text=msg_promote(tgt,tr),parse_mode="HTML")
    await update.message.reply_text(f"✅ {RANK_TITLE[tr]} назначен(а).")

async def do_demote(update,context,db,mod,mod_rank,username,tr):
    if mod_rank < 4:
        await update.message.reply_text("❌ Недостаточно прав."); return
    chat_id = db.get("chat_id")
    tgt = await find_member(context,db,username)
    if not tgt:
        await update.message.reply_text(f"❌ @{username} не найден."); return
    uid = str(tgt.id)
    name = getattr(tgt,"full_name",None) or getattr(tgt,"first_name",None) or str(uid)
    if tr == 0: db["admins"].pop(uid,None)
    else: db["admins"][uid]={"rank":tr,"username":getattr(tgt,"username",None),"name":name}
    save_db(db)
    try:
        await context.bot.promote_chat_member(
            chat_id=chat_id,user_id=tgt.id,
            can_delete_messages=(tr>0),can_restrict_members=(tr>0),
            can_pin_messages=(tr>=3),can_manage_chat=False,can_promote_members=False)
    except TelegramError as e:
        logger.warning(f"demote TG: {e}")
    await context.bot.send_message(chat_id=chat_id,text=msg_demote(tgt,tr),parse_mode="HTML")
    await update.message.reply_text("✅ Готово.")

# ── Формы ────────────────────────────────────────────────────────────────────
def make_form_keyboard(form_id):
    """Inline-кнопки Принять / Отклонить"""
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("✅ Принять",   callback_data=f"form_accept_{form_id}"),
        InlineKeyboardButton("❌ Отклонить", callback_data=f"form_reject_{form_id}"),
    ]])

async def do_submit(update, context, db, user, days, tgt_un, sub_un):
    """Подача формы на бан (только ранги 1-3)"""
    form = {
        "id": len(db.get("ban_forms", [])) + 1,
        "days": days,
        "target_username": tgt_un,
        "submitter_id": user.id,
        "submitter_name": user.full_name,
        "submitter_username": sub_un,
        "status": "pending"
    }
    db.setdefault("ban_forms", []).append(form)
    save_db(db)

    # ✅ Уведомляем отправителя
    await update.message.reply_html(
        f"📋 <b>Форма #{form['id']} отправлена!</b>\n\n"
        f"👤 Цель: @{tgt_un}\n"
        f"📅 Срок: {days} дней\n\n"
        f"⏳ Ожидайте решения старшего администратора."
    )

    # ✅ Уведомляем старших (ранг 4+) и создателя — с кнопками
    notify = (
        f"📋 <b>Новая форма на бан #{form['id']}</b>\n\n"
        f"👤 <b>Цель:</b> @{tgt_un}\n"
        f"📅 <b>Срок:</b> {days} дней\n"
        f"👮 <b>Подал:</b> {user.full_name} (@{sub_un})\n\n"
        f"Выберите действие:"
    )
    keyboard = make_form_keyboard(form["id"])

    seniors = {CREATOR_ID} | {int(uid) for uid, info in db["admins"].items() if info.get("rank", 0) >= 4}
    for sid in seniors:
        try:
            await context.bot.send_message(sid, notify, parse_mode="HTML", reply_markup=keyboard)
        except TelegramError as e:
            logger.warning(f"Не удалось отправить форму {sid}: {e}")

async def on_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Обработка нажатий кнопок Принять / Отклонить"""
    query = update.callback_query
    # НЕ вызываем query.answer() здесь — делаем это внутри обработчиков

    db   = load_db()
    user = query.from_user
    rank = get_rank(db, user.id)

    if rank < 4:
        await query.answer("❌ У вас нет прав для этого действия.", show_alert=True)
        return

    m = re.match(r"^form_(accept|reject)_(\d+)$", query.data)
    if not m:
        await query.answer()
        return

    action = m.group(1)
    fid    = int(m.group(2))

    form = next((f for f in db.get("ban_forms", []) if f["id"] == fid and f["status"] == "pending"), None)
    if not form:
        await query.answer("⚠️ Форма уже обработана.", show_alert=True)
        try:
            await query.edit_message_reply_markup(reply_markup=None)
        except TelegramError:
            pass
        return

    if action == "accept":
        await _accept_form(query, context, db, user, form)
    else:
        await _reject_form(query, context, db, user, form)

async def _accept_form(query, context, db, mod, form):
    fid             = form["id"]
    chat_id         = db.get("chat_id")
    target_username = form["target_username"].lstrip("@")

    until = datetime.now(timezone.utc) + timedelta(days=form["days"])

    # Резолвим user_id — сначала кеш, потом get_chat (не требует участия в чате)
    user_id   = None
    full_name = f"@{target_username}"

    # 1. Кеш
    for uid, info in db.get("members", {}).items():
        if (info.get("username") or "").lower() == target_username.lower():
            user_id   = int(uid)
            full_name = info.get("name", full_name)
            break

    # 2. get_chat по @username — работает для любого публичного аккаунта
    if not user_id:
        try:
            chat = await context.bot.get_chat(f"@{target_username}")
            user_id   = chat.id
            full_name = chat.full_name or full_name
            db.setdefault("members", {})[str(user_id)] = {"username": target_username, "name": full_name}
            save_db(db)
        except TelegramError as e:
            logger.warning(f"get_chat @{target_username}: {e}")

    # 3. Баним — если нашли ID баним по ID, иначе сообщаем об ошибке
    if user_id:
        try:
            await context.bot.ban_chat_member(chat_id=chat_id, user_id=user_id, until_date=until)
        except TelegramError as e:
            await query.answer(f"❌ Ошибка бана: {e}", show_alert=True)
            return
    else:
        await query.answer(
            f"❌ Не удалось найти @{target_username}. Аккаунт должен быть публичным или написать в чате.",
            show_alert=True
        )
        return

    form["status"] = "accepted"
    save_db(db)

    # Объект для msg_ban / link()
    class _T:
        pass
    tgt_obj = _T()
    tgt_obj.id        = user_id
    tgt_obj.full_name = full_name
    tgt_obj.first_name = full_name

    reason = f"Форма #{fid}, by @{form['submitter_username']}"
    await context.bot.send_message(
        chat_id=chat_id,
        text=msg_ban(tgt_obj, mod, f"{form['days']} д.", reason),
        parse_mode="HTML"
    )

    await query.answer("✅ Бан выдан.")

    # Убираем кнопки
    await query.edit_message_text(
        f"✅ <b>Форма #{fid} принята</b>\n\n"
        f"👤 Цель: @{target_username}\n"
        f"📅 Срок: {form['days']} дней\n"
        f"👮 Принял: {mod.full_name}",
        parse_mode="HTML"
    )

    # Уведомление отправителю формы
    try:
        await context.bot.send_message(
            form["submitter_id"],
            f"✅ <b>Форма #{fid} принята!</b>\n\n"
            f"@{target_username} забанен на {form['days']} дней.",
            parse_mode="HTML"
        )
    except TelegramError:
        pass

async def _reject_form(query, context, db, mod, form):
    fid = form["id"]
    form["status"] = "rejected"
    save_db(db)

    await query.answer("❌ Форма отклонена.")

    # Убираем кнопки из сообщения
    await query.edit_message_text(
        f"❌ <b>Форма #{fid} отклонена</b>\n\n"
        f"👤 Цель: @{form['target_username']}\n"
        f"📅 Срок: {form['days']} дней\n"
        f"👮 Отклонил: {mod.full_name}",
        parse_mode="HTML"
    )

    # Уведомление отправителю
    try:
        await context.bot.send_message(
            form["submitter_id"],
            f"❌ <b>Форма #{fid} отклонена.</b>\n\n"
            f"Старший администратор отказал в бане @{form['target_username']}.",
            parse_mode="HTML"
        )
    except TelegramError:
        pass

async def show_forms(update, context, db):
    """Показать ожидающие формы с кнопками"""
    pend = [f for f in db.get("ban_forms", []) if f["status"] == "pending"]
    if not pend:
        await update.message.reply_text("📋 Нет ожидающих форм."); return
    await update.message.reply_html(f"📋 <b>Ожидающих форм: {len(pend)}</b>")
    for f in pend:
        notify = (
            f"📋 <b>Форма #{f['id']}</b>\n\n"
            f"👤 <b>Цель:</b> @{f['target_username']}\n"
            f"📅 <b>Срок:</b> {f['days']} дней\n"
            f"👮 <b>Подал:</b> @{f['submitter_username']}\n\n"
            f"Выберите действие:"
        )
        await update.message.reply_html(notify, reply_markup=make_form_keyboard(f["id"]))

def main():
    app = Application.builder().token(BOT_TOKEN).build()
    app.add_handler(MessageHandler(filters.ChatType.GROUPS & filters.TEXT, on_group_msg))
    app.add_handler(MessageHandler(filters.ChatType.PRIVATE & filters.TEXT, on_private_msg))
    # ✅ Обработчик кнопок форм
    app.add_handler(CallbackQueryHandler(on_callback, pattern=r"^form_(accept|reject)_\d+$"))
    logger.info("🤖 Iris | Чат-менеджер запущен")
    app.run_polling(allowed_updates=Update.ALL_TYPES)

if __name__ == "__main__":
    main()
