import asyncio
import base64
import datetime
import io
import json
import os
import re
import sys
from typing import Dict, List, Optional, Tuple

import discord
import gspread
import requests
from google.oauth2.service_account import Credentials
from google.auth.transport.requests import Request as GoogleAuthRequest

# =============================================================================
# 定数・ロール・カラー・チャンネル定義
# =============================================================================
ROLE_GUEST = "生徒役ゲスト"
ROLE_WRITER = "台本師"
ROLE_EDITOR = "編集師"
ROLE_ACTOR = "演者"
TEAM_ROLES = [f"{i}問目" for i in range(1, 6)]

ROLE_COLORS: Dict[str, int] = {
    ROLE_GUEST: 0xE05A47,   # 朱色
    ROLE_WRITER: 0x3B82F6,  # ロイヤルブルー
    ROLE_EDITOR: 0x9B59B6,  # アメジストパープル
    ROLE_ACTOR: 0x1ABC9C,   # エメラルドティール
    "1問目": 0x5865F2,      # インディゴ
    "2問目": 0x26A69A,      # ティールグリーン
    "3問目": 0xF59E0B,      # アンバーゴールド
    "4問目": 0xEC4899,      # ローズピンク
    "5問目": 0x8B5CF6,      # バイオレット
}

FULLWIDTH_INDENT_3 = "\u3000\u3000\u3000"  # 2人目以降の演者インデント（全角空白3つ）

# 企画サーバー側チャンネル・カテゴリー名
LOG_CHANNEL_NAME = "スズリ管理ログ"
CAT_INFO = "インフォメーション"
CAT_COMM = "コミュニケーション"
CAT_SUBMIT = "提出専用スペース"

INFO_CHANNELS = [
    "全体お知らせ",
    "企画概要・ルール",
    "制作スケジュール",
    "当日のタイムテーブル",
    "背景・フライヤー",
    "チーム編成一覧",
    "アイコンリング",
]
COMM_CHANNELS = ["入室", "雑談ルーム", "枠シェア・告知", "cast投稿報告"]
COPY_INITIAL_CHANNELS = INFO_CHANNELS + ["雑談ルーム", "枠シェア・告知", "cast投稿報告"]  # 計10ch

FORUM_ONBOARDING = "📋正式名称・アイコン提出"
FORUM_SCRIPT = "📖台本提出"
FORUM_AUDIO = "🎧完成音源提出"

PERSONAL_CAT_MAP = {
    ROLE_WRITER: "個人部屋（台本師）",
    ROLE_ACTOR: "個人部屋（演者）",
    ROLE_EDITOR: "個人部屋（編集師）",
    ROLE_GUEST: "個人部屋（ゲスト）",
}

ONBOARDING_THREADS = [
    ("台本師用", ROLE_WRITER),
    ("演者用", ROLE_ACTOR),
    ("編集師用", ROLE_EDITOR),
    ("生徒役ゲスト用", ROLE_GUEST),
]

# ちょろりん放送（HQサーバー）側チャンネル・スレッド名（Code.gsの手順表記と完全一致）
HQ_CH_OPS = "企画運営"
HQ_FORUM_SERVER_TEXT = "📋サーバーテキスト置き場"
HQ_FORUM_X_TEXT = "🐦xテキスト置き場"
HQ_FORUM_IMAGES = "🖼画像置き場"

HQ_TH_INITIAL = "01_初期チャンネル案内文"
HQ_TH_ANNOUNCE = "02_全体お知らせ"
HQ_TH_PERSONAL = "03_個人部屋_初回挨拶"
HQ_TH_TEAM_OPEN = "04_チーム公開_打ち合わせ挨拶"
HQ_TH_PREV_DAY = "05_本番前日_個人部屋お礼テンプレ"
HQ_TH_TIMETABLE = "06_当日タイムテーブル公開用"

HQ_X_THREAD_GROUPS = [
    ("01_公募・事前告知", ["X_01", "X_02"]),
    ("02_本告知・直前カウントダウン（X_03〜X_06）", ["X_03", "X_04", "X_05", "X_06"]),
    ("03_本番当日・終演・リプレイ（X_07〜X_10）", ["X_07", "X_08", "X_09", "X_10"]),
    ("04_各作品CAST拡散（X_11_Q1〜Q5）", ["X_11_Q1", "X_11_Q2", "X_11_Q3", "X_11_Q4", "X_11_Q5"]),
]

COPY_TIP = "💡 コピー時はメッセージ右上の「… ＞ テキストをコピー」（スマホは長押し ＞ テキストをコピー）を使うと、チャンネル青リンクや全角空白が崩れずそのまま貼れます。"
WEEKDAYS_JP = ["月", "火", "水", "木", "金", "土", "日"]


# =============================================================================
# Google Sheets ＆ 月次一般化カレンダー計算ヘルパー
# =============================================================================
def get_gspread_client() -> Tuple[gspread.Client, Credentials]:
    raw_json = os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON", "").strip()
    if not raw_json:
        raise RuntimeError("環境変数 GOOGLE_SERVICE_ACCOUNT_JSON が未設定です。")
    info = json.loads(raw_json)
    scopes = [
        "https://www.googleapis.com/auth/spreadsheets",
        "https://www.googleapis.com/auth/drive.readonly",
    ]
    creds = Credentials.from_service_account_info(info, scopes=scopes)
    return gspread.authorize(creds), creds


def parse_jp_date(val: str) -> datetime.date:
    val = str(val).strip()
    for fmt in ("%Y/%m/%d", "%Y-%m-%d", "%Y年%m月%d日"):
        try:
            return datetime.datetime.strptime(val[:10], fmt).date()
        except ValueError:
            continue
    m = re.search(r"(\d{4})\D+(\d{1,2})\D+(\d{1,2})", val)
    if m:
        return datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    return datetime.date(2027, 3, 9)


def add_months(year: int, month: int, delta: int) -> Tuple[int, int]:
    total = (year * 12 + (month - 1)) + delta
    return total // 12, (total % 12) + 1


def end_of_month(year: int, month: int) -> datetime.date:
    ny, nm = add_months(year, month, 1)
    return datetime.date(ny, nm, 1) - datetime.timedelta(days=1)


def fmt_md_w(dt: datetime.date) -> str:
    return f"{dt.month}月{dt.day}日（{WEEKDAYS_JP[dt.weekday()]}）"


def fmt_cast_date(dt: datetime.date) -> str:
    return f"{dt.month}月{dt.day}日({WEEKDAYS_JP[dt.weekday()]})"


def fmt_full_date(dt: datetime.date) -> str:
    return f"{dt.year}年{dt.month}月{dt.day}日（{WEEKDAYS_JP[dt.weekday()]}）"


def fmt_hhmm(val: str) -> str:
    """シートから '20:10:00' 形式で返ってきた時刻文字列の秒(:00)を除去して '20:10' に整える"""
    s = str(val or "").strip()
    m = re.match(r"^(\d{1,2}:\d{2})(?::\d{2})?$", s)
    return m.group(1) if m else s


def clean_x_handle(raw: str) -> str:
    """URLや先頭@・クエリ文字列・旧初期値(guest_sample等)を除去して純粋なX IDのみを返す"""
    s = str(raw or "").strip()
    s = re.sub(r"^https?://(?:x|twitter)\.com/", "", s, flags=re.IGNORECASE)
    s = re.split(r"[/?#\s]", s)[0].lstrip("@").strip()
    if s in ("", "guest_sample", "guest_id", "なし", "-", "ー"):
        return ""
    return s


def norm_person_exact(name: str) -> str:
    return re.sub(r"[\s ]+", "", str(name or "")).strip().lower()


def norm_person_base(name: str) -> str:
    s = re.sub(r"[  ]*[(（][^)）]*[)）]", "", str(name or ""))
    return re.sub(r"[\s ]+", "", s).strip().lower()


def split_cell_names(cell_val: str) -> List[str]:
    raw = str(cell_val or "").strip()
    if not raw:
        return []
    return [p.strip() for p in re.split(r"[／/、,\n]+", raw) if p.strip()]


def format_actors_credit(actors: List[str], empty_label: str = "（演者）") -> str:
    clean = [a.strip() for a in actors if a and a.strip()]
    if not clean:
        return empty_label
    lines = [clean[0]] + [f"{FULLWIDTH_INDENT_3}{a}" for a in clean[1:]]
    return "\n".join(lines)


def pad_row(row: List[str], size: int) -> List[str]:
    return row + [""] * max(0, size - len(row))


def resolve_guest_from_roster(ss: gspread.Spreadsheet) -> Tuple[str, str]:
    """設定・マスタの数式未適用シートでも参加者名簿（生徒役ゲスト）から自動補完するフォールバック"""
    try:
        s_roster = ss.worksheet("参加者名簿")
        rows = [pad_row(r, 11) for r in s_roster.get_all_values()[1:]]
    except Exception:
        return "", ""

    verified_match = None
    unverified_match = None
    for r in rows:
        role_main, role_sub, name, x_raw, checked = (
            r[0].strip(), r[1].strip(), r[2].strip(), r[4].strip(), r[6].strip().upper()
        )
        if not name:
            continue
        if role_main == ROLE_GUEST or ROLE_GUEST in role_sub:
            pair = (name, clean_x_handle(x_raw))
            if checked == "TRUE":
                verified_match = pair
                break
            if unverified_match is None:
                unverified_match = pair

    return verified_match or unverified_match or ("", "")


def build_project_context(ss: gspread.Spreadsheet) -> dict:
    s_master = ss.worksheet("設定・マスタ")
    vals = s_master.get("B2:B25")

    def v(idx: int, default: str = "") -> str:
        return str(vals[idx][0]).strip() if idx < len(vals) and vals[idx] else default

    d_date = parse_jp_date(v(0, "2027/03/09"))
    edition = v(1, "1")

    y_m2, m_m2 = add_months(d_date.year, d_date.month, -2)
    y_m1, m_m1 = add_months(d_date.year, d_date.month, -1)

    dt_writers_join = datetime.date(y_m2, m_m2, 10)
    dt_check = datetime.date(y_m2, m_m2, 15)
    dt_script_end = end_of_month(y_m2, m_m2)
    dt_prod_start = datetime.date(y_m1, m_m1, 1)
    dt_audio_end = end_of_month(y_m1, m_m1)
    dt_m0_start = datetime.date(d_date.year, d_date.month, 1)

    guild_str = v(10, "0")
    hq_guild_str = v(20, "0")

    event_time = v(3, "20:00〜21:30") or "20:00〜21:30"
    start_time = re.split(r"[〜~\-ー]", event_time)[0].strip() or "20:00"

    raw_guest_name = v(5, "")
    raw_guest_x = clean_x_handle(v(6, ""))
    if not raw_guest_name or raw_guest_name in ("テスト生徒ゲスト", "（生徒役ゲスト未定）", "（ゲスト未定）"):
        r_gname, r_gx = resolve_guest_from_roster(ss)
        guest_name = r_gname or "（生徒役ゲスト未定）"
        guest_x = r_gx or raw_guest_x
    else:
        guest_name = raw_guest_name
        guest_x = raw_guest_x

    guest_disp = (
        f"{guest_name}（@{guest_x}）"
        if guest_x and "未定" not in guest_name
        else guest_name
    )

    return {
        "d_date": d_date,
        "edition": edition,
        "title_label": v(2, f"辞典声劇{edition}") or f"辞典声劇{edition}",
        "event_time": event_time,
        "start_time": start_time,
        "host_name": v(4, "✪ᴿ*:ちょろりん"),
        "guest_name": guest_name,
        "guest_x": guest_x,
        "guest_disp": guest_disp,
        "wrap_l": v(7, "▌") or "▌",
        "wrap_r": v(8, "▐") or "▐",
        "common_hashtag": v(9, ""),
        "guild_id": int(guild_str) if guild_str.isdigit() else 0,
        "spoon_url": v(11, ""),
        "ring_url": v(12, ""),
        "replay_url": v(13, ""),
        "debug_allowed": v(18, "FALSE").upper() == "TRUE",
        "symbol": v(19, "▣") or "▣",
        "hq_guild_id": int(hq_guild_str) if hq_guild_str.isdigit() else 0,
        "hq_ops_ch_id": v(22, ""),
        "hq_webhook_url": v(23, ""),
        "d_writers_join": fmt_md_w(dt_writers_join),
        "d_check": fmt_md_w(dt_check),
        "d_script_end": fmt_md_w(dt_script_end),
        "d_prod_start": fmt_md_w(dt_prod_start),
        "d_flyer": fmt_md_w(d_date - datetime.timedelta(days=14)),
        "d_audio_end": fmt_md_w(dt_audio_end),
        "d_m0_start": fmt_md_w(dt_m0_start),
        "d_ring": fmt_md_w(d_date - datetime.timedelta(days=7)),
        "d_prev_day": fmt_md_w(d_date - datetime.timedelta(days=1)),
        "d_event_full": fmt_full_date(d_date),
        "d_event_short": fmt_md_w(d_date),
        "d_cast_short": fmt_cast_date(d_date),
        "m2_label": f"{m_m2}月",
        "m1_label": f"{m_m1}月",
        "event_month": f"{d_date.month}月",
    }


# =============================================================================
# Discord ユーティリティ（企画鯖・ちょろりん放送 共通）
# =============================================================================
def jump_url(guild: discord.Guild, channel_id: int) -> str:
    return f"<#{channel_id}> （ https://discord.com/channels/{guild.id}/{channel_id} ）"


def linkify_discord_channels(
    text: str,
    event_guild: discord.Guild,
    local_category: Optional[discord.CategoryChannel] = None,
) -> str:
    """本文中の `#チャンネル名` やフォーラム名を企画サーバーの `<#ID>` 青リンクに変換する"""
    if not text:
        return text

    hash_targets: Dict[str, str] = {}
    bare_targets: Dict[str, str] = {}

    for cat in event_guild.categories:
        if cat.name in (CAT_INFO, CAT_COMM, CAT_SUBMIT):
            for ch in cat.channels:
                hash_targets[ch.name] = ch.mention
                if ch.name.startswith(("📋", "📖", "🎧", "📂")):
                    bare_targets[ch.name] = ch.mention

    if local_category:
        for ch in local_category.channels:
            hash_targets[ch.name] = ch.mention
            if ch.name.startswith(("📋", "📖", "🎧", "📂")):
                bare_targets[ch.name] = ch.mention
            if isinstance(ch, discord.VoiceChannel) and ch.name == "読み合わせ":
                bare_targets["🔊読み合わせ"] = ch.mention

    for name in sorted(hash_targets.keys(), key=len, reverse=True):
        mention = hash_targets[name]
        esc = re.escape(name)
        text = re.sub(rf"`#{esc}`", mention, text)
        text = re.sub(rf"(?<!<)#{esc}(?![ァ-ヶー一-龠々a-zA-Z0-9_・])", mention, text)

    for name in sorted(bare_targets.keys(), key=len, reverse=True):
        mention = bare_targets[name]
        esc = re.escape(name)
        text = re.sub(rf"`{esc}`", mention, text)
        text = re.sub(rf"(?<!<#){esc}", mention, text)

    return text


async def get_all_threads(forum: discord.ForumChannel) -> List[discord.Thread]:
    threads = {t.id: t for t in forum.threads}
    async for t in forum.archived_threads(limit=100):
        threads[t.id] = t
    return list(threads.values())


async def ensure_role(guild: discord.Guild, name: str, hoist: bool = False) -> discord.Role:
    color_val = ROLE_COLORS.get(name)
    target_colour = discord.Colour(color_val) if color_val is not None else discord.Colour.default()

    role = discord.utils.get(guild.roles, name=name)
    if role is None:
        role = await guild.create_role(
            name=name,
            hoist=hoist,
            mentionable=True,
            colour=target_colour,
        )
    else:
        edit_kwargs = {}
        if role.hoist != hoist:
            edit_kwargs["hoist"] = hoist
        if color_val is not None and role.colour == discord.Colour.default():
            edit_kwargs["colour"] = target_colour
        if edit_kwargs:
            try:
                await role.edit(**edit_kwargs)
            except discord.Forbidden:
                pass
    return role


async def ensure_category(
    guild: discord.Guild,
    name: str,
    overwrites: Dict[discord.abc.Snowflake, discord.PermissionOverwrite],
) -> discord.CategoryChannel:
    cat = discord.utils.get(guild.categories, name=name)
    if cat is None:
        cat = await guild.create_category(name=name, overwrites=overwrites)
    else:
        await cat.edit(overwrites=overwrites)
    return cat


async def ensure_text_channel(
    guild: discord.Guild,
    name: str,
    category: Optional[discord.CategoryChannel] = None,
    overwrites: Optional[dict] = None,
    initial_text: Optional[str] = None,
    update_existing_initial: bool = False,
    strict_category: bool = False,
) -> discord.TextChannel:
    if category:
        ch = discord.utils.get(category.text_channels, name=name)
    elif strict_category:
        ch = None
    else:
        ch = discord.utils.get(guild.text_channels, name=name)

    created = False
    if ch is None:
        kwargs = {"name": name}
        if category:
            kwargs["category"] = category
        if overwrites is not None:
            kwargs["overwrites"] = overwrites
        ch = await guild.create_text_channel(**kwargs)
        created = True
    elif overwrites is not None:
        await ch.edit(overwrites=overwrites)

    if initial_text:
        bot_first_msg = None
        has_any_msg = False
        if not created:
            async for m in ch.history(limit=5, oldest_first=True):
                has_any_msg = True
                if m.author == guild.me:
                    bot_first_msg = m
                    break
        if not has_any_msg:
            await ch.send(initial_text[:1990])
        elif update_existing_initial and bot_first_msg and bot_first_msg.content != initial_text[:1990]:
            await bot_first_msg.edit(content=initial_text[:1990])
    return ch


async def ensure_forum_channel(
    guild: discord.Guild,
    name: str,
    category: discord.CategoryChannel,
    overwrites: dict,
    topic: str = "",
    strict_category: bool = False,
) -> discord.ForumChannel:
    forum = discord.utils.get(category.forums, name=name)
    if forum is None and not strict_category:
        forum = discord.utils.get(guild.forums, name=name)

    if forum is None:
        try:
            forum = await guild.create_forum(name=name, category=category, overwrites=overwrites, topic=topic)
        except discord.HTTPException as e:
            raise RuntimeError(
                f"フォーラム『{name}』（サーバー: {guild.name}）の作成に失敗しました。サーバー設定で「コミュニティ機能」を有効にしてください。詳細: {e}"
            ) from e
    else:
        await forum.edit(category=category, overwrites=overwrites, topic=topic)
    return forum


async def ensure_forum_thread(
    forum: discord.ForumChannel,
    title_prefix: str,
    full_title: str,
    content: str,
    copy_template: Optional[str] = None,
    update_existing_initial: bool = False,
) -> discord.Thread:
    all_threads = await get_all_threads(forum)
    for t in all_threads:
        if t.name == full_title or t.name.startswith(title_prefix):
            if t.archived:
                await t.edit(archived=False)
            if t.name != full_title and update_existing_initial:
                await t.edit(name=full_title)
            if update_existing_initial:
                try:
                    starter = await t.fetch_message(t.id)
                    if starter.author == forum.guild.me and starter.content != content[:1990]:
                        await starter.edit(content=content[:1990])
                except Exception:
                    pass
                if copy_template:
                    bot_second_msg = None
                    async for m in t.history(limit=5, oldest_first=True):
                        if m.id != t.id and m.author == forum.guild.me:
                            bot_second_msg = m
                            break
                    if bot_second_msg:
                        if bot_second_msg.content != copy_template[:1990]:
                            await bot_second_msg.edit(content=copy_template[:1990])
                    else:
                        await t.send(copy_template[:1990])
            return t

    res = await forum.create_thread(name=full_title, content=content[:1990])
    if copy_template:
        await asyncio.sleep(0.3)
        await res.thread.send(copy_template[:1990])
    return res.thread


async def sync_hq_template_thread(
    forum: discord.ForumChannel,
    title_prefix: str,
    full_title: str,
    messages: List[str],
) -> discord.Thread:
    """ちょろりん放送のテンプレート置き場スレッドを作成し、2回目以降は差分のみ上書き更新する"""
    if not messages:
        raise ValueError("messages must not be empty")

    safe_msgs = [m[:1990] for m in messages]
    all_threads = await get_all_threads(forum)
    target = next((t for t in all_threads if t.name == full_title or t.name.startswith(title_prefix)), None)

    if target is None:
        res = await forum.create_thread(name=full_title, content=safe_msgs[0])
        for m in safe_msgs[1:]:
            await asyncio.sleep(0.35)
            await res.thread.send(m)
        return res.thread

    if target.archived:
        await target.edit(archived=False)
    if target.name != full_title:
        await target.edit(name=full_title)

    bot_msgs: List[discord.Message] = []
    async for m in target.history(limit=200, oldest_first=True):
        if m.author == forum.guild.me:
            bot_msgs.append(m)

    if not bot_msgs or bot_msgs[0].id != target.id:
        try:
            starter = await target.fetch_message(target.id)
            if starter.author == forum.guild.me and all(x.id != starter.id for x in bot_msgs):
                bot_msgs.insert(0, starter)
        except Exception:
            pass

    common_len = min(len(bot_msgs), len(safe_msgs))
    for i in range(common_len):
        if bot_msgs[i].content != safe_msgs[i]:
            await bot_msgs[i].edit(content=safe_msgs[i])
            await asyncio.sleep(0.25)

    if len(safe_msgs) > len(bot_msgs):
        for m in safe_msgs[len(bot_msgs):]:
            await asyncio.sleep(0.35)
            await target.send(m)
    elif len(bot_msgs) > len(safe_msgs):
        for extra_m in bot_msgs[len(safe_msgs):]:
            if extra_m.id != target.id:
                try:
                    await extra_m.delete()
                    await asyncio.sleep(0.2)
                except Exception:
                    pass

    return target


async def log_to_server(
    event_guild: discord.Guild,
    msg: str,
    hq_ops_ch: Optional[discord.TextChannel] = None,
    notify_hq: bool = False,
):
    print(msg)
    ch = discord.utils.get(event_guild.text_channels, name=LOG_CHANNEL_NAME)
    if ch:
        try:
            await ch.send(msg[:1990])
        except Exception:
            pass
    if notify_hq and hq_ops_ch:
        try:
            await hq_ops_ch.send(msg[:1990])
        except Exception:
            pass


# =============================================================================
# ちょろりん放送（HQサーバー）回別カテゴリー取得・構築ヘルパー
# =============================================================================
async def ensure_hq_workspace(
    hq_guild: discord.Guild,
    ss: gspread.Spreadsheet,
    ctx: dict,
    create_if_missing: bool = True,
) -> Optional[dict]:
    """ちょろりん放送内の非公開カテゴリー『辞典声劇{回}』と4チャンネル＋Webhookを整備する"""
    cat_name = ctx["title_label"]
    hq_cat = discord.utils.get(hq_guild.categories, name=cat_name)
    if hq_cat is None and not create_if_missing:
        return None

    me = hq_guild.me
    bot_ow = discord.PermissionOverwrite(
        view_channel=True, send_messages=True, manage_channels=True,
        manage_threads=True, create_public_threads=True, send_messages_in_threads=True,
        attach_files=True, embed_links=True, read_message_history=True,
        manage_messages=True, manage_webhooks=True
    )
    hq_ow = {
        hq_guild.default_role: discord.PermissionOverwrite(view_channel=False),
        me: bot_ow,
    }
    # ちょろりん放送側に「運営」ロールが存在する場合は閲覧・投稿を自動許可
    staff_role = discord.utils.get(hq_guild.roles, name="運営")
    if staff_role:
        hq_ow[staff_role] = discord.PermissionOverwrite(
            view_channel=True, send_messages=True, create_public_threads=True,
            send_messages_in_threads=True, attach_files=True, read_message_history=True
        )

    hq_cat = await ensure_category(hq_guild, cat_name, hq_ow)

    ops_ch = await ensure_text_channel(
        hq_guild, HQ_CH_OPS, category=hq_cat, overwrites=hq_ow,
        initial_text=(
            f"# {ctx['symbol']} 【{cat_name}】企画運営・日次Todo司令塔\n"
            f"毎朝 7:30 の企画運営Todoレポート、および提出フォーラム回収の速報がこちらに届きます。"
        ),
        strict_category=True,
    )

    f_server_text = await ensure_forum_channel(
        hq_guild, HQ_FORUM_SERVER_TEXT, hq_cat, overwrites=hq_ow,
        topic=f"『{cat_name}』企画サーバーへ主催アカウントからコピペ投稿する文面置き場",
        strict_category=True,
    )
    f_x_text = await ensure_forum_channel(
        hq_guild, HQ_FORUM_X_TEXT, hq_cat, overwrites=hq_ow,
        topic=f"『{cat_name}』X（旧Twitter）告知ポスト用コピペ置き場",
        strict_category=True,
    )
    f_images = await ensure_forum_channel(
        hq_guild, HQ_FORUM_IMAGES, hq_cat, overwrites=hq_ow,
        topic=f"『{cat_name}』フライヤー・アイコンリング・CASTサムネイル等の画像保管庫",
        strict_category=True,
    )

    # 進行ログ追送用スレッド（03・04）と画像整理スレッドを初期確保
    await ensure_forum_thread(
        f_server_text, HQ_TH_PERSONAL, HQ_TH_PERSONAL,
        f"{ctx['symbol']} **個人部屋の初回挨拶コピペ置き場**\n"
        f"`参加者名簿` の水色G列「確認チェック」をONにして `2-B. onboard_verified`（または12時/21時定時実行）が動くと、"
        f"この下に**個人部屋への直リンク**と**コピペ用初回挨拶文**が自動出力されます。\n\n{COPY_TIP}"
    )
    await ensure_forum_thread(
        f_server_text, HQ_TH_TEAM_OPEN, HQ_TH_TEAM_OPEN,
        f"{ctx['symbol']} **チーム公開時の `#打ち合わせ` 挨拶 ＆ `#チーム編成一覧` 更新テキスト置き場**\n"
        f"`5. setup_team_room` でチーム部屋を公開すると、この下に各チームの `#打ち合わせ` へ主催から投稿する挨拶文と、"
        f"`#チーム編成一覧` の最新更新テキストが自動出力されます。\n\n{COPY_TIP}"
    )
    for img_th in ["01_全体フライヤー・背景", "02_アイコンリング", "03_各問CASTサムネイル"]:
        await ensure_forum_thread(f_images, img_th[:5], img_th, f"{ctx['symbol']} {img_th} の素材保管スレッドです。")

    # #企画運営 の Webhook を自動取得・作成して 設定・マスタ B24:B25 に記録
    webhook_url = ctx.get("hq_webhook_url", "")
    try:
        webhooks = await ops_ch.webhooks()
        wh = next((w for w in webhooks if w.name == "スズリ企画運営通知" and w.url), None)
        if wh is None:
            wh = await ops_ch.create_webhook(name="スズリ企画運営通知")
        webhook_url = wh.url
    except Exception as e:
        print(f"Webhook自動作成スキップ（Botに『ウェブフックの管理』権限があるか確認してください）: {e}")

    s_master = ss.worksheet("設定・マスタ")
    s_master.update(range_name="B24:B25", values=[[str(ops_ch.id)], [webhook_url]])

    return {
        "category": hq_cat,
        "ops_ch": ops_ch,
        "f_server_text": f_server_text,
        "f_x_text": f_x_text,
        "f_images": f_images,
    }


async def append_hq_copy_pair(
    hq_ws: Optional[dict],
    forum_key: str,
    thread_prefix: str,
    header_text: str,
    copy_body: str,
    fallback_guild: discord.Guild,
):
    """ちょろりん放送の指定スレッドへ『見出し（直リンク付き）』＋『コピペ専用本文』を2通ペアで追送する"""
    if hq_ws and hq_ws.get(forum_key):
        forum: discord.ForumChannel = hq_ws[forum_key]
        threads = await get_all_threads(forum)
        th = next((t for t in threads if t.name.startswith(thread_prefix)), None)
        if th:
            if th.archived:
                await th.edit(archived=False)
            await th.send(header_text[:1990])
            await asyncio.sleep(0.3)
            await th.send(copy_body[:1990])
            return

    # B22未設定時のフォールバック：企画鯖の管理ログに出力
    await log_to_server(fallback_guild, f"{header_text}\n```text\n{copy_body[:1600]}\n```")


# =============================================================================
# テキスト生成（常設10ch・個人部屋挨拶・編成一覧・本番前日個別お礼・当日タイムテーブル公開文）
# =============================================================================
def build_static_texts(ctx: dict, event_guild: discord.Guild) -> Dict[str, str]:
    tl = ctx["title_label"]
    sym = ctx["symbol"]
    raw_texts = {
        "全体お知らせ": (
            f"# {sym} 『{tl}』企画サーバーへようこそ！\n\n"
            f"ご参加いただきありがとうございます！主催のちょろりんです。\n"
            f"入室された方は、最初に以下の3ステップをお願いします。\n"
            f"1. #企画概要・ルール と #制作スケジュール の確認（確認後リアクションをお願いします）\n"
            f"2. {FORUM_ONBOARDING} 内の**ご自身の役割スレッドへの4項目（正式名称・X ID・Spoon ID・アイコン）提出**\n"
            f"3. 確認後にサーバー下部へ作成されるあなた専用の「個人部屋」の確認\n\n"
            f"また、大事な連絡を見逃さないよう、本サーバーの通知設定は「@mentionsのみ」にしておくことを推奨いたします。本番までどうぞよろしくお願いいたします！"
        ),
        "企画概要・ルール": (
            f"# {sym} 企画概要・ルール\n\n"
            f"## ■ 企画概要\n"
            f"「言葉の意味や語源を、物語で体感する」\n"
            f"ちょろりん先生（MC）と生徒役ゲストによる授業形式の生放送（約90分）の中で、全5問（5作品）のオリジナル声劇を上演し、言葉の本来の意味や由来を楽しく紐解いていく企画です。\n\n"
            f"- **企画名**：{tl}\n"
            f"- **開催日時**：{ctx['d_event_full']} {ctx['event_time']}（Spoon ちょろりん枠）\n\n"
            f"---\n\n"
            f"## ■ 作品・執筆ルール\n"
            f"- **作品タイトル**：扱う言葉（故事成語・ことわざ・慣用句）そのものを作品タイトルとします。\n"
            f"- **上演尺**：1作品あたり **4〜6分**（文字数目安：約1,200〜1,800文字）\n"
            f"- **出演人数**：**2〜4名**の掛け合い（兼ね役可）\n"
            f"- **舞台設定**：**現代舞台**\n"
            f"- **執筆方法**：主催より共有する専用のGoogleドキュメントに直接執筆していただきます。\n"
            f"- **表現上のポイント**：セリフの中で言葉の意味や由来を直接説明しすぎず、登場人物のやり取りや物語の構造そのもので言葉の本質が伝わる形にしてください（種明かしや語源解説は上演後の授業パートで行います）。\n\n"
            f"---\n\n"
            f"## ■ 進行の特徴（順次チーム公開 ＆ 台本師主導での制作）\n"
            f"- **チーム部屋の順次公開**：全チームの台本が出揃うのを待って一斉公開するのではなく、**台本とチーム編成が確定した組から順次チームカテゴリー（【〇問目】）を公開**します。\n"
            f"- **台本師主導での制作進行**：チーム部屋公開後のスケジュール調整、読み合わせの進行、役柄・演出イメージの共有は、原則として**各チームの台本師さん主導**で進めていただきます。演者・編集師のみなさまは台本師さんの案内に沿ってご協力をお願いいたします。\n\n"
            f"---\n\n"
            f"## ■ 音源共有・提出ルール\n"
            f"- **ファイル共有方法**：収録データ・仮組・完成音源の共有には**「ギガワタス」**を使用し、保持期間は**「60日」**に設定してください（パスワード不要）。\n"
            f"- **提出先**：チーム内のやり取りは各チームの「収録・編集音源共有」フォーラム（収録音源提出／仮組音源共有スレッド）を使用し、完成音源は {FORUM_AUDIO} 内の該当スレッドへご提出ください。提出後に主催側でラウドネス確認を行います。\n\n"
            f"---\n\n"
            f"## ■ 情報管理・注意事項\n"
            f"- **情報解禁前の口外禁止**：公式告知前のチーム編成、作品タイトル（扱う言葉）、作品内容などをSNSや配信等で口外しないようお願いします。\n"
            f"- **サーバー内でのネタバレ配慮**：#雑談ルーム など全体が見えるチャンネルでは作品タイトルや物語の核心に触れないようご配慮ください。\n"
            f"- **個別相談**：スケジュール上の懸念や体調不良など、困ったことがあれば早めに「個人部屋」にてご相談ください。"
        ),
        "制作スケジュール": (
            f"# {sym} 制作スケジュール\n\n"
            f"台本と編成が決まったチームから順次チーム部屋を公開し、台本師さん主導で制作を進めていただきます。制作期間中は #全体お知らせ にて進捗を共有します。\n\n"
            f"## ■ {ctx['m2_label']}：メンバー確定・台本完成（{ctx['d_writers_join']}〜{ctx['d_script_end']}）\n"
            f"- **{ctx['d_writers_join']}〜**：全5名の台本師確定・合流順に個人部屋および専用ドキュメントでの執筆開始\n"
            f"- **{ctx['d_check']}目安**：作品タイトル・構成・手配方針の確認\n"
            f"- **{ctx['m2_label']}中（順次）**：演者・編集師の確定・台本と編成が揃った組から順次チーム部屋を公開\n"
            f"- **{ctx['d_script_end']}**：**【最終締切】完成台本・作品情報の提出**（{FORUM_SCRIPT} の担当スレッドへ提出／全チーム部屋公開完了）\n\n"
            f"## ■ {ctx['m1_label']}：読み合わせ・音源制作（{ctx['d_prod_start']}〜{ctx['d_audio_end']}）\n"
            f"- **{ctx['d_prod_start']}〜**：各チーム（台本師主導）での読み合わせ・音声収録・仮組確認・編集\n"
            f"- **{ctx['d_flyer']}〜**：#背景・フライヤー 公開（外部情報解禁）・生徒役ゲスト紹介\n"
            f"- **{ctx['d_audio_end']}**：**【最終締切】完成音源の提出**（{FORUM_AUDIO} の担当スレッドへ提出）\n\n"
            f"## ■ {ctx['event_month']}：直前準備・本番生放送（{ctx['d_m0_start']}〜{ctx['d_event_short']}）\n"
            f"- **{ctx['d_ring']}**：#アイコンリング 配布・#当日のタイムテーブル 案内\n"
            f"- **{ctx['d_event_short']} {ctx['event_time']}**：**『{tl}』本番生放送**\n"
            f"  ※本番終了後、各チームカテゴリーに「cast投稿コピペ用」チャンネルが公開され、各自のアカウントでのCAST投稿が可能になります。"
        ),
        "当日のタイムテーブル": f"# {sym} 当日のタイムテーブル\n当日の詳細タイムテーブルは **{ctx['d_ring']}** 頃にこちらへ公開いたします。",
        "背景・フライヤー": f"# {sym} 背景・フライヤー\n公式告知フライヤーおよび配信背景は **{ctx['d_flyer']}** 以降にこちらへ共有いたします。",
        "チーム編成一覧": f"# {sym} チーム編成一覧\nチームカテゴリーの順次公開に合わせてこちらを更新いたします。",
        "アイコンリング": f"# {sym} アイコンリング\n参加者用アイコンリング素材は **{ctx['d_ring']}** にこちらへ配布いたします。",
        "雑談ルーム": (
            f"# {sym} 雑談ルーム\n"
            f"参加者のみなさんが自由に交流できる雑談チャンネルです！\n"
            f"（※生徒役ゲストの方も閲覧できるため、作品タイトルや内容のネタバレのみご注意ください！）"
        ),
        "枠シェア・告知": (
            f"# {sym} 枠シェア・告知\n"
            f"参加者のみなさんの個人Spoon配信（LIVE・CAST）や企画の宣伝スペースです！いつでも自由にURLを貼ってご活用ください。"
        ),
        "cast投稿報告": (
            f"# {sym} CAST投稿報告\n"
            f"本番終了後、各チームカテゴリーに公開される「cast投稿コピペ用」チャンネルの案内を使ってSpoon CASTを投稿された際は、こちらのチャンネルにURLをご共有ください！主催のXでも拡散させていただきます。"
        ),
    }
    return {k: linkify_discord_channels(v, event_guild) for k, v in raw_texts.items()}


def build_personal_greeting(
    role_name: str,
    person_name: str,
    mention_str: str,
    ctx: dict,
    event_guild: discord.Guild,
    work_row: Optional[List[str]] = None,
) -> str:
    """主催ちょろりん本人が個人部屋へコピペ送信するための丁寧な初回挨拶文"""
    tl = ctx["title_label"]
    head = f"{mention_str}\n" if mention_str else ""

    if role_name == ROLE_WRITER:
        if work_row:
            w = pad_row(work_row, 18)
            q_no = w[0]
            title = w[8].strip() or "（扱う言葉をご相談の上決定）"
            doc_url = w[11].strip()
            script_th_id = w[15].strip()
            f_script = discord.utils.get(event_guild.forums, name=FORUM_SCRIPT)
            script_link = f"<#{script_th_id}>" if script_th_id.isdigit() else (f_script.mention if f_script else FORUM_SCRIPT)
            if doc_url:
                raw = (
                    f"{head}{person_name}さん、改めまして『{tl}』へのご参加ありがとうございます！主催のちょろりんです。\n"
                    f"こちらは私と{person_name}さんだけが閲覧できる個人部屋です。執筆や進行に関するご相談は、いつでもこちらにお送りください。\n\n"
                    f"さっそくですが、本作の執筆条件と専用ドキュメントをご案内いたします（基本ルールは #企画概要・ルール もあわせてご確認ください）。\n\n"
                    f"■ 執筆条件・専用ドキュメント\n"
                    f"- 担当枠：【{q_no}問目】\n"
                    f"- 作品タイトル（扱う言葉）：『{title}』\n"
                    f"- 舞台設定：現代舞台\n"
                    f"- 作品尺目安：**4〜6分**（約1,200〜1,800文字）\n"
                    f"- 出演人数：2〜4名（兼ね役可）\n"
                    f"- 執筆用Googleドキュメント：{doc_url}\n"
                    f"（※提出スレッド {script_link} にも同じリンクを設置しております。完成後はそちらのスレッドへ作品情報をご提出ください）\n\n"
                    f"■ 演者・編集師の手配と制作進行について\n"
                    f"本企画では、チーム部屋公開後の日程調整・読み合わせ・役柄や演出イメージの共有など、**台本師である{person_name}さん主導**でチーム制作を進めていただく形をとっております。\n"
                    f"つきましては、**{ctx['d_check']}** を目安に以下の手配ご希望をこちらのお部屋でお知らせください！\n"
                    f"- 演者・編集師の手配：（ご自身でお誘いしたい方がいる ／ 主催にお任せ ／ 一部のみ指定したい）\n\n"
                    f"台本と編成が固まり次第、順次チーム部屋を公開して制作スタートとなります（台本の最終締切は **{ctx['d_script_end']}** です）。どうぞよろしくお願いいたします！"
                )
                return linkify_discord_channels(raw, event_guild)

        raw = (
            f"{head}{person_name}さん、改めまして『{tl}』へのご参加ありがとうございます！主催のちょろりんです。\n"
            f"こちらは私と{person_name}さんだけが閲覧できる個人部屋です。#企画概要・ルール と #制作スケジュール をご確認のうえ、担当枠および執筆用Googleドキュメントのご案内まで今しばらくお待ちください！"
        )
        return linkify_discord_channels(raw, event_guild)

    if role_name == ROLE_ACTOR:
        raw = (
            f"{head}{person_name}さん、改めまして『{tl}』へのご参加ありがとうございます！主催のちょろりんです。\n"
            f"こちらは私と{person_name}さんだけが閲覧できる個人部屋です。制作期間中のご質問や個別のご相談は、いつでもこちらにお送りください。\n\n"
            f"本企画では、台本と編成が確定したチームから順次「【〇問目】チームカテゴリー」を公開し、公開後は**各チームの台本師さん主導**で日程調整や読み合わせ・収録を進めてまいります。\n"
            f"#企画概要・ルール と #制作スケジュール をご確認いただきつつ、担当チームの公開まで今しばらくお待ちください。\n\n"
            f"本番当日まで、どうぞよろしくお願いいたします！"
        )
        return linkify_discord_channels(raw, event_guild)

    if role_name == ROLE_EDITOR:
        raw = (
            f"{head}{person_name}さん、改めまして『{tl}』へのご参加ありがとうございます！主催のちょろりんです。\n"
            f"こちらは私と{person_name}さんだけが閲覧できる個人部屋です。編集作業にあたっての確認事項やスケジュールのご相談は、いつでもこちらにお送りください。\n\n"
            f"本企画では、台本と編成が固まった組から順次「【〇問目】チームカテゴリー」を公開し、**各チームの台本師さん主導**で収録や演出イメージのすり合わせを進めてまいります。\n"
            f"チーム部屋公開後はチーム内の「収録・編集音源共有」フォーラムにて素材受け取りと仮組共有を行っていただき、最終完成した音源は {FORUM_AUDIO} の担当スレッドへご提出をお願いいたします（ギガワタス保持期間60日ルール）。\n\n"
            f"完成音源（4〜6分尺）の最終提出締切は **{ctx['d_audio_end']}** です。お力添えいただき本当に心強いです。どうぞよろしくお願いいたします！"
        )
        return linkify_discord_channels(raw, event_guild)

    raw = (
        f"{head}{person_name}さん、改めまして『{tl}』生徒役ゲストのご快諾、本当にありがとうございます！主催のちょろりんです。\n"
        f"こちらは私と{person_name}さんだけが閲覧できる個人部屋です。当日までのご連絡や打ち合わせ日程の調整は、すべてこちらで行わせていただきます。\n\n"
        f"当日の授業パートで「どんな言葉が題材なのか」「どんな物語なのか」を新鮮なリアクションで楽しんでいただけるよう、本サーバー内では各作品の台本や制作部屋が{person_name}さんからは見えない設定になっております。\n"
        f"{ctx['event_month']}に入りましたら、当日の大まかな進行流れの確認と、数分程度の事前音声チェックの日程をご相談させてください。\n\n"
        f"当日ご一緒できるのを楽しみにしております。どうぞよろしくお願いいたします！"
    )
    return linkify_discord_channels(raw, event_guild)


def build_team_roster_text(work_rows: List[List[str]], prog_rows: List[List[str]], ctx: dict) -> str:
    lines = [f"# {ctx['symbol']} 『{ctx['title_label']}』チーム編成一覧\n"]
    for i, w in enumerate(work_rows):
        q_no = w[0] or str(i + 1)
        pub = prog_rows[i][9] if i < len(prog_rows) else "未公開"
        if pub != "公開済":
            lines.append(f"## 【{q_no}問目】（準備中）\n")
            continue
        title = w[8].strip() or "（タイトル未定）"
        writer = w[2].strip() or "―"
        actors_list = [w[idx].strip() for idx in (3, 4, 5, 6) if w[idx].strip()]
        actors_block = format_actors_credit(actors_list, empty_label="―")
        editor = w[7].strip() or "―"
        lines.append(f"## 【{q_no}問目】『{title}』\n台本：{writer}\n演者：{actors_block}\n編集：{editor}\n")
    return "\n".join(lines).strip()


def parse_cue_sheet(ss: gspread.Spreadsheet) -> Tuple[List[dict], Dict[int, dict]]:
    """[当日香盤表] から全進行行と {問番: {'start': '20:10', 'end': '20:24', 'part': ...}} を読み取る"""
    default_q_times: Dict[int, dict] = {
        1: {"start": "20:10", "end": "20:24", "part": "1問目 上演＆語源解説授業"},
        2: {"start": "20:24", "end": "20:38", "part": "2問目 上演＆語源解説授業"},
        3: {"start": "20:38", "end": "20:52", "part": "3問目 上演＆語源解説授業"},
        4: {"start": "20:52", "end": "21:06", "part": "4問目 上演＆語源解説授業"},
        5: {"start": "21:06", "end": "21:20", "part": "5問目 上演＆語源解説授業"},
    }
    cue_rows: List[dict] = []
    q_time_map: Dict[int, dict] = {k: dict(v) for k, v in default_q_times.items()}

    try:
        ws_cue = ss.worksheet("当日香盤表")
        vals = ws_cue.get_all_values()
    except Exception:
        vals = []

    fw_to_hw = str.maketrans("１２３４５", "12345")
    for row in vals[1:]:
        r = pad_row(row, 9)
        st = fmt_hhmm(r[0])
        ed = fmt_hhmm(r[1])
        dur = r[2].strip()
        part = r[3].strip()
        if not st and not part:
            continue

        m = re.search(r"([1-5１-５])\s*問目", part)
        q_num = int(m.group(1).translate(fw_to_hw)) if m else None
        cue_rows.append({
            "start": st,
            "end": ed,
            "duration": dur,
            "part": part,
            "q_num": q_num,
        })
        if q_num in q_time_map:
            if st:
                q_time_map[q_num]["start"] = st
            if ed:
                q_time_map[q_num]["end"] = ed
            if part:
                q_time_map[q_num]["part"] = part

    if not cue_rows:
        cue_rows = [
            {"start": "20:00", "end": "20:10", "duration": "10分", "part": "オープニング・生徒役ゲスト紹介", "q_num": None},
            *[{"start": v["start"], "end": v["end"], "duration": "14分", "part": v["part"], "q_num": k} for k, v in sorted(q_time_map.items())],
            {"start": "21:20", "end": "21:30", "duration": "10分", "part": "エンディング・総括", "q_num": None},
        ]

    return cue_rows, q_time_map


def parse_works_assignments(ss: gspread.Spreadsheet) -> Tuple[Dict[int, dict], Dict[str, List[dict]], Dict[str, List[dict]]]:
    """[作品情報まとめ] から問別クレジットと人物別の担当問・役割リストを抽出する"""
    works_by_q: Dict[int, dict] = {}
    by_exact: Dict[str, List[dict]] = {}
    by_base: Dict[str, List[dict]] = {}

    try:
        ws_works = ss.worksheet("作品情報まとめ")
        vals = ws_works.get_all_values()[1:6]
    except Exception:
        vals = []

    def add_entry(target_map: Dict[str, List[dict]], key: str, q_num: int, role_label: str):
        if not key:
            return
        items = target_map.setdefault(key, [])
        for it in items:
            if it["q"] == q_num:
                if role_label not in it["roles"]:
                    it["roles"].append(role_label)
                return
        items.append({"q": q_num, "roles": [role_label]})

    for idx, raw_row in enumerate(vals, start=1):
        r = pad_row(raw_row, 18)
        q_str = r[0].strip()
        q_num = int(q_str) if q_str.isdigit() else idx

        writers = split_cell_names(r[2])
        actors: List[str] = []
        for c_idx in (3, 4, 5, 6):
            for a_name in split_cell_names(r[c_idx]):
                if a_name not in actors:
                    actors.append(a_name)
        editors = split_cell_names(r[7])

        works_by_q[q_num] = {
            "writer": " ／ ".join(writers),
            "actors": actors,
            "editor": " ／ ".join(editors),
        }

        for w_name in writers:
            add_entry(by_exact, norm_person_exact(w_name), q_num, ROLE_WRITER)
            add_entry(by_base, norm_person_base(w_name), q_num, ROLE_WRITER)
        for a_name in actors:
            add_entry(by_exact, norm_person_exact(a_name), q_num, ROLE_ACTOR)
            add_entry(by_base, norm_person_base(a_name), q_num, ROLE_ACTOR)
        for e_name in editors:
            add_entry(by_exact, norm_person_exact(e_name), q_num, ROLE_EDITOR)
            add_entry(by_base, norm_person_base(e_name), q_num, ROLE_EDITOR)

    for m in (by_exact, by_base):
        for k in m:
            m[k].sort(key=lambda x: x["q"])

    return works_by_q, by_exact, by_base


def build_role_thanks_phrase(roles_set: set) -> str:
    parts = []
    if ROLE_WRITER in roles_set:
        parts.append("素敵な台本のご執筆")
    if ROLE_ACTOR in roles_set:
        parts.append("魅力的なお芝居・ご収録")
    if ROLE_EDITOR in roles_set:
        parts.append("丁寧で素敵な音声編集")
    if not parts:
        return "素敵な作品づくり"
    if len(parts) == 2:
        return f"{parts[0]}や{parts[1]}"
    return "・".join(parts)


def build_prev_day_messages(
    ss: gspread.Spreadsheet,
    ctx: dict,
    event_guild: discord.Guild,
) -> List[str]:
    """
    05_本番前日_個人部屋お礼テンプレ：
    [参加者名簿] × [作品情報まとめ] × [当日香盤表] を突合し、
    各参加者ごとに『見出し（個人部屋ジャンプURL付き）』＋『1クリックでコピーできる個別完成本文』のペアを人数分出力する
    """
    sym = ctx["symbol"]
    tl = ctx["title_label"]
    start_time = ctx["start_time"]
    spoon_url = str(ctx.get("spoon_url", "")).strip()
    has_custom_spoon = bool(spoon_url and spoon_url.rstrip("/") != "https://www.spooncast.net/jp")

    _, q_time_map = parse_cue_sheet(ss)
    _, assign_exact, assign_base = parse_works_assignments(ss)

    s_roster = ss.worksheet("参加者名簿")
    r_rows = [pad_row(r, 11) for r in s_roster.get_all_values()[1:]]

    # 同一人物の名寄せ（兼任で複数回登録された場合も1人1通に統合）
    merged_members: List[dict] = []
    idx_by_key: Dict[str, int] = {}

    for r in r_rows:
        role_main = r[0].strip()
        role_sub = r[1].strip()
        name = r[2].strip()
        discord_id = r[5].strip()
        room_id = r[9].strip()
        if not name:
            continue

        dedup_key = f"id:{discord_id}" if discord_id.isdigit() else f"name:{norm_person_exact(name)}"
        role_tokens = [
            tok.strip()
            for tok in re.split(r"[・／/,，、\s]+", f"{role_main} {role_sub}")
            if tok.strip() and tok.strip() != "なし"
        ]

        if dedup_key in idx_by_key:
            m_obj = merged_members[idx_by_key[dedup_key]]
            for rt in role_tokens:
                if rt not in m_obj["roles"]:
                    m_obj["roles"].append(rt)
            if not m_obj["room_id"] and room_id.isdigit():
                m_obj["room_id"] = room_id
            if not m_obj["discord_id"] and discord_id.isdigit():
                m_obj["discord_id"] = discord_id
        else:
            idx_by_key[dedup_key] = len(merged_members)
            merged_members.append({
                "name": name,
                "roles": role_tokens,
                "discord_id": discord_id if discord_id.isdigit() else "",
                "room_id": room_id if room_id.isdigit() else "",
            })

    msgs: List[str] = [
        f"{sym} **本番前日（{ctx['d_prev_day']}）個人部屋への個別お礼＆時刻案内（全員分自動生成）**\n"
        f"各見出しの貼付先リンク（個人部屋）を開き、直下の完成メッセージをコピーして主催アカウントから送信してください。\n\n{COPY_TIP}"
    ]

    room_links_summary: List[str] = []
    role_priority = {ROLE_GUEST: 0, ROLE_WRITER: 1, ROLE_ACTOR: 2, ROLE_EDITOR: 3}

    for m_obj in merged_members:
        name = m_obj["name"]
        assigns = (
            assign_exact.get(norm_person_exact(name))
            or assign_base.get(norm_person_base(name))
            or []
        )
        non_ops_roles = [rl for rl in m_obj["roles"] if rl not in ("運営", "主催")]
        if not non_ops_roles and not assigns:
            continue

        # 個人部屋チャンネル解決（シートJ列 → 個人部屋カテゴリー内チャンネル検索フォールバック）
        room_id = m_obj["room_id"]
        if not room_id:
            target_slug = re.sub(r"\s+", "-", name.lower())[:90]
            for cat in event_guild.categories:
                if cat.name.startswith("個人部屋（"):
                    for ch in cat.text_channels:
                        if ch.name == target_slug or norm_person_exact(name) in norm_person_exact(ch.name):
                            room_id = str(ch.id)
                            break
                if room_id:
                    break

        room_link = jump_url(event_guild, int(room_id)) if room_id.isdigit() else "（個人部屋未開設）"
        mention_head = f"<@{m_obj['discord_id']}>\n" if m_obj["discord_id"] else ""
        spoon_block = f"\n▼ 配信枠（Spoon ちょろりん枠）\n{spoon_url}\n" if has_custom_spoon else ""

        # --- パターンA：生徒役ゲスト専任 ---
        if ROLE_GUEST in non_ops_roles and not assigns:
            if room_id.isdigit():
                room_links_summary.append(f"・【{ROLE_GUEST}】**{name}** さん：{room_link}")

            header = f"📌 **【{ROLE_GUEST}】{name} さん 本番前日案内** ｜ 貼付先：{room_link}"
            raw_body = (
                f"{mention_head}{name}さん、いよいよ明日 **{ctx['d_event_short']} {start_time}** より『{tl}』本番生放送です！\n"
                f"生徒役ゲストをお引き受けいただき、本当にありがとうございます。\n"
                f"明日は開始10〜15分前（19:45〜19:50頃）を目安に準備を進めてまいりますので、どうぞよろしくお願いいたします。\n\n"
                f"■ 明日のご出演時間帯\n"
                f"・**{ctx['event_time']}**（全体の流れは #当日のタイムテーブル にて公開しております）\n"
                f"{spoon_block}\n"
                f"全5問、一体どんな言葉の物語が飛び出すのか、当日はリラックスして一緒に授業を楽しんでいただけたら嬉しいです！明日ご一緒できるのを楽しみにしております！"
            )
            msgs.append(header)
            msgs.append(linkify_discord_channels(raw_body, event_guild))
            continue

        # --- パターンB：制作陣（台本師・演者・編集師／複数問掛け持ち・兼任対応） ---
        roles_set = set(non_ops_roles)
        sched_lines: List[str] = []
        for item in assigns:
            q_num = item["q"]
            q_roles = item["roles"]
            roles_set.update(q_roles)
            t_info = q_time_map.get(q_num, {})
            st = t_info.get("start", "20:00")
            ed = t_info.get("end", "")
            range_note = f"{st}〜{ed}目安" if (st and ed) else f"{st}頃〜"
            role_note = "・".join(q_roles)
            sched_lines.append(f"・【{q_num}問目】上演＆解説パート：**{st}頃〜**（{range_note} ／ ご担当：{role_note}）")

        if not sched_lines:
            sched_lines.append(
                "・【担当問未割当】（※`作品情報まとめ` シートへお名前を入力後、メニュー「📤 ちょろりん放送のテキスト置き場を更新」で自動反映されます）"
            )

        ordered_roles = sorted(roles_set, key=lambda x: role_priority.get(x, 9))
        role_badge = "・".join(ordered_roles) if ordered_roles else "制作メンバー"
        if room_id.isdigit():
            room_links_summary.append(f"・【{role_badge}】**{name}** さん：{room_link}")

        thanks_phrase = build_role_thanks_phrase(roles_set)
        guest_extra = (
            "\nまた、明日は生徒役ゲストとしても全編ご一緒できるのを心より楽しみにしております！\n"
            if ROLE_GUEST in roles_set
            else ""
        )
        header = f"📌 **【{role_badge}】{name} さん 本番前日お礼＆時刻案内** ｜ 貼付先：{room_link}"
        raw_body = (
            f"{mention_head}{name}さん、いよいよ明日 **{ctx['d_event_short']} {start_time}** より『{tl}』本番生放送です！\n"
            f"これまで{thanks_phrase}にお力添えいただき、本当にありがとうございます。\n"
            f"{guest_extra}\n"
            f"■ 明日の上演目安時刻\n"
            + "\n".join(sched_lines)
            + f"\n※生放送の進行により時刻が前後する場合があります（全体スケジュールは #当日のタイムテーブル をご参照ください）。\n"
            f"{spoon_block}\n"
            f"リアルタイムでお聴きいただける場合は、ぜひコメント欄でも一緒に授業を楽しんでいただけたら嬉しいです（リプレイも公開いたしますのでご安心ください）。\n"
            f"なお、本番終了後にチームカテゴリー内へ「cast投稿コピペ用」チャンネルが公開され、各自のアカウントでのCAST投稿が可能になります。\n\n"
            f"明日の開講を心より楽しみにしております。どうぞよろしくお願いいたします！"
        )
        msgs.append(header)
        msgs.append(linkify_discord_channels(raw_body, event_guild))

    if len(msgs) == 1:
        msgs.append(
            "📌 **【自動生成待機中】登録済み参加者がまだいません**\n"
            "`参加者名簿` に参加者が登録され、`作品情報まとめ` に各問の担当メンバーが入力されると、"
            "ここに参加者全員分の【個人部屋直リンク・メンション・担当問・上演時刻】が入った完成メッセージが自動出力されます。"
        )
    elif room_links_summary:
        msgs.append(f"📌 **開設済み個人部屋 ジャンプ一覧（{len(room_links_summary)}名）**\n" + "\n".join(room_links_summary))

    return msgs


def build_timetable_public_messages(
    ss: gspread.Spreadsheet,
    ctx: dict,
    event_guild: discord.Guild,
) -> List[str]:
    """
    06_当日タイムテーブル公開用：
    [当日香盤表] × [作品情報まとめ] × [設定・マスタ] から、本番1週間前に #当日のタイムテーブル へ貼る完成本文を生成する
    （※クイズ形式のため各問の作品タイトルは非表示とし、上演時刻と制作陣クレジットのみ掲載）
    """
    sym = ctx["symbol"]
    tl = ctx["title_label"]
    guest_name = ctx["guest_name"]
    guest_x = ctx["guest_x"]
    if "未定" in guest_name:
        guest_line = guest_name
    elif guest_x:
        guest_line = f"{guest_name} さん（@{guest_x}）"
    else:
        guest_line = f"{guest_name} さん"

    spoon_url = str(ctx.get("spoon_url", "")).strip()
    has_custom_spoon = bool(spoon_url and spoon_url.rstrip("/") != "https://www.spooncast.net/jp")
    place_line = f"Spoon ちょろりん枠（ {spoon_url} ）" if has_custom_spoon else "Spoon ちょろりん枠"

    cue_rows, _ = parse_cue_sheet(ss)
    works_by_q, _, _ = parse_works_assignments(ss)

    tt_ch = discord.utils.get(event_guild.text_channels, name="当日のタイムテーブル")
    tt_link = jump_url(event_guild, tt_ch.id) if tt_ch else "`#当日のタイムテーブル`"

    header_msg = (
        f"{sym} **『{tl}』#当日のタイムテーブル 本番1週間前（{ctx['d_ring']}）公開用テキスト**\n"
        f"貼付先：{tt_link}\n"
        f"直下のメッセージをコピーして企画サーバーの `#当日のタイムテーブル` へ投稿してください（クイズ演出のため作品タイトルは伏せて自動生成しています）。\n\n{COPY_TIP}"
    )

    lines: List[str] = [
        f"# {sym} 『{tl}』当日のタイムテーブル",
        "",
        f"- **開催日時**：{ctx['d_event_full']} {ctx['event_time']}（予定）",
        f"- **配信場所**：{place_line}",
        f"- **先生役（MC）**：ちょろりん",
        f"- **生徒役ゲスト**：{guest_line}",
        "",
        "---",
        "",
        "## ■ 進行スケジュール（目安）",
    ]

    for row in cue_rows:
        st, ed = row["start"], row["end"]
        t_range = f"{st}〜{ed}" if (st and ed) else (st or ed)
        q_num = row["q_num"]
        if q_num:
            lines.append(f"- **{t_range}** ｜ **【{q_num}問目】上演＆語源解説授業**")
            w_info = works_by_q.get(q_num, {})
            credits = []
            if w_info.get("writer"):
                credits.append(f"台本：{w_info['writer']}")
            if w_info.get("actors"):
                credits.append(f"演者：{' ／ '.join(w_info['actors'])}")
            if w_info.get("editor"):
                credits.append(f"編集：{w_info['editor']}")
            if credits:
                lines.append(f" └ {' ｜ '.join(credits)}")
        else:
            lines.append(f"- **{t_range}** ｜ **{row['part']}**")

    lines.extend([
        "",
        "※生放送の進行状況により、各パートの開始時刻は前後する場合がございます。",
        "※各問の作品タイトル（題材となった言葉）は、クイズ形式のため当日の生放送内にて発表いたします！",
    ])

    body_msg = linkify_discord_channels("\n".join(lines), event_guild)
    return [header_msg, body_msg]


async def sync_dynamic_hq_threads(
    event_guild: discord.Guild,
    hq_ws: Optional[dict],
    ss: gspread.Spreadsheet,
):
    """個人部屋開設・提出同期・チーム公開時に、HQ側の『05_本番前日』と『06_当日タイムテーブル』も最新状態へ自動同期する"""
    if not hq_ws or not hq_ws.get("f_server_text"):
        return
    latest_ctx = build_project_context(ss)
    f_server: discord.ForumChannel = hq_ws["f_server_text"]

    prev_msgs = build_prev_day_messages(ss, latest_ctx, event_guild)
    await sync_hq_template_thread(f_server, "05_本番前日", HQ_TH_PREV_DAY, prev_msgs)

    tt_msgs = build_timetable_public_messages(ss, latest_ctx, event_guild)
    await sync_hq_template_thread(f_server, "06_当日タイムテーブル", HQ_TH_TIMETABLE, tt_msgs)


# =============================================================================
# モード1 & 2: setup_server / export_texts_to_hq
# =============================================================================
async def run_export_texts_to_hq(
    event_guild: discord.Guild,
    hq_guild: discord.Guild,
    ss: gspread.Spreadsheet,
    ctx: dict,
    hq_ws: Optional[dict] = None,
):
    """ちょろりん放送の『📋サーバーテキスト置き場』『🐦xテキスト置き場』へ最新文面を一括出力・更新する"""
    ctx = build_project_context(ss)
    if hq_ws is None:
        hq_ws = await ensure_hq_workspace(hq_guild, ss, ctx, create_if_missing=True)

    f_server: discord.ForumChannel = hq_ws["f_server_text"]
    f_x: discord.ForumChannel = hq_ws["f_x_text"]
    sym = ctx["symbol"]
    tl = ctx["title_label"]

    def sanitize_legacy_guest_placeholders(body_text: str) -> str:
        text = body_text.replace("テスト生徒ゲスト（@guest_sample）", ctx["guest_disp"])
        text = text.replace("テスト生徒ゲスト", ctx["guest_name"])
        text = text.replace("（@guest_sample）", f"（@{ctx['guest_x']}）" if ctx["guest_x"] else "")
        return text

    # 1. 01_初期チャンネル案内文（常設10ch）
    static_texts = build_static_texts(ctx, event_guild)
    init_msgs = [
        f"{sym} **『{tl}』企画サーバー 常設10チャンネル初期案内文**\n"
        f"各見出しの貼付先リンクを開き、直下のメッセージをコピーして主催アカウントから投稿してください。\n\n{COPY_TIP}"
    ]
    for idx, ch_name in enumerate(COPY_INITIAL_CHANNELS, start=1):
        target_ch = discord.utils.get(event_guild.text_channels, name=ch_name)
        link_str = jump_url(event_guild, target_ch.id) if target_ch else f"`#{ch_name}`"
        init_msgs.append(f"📌 **【{idx}/10】`#{ch_name}` 初期文** ｜ 貼付先：{link_str}")
        init_msgs.append(static_texts[ch_name])
    await sync_hq_template_thread(f_server, "01_初期チャンネル案内文", HQ_TH_INITIAL, init_msgs)

    # 2. 02_全体お知らせ（ANN_01 〜 ANN_10）
    s_text = ss.worksheet("定期文・X告知")
    t_rows = [pad_row(r, 5) for r in s_text.get_all_values()[1:]]
    ann_ch = discord.utils.get(event_guild.text_channels, name="全体お知らせ")
    ann_link = jump_url(event_guild, ann_ch.id) if ann_ch else "`#全体お知らせ`"

    ann_msgs = [
        f"{sym} **『{tl}』#全体お知らせ 定期アナウンス（全10通）**\n"
        f"貼付先：{ann_link}\n各見出しの直下のメッセージをコピーして投稿してください（企画鯖のチャンネル青リンク変換済みです）。\n\n{COPY_TIP}"
    ]
    for r in t_rows:
        tid, _, timing, title, body = r[0].strip(), r[1].strip(), r[2].strip(), r[3].strip(), r[4].strip()
        if tid.startswith("ANN_") and body:
            clean_body = sanitize_legacy_guest_placeholders(body)
            ann_msgs.append(f"📌 **【{tid}】{title}**（送信目安：{timing}）｜ 貼付先：{ann_link}")
            ann_msgs.append(linkify_discord_channels(clean_body, event_guild))
    await sync_hq_template_thread(f_server, "02_全体お知らせ", HQ_TH_ANNOUNCE, ann_msgs)

    # 3. 05_本番前日_個人部屋お礼テンプレ（参加者全員分の個別完成メッセージ）
    prev_msgs = build_prev_day_messages(ss, ctx, event_guild)
    await sync_hq_template_thread(f_server, "05_本番前日", HQ_TH_PREV_DAY, prev_msgs)

    # 4. 06_当日タイムテーブル公開用（当日香盤表・作品情報まとめ・生徒役ゲスト名から自動生成）
    tt_msgs = build_timetable_public_messages(ss, ctx, event_guild)
    await sync_hq_template_thread(f_server, "06_当日タイムテーブル", HQ_TH_TIMETABLE, tt_msgs)

    # 5. 🐦xテキスト置き場（フェーズ別4スレッド）
    x_map = {r[0].strip(): r for r in t_rows if r[0].strip().startswith("X_")}
    for th_title, id_list in HQ_X_THREAD_GROUPS:
        x_msgs = [
            f"{sym} **『{tl}』X（旧Twitter）告知ポスト：{th_title}**\n"
            f"各見出しの直下のメッセージをコピーしてXへ投稿してください。\n\n{COPY_TIP}"
        ]
        for xid in id_list:
            if xid in x_map:
                r = x_map[xid]
                x_msgs.append(f"📌 **【{xid}】{r[3].strip()}**（目安：{r[2].strip()}）")
                x_msgs.append(sanitize_legacy_guest_placeholders(r[4].strip()))
        await sync_hq_template_thread(f_x, th_title[:7], th_title, x_msgs)

    await log_to_server(
        event_guild,
        f"{sym} `export_texts_to_hq` 完了：ちょろりん放送『{tl}』カテゴリーのテキスト置き場（個別前日お礼・当日タイムテーブル含む）・X置き場を最新化しました。",
        hq_ops_ch=hq_ws["ops_ch"],
        notify_hq=True,
    )


async def run_setup_server(
    event_guild: discord.Guild,
    hq_guild: Optional[discord.Guild],
    ss: gspread.Spreadsheet,
    ctx: dict,
):
    sym = ctx["symbol"]
    default_role = event_guild.default_role
    perms = default_role.permissions
    if perms.mention_everyone:
        perms.update(mention_everyone=False)
        try:
            await default_role.edit(permissions=perms)
        except discord.Forbidden:
            pass

    r_guest = await ensure_role(event_guild, ROLE_GUEST, hoist=True)
    r_writer = await ensure_role(event_guild, ROLE_WRITER, hoist=True)
    r_editor = await ensure_role(event_guild, ROLE_EDITOR, hoist=True)
    await ensure_role(event_guild, ROLE_ACTOR, hoist=True)
    for tr in TEAM_ROLES:
        await ensure_role(event_guild, tr, hoist=False)

    me = event_guild.me
    bot_ow = discord.PermissionOverwrite(
        view_channel=True, send_messages=True, manage_channels=True,
        manage_threads=True, create_public_threads=True, send_messages_in_threads=True,
        attach_files=True, read_message_history=True, manage_messages=True
    )

    await ensure_text_channel(
        event_guild, LOG_CHANNEL_NAME,
        overwrites={default_role: discord.PermissionOverwrite(view_channel=False), me: bot_ow},
        initial_text=f"{sym} Bot『スズリ』管理ログを初期化しました。",
        update_existing_initial=True,
    )

    info_ow = {
        default_role: discord.PermissionOverwrite(view_channel=True, send_messages=False, add_reactions=True, read_message_history=True),
        me: bot_ow,
    }
    cat_info = await ensure_category(event_guild, CAT_INFO, info_ow)

    comm_ow = {
        default_role: discord.PermissionOverwrite(view_channel=True, send_messages=True, attach_files=True, embed_links=True, read_message_history=True),
        me: bot_ow,
    }
    cat_comm = await ensure_category(event_guild, CAT_COMM, comm_ow)

    cat_sub = await ensure_category(event_guild, CAT_SUBMIT, {default_role: discord.PermissionOverwrite(view_channel=False), me: bot_ow})
    reply_only = discord.PermissionOverwrite(
        view_channel=True, send_messages=False, create_public_threads=False,
        send_messages_in_threads=True, attach_files=True, embed_links=True, read_message_history=True
    )
    read_only = discord.PermissionOverwrite(
        view_channel=True, send_messages=False, create_public_threads=False,
        send_messages_in_threads=False, read_message_history=True
    )
    hidden = discord.PermissionOverwrite(view_channel=False)

    # 1. 常設チャンネル（インフォ7ch・コミュ4ch）は空チャンネルとして作成（案内文はちょろりん放送経由で本人コピペ）
    for ch_name in INFO_CHANNELS:
        await ensure_text_channel(event_guild, ch_name, category=cat_info)
    for ch_name in COMM_CHANNELS:
        await ensure_text_channel(event_guild, ch_name, category=cat_comm)

    ch_entry = discord.utils.get(cat_comm.text_channels, name="入室")
    if ch_entry:
        async for m in ch_entry.history(limit=10):
            if m.author == event_guild.me:
                try:
                    await m.delete()
                except Exception:
                    pass

    # 2. 提出専用スペース（フォーラム3ch）は事務回収窓口としてスズリが直接スレッド＆2通分割フォームを設置
    f_onboard = await ensure_forum_channel(
        event_guild, FORUM_ONBOARDING, cat_sub,
        overwrites={default_role: reply_only, me: bot_ow},
        topic="どの役割の方もご自身の担当スレッドを開き、「正式名称・X ID・Spoon ID・アイコン画像」の4項目すべてをご提出ください。"
    )
    await ensure_forum_channel(
        event_guild, FORUM_SCRIPT, cat_sub,
        overwrites={default_role: hidden, r_guest: hidden, r_writer: reply_only, me: bot_ow},
        topic="各台本師専用スレッド内のGoogleドキュメントへ執筆し、完成後に作品情報をご提出ください。"
    )
    f_audio = await ensure_forum_channel(
        event_guild, FORUM_AUDIO, cat_sub,
        overwrites={default_role: hidden, r_guest: hidden, r_writer: read_only, r_editor: reply_only, me: bot_ow},
        topic="ご担当問のスレッドを開き、完成音源のギガワタスURL（保持期間60日）をご提出ください。"
    )

    onboard_copy_tmpl = "正式名称：\nX ID：\nSpoon ID："
    for th_title, role_label in ONBOARDING_THREADS:
        onboard_intro = (
            f"{sym} 【{role_label}】の基本情報・アイコン提出スレッドです。\n"
            f"どの役割の方も、**以下の4項目すべて（正式名称・X ID・Spoon ID・アイコン画像）**をご提出ください！\n"
            f"（アイコン画像を1枚添付して送信してください。）\n\n"
            f"▼ 提出テンプレート"
        )
        await ensure_forum_thread(
            f_onboard, th_title, th_title, onboard_intro,
            copy_template=onboard_copy_tmpl, update_existing_initial=True
        )

    audio_copy_tmpl = "作品タイトル：\n編集師名：\n再生時間：\nギガワタスURL：\n備考："
    for q in range(1, 6):
        t_name = f"【{q}問目】完成音源"
        audio_intro = (
            f"{sym} 【{q}問目】の完成音源提出スレッドです。\n"
            f"編集が完了しましたら、**{ctx['d_audio_end']}** までに下のテンプレートをコピーしてご提出ください。\n"
            f"（ギガワタスは保持期間「60日」・パスワードなしでアップロードしてください。）\n\n"
            f"▼ 提出テンプレート"
        )
        await ensure_forum_thread(
            f_audio, f"【{q}問目】", t_name, audio_intro,
            copy_template=audio_copy_tmpl, update_existing_initial=True
        )

    # 3. ちょろりん放送（HQ）側の回別カテゴリー構築・Webhook登録・全コピペテキスト出力
    if hq_guild is not None:
        hq_ws = await ensure_hq_workspace(hq_guild, ss, ctx, create_if_missing=True)
        await run_export_texts_to_hq(event_guild, hq_guild, ss, ctx, hq_ws=hq_ws)
        await log_to_server(
            event_guild,
            f"{sym} `setup_server` 完了：企画鯖の骨格構築 ＋ ちょろりん放送『{ctx['title_label']}』カテゴリー生成＆Webhook登録を完了しました。",
            hq_ops_ch=hq_ws["ops_ch"],
            notify_hq=True,
        )
    else:
        await log_to_server(
            event_guild,
            f"{sym} `setup_server` 完了（企画鯖のみ）：`設定・マスタ` B22（ちょろりん放送サーバーID）が未入力のため、"
            f"ちょろりん放送側のカテゴリー生成はスキップしました。B22に入力して再実行するとコピペ置き場と日次通知Webhookが自動整備されます。"
        )


# =============================================================================
# モード3: collect_submissions（提出回収 → 名簿登録＆#企画運営へ速報）
# =============================================================================
def parse_field(text: str, patterns: List[str]) -> str:
    for pat in patterns:
        m = re.search(rf"(?:{pat})[^:\n：]*[：:]\s*(.+)", text, flags=re.IGNORECASE)
        if m:
            return m.group(1).strip()
    return ""


async def run_collect_submissions(
    event_guild: discord.Guild,
    hq_ws: Optional[dict],
    ss: gspread.Spreadsheet,
    ctx: dict,
):
    sym = ctx["symbol"]
    f_onboard = discord.utils.get(event_guild.forums, name=FORUM_ONBOARDING)
    if not f_onboard:
        raise RuntimeError(f"`{FORUM_ONBOARDING}` が見つかりません。")

    s_roster = ss.worksheet("参加者名簿")
    roster_rows = [pad_row(r, 11) for r in s_roster.get_all_values()]

    processed_msg_ids = set()
    for r in roster_rows[1:]:
        if r[10].strip():
            for mid in r[10].split(","):
                processed_msg_ids.add(mid.strip())

    by_formal_name: Dict[str, Tuple[int, List[str]]] = {}
    used_rows = set()
    for idx, r in enumerate(roster_rows[1:], start=2):
        if r[2].strip():
            by_formal_name[r[2].strip()] = (idx, r)
            used_rows.add(idx)

    def next_empty_row() -> int:
        r_num = 2
        while r_num in used_rows:
            r_num += 1
        used_rows.add(r_num)
        return r_num

    all_threads = await get_all_threads(f_onboard)
    collected_names = []

    for th_title, role_name in ONBOARDING_THREADS:
        thread = next((t for t in all_threads if t.name == th_title), None)
        if not thread:
            continue

        async for msg in thread.history(limit=100, oldest_first=True):
            if msg.id == thread.id or msg.author.bot or str(msg.id) in processed_msg_ids:
                continue

            formal_name = parse_field(msg.content, ["正式名称", "活動名", "お名前", "名前"])
            if not formal_name:
                first_line = msg.content.strip().splitlines()[0].strip() if msg.content.strip() else ""
                formal_name = first_line if (first_line and len(first_line) <= 30) else msg.author.display_name

            x_id = parse_field(msg.content, ["X ID", "X_ID", "X", "Twitter"])
            spoon_id = parse_field(msg.content, ["Spoon ID", "Spoon_ID", "Spoon", "スプーン"])
            att_url = msg.attachments[0].url if msg.attachments else ""

            is_complete = bool(formal_name and x_id and spoon_id and att_url)
            initial_status = "確認待ち" if is_complete else "不足あり（要確認）"

            if formal_name in by_formal_name:
                row_idx, existing = by_formal_name[formal_name]
                main_r = existing[0].strip()
                sub_r = "" if existing[1].strip() == "なし" else existing[1].strip()
                if role_name != main_r and role_name not in sub_r.split(","):
                    new_sub = ",".join([x for x in [sub_r, role_name] if x])
                    s_roster.update_cell(row_idx, 2, new_sub)
                if spoon_id and not existing[3].strip():
                    s_roster.update_cell(row_idx, 4, spoon_id)
                if x_id and not existing[4].strip():
                    s_roster.update_cell(row_idx, 5, x_id)
                if att_url and not existing[8].strip():
                    s_roster.update_cell(row_idx, 9, att_url)
                s_roster.update_cell(row_idx, 7, False)
                s_roster.update_cell(row_idx, 8, "兼任確認待ち")
                merged_mids = f"{existing[10]},{msg.id}".strip(",")
                s_roster.update_cell(row_idx, 11, merged_mids)
                existing[10] = merged_mids
                collected_names.append(f"{formal_name}（兼任:{role_name}）")
            else:
                target_row = next_empty_row()
                new_row = [
                    role_name, "なし", formal_name, spoon_id, x_id, str(msg.author.id),
                    False, initial_status, att_url, "", str(msg.id)
                ]
                s_roster.update(
                    range_name=f"A{target_row}:K{target_row}",
                    values=[new_row],
                    value_input_option="USER_ENTERED",
                )
                by_formal_name[formal_name] = (target_row, [str(x) for x in new_row])
                flag = "" if is_complete else " ⚠️項目不足"
                collected_names.append(f"{formal_name}（{role_name}{flag}）")

            processed_msg_ids.add(str(msg.id))
            try:
                await msg.add_reaction("📥")
            except Exception:
                pass

    hq_ops = hq_ws["ops_ch"] if hq_ws else None
    if collected_names:
        await log_to_server(
            event_guild,
            f"📥 入室提出を **{len(collected_names)}件** 回収しました：{', '.join(collected_names)}\n"
            f"→ `参加者名簿` の水色G列「確認チェック」をONにすると個人部屋作成＆挨拶出力が行われます。",
            hq_ops_ch=hq_ops,
            notify_hq=True,
        )
    else:
        await log_to_server(event_guild, f"{sym} `collect_submissions` 完了：新規提出はありませんでした。")


# =============================================================================
# モード4: onboard_verified（個人部屋の箱のみ作成 ＆ ちょろりん放送へ初回挨拶を出力）
# =============================================================================
def upload_icon_via_gas(att_bytes: bytes, filename: str, content_type: str, role_name: str) -> str:
    gas_url = os.environ.get("GAS_WEBAPP_URL", "").strip()
    if not gas_url:
        return ""
    try:
        payload = {
            "mode": "upload_icon",
            "role": role_name,
            "filename": filename,
            "mimeType": content_type or "image/png",
            "base64": base64.b64encode(att_bytes).decode("ascii"),
        }
        r = requests.post(gas_url, json=payload, timeout=25)
        data = r.json()
        if data.get("status") == "ok":
            return data.get("url", "")
    except Exception as e:
        print(f"GASアイコン保存スキップ: {e}")
    return ""


async def find_submission_message(f_onboard: Optional[discord.ForumChannel], msg_id_str: str) -> Optional[discord.Message]:
    if not f_onboard or not msg_id_str:
        return None
    last_id = msg_id_str.split(",")[-1].strip()
    if not last_id.isdigit():
        return None
    target_id = int(last_id)
    for th in await get_all_threads(f_onboard):
        try:
            return await th.fetch_message(target_id)
        except Exception:
            continue
    return None


async def run_onboard_verified(
    event_guild: discord.Guild,
    hq_ws: Optional[dict],
    ss: gspread.Spreadsheet,
    ctx: dict,
):
    sym = ctx["symbol"]
    f_onboard = discord.utils.get(event_guild.forums, name=FORUM_ONBOARDING)
    s_roster = ss.worksheet("参加者名簿")
    s_works = ss.worksheet("作品情報まとめ")

    roster_rows = [pad_row(r, 11) for r in s_roster.get_all_values()]
    work_rows = [pad_row(r, 18) for r in s_works.get_all_values()[1:6]]
    done_statuses = ("挨拶出力済", "仮挨拶出力済", "挨拶送信済", "仮挨拶済", "保留")
    onboarded_names = []

    for row_idx, r in enumerate(roster_rows[1:], start=2):
        formal_name = r[2].strip()
        if not formal_name:
            continue

        is_checked = r[6].strip().upper() == "TRUE"
        bot_status = r[7].strip()
        if not is_checked or bot_status in done_statuses:
            continue

        main_role = r[0].strip() or ROLE_ACTOR
        sub_roles = [x.strip() for x in re.split(r"[・／/,，、]+", r[1]) if x.strip() and x.strip() != "なし"]
        discord_id_str = r[5].strip()
        existing_icon = r[8].strip()
        existing_room_id = r[9].strip()
        msg_ids_str = r[10].strip()

        member = None
        if discord_id_str.isdigit():
            member = event_guild.get_member(int(discord_id_str))
            if member is None:
                try:
                    member = await event_guild.fetch_member(int(discord_id_str))
                except discord.NotFound:
                    member = None

        for r_name in [main_role] + sub_roles:
            if r_name in PERSONAL_CAT_MAP:
                role_obj = await ensure_role(event_guild, r_name, hoist=True)
                if member:
                    try:
                        await member.add_roles(role_obj)
                    except discord.Forbidden:
                        pass

        src_msg = await find_submission_message(f_onboard, msg_ids_str)
        if src_msg:
            if src_msg.attachments and "drive.google.com" not in existing_icon:
                att = src_msg.attachments[0]
                att_bytes = await att.read()
                safe_name = re.sub(r'[\\/:*?"<>|]', "_", f"{formal_name}_{att.filename}")
                drive_url = upload_icon_via_gas(att_bytes, safe_name, att.content_type or "image/png", main_role)
                if drive_url:
                    s_roster.update_cell(row_idx, 9, drive_url)
            try:
                await src_msg.add_reaction("✅")
            except Exception:
                pass

        p_ch = event_guild.get_channel(int(existing_room_id)) if existing_room_id.isdigit() else None
        writer_work = next((w for w in work_rows if w[2].strip() == formal_name), None)

        # 個人部屋が未作成の場合のみ「空の箱」を作成し、挨拶文はちょろりん放送の 03_個人部屋_初回挨拶 へ出力
        if p_ch is None:
            cat_name = PERSONAL_CAT_MAP.get(main_role, PERSONAL_CAT_MAP[ROLE_ACTOR])
            cat_ow = {
                event_guild.default_role: discord.PermissionOverwrite(view_channel=False),
                event_guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, manage_channels=True, read_message_history=True),
            }
            p_cat = await ensure_category(event_guild, cat_name, cat_ow)

            ch_slug = re.sub(r"\s+", "-", formal_name.lower())[:90] or f"room-{row_idx}"
            room_ow = dict(cat_ow)
            if member:
                room_ow[member] = discord.PermissionOverwrite(
                    view_channel=True, send_messages=True, attach_files=True, embed_links=True, read_message_history=True
                )
            p_ch = await ensure_text_channel(event_guild, ch_slug, category=p_cat, overwrites=room_ow)
            s_roster.update_cell(row_idx, 10, str(p_ch.id))

            mention_str = member.mention if member else (f"<@{discord_id_str}>" if discord_id_str.isdigit() else "")
            greeting = build_personal_greeting(main_role, formal_name, mention_str, ctx, event_guild, writer_work)
            header = f"📌 【{main_role}】**{formal_name}** さん 個人部屋初回挨拶 ｜ 貼付先：{jump_url(event_guild, p_ch.id)}"
            await append_hq_copy_pair(hq_ws, "f_server_text", HQ_TH_PERSONAL, header, greeting, event_guild)

        has_writer_doc = bool(writer_work and writer_work[11].strip())
        new_status = "挨拶出力済" if (main_role != ROLE_WRITER or has_writer_doc) else "仮挨拶出力済"
        s_roster.update_cell(row_idx, 8, new_status)
        onboarded_names.append(f"{formal_name}（{main_role}）")

    hq_ops = hq_ws["ops_ch"] if hq_ws else None
    if onboarded_names:
        await sync_dynamic_hq_threads(event_guild, hq_ws, ss)
        await log_to_server(
            event_guild,
            f"✅ 確認済メンバー **{len(onboarded_names)}名** の個人部屋を開設し、`{HQ_TH_PERSONAL}`・`{HQ_TH_PREV_DAY}`・`{HQ_TH_TIMETABLE}` を更新しました：{', '.join(onboarded_names)}",
            hq_ops_ch=hq_ops,
            notify_hq=True,
        )
    else:
        await log_to_server(event_guild, f"{sym} `onboard_verified` 完了：新規の確認チェック済メンバーはありませんでした。")


# =============================================================================
# モード5: setup_script_threads（台本提出スレッド設置 ＆ 仮挨拶台本師への執筆条件出力）
# =============================================================================
async def run_setup_script_threads(
    event_guild: discord.Guild,
    hq_ws: Optional[dict],
    ss: gspread.Spreadsheet,
    ctx: dict,
):
    sym = ctx["symbol"]
    f_script = discord.utils.get(event_guild.forums, name=FORUM_SCRIPT)
    if not f_script:
        raise RuntimeError(f"`{FORUM_SCRIPT}` が見つかりません。")

    s_roster = ss.worksheet("参加者名簿")
    s_works = ss.worksheet("作品情報まとめ")
    s_prog = ss.worksheet("チーム進行表")

    roster = [pad_row(r, 11) for r in s_roster.get_all_values()]
    work_rows = [pad_row(r, 18) for r in s_works.get_all_values()[1:6]]
    existing_threads = {str(t.id): t for t in await get_all_threads(f_script)}

    script_copy_tmpl = (
        "作品タイトル：\n"
        "想定上演尺：\n"
        "登場人物一覧：\n"
        "演者・編集師への申し送り："
    )

    created_count = 0
    protected_count = 0

    for i, w in enumerate(work_rows):
        row_num = i + 2
        q_no = w[0] or str(i + 1)
        writer_name = w[2].strip()
        doc_url = w[11].strip()
        saved_th_id = w[15].strip()

        if not writer_name or not doc_url:
            continue

        title_prefix = f"【{q_no}問目】"
        full_title = f"【{q_no}問目】台本（{writer_name}）"
        raw_intro = (
            f"{sym} {writer_name}さん専用の台本執筆・提出スレッドです（執筆ルールは #企画概要・ルール をご参照ください）。\n"
            f"台本は以下の専用Googleドキュメントへ直接ご執筆ください！\n\n"
            f"▼ 執筆用Googleドキュメント\n"
            f"{doc_url}\n\n"
            f"台本が完成しましたら（最終締切：**{ctx['d_script_end']}**／完成次第いつでも提出可）、下のテンプレートをコピーして作品情報をご提出ください。確認後、メンバーが揃い次第チーム部屋を公開いたします！\n"
            f"（作品タイトルは扱う言葉そのものをご記入ください。想定上演尺は4〜6分目安です。）\n\n"
            f"▼ 提出テンプレート"
        )
        intro = linkify_discord_channels(raw_intro, event_guild)

        if saved_th_id and saved_th_id in existing_threads:
            # 既存スレッドを保護しつつ、Bot自身の1通目案内文に更新があれば上書き同期する
            th_existing = existing_threads[saved_th_id]
            try:
                starter = await th_existing.fetch_message(th_existing.id)
                if starter.author == event_guild.me and starter.content != intro[:1990]:
                    await starter.edit(content=intro[:1990])
            except Exception:
                pass
            protected_count += 1
        else:
            thread = await ensure_forum_thread(
                f_script, title_prefix, full_title, intro,
                copy_template=script_copy_tmpl, update_existing_initial=True
            )
            w[15] = str(thread.id)
            s_works.update_cell(row_num, 16, str(thread.id))
            s_prog.update(
                range_name=f"H{row_num}",
                values=[[f'=IF(\'作品情報まとめ\'!L{row_num}<>"", "共有済", "未共有")']],
                value_input_option="USER_ENTERED",
            )
            created_count += 1

        # Docs発行前に入室して「仮挨拶出力済」だった台本師には、正式な執筆条件＆専用Docs案内を 03_個人部屋_初回挨拶 へ出力
        for r_idx, r_data in enumerate(roster[1:], start=2):
            if r_data[2].strip() == writer_name and r_data[7].strip() in ("仮挨拶出力済", "仮挨拶済"):
                room_id_str = r_data[9].strip()
                discord_id_str = r_data[5].strip()
                mention_str = f"<@{discord_id_str}>" if discord_id_str.isdigit() else ""
                greeting = build_personal_greeting(ROLE_WRITER, writer_name, mention_str, ctx, event_guild, w)
                room_link = jump_url(event_guild, int(room_id_str)) if room_id_str.isdigit() else "（個人部屋）"
                header = f"📌 【台本師・執筆条件確定】**{writer_name}** さん（{q_no}問目）個人部屋案内 ｜ 貼付先：{room_link}"
                await append_hq_copy_pair(hq_ws, "f_server_text", HQ_TH_PERSONAL, header, greeting, event_guild)
                s_roster.update_cell(r_idx, 8, "挨拶出力済")

    hq_ops = hq_ws["ops_ch"] if hq_ws else None
    await log_to_server(
        event_guild,
        f"{sym} `setup_script_threads` 完了：新規台本スレッド設置 {created_count} 問 ／ 既設置保護（案内文同期済） {protected_count} 問",
        hq_ops_ch=hq_ops,
        notify_hq=created_count > 0,
    )


# =============================================================================
# モード6: sync_submissions（台本・完成音源同期 ＆ #企画運営へ速報）
# =============================================================================
def is_already_synced_by_bot(msg: discord.Message) -> bool:
    for react in msg.reactions:
        if str(react.emoji) == "✅" and react.me:
            return True
    return False


async def run_sync_submissions(
    event_guild: discord.Guild,
    hq_ws: Optional[dict],
    ss: gspread.Spreadsheet,
    ctx: dict,
):
    sym = ctx["symbol"]
    s_works = ss.worksheet("作品情報まとめ")
    s_prog = ss.worksheet("チーム進行表")
    work_rows = [pad_row(r, 18) for r in s_works.get_all_values()[1:6]]

    synced_scripts = []
    synced_audios = []

    f_script = discord.utils.get(event_guild.forums, name=FORUM_SCRIPT)
    if f_script:
        threads = await get_all_threads(f_script)
        for i, w in enumerate(work_rows):
            row_num = i + 2
            q_no = w[0] or str(i + 1)
            th = next((t for t in threads if t.name.startswith(f"【{q_no}問目】")), None)
            if not th:
                continue
            async for msg in th.history(limit=30, oldest_first=False):
                if msg.id == th.id or msg.author.bot:
                    continue
                if is_already_synced_by_bot(msg):
                    break

                title = parse_field(msg.content, ["作品タイトル", "タイトル", "作品名", "題材ワード"])
                dur = parse_field(msg.content, ["想定上演尺", "想定尺", "上演尺"])
                chars = parse_field(msg.content, ["登場人物", "申し送り"])

                if title or dur or chars:
                    if title:
                        s_works.update_cell(row_num, 9, title)
                    if dur:
                        m_num = re.search(r"(\d+(?:\.\d+)?)", dur)
                        s_works.update_cell(row_num, 10, m_num.group(1) if m_num else dur)
                    if chars:
                        s_works.update_cell(row_num, 11, chars)

                    s_prog.update_cell(row_num, 7, "確定済")
                    s_prog.update_cell(row_num, 9, "提出済")
                    synced_scripts.append(f"【{q_no}問目】『{title or w[8]}』")
                    try:
                        await msg.add_reaction("✅")
                    except Exception:
                        pass
                    break

    f_audio = discord.utils.get(event_guild.forums, name=FORUM_AUDIO)
    if f_audio:
        threads = await get_all_threads(f_audio)
        for i, w in enumerate(work_rows):
            row_num = i + 2
            q_no = w[0] or str(i + 1)
            th = next((t for t in threads if t.name.startswith(f"【{q_no}問目】")), None)
            if not th:
                continue
            async for msg in th.history(limit=30, oldest_first=False):
                if msg.id == th.id or msg.author.bot:
                    continue
                if is_already_synced_by_bot(msg):
                    break

                url_m = re.search(r"(https?://\S+)", msg.content)
                dur = parse_field(msg.content, ["再生時間", "尺", "時間"])
                if url_m:
                    s_works.update_cell(row_num, 13, url_m.group(1))
                    if dur:
                        s_works.update_cell(row_num, 14, dur)
                    s_prog.update(
                        range_name=f"N{row_num}",
                        values=[[f'=IF(\'作品情報まとめ\'!M{row_num}<>"", "完パケ済", "未提出")']],
                        value_input_option="USER_ENTERED",
                    )
                    synced_audios.append(f"【{q_no}問目】（{dur or '尺未記入'}）")
                    try:
                        await msg.add_reaction("✅")
                    except Exception:
                        pass
                    break

    hq_ops = hq_ws["ops_ch"] if hq_ws else None
    has_updates = bool(synced_scripts or synced_audios)
    if has_updates:
        await sync_dynamic_hq_threads(event_guild, hq_ws, ss)

    parts = []
    if synced_scripts:
        parts.append(f"📖 台本提出：{', '.join(synced_scripts)}")
    if synced_audios:
        parts.append(f"🎧 完成音源提出：{', '.join(synced_audios)}")
    detail = " ／ ".join(parts) if parts else "新規提出なし"
    await log_to_server(
        event_guild,
        f"{sym} `sync_submissions` 完了：{detail}",
        hq_ops_ch=hq_ops,
        notify_hq=has_updates,
    )


# =============================================================================
# モード7: setup_team_room（チーム順次公開 ＆ #打ち合わせ挨拶・編成一覧をHQ出力）
# =============================================================================
async def run_setup_team_room(
    event_guild: discord.Guild,
    hq_ws: Optional[dict],
    ss: gspread.Spreadsheet,
    ctx: dict,
    target_q: str,
):
    sym = ctx["symbol"]
    tl = ctx["title_label"]
    s_roster = ss.worksheet("参加者名簿")
    s_works = ss.worksheet("作品情報まとめ")
    s_prog = ss.worksheet("チーム進行表")

    roster_map = {
        r[2].strip(): int(r[5].strip())
        for r in [pad_row(x, 11) for x in s_roster.get_all_values()[1:]]
        if r[2].strip() and r[5].strip().isdigit()
    }
    work_rows = [pad_row(r, 18) for r in s_works.get_all_values()[1:6]]
    prog_rows = [pad_row(r, 17) for r in s_prog.get_all_values()[1:6]]

    r_guest = await ensure_role(event_guild, ROLE_GUEST, hoist=True)
    f_audio = discord.utils.get(event_guild.forums, name=FORUM_AUDIO)
    audio_threads = await get_all_threads(f_audio) if f_audio else []
    published_now = []

    for i, w in enumerate(work_rows):
        row_num = i + 2
        q_no = str(w[0]).strip() or str(i + 1)
        writer_name = w[2].strip()
        actor_names = [w[idx].strip() for idx in (3, 4, 5, 6) if w[idx].strip()]
        editor_name = w[7].strip()
        title = w[8].strip()
        est_min = w[9].strip() or "5"
        doc_url = w[11].strip()

        script_status = prog_rows[i][8].strip()
        pub_status = prog_rows[i][9].strip()

        if target_q.isdigit():
            if q_no != target_q:
                continue
        elif target_q == "ready":
            if pub_status == "公開済" or script_status != "提出済" or not writer_name or not actor_names or not editor_name:
                continue
        elif target_q != "all":
            continue

        team_role = await ensure_role(event_guild, f"{q_no}問目", hoist=False)

        writer_id = roster_map.get(writer_name)
        actor_ids = [roster_map.get(a) for a in actor_names]
        editor_id = roster_map.get(editor_name)

        for mid in set(mid for mid in ([writer_id] + actor_ids + [editor_id]) if mid):
            mem = event_guild.get_member(mid)
            if mem is None:
                try:
                    mem = await event_guild.fetch_member(mid)
                except discord.NotFound:
                    mem = None
            if mem:
                try:
                    await mem.add_roles(team_role)
                except discord.Forbidden:
                    pass

        cat_title = f"【{q_no}問目】{title}" if title else f"【{q_no}問目】"
        team_ow = {
            event_guild.default_role: discord.PermissionOverwrite(view_channel=False),
            r_guest: discord.PermissionOverwrite(view_channel=False),
            team_role: discord.PermissionOverwrite(
                view_channel=True, send_messages=True, connect=True, speak=True,
                attach_files=True, embed_links=True, create_public_threads=True,
                send_messages_in_threads=True, read_message_history=True
            ),
            event_guild.me: discord.PermissionOverwrite(
                view_channel=True, send_messages=True, manage_channels=True,
                manage_threads=True, connect=True, read_message_history=True
            ),
        }

        existing_cat = next((c for c in event_guild.categories if c.name.startswith(f"【{q_no}問目】")), None)
        if existing_cat:
            await existing_cat.edit(name=cat_title, overwrites=team_ow)
            t_cat = existing_cat
        else:
            t_cat = await event_guild.create_category(name=cat_title, overwrites=team_ow)

        personal_positions = [c.position for c in event_guild.categories if c.name.startswith("個人部屋（")]
        if personal_positions:
            target_pos = max(0, min(personal_positions))
            if t_cat.position >= target_pos:
                try:
                    await t_cat.edit(position=target_pos)
                except Exception:
                    pass

        # チャンネル作成（#打ち合わせ は空チャンネルとして作成し、挨拶文はちょろりん放送へ出力）
        ch_script = await ensure_text_channel(event_guild, "台本置き場", category=t_cat, strict_category=True)
        ch_meet = await ensure_text_channel(event_guild, "打ち合わせ", category=t_cat, strict_category=True)
        f_share = await ensure_forum_channel(
            event_guild, "📂収録・編集音源共有", t_cat, overwrites=team_ow,
            topic="演者の収録音源提出スレッドと、編集師の仮組音源共有スレッドに分かれています（ギガワタス保持期間60日）。",
            strict_category=True,
        )
        cast_ow = {
            event_guild.default_role: discord.PermissionOverwrite(view_channel=False),
            r_guest: discord.PermissionOverwrite(view_channel=False),
            team_role: discord.PermissionOverwrite(view_channel=False),
            event_guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, manage_channels=True, attach_files=True),
        }
        cast_ch = await ensure_text_channel(event_guild, "cast投稿コピペ用", category=t_cat, overwrites=cast_ow, strict_category=True)
        vc = discord.utils.get(t_cat.voice_channels, name="読み合わせ")
        if vc is None:
            vc = await event_guild.create_voice_channel(name="読み合わせ", category=t_cat)

        actors_block = format_actors_credit(actor_names, empty_label="（未定）")
        writer_mention = f"<@{writer_id}>" if writer_id else f"**{writer_name}**"
        actor_mentions = " ".join([f"<@{aid}>" for aid in actor_ids if aid]) or " ／ ".join(actor_names) or "（未定）"
        editor_mention = f"<@{editor_id}>" if editor_id else (editor_name or "（未定）")

        audio_th = next((t for t in audio_threads if t.name.startswith(f"【{q_no}問目】")), None)
        audio_submit_link = audio_th.mention if audio_th else (f_audio.mention if f_audio else FORUM_AUDIO)

        # ① #台本置き場（事務スペック：スズリが企画鯖へ直接送信）
        script_msg = linkify_discord_channels(
            f"{team_role.mention}\n"
            f"{sym} 【{q_no}問目】『{title or '（タイトル未定）'}』作品情報（基本ルールは #企画概要・ルール をご参照ください）\n\n"
            f"作品タイトル：{title or '（未定）'}\n"
            f"台本：{writer_name}\n"
            f"演者：{actors_block}\n"
            f"編集：{editor_name or '（未定）'}\n"
            f"想定上演尺：約{est_min}分\n"
            f"台本Googleドキュメント：{doc_url or '（後ほど共有）'}\n\n"
            f"（※作品タイトルおよび内容は、公式の情報解禁および本番上演まで外部へ口外しないようお願いいたします）",
            event_guild, local_category=t_cat
        )
        await ensure_text_channel(
            event_guild, "台本置き場", category=t_cat,
            initial_text=script_msg, update_existing_initial=True, strict_category=True
        )

        # ② #打ち合わせ（主催挨拶：新規公開時のみ ちょろりん放送 > 04_チーム公開_打ち合わせ挨拶 へ出力）
        if pub_status != "公開済":
            meet_copy_body = linkify_discord_channels(
                f"{team_role.mention}\n"
                f"【{q_no}問目】『{title or '（タイトル未定）'}』チームのみなさま、お待たせいたしました！主催のちょろりんです。\n"
                f"こちらは【{q_no}問目】チームの打ち合わせチャンネルです！\n\n"
                f"本企画では、**台本師の {writer_mention} さん主導**でチームの制作進行（{vc.mention} での読み合わせ日程調整、{ch_script.mention} の役柄・演出イメージ共有、{f_share.mention} への収録スケジュール目安決めなど）を進めていただきます。\n\n"
                f"まずはメンバー全員の簡単な自己紹介からスタートし、{writer_mention} さんの案内に沿ってスケジュール調整を進めてください！\n"
                f"完成音源（4〜6分目安）の最終提出締切は **{ctx['d_audio_end']}** です。素敵な作品になるよう、楽しく進めていきましょう！",
                event_guild, local_category=t_cat
            )
            meet_header = f"📌 【{q_no}問目】『{title}』`#打ち合わせ` キックオフ挨拶 ｜ 貼付先：{jump_url(event_guild, ch_meet.id)}"
            await append_hq_copy_pair(hq_ws, "f_server_text", HQ_TH_TEAM_OPEN, meet_header, meet_copy_body, event_guild)

        # ③ 📂収録・編集音源共有（収録／仮組2スレッド：スズリが企画鯖へ直接設置）
        mix_filename = f"{tl}_{q_no}問目_仮組.mp3"
        mix_intro = linkify_discord_channels(
            f"編集師：{editor_mention}\n"
            f"台本師：{writer_mention}\n"
            f"演者：{actor_mentions}\n\n"
            f"{sym} 編集師さんからの**仮組・修正版音源の共有スレッド**です！\n\n"
            f"■ 仮組共有・完成音源提出ルール\n"
            f"- アップロード先は**「ギガワタス」**を使用し、保持期間は**「60日」**に設定してください（パスワード不要）。\n"
            f"- ファイル名は `{mix_filename}` の形式で統一をお願いします。\n"
            f"- 仮組をアップロードした際は、台本師さん・演者さんへメンションを付けて下のテンプレートで共有してください。\n"
            f"- チーム内での確認が完了した**最終完成音源**は、編集師さんより提出スレッド {audio_submit_link} へご提出をお願いします（最終締切：**{ctx['d_audio_end']}**）。\n\n"
            f"▼ 仮組共有テンプレート",
            event_guild, local_category=t_cat
        )
        mix_copy_tmpl = "種別（初稿仮組／修正版）：\n再生時間：\nギガワタスURL：\n確認してほしい点・連絡メモ："
        await ensure_forum_thread(
            f_share, "仮組音源共有", "仮組音源共有", mix_intro,
            copy_template=mix_copy_tmpl, update_existing_initial=True
        )

        rec_filename = f"{tl}_{q_no}問目_名前.wav"
        rec_intro = linkify_discord_channels(
            f"演者：{actor_mentions}\n"
            f"編集師：{editor_mention}\n\n"
            f"{sym} 演者のみなさまの**収録音源提出スレッド**です！\n\n"
            f"■ 収録・ファイル共有ルール\n"
            f"- アップロード先は**「ギガワタス」**を使用し、保持期間は**「60日」**に設定してください（パスワード不要）。\n"
            f"- ファイル名は `{rec_filename}` の形式で統一をお願いします。\n"
            f"- 音源をアップロードした際は、編集師さん・台本師さんへメンションを付けて下のテンプレートでご提出ください。\n\n"
            f"▼ 収録音源提出テンプレート",
            event_guild, local_category=t_cat
        )
        rec_copy_tmpl = "名前（役名）：\nギガワタスURL：\n連絡メモ："
        await ensure_forum_thread(
            f_share, "収録音源提出", "収録音源提出", rec_intro,
            copy_template=rec_copy_tmpl, update_existing_initial=True
        )

        s_works.update_cell(row_num, 17, str(t_cat.id))
        s_works.update_cell(row_num, 18, str(cast_ch.id))
        s_prog.update(
            range_name=f"J{row_num}",
            values=[[f'=IF(\'作品情報まとめ\'!Q{row_num}<>"", "公開済", "未公開")']],
            value_input_option="USER_ENTERED",
        )
        prog_rows[i][9] = "公開済"
        published_now.append(f"【{q_no}問目】")

    # 公開があった場合は最新の #チーム編成一覧 ＋ 05_本番前日 ＋ 06_当日タイムテーブル も自動同期
    if published_now:
        roster_ch = discord.utils.get(event_guild.text_channels, name="チーム編成一覧")
        roster_link = jump_url(event_guild, roster_ch.id) if roster_ch else "`#チーム編成一覧`"
        roster_text = build_team_roster_text(work_rows, prog_rows, ctx)
        roster_header = f"📌 最新版 `#チーム編成一覧` 更新用テキスト（{', '.join(published_now)} 反映済）｜ 貼付先：{roster_link}"
        await append_hq_copy_pair(hq_ws, "f_server_text", HQ_TH_TEAM_OPEN, roster_header, roster_text, event_guild)
        await sync_dynamic_hq_threads(event_guild, hq_ws, ss)

    hq_ops = hq_ws["ops_ch"] if hq_ws else None
    summary = "、".join(published_now) if published_now else "該当なし（条件未達または公開済）"
    await log_to_server(
        event_guild,
        f"{sym} `setup_team_room` (target={target_q}) 完了：公開チーム → {summary}",
        hq_ops_ch=hq_ops,
        notify_hq=bool(published_now),
    )


# =============================================================================
# モード8: post_progress（企画鯖 #全体お知らせ へ5段階進捗バーを直接投稿）
# =============================================================================
async def run_post_progress(event_guild: discord.Guild, ss: gspread.Spreadsheet, ctx: dict):
    sym = ctx["symbol"]
    s_prog = ss.worksheet("チーム進行表")
    p_rows = [pad_row(r, 17) for r in s_prog.get_all_values()[1:6]]
    scripts_done = sum(1 for r in p_rows if r[8] == "提出済")
    teams_pub = sum(1 for r in p_rows if r[9] == "公開済")
    audios_done = sum(1 for r in p_rows if r[13] == "完パケ済")

    if audios_done == 5:
        step, bar, label = 4, "[■■■■□]", "全音源完パケ完了・本番準備フェーズ"
    elif teams_pub == 5 and audios_done > 0:
        step, bar, label = 3, "[■■■□□]", "音声収録〜編集・仮組確認フェーズ"
    elif scripts_done == 5 and teams_pub == 5:
        step, bar, label = 2, "[■■□□□]", "全台本完成・読み合わせ＆音源制作フェーズ"
    else:
        step, bar, label = 1, "[■□□□□]", "メンバー確定・台本執筆＆順次チーム公開フェーズ"

    raw_msg = (
        f"## {sym} 『{ctx['title_label']}』現在の制作進捗\n"
        f"**{bar} Step {step}/5：{label}**\n"
        f"- 完成台本提出（{FORUM_SCRIPT}）：{scripts_done} / 5 問（最終締切：{ctx['d_script_end']}）\n"
        f"- チーム部屋公開（#チーム編成一覧）：{teams_pub} / 5 問\n"
        f"- 完成音源提出（{FORUM_AUDIO}）：{audios_done} / 5 問（最終締切：{ctx['d_audio_end']}）"
    )
    ch = discord.utils.get(event_guild.text_channels, name="全体お知らせ")
    if ch:
        await ch.send(linkify_discord_channels(raw_msg, event_guild))
    await log_to_server(event_guild, f"{sym} `post_progress` 完了：Step {step}/5 進捗バーを投稿しました。")


# =============================================================================
# モード9: distribute_cast_guide（本番終了後：#cast投稿コピペ用 一斉解禁＆10通分割直接配布）
# =============================================================================
def download_thumbnail(url_or_id: str, creds: Credentials) -> Optional[Tuple[bytes, str]]:
    val = str(url_or_id).strip()
    if not val:
        return None
    m = re.search(r"/d/([a-zA-Z0-9_-]+)", val)
    file_id = m.group(1) if m else (val if re.fullmatch(r"[a-zA-Z0-9_-]{20,}", val) else "")

    if file_id:
        try:
            if not creds.valid:
                creds.refresh(GoogleAuthRequest())
            r = requests.get(
                f"https://www.googleapis.com/drive/v3/files/{file_id}?alt=media",
                headers={"Authorization": f"Bearer {creds.token}"},
                timeout=20,
            )
            if r.status_code == 200:
                return r.content, f"thumb_{file_id[:8]}.png"
        except Exception:
            pass
        val = f"https://drive.google.com/uc?export=download&id={file_id}"

    if val.startswith("http"):
        try:
            r = requests.get(val, timeout=20)
            if r.status_code == 200:
                return r.content, "thumbnail.png"
        except Exception:
            pass
    return None


async def run_distribute_cast_guide(
    event_guild: discord.Guild,
    hq_ws: Optional[dict],
    ss: gspread.Spreadsheet,
    creds: Credentials,
    ctx: dict,
    target_q: str,
):
    ctx = build_project_context(ss)
    sym = ctx["symbol"]
    s_works = ss.worksheet("作品情報まとめ")
    s_prog = ss.worksheet("チーム進行表")
    work_rows = [pad_row(r, 18) for r in s_works.get_all_values()[1:6]]
    sent_teams = []

    for i, w in enumerate(work_rows):
        row_num = i + 2
        q_no = str(w[0]).strip() or str(i + 1)
        if target_q.isdigit() and q_no != target_q:
            continue

        team_role = discord.utils.get(event_guild.roles, name=f"{q_no}問目")
        cast_ch_id = w[17].strip()
        cast_ch = event_guild.get_channel(int(cast_ch_id)) if cast_ch_id.isdigit() else None
        if cast_ch is None:
            t_cat = next((c for c in event_guild.categories if c.name.startswith(f"【{q_no}問目】")), None)
            if t_cat:
                cast_ch = discord.utils.get(t_cat.text_channels, name="cast投稿コピペ用")
        if cast_ch is None or team_role is None:
            continue

        await cast_ch.set_permissions(team_role, view_channel=True, send_messages=False, read_message_history=True)

        writer = w[2].strip() or "（台本師）"
        actors = [w[idx].strip() for idx in (3, 4, 5, 6) if w[idx].strip()]
        editor = w[7].strip() or "（編集師）"
        title = w[8].strip() or f"第{q_no}問作品"
        thumb_ref = w[14].strip()
        wl, wr = ctx["wrap_l"], ctx["wrap_r"]

        actors_block = format_actors_credit(actors, empty_label="（演者）")
        hashtag_line = f"{ctx['common_hashtag']} #声劇".strip() if ctx["common_hashtag"] else "#声劇"
        comment_text = (
            f"{wl} {title} {wr}\n"
            f"台本：{writer}\n"
            f"演者：{actors_block}\n"
            f"編集：{editor}\n\n"
            f"『{ctx['title_label']}』\n"
            f"主催 ：{ctx['host_name']}\n"
            f"ゲスト：{ctx['guest_name']}\n"
            f"開催日：{ctx['d_cast_short']}{ctx['start_time']}~"
        )

        messages_1_to_9 = [
            f"{team_role.mention}\n■ 公開タイミング：本編終了後より順次公開\n📌 【指定カテゴリー】",
            "声劇",
            "📌 【作品名】",
            f"{wl} {title} {wr}",
            "📌 【ハッシュタグ】",
            hashtag_line,
            "📌 【コメント欄テキスト】",
            comment_text,
            "📌 【サムネイル】",
        ]

        existing_bot_msgs = []
        async for m in cast_ch.history(limit=20, oldest_first=True):
            if m.author == event_guild.me:
                existing_bot_msgs.append(m)

        if len(existing_bot_msgs) >= 9:
            for idx_m, m_text in enumerate(messages_1_to_9):
                if existing_bot_msgs[idx_m].content != m_text:
                    await existing_bot_msgs[idx_m].edit(content=m_text)
            if len(existing_bot_msgs) == 9 and thumb_ref:
                thumb_data = download_thumbnail(thumb_ref, creds)
                if thumb_data:
                    img_bytes, fname = thumb_data
                    await cast_ch.send(file=discord.File(io.BytesIO(img_bytes), filename=fname))
        else:
            for m in existing_bot_msgs:
                try:
                    await m.delete()
                except Exception:
                    pass
            for m_text in messages_1_to_9:
                await cast_ch.send(m_text)
                await asyncio.sleep(0.35)

            thumb_data = download_thumbnail(thumb_ref, creds)
            if thumb_data:
                img_bytes, fname = thumb_data
                await cast_ch.send(file=discord.File(io.BytesIO(img_bytes), filename=fname))

        s_prog.update_cell(row_num, 16, "解禁済")
        sent_teams.append(f"【{q_no}問目】")

    hq_ops = hq_ws["ops_ch"] if hq_ws else None
    await log_to_server(
        event_guild,
        f"{sym} `distribute_cast_guide` 完了：解禁・10通分割配布 → {'、'.join(sent_teams) or '対象なし'}",
        hq_ops_ch=hq_ops,
        notify_hq=bool(sent_teams),
    )


# =============================================================================
# モード10: cleanup_debug（dynamic_only / full_reset 対応）
# =============================================================================
async def run_cleanup_debug(
    event_guild: discord.Guild,
    hq_guild: Optional[discord.Guild],
    ss: gspread.Spreadsheet,
    ctx: dict,
    scope: str,
):
    if not ctx["debug_allowed"]:
        raise RuntimeError("`設定・マスタ` B20「デバッグリセット許可」が FALSE のためリセットを中止しました。")

    deleted_ch = 0
    for cat in list(event_guild.categories):
        is_dynamic = cat.name.startswith("【") or cat.name.startswith("個人部屋（")
        is_fixed = cat.name in (CAT_INFO, CAT_COMM, CAT_SUBMIT)
        if is_dynamic or (scope == "full_reset" and is_fixed):
            for ch in list(cat.channels):
                await ch.delete()
                deleted_ch += 1
            await cat.delete()

    if scope == "full_reset":
        for r_name in [ROLE_GUEST, ROLE_WRITER, ROLE_EDITOR, ROLE_ACTOR] + TEAM_ROLES:
            r = discord.utils.get(event_guild.roles, name=r_name)
            if r:
                try:
                    await r.delete()
                except discord.Forbidden:
                    pass

        # full_reset の場合はちょろりん放送側の回別カテゴリー（辞典声劇{回} のみ）も削除
        if hq_guild is not None:
            hq_cat = discord.utils.get(hq_guild.categories, name=ctx["title_label"])
            if hq_cat:
                for ch in list(hq_cat.channels):
                    await ch.delete()
                    deleted_ch += 1
                await hq_cat.delete()
            ss.worksheet("設定・マスタ").batch_clear(["B24:B25"])

    s_roster = ss.worksheet("参加者名簿")
    s_roster.batch_clear(["A2:F51", "H2:K51"])
    s_roster.update(range_name="G2:G51", values=[[False]] * 50, value_input_option="USER_ENTERED")

    s_works = ss.worksheet("作品情報まとめ")
    s_works.batch_clear(["M2:N6", "P2:R6"])  # L列（専用台本Docs_URL）は保護

    s_prog = ss.worksheet("チーム進行表")
    reset_prog_rows = [
        [
            "未着手",
            f'=IF(\'作品情報まとめ\'!Q{r}<>"", "公開済", "未公開")',
            "未実施",
            "未提出",
            "未着手",
            f'=IF(\'作品情報まとめ\'!M{r}<>"", "完パケ済", "未提出")',
            "未確認",
            "未解禁",
        ]
        for r in range(2, 7)
    ]
    s_prog.update(
        range_name="I2:P6",
        values=reset_prog_rows,
        value_input_option="USER_ENTERED",
    )

    await log_to_server(
        event_guild,
        f"🧪 `cleanup_debug` ({scope}) 完了：{deleted_ch} ch削除、専用Docsと進行表数式を保護したまま初期化しました。"
    )


# =============================================================================
# エントリーポイント
# =============================================================================
def main():
    token = os.environ.get("DISCORD_BOT_TOKEN", "").strip()
    sheet_id = os.environ.get("SPREADSHEET_ID", "").strip()
    if not token or not sheet_id:
        print("エラー: DISCORD_BOT_TOKEN または SPREADSHEET_ID が未設定です。", file=sys.stderr)
        sys.exit(1)

    event_name = os.environ.get("EVENT_NAME", "workflow_dispatch")
    action = "cron_sync" if event_name == "schedule" else os.environ.get("INPUT_ACTION", "setup_server").strip()
    target_q = os.environ.get("INPUT_TARGET_QUESTION", "ready").strip()
    cleanup_scope = os.environ.get("INPUT_CLEANUP_SCOPE", "dynamic_only").strip()

    gc, creds = get_gspread_client()
    ss = gc.open_by_key(sheet_id)
    ctx = build_project_context(ss)
    if not ctx["guild_id"]:
        print("エラー: `設定・マスタ` B12 に企画DiscordサーバーIDを入力してください。", file=sys.stderr)
        sys.exit(1)

    intents = discord.Intents.default()
    intents.members = True
    intents.message_content = True
    client = discord.Client(intents=intents)
    exit_code = 0

    @client.event
    async def on_ready():
        nonlocal exit_code
        if getattr(client, "_already_ran", False):
            return
        client._already_ran = True

        event_guild = client.get_guild(ctx["guild_id"])
        hq_guild = client.get_guild(ctx["hq_guild_id"]) if ctx["hq_guild_id"] else None

        try:
            if event_guild is None:
                raise RuntimeError(f"Bot『スズリ』が企画サーバー (ID: {ctx['guild_id']}) に参加していません。")
            if ctx["hq_guild_id"] and hq_guild is None:
                raise RuntimeError(
                    f"Bot『スズリ』がちょろりん放送サーバー (ID: {ctx['hq_guild_id']}) に参加していません。Botを招待してください。"
                )

            # 既存HQワークスペースの取得（未構築なら setup_server / export_texts_to_hq 時のみ新規作成）
            hq_ws = None
            if hq_guild is not None and action not in ("setup_server", "export_texts_to_hq", "cleanup_debug"):
                hq_ws = await ensure_hq_workspace(hq_guild, ss, ctx, create_if_missing=True)

            if action == "setup_server":
                await run_setup_server(event_guild, hq_guild, ss, ctx)
            elif action == "export_texts_to_hq":
                if hq_guild is None:
                    raise RuntimeError("`設定・マスタ` B22 に「ちょろりん放送サーバーID」を入力してください。")
                await run_export_texts_to_hq(event_guild, hq_guild, ss, ctx)
            elif action in ("collect_submissions", "collect_onboarding"):
                await run_collect_submissions(event_guild, hq_ws, ss, ctx)
            elif action == "onboard_verified":
                await run_onboard_verified(event_guild, hq_ws, ss, ctx)
            elif action == "setup_script_threads":
                await run_setup_script_threads(event_guild, hq_ws, ss, ctx)
            elif action == "sync_submissions":
                await run_sync_submissions(event_guild, hq_ws, ss, ctx)
            elif action == "setup_team_room":
                await run_setup_team_room(event_guild, hq_ws, ss, ctx, target_q)
            elif action == "post_progress":
                await run_post_progress(event_guild, ss, ctx)
            elif action == "distribute_cast_guide":
                await run_distribute_cast_guide(event_guild, hq_ws, ss, creds, ctx, target_q)
            elif action == "cleanup_debug":
                await run_cleanup_debug(event_guild, hq_guild, ss, ctx, cleanup_scope)
            elif action == "cron_sync":
                await run_collect_submissions(event_guild, hq_ws, ss, ctx)
                await run_onboard_verified(event_guild, hq_ws, ss, ctx)
                await run_sync_submissions(event_guild, hq_ws, ss, ctx)
            else:
                raise RuntimeError(f"未定義の action です: {action}")
        except Exception as e:
            exit_code = 1
            err_msg = f"❌ エラー発生 ({action}): {e}"
            print(err_msg, file=sys.stderr)
            if event_guild:
                await log_to_server(event_guild, err_msg)
        finally:
            await client.close()

    client.run(token)
    sys.exit(exit_code)


if __name__ == "__main__":
    main()
