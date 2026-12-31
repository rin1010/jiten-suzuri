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

BASE_ROLE_COLORS: Dict[str, int] = {
    ROLE_GUEST: 0xE05A47,   # 朱色
    ROLE_WRITER: 0x3B82F6,  # ロイヤルブルー
    ROLE_EDITOR: 0x9B59B6,  # アメジストパープル
    ROLE_ACTOR: 0x1ABC9C,   # エメラルドティール
}

# 問数が増えても自動で色分けされるチームロール用カラーパレット
TEAM_COLOR_PALETTE: List[int] = [
    0x5865F2,  # 1問目: インディゴ
    0x26A69A,  # 2問目: ティールグリーン
    0xF59E0B,  # 3問目: アンバーゴールド
    0xEC4899,  # 4問目: ローズピンク
    0x8B5CF6,  # 5問目: バイオレット
    0x06B6D4,  # 6問目: シアン
    0x84CC16,  # 7問目: ライムグリーン
    0xF97316,  # 8問目: オレンジ
    0x14B8A6,  # 9問目: エメラルド
    0xA855F7,  # 10問目: パープル
]

FULLWIDTH_INDENT_3 = "\u3000\u3000\u3000"  # 2人目以降の演者インデント（全角空白3つ）
FW_DIGITS_MAP = str.maketrans("０１２３４５６７８９", "0123456789")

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

# ちょろりん放送（HQサーバー）側チャンネル・スレッド名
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

COPY_TIP = "💡 コピー時はメッセージ右上の「… ＞ テキストをコピー」（スマホは長押し ＞ テキストをコピー）を使うと、チャンネル青リンクや全角空白が崩れずそのまま貼れます。"
WEEKDAYS_JP = ["月", "火", "水", "木", "金", "土", "日"]


def get_team_roles(q_count: int) -> List[str]:
    return [f"{q}問目" for q in range(1, max(1, q_count) + 1)]


def get_role_color(name: str) -> Optional[int]:
    if name in BASE_ROLE_COLORS:
        return BASE_ROLE_COLORS[name]
    m = re.fullmatch(r"(\d+)問目", name)
    if m:
        q_idx = max(1, int(m.group(1))) - 1
        return TEAM_COLOR_PALETTE[q_idx % len(TEAM_COLOR_PALETTE)]
    return None


def build_hq_x_thread_groups(q_count: int) -> List[Tuple[str, str, List[str]]]:
    """(スレッド検索プレフィックス, スレッド正式タイトル, 対象テンプレートIDリスト) を問題数に応じて生成する"""
    n = max(1, q_count)
    q_ids = [f"X_11_Q{q}" for q in range(1, n + 1)]
    q_range = f"X_11_Q1〜Q{n}" if n > 1 else "X_11_Q1"
    return [
        ("01_公募・事前告知", "01_公募・事前告知", ["X_01", "X_02"]),
        ("02_本告知・直前", "02_本告知・直前カウントダウン（X_03〜X_06）", ["X_03", "X_04", "X_05", "X_06"]),
        ("03_本番当日・終演", "03_本番当日・終演・リプレイ（X_07〜X_10）", ["X_07", "X_08", "X_09", "X_10"]),
        ("04_各作品CAST拡散", f"04_各作品CAST拡散（{q_range}）", q_ids),
    ]


# =============================================================================
# Google Sheets ＆ 月次一般化カレンダー・問題数可変ヘルパー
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


def calc_duration_note(event_time: str) -> str:
    """開催時刻（例: '20:00〜21:30'）から放送尺目安（例: '（約90分）'）を自動算出する"""
    m = re.search(r"(\d{1,2}):(\d{2})\s*[〜~\-ー]\s*(\d{1,2}):(\d{2})", str(event_time or ""))
    if not m:
        return ""
    st_m = int(m.group(1)) * 60 + int(m.group(2))
    ed_m = int(m.group(3)) * 60 + int(m.group(4))
    if ed_m < st_m:
        ed_m += 24 * 60
    diff = ed_m - st_m
    return f"（約{diff}分）" if diff > 0 else ""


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


def split_discord_text(text: str, limit: int = 1990) -> List[str]:
    """2000文字制限を超える長文になった場合のみ、改行単位で安全に分割する"""
    if len(text) <= limit:
        return [text]
    chunks: List[str] = []
    cur_lines: List[str] = []
    cur_len = 0
    for line in text.splitlines():
        add_len = len(line) + (1 if cur_lines else 0)
        if cur_lines and cur_len + add_len > limit:
            chunks.append("\n".join(cur_lines))
            cur_lines = [line[:limit]]
            cur_len = len(cur_lines[0])
        else:
            cur_lines.append(line[:limit])
            cur_len += add_len
    if cur_lines:
        chunks.append("\n".join(cur_lines))
    return chunks or [text[:limit]]


def read_works_rows(s_works: gspread.Worksheet, q_count: int) -> List[List[str]]:
    """[作品情報まとめ] から確定問題数(1〜q_count)分の行リストを取得する"""
    raw_rows = s_works.get_all_values()[1:]
    result: List[List[str]] = []
    for idx in range(q_count):
        if idx < len(raw_rows):
            r = pad_row(raw_rows[idx], 18)
            if not str(r[0]).strip():
                r[0] = str(idx + 1)
            result.append(r)
        else:
            r = pad_row([str(idx + 1), "台本師主導", "", "", "", "", "", "", "", "5"], 18)
            result.append(r)
    return result


def read_prog_rows(s_prog: gspread.Worksheet, q_count: int) -> List[List[str]]:
    """[チーム進行表] から確定問題数(1〜q_count)分の行リストを取得する"""
    raw_rows = s_prog.get_all_values()[1:]
    result: List[List[str]] = []
    for idx in range(q_count):
        if idx < len(raw_rows):
            r = pad_row(raw_rows[idx], 17)
            if not str(r[0]).strip():
                r[0] = str(idx + 1)
            result.append(r)
        else:
            r = pad_row(
                [
                    str(idx + 1), "台本師主導", "", "", "", "",
                    "未確定", "未共有", "未着手", "未公開", "未実施",
                    "未提出", "未着手", "未提出", "未確認", "未解禁", "",
                ],
                17,
            )
            result.append(r)
    return result


def ensure_question_sheet_rows(ss: gspread.Spreadsheet, q_count: int):
    """問題数が既存シートの行数を超えている場合、[作品情報まとめ]・[チーム進行表] の不足行を自動補完する"""
    s_works = ss.worksheet("作品情報まとめ")
    w_vals = s_works.get_all_values()
    existing_w = max(0, len(w_vals) - 1)
    if existing_w < q_count:
        add_w = [
            [q, "台本師主導", "", "", "", "", "", "", "", 5, "", "", "", "", "", "", "", ""]
            for q in range(existing_w + 1, q_count + 1)
        ]
        start_r = existing_w + 2
        end_r = q_count + 1
        s_works.update(
            range_name=f"A{start_r}:R{end_r}",
            values=add_w,
            value_input_option="USER_ENTERED",
        )

    s_prog = ss.worksheet("チーム進行表")
    p_vals = s_prog.get_all_values()
    existing_p = max(0, len(p_vals) - 1)
    if existing_p < q_count:
        add_p = []
        for q in range(existing_p + 1, q_count + 1):
            r = q + 1
            add_p.append([
                q,
                f"='作品情報まとめ'!B{r}",
                f"='作品情報まとめ'!I{r}",
                f"='作品情報まとめ'!C{r}",
                f'=TEXTJOIN("／", TRUE, \'作品情報まとめ\'!D{r}:G{r})',
                f"='作品情報まとめ'!H{r}",
                "未確定",
                f'=IF(\'作品情報まとめ\'!L{r}<>"", "共有済", "未共有")',
                "未着手",
                f'=IF(\'作品情報まとめ\'!Q{r}<>"", "公開済", "未公開")',
                "未実施",
                "未提出",
                "未着手",
                f'=IF(\'作品情報まとめ\'!M{r}<>"", "完パケ済", "未提出")',
                "未確認",
                "未解禁",
                "",
            ])
        start_r = existing_p + 2
        end_r = q_count + 1
        s_prog.update(
            range_name=f"A{start_r}:Q{end_r}",
            values=add_p,
            value_input_option="USER_ENTERED",
        )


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


def infer_q_count_from_works(ss: gspread.Spreadsheet) -> int:
    """設定・マスタに『問題数』行がまだない場合のフォールバックとして[作品情報まとめ]の有効問番行数を数える"""
    try:
        s_works = ss.worksheet("作品情報まとめ")
        rows = s_works.get_all_values()[1:]
    except Exception:
        return 5

    numbered = 0
    for r in rows:
        if r and str(r[0]).strip().translate(FW_DIGITS_MAP).isdigit():
            q_val = int(str(r[0]).strip().translate(FW_DIGITS_MAP))
            if q_val >= 1:
                numbered = max(numbered, q_val)
    return numbered if numbered >= 1 else 5


def read_master_key_map(s_master: gspread.Worksheet) -> Tuple[Dict[str, str], Dict[str, int]]:
    """[設定・マスタ] をA列の項目名ベースで読み取り、行追加や並び順変更に影響されない辞書と行番号マップを返す"""
    all_rows = s_master.get_all_values()
    kv: Dict[str, str] = {}
    row_map: Dict[str, int] = {}
    for idx, row in enumerate(all_rows, start=1):
        if not row:
            continue
        key = str(row[0]).strip()
        if not key or key == "項目":
            continue
        if key == "運営・進行担当リスト":
            break
        val = str(row[1]).strip() if len(row) > 1 else ""
        kv[key] = val
        row_map[key] = idx
    return kv, row_map


def update_master_by_keys(s_master: gspread.Worksheet, updates: Dict[str, str]):
    """[設定・マスタ] の指定項目名に対応するB列セルを、行番号ズレなく安全に更新する"""
    _, row_map = read_master_key_map(s_master)
    for key, val in updates.items():
        r_idx = row_map.get(key)
        if r_idx:
            s_master.update(range_name=f"B{r_idx}", values=[[val]])


def build_project_context(ss: gspread.Spreadsheet) -> dict:
    s_master = ss.worksheet("設定・マスタ")
    kv, row_map = read_master_key_map(s_master)

    def m_get(*keys: str, default: str = "") -> str:
        for k in keys:
            if k in kv:
                return kv[k]
        return default

    d_date = parse_jp_date(m_get("開催日", default="2027/03/09"))
    edition = m_get("回次", default="1") or "1"

    # 問題数の解決（設定・マスタ「問題数」→ 作品情報まとめ行数 → デフォルト5）
    raw_q_count = m_get("問題数", "全問数", "上演問数", "作品数", default="").translate(FW_DIGITS_MAP)
    if raw_q_count.isdigit() and int(raw_q_count) >= 1:
        q_count = int(raw_q_count)
    else:
        q_count = infer_q_count_from_works(ss)

    y_m2, m_m2 = add_months(d_date.year, d_date.month, -2)
    y_m1, m_m1 = add_months(d_date.year, d_date.month, -1)

    dt_writers_join = datetime.date(y_m2, m_m2, 10)
    dt_check = datetime.date(y_m2, m_m2, 15)
    dt_script_end = end_of_month(y_m2, m_m2)
    dt_prod_start = datetime.date(y_m1, m_m1, 1)
    dt_audio_end = end_of_month(y_m1, m_m1)
    dt_m0_start = datetime.date(d_date.year, d_date.month, 1)

    guild_str = m_get("DiscordサーバーID", default="0")
    hq_guild_str = m_get("ちょろりん放送サーバーID", default="0")

    event_time = m_get("開催時刻", default="20:00〜21:30") or "20:00〜21:30"
    start_time = re.split(r"[〜~\-ー]", event_time)[0].strip() or "20:00"
    duration_note = calc_duration_note(event_time)

    raw_guest_name = m_get("生徒役ゲスト", default="")
    raw_guest_x = clean_x_handle(m_get("生徒役ゲストX_ID", default=""))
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
        "q_count": q_count,
        "title_label": m_get("企画タイトル表記", default=f"辞典声劇{edition}") or f"辞典声劇{edition}",
        "event_time": event_time,
        "start_time": start_time,
        "duration_note": duration_note,
        "host_name": m_get("主催表記", default="✪ᴿ*:ちょろりん") or "✪ᴿ*:ちょろりん",
        "guest_name": guest_name,
        "guest_x": guest_x,
        "guest_disp": guest_disp,
        "wrap_l": m_get("作品タイトル囲い左", default="▌") or "▌",
        "wrap_r": m_get("作品タイトル囲い右", default="▐") or "▐",
        "common_hashtag": m_get("共通ハッシュタグ", default=""),
        "guild_id": int(guild_str) if guild_str.isdigit() else 0,
        "spoon_url": m_get("Spoon配信枠URL", default=""),
        "ring_url": m_get("アイコンリング配布URL", default=""),
        "replay_url": m_get("本番リプレイCAST_URL", default=""),
        "debug_allowed": m_get("デバッグリセット許可", default="FALSE").upper() == "TRUE",
        "symbol": m_get("企画シンボル記号", default="▣") or "▣",
        "hq_guild_id": int(hq_guild_str) if hq_guild_str.isdigit() else 0,
        "hq_ops_ch_id": m_get("企画運営CH_ID（自動記録）", default=""),
        "hq_webhook_url": m_get("企画運営Webhook_URL（自動記録）", default=""),
        "master_row_map": row_map,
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
    event_guild: Optional[discord.Guild],
    local_category: Optional[discord.CategoryChannel] = None,
) -> str:
    """本文中の `#チャンネル名` やフォーラム名を企画サーバーの `<#ID>` 青リンクに変換する（鯖未構築時はそのまま返す）"""
    if not text or event_guild is None:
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


async def thread_has_human_messages(thread: discord.Thread) -> bool:
    async for m in thread.history(limit=30):
        if not m.author.bot:
            return True
    return False


async def ensure_role(guild: discord.Guild, name: str, hoist: bool = False) -> discord.Role:
    color_val = get_role_color(name)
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



CLOSED_THREAD_TAG_KEYWORDS = ("完了", "確認済", "納品完了", "クローズ", "終了", "締切済", "FIX")


def is_thread_closed_or_completed(thread: discord.Thread) -> bool:
    """
    フォーラムスレッドの終了判定：
    1) スレッドがロック（クローズ）されている場合
    2) 適用されているフォーラムタグ名に完了系キーワード（完了 / 確認済 / 納品完了 / クローズ 等）が含まれる場合
    """
    if getattr(thread, "locked", False):
        return True
    for tag in getattr(thread, "applied_tags", []) or []:
        t_name = str(getattr(tag, "name", "") or "").strip()
        if any(kw in t_name for kw in CLOSED_THREAD_TAG_KEYWORDS):
            return True
    return False


async def apply_forum_tag_if_exists(thread: discord.Thread, keyword_candidates: Tuple[str, ...]):
    """フォーラム側に該当するステータスタグ（例: 提出済 / 確認待ち / 完了）が存在する場合のみ安全に付与する"""
    parent = getattr(thread, "parent", None)
    if not isinstance(parent, discord.ForumChannel):
        return
    avail = getattr(parent, "available_tags", []) or []
    if not avail:
        return
    matched_tag = None
    for kw in keyword_candidates:
        matched_tag = next((tg for tg in avail if kw in tg.name), None)
        if matched_tag:
            break
    if not matched_tag:
        return
    current = list(getattr(thread, "applied_tags", []) or [])
    if any(tg.id == matched_tag.id for tg in current):
        return
    if len(current) >= 5:
        return
    try:
        await thread.edit(applied_tags=current + [matched_tag])
    except Exception:
        pass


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
            # 終了・ロック済みスレッドは勝手に掘り起こさない
            if is_thread_closed_or_completed(t) and not update_existing_initial:
                return t

            if update_existing_initial and not getattr(t, "locked", False):
                need_unarchive = t.archived
                if need_unarchive:
                    try:
                        await t.edit(archived=False)
                    except Exception:
                        pass
                if t.name != full_title:
                    try:
                        await t.edit(name=full_title)
                    except Exception:
                        pass
                try:
                    starter = await t.fetch_message(t.id)
                    if starter.author == forum.guild.me and starter.content != content[:1990]:
                        await starter.edit(content=content[:1990])
                except Exception:
                    pass
                if copy_template:
                    bot_second_msg = None
                    async for m in t.history(limit=10, oldest_first=True):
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


async def sync_channel_messages(channel: discord.abc.Messageable, messages: List[str]):
    """通常テキストチャンネル内のBot投稿メッセージ群を重複なく差分同期（冪等更新）する"""
    safe_msgs: List[str] = []
    for raw_m in messages:
        safe_msgs.extend(split_discord_text(raw_m, limit=1990))
    if not safe_msgs:
        return

    me_user = channel.guild.me if hasattr(channel, "guild") and channel.guild else None
    bot_msgs: List[discord.Message] = []
    async for m in channel.history(limit=100, oldest_first=True):
        if (me_user and m.author == me_user) or m.author.bot:
            if me_user is None or m.author.id == me_user.id:
                bot_msgs.append(m)

    common_len = min(len(bot_msgs), len(safe_msgs))
    for i in range(common_len):
        if bot_msgs[i].content != safe_msgs[i]:
            await bot_msgs[i].edit(content=safe_msgs[i])
            await asyncio.sleep(0.25)

    if len(safe_msgs) > len(bot_msgs):
        for m in safe_msgs[len(bot_msgs):]:
            await asyncio.sleep(0.35)
            await channel.send(m)
    elif len(bot_msgs) > len(safe_msgs):
        for extra_m in bot_msgs[len(safe_msgs):]:
            try:
                await extra_m.delete()
                await asyncio.sleep(0.2)
            except Exception:
                pass


async def sync_hq_template_thread(
    forum: discord.ForumChannel,
    title_prefix: str,
    full_title: str,
    messages: List[str],
) -> discord.Thread:
    """ちょろりん放送のテンプレート置き場スレッドを作成し、2回目以降は差分のみ上書き更新する"""
    if not messages:
        raise ValueError("messages must not be empty")

    safe_msgs: List[str] = []
    for raw_m in messages:
        safe_msgs.extend(split_discord_text(raw_m, limit=1990))

    all_threads = await get_all_threads(forum)
    target = next((t for t in all_threads if t.name == full_title or t.name.startswith(title_prefix)), None)

    if target is None:
        res = await forum.create_thread(name=full_title, content=safe_msgs[0])
        for m in safe_msgs[1:]:
            await asyncio.sleep(0.35)
            await res.thread.send(m)
        return res.thread

    if getattr(target, "locked", False):
        return target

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

    needs_change = (
        target.name != full_title
        or len(bot_msgs) != len(safe_msgs)
        or any(bot_msgs[i].content != safe_msgs[i] for i in range(min(len(bot_msgs), len(safe_msgs))))
    )
    if not needs_change:
        return target

    if target.archived:
        await target.edit(archived=False)
    if target.name != full_title:
        await target.edit(name=full_title)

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
    event_guild: Optional[discord.Guild],
    msg: str,
    hq_ops_ch: Optional[discord.TextChannel] = None,
    notify_hq: bool = False,
):
    print(msg)
    if event_guild is not None:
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

    webhook_url = ctx.get("hq_webhook_url", "")
    try:
        webhooks = await ops_ch.webhooks()
        wh = next((w for w in webhooks if w.name == "スズリ企画運営通知" and w.url), None)
        if wh is None:
            wh = await ops_ch.create_webhook(name="スズリ企画運営通知")
        webhook_url = wh.url
    except Exception as e:
        print(f"Webhook自動作成スキップ（Botに『ウェブフックの管理』権限があるか確認してください）: {e}")

    if str(ctx.get("hq_ops_ch_id", "")) != str(ops_ch.id) or (webhook_url and ctx.get("hq_webhook_url") != webhook_url):
        s_master = ss.worksheet("設定・マスタ")
        update_master_by_keys(
            s_master,
            {
                "企画運営CH_ID（自動記録）": str(ops_ch.id),
                "企画運営Webhook_URL（自動記録）": webhook_url,
            },
        )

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
    fallback_guild: Optional[discord.Guild],
    dedup_key: Optional[str] = None,
):
    """
    ちょろりん放送の指定スレッドへ『見出し（直リンク付き）』＋『コピペ専用本文』を出力する。
    重複投稿防止のため、同じ見出しキー（dedup_key または header_text の「｜貼付先」より前）が既に投稿されている場合は
    新規追送せず既存メッセージをインプレース更新（内容同一ならスキップ）する。
    """
    body_chunks = split_discord_text(copy_body, limit=1990)
    match_prefix = (dedup_key or header_text.split("｜")[0]).strip()

    if hq_ws and hq_ws.get(forum_key):
        forum: discord.ForumChannel = hq_ws[forum_key]
        threads = await get_all_threads(forum)
        th = next((t for t in threads if t.name.startswith(thread_prefix)), None)
        if th:
            if getattr(th, "locked", False):
                return
            history_msgs: List[discord.Message] = []
            async for m in th.history(limit=200, oldest_first=True):
                if m.id != th.id and m.author == forum.guild.me:
                    history_msgs.append(m)

            if match_prefix and len(body_chunks) == 1:
                for idx, m in enumerate(history_msgs):
                    if m.content.strip().startswith(match_prefix):
                        # 既存の見出し＋直後の本文ペアを発見 → 差分がある場合のみ上書きし、重複投稿を防止
                        next_msg = history_msgs[idx + 1] if (idx + 1 < len(history_msgs) and not history_msgs[idx + 1].content.lstrip().startswith("📌")) else None
                        need_edit_h = m.content != header_text[:1990]
                        need_edit_b = (next_msg is not None and next_msg.content != body_chunks[0])
                        if not need_edit_h and next_msg is not None and not need_edit_b:
                            return
                        if th.archived:
                            await th.edit(archived=False)
                        if need_edit_h:
                            await m.edit(content=header_text[:1990])
                        if next_msg is not None:
                            if need_edit_b:
                                await next_msg.edit(content=body_chunks[0])
                        else:
                            await th.send(body_chunks[0])
                        return

            if th.archived:
                await th.edit(archived=False)
            await th.send(header_text[:1990])
            for chunk in body_chunks:
                await asyncio.sleep(0.3)
                await th.send(chunk)
            return

    await log_to_server(fallback_guild, f"{header_text}\n```text\n{copy_body[:1600]}\n```")

# =============================================================================
# テキスト生成（常設10ch・個人部屋挨拶・編成一覧・本番前日個別お礼・当日タイムテーブル公開文）
# =============================================================================
def build_static_texts(ctx: dict, event_guild: Optional[discord.Guild]) -> Dict[str, str]:
    tl = ctx["title_label"]
    sym = ctx["symbol"]
    q_count = ctx["q_count"]
    dur_note = ctx["duration_note"]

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
            f"ちょろりん先生（MC）と生徒役ゲストによる授業形式の生放送{dur_note}の中で、全{q_count}問（{q_count}作品）のオリジナル声劇を上演し、言葉の本来の意味や由来を楽しく紐解いていく企画です。\n\n"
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
            f"- **{ctx['d_writers_join']}〜**：全{q_count}問の台本師確定・合流順に個人部屋および専用ドキュメントでの執筆開始\n"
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
    writer_works: Optional[List[List[str]]] = None,
) -> str:
    """主催ちょろりん本人が個人部屋へコピペ送信するための丁寧な初回挨拶文（台本師の複数問担当にも対応）"""
    tl = ctx["title_label"]
    head = f"{mention_str}\n" if mention_str else ""

    if role_name == ROLE_WRITER:
        valid_works = [pad_row(w, 18) for w in (writer_works or []) if pad_row(w, 18)[11].strip()]
        if valid_works:
            f_script = discord.utils.get(event_guild.forums, name=FORUM_SCRIPT)
            fallback_forum_link = f_script.mention if f_script else FORUM_SCRIPT

            if len(valid_works) == 1:
                w = valid_works[0]
                q_no = w[0]
                title = w[8].strip() or "（扱う言葉をご相談の上決定）"
                doc_url = w[11].strip()
                script_th_id = w[15].strip()
                script_link = f"<#{script_th_id}>" if script_th_id.isdigit() else fallback_forum_link
                spec_block = (
                    f"- 担当枠：【{q_no}問目】\n"
                    f"- 作品タイトル（扱う言葉）：『{title}』\n"
                    f"- 舞台設定：現代舞台\n"
                    f"- 作品尺目安：**4〜6分**（約1,200〜1,800文字）\n"
                    f"- 出演人数：2〜4名（兼ね役可）\n"
                    f"- 執筆用Googleドキュメント：{doc_url}\n"
                    f"（※提出スレッド {script_link} にも同じリンクを設置しております。完成後はそちらのスレッドへ作品情報をご提出ください）"
                )
            else:
                lines = [
                    "- 舞台設定：現代舞台 ／ 作品尺目安：**4〜6分**（約1,200〜1,800文字） ／ 出演人数：2〜4名（兼ね役可）"
                ]
                for w in valid_works:
                    q_no = w[0]
                    title = w[8].strip() or "（扱う言葉をご相談の上決定）"
                    doc_url = w[11].strip()
                    script_th_id = w[15].strip()
                    script_link = f"<#{script_th_id}>" if script_th_id.isdigit() else fallback_forum_link
                    lines.append(f"- 【{q_no}問目】『{title}』：{doc_url} （提出先：{script_link}）")
                spec_block = "\n".join(lines)

            raw = (
                f"{head}{person_name}さん、改めまして『{tl}』へのご参加ありがとうございます！主催のちょろりんです。\n"
                f"こちらは私と{person_name}さんだけが閲覧できる個人部屋です。執筆や進行に関するご相談は、いつでもこちらにお送りください。\n\n"
                f"さっそくですが、本作の執筆条件と専用ドキュメントをご案内いたします（基本ルールは #企画概要・ルール もあわせてご確認ください）。\n\n"
                f"■ 執筆条件・専用ドキュメント\n"
                f"{spec_block}\n\n"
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
        q_no = str(w[0]).strip() or str(i + 1)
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


def build_default_q_times(q_count: int, start_time: str = "20:00") -> Dict[int, dict]:
    """確定問題数(1〜q_count)に応じた標準14分枠の進行目安時刻を生成する"""
    m = re.match(r"^(\d{1,2}):(\d{2})", str(start_time or "20:00").strip())
    base_min = (int(m.group(1)) * 60 + int(m.group(2))) if m else 20 * 60
    cur = base_min + 10  # オープニング10分後
    q_times: Dict[int, dict] = {}
    for q in range(1, max(1, q_count) + 1):
        st_h, st_m = (cur // 60) % 24, cur % 60
        ed_cur = cur + 14
        ed_h, ed_m = (ed_cur // 60) % 24, ed_cur % 60
        q_times[q] = {
            "start": f"{st_h:02d}:{st_m:02d}",
            "end": f"{ed_h:02d}:{ed_m:02d}",
            "part": f"{q}問目 上演＆語源解説授業",
        }
        cur = ed_cur
    return q_times


def parse_cue_sheet(ss: gspread.Spreadsheet, q_count: int, start_time: str = "20:00") -> Tuple[List[dict], Dict[int, dict]]:
    """
    [当日香盤表] から確定問題数(1〜q_count)に合わせた進行行リストと {問番: {'start', 'end', 'part'}} を読み取る。
    シート側に余分な問番行(> q_count)が残っていても除外し、不足問番があれば標準枠で自動補完する。
    """
    default_q_times = build_default_q_times(q_count, start_time)
    cue_rows: List[dict] = []
    q_time_map: Dict[int, dict] = {k: dict(v) for k, v in default_q_times.items()}
    seen_q = set()

    try:
        ws_cue = ss.worksheet("当日香盤表")
        vals = ws_cue.get_all_values()
    except Exception:
        vals = []

    for row in vals[1:]:
        r = pad_row(row, 9)
        st = fmt_hhmm(r[0])
        ed = fmt_hhmm(r[1])
        dur = r[2].strip()
        part = r[3].strip()
        if not st and not part:
            continue

        m = re.search(r"([0-9０-９]+)\s*問目", part)
        q_num = int(m.group(1).translate(FW_DIGITS_MAP)) if m else None
        if q_num is not None and (q_num < 1 or q_num > q_count):
            continue

        if q_num is not None:
            seen_q.add(q_num)
            if st:
                q_time_map[q_num]["start"] = st
            if ed:
                q_time_map[q_num]["end"] = ed
            if part:
                q_time_map[q_num]["part"] = part

        cue_rows.append({
            "start": st,
            "end": ed,
            "duration": dur,
            "part": part,
            "q_num": q_num,
        })

    # 香盤表の行数更新前でも不足問番があればエンディング直前へ補完
    missing_qs = [q for q in range(1, q_count + 1) if q not in seen_q]
    if not cue_rows:
        m_st = re.match(r"^(\d{1,2}):(\d{2})", str(start_time or "20:00").strip())
        base_min = (int(m_st.group(1)) * 60 + int(m_st.group(2))) if m_st else 20 * 60
        op_st = f"{(base_min // 60) % 24:02d}:{base_min % 60:02d}"
        op_ed = f"{((base_min + 10) // 60) % 24:02d}:{(base_min + 10) % 60:02d}"
        last_ed_str = q_time_map[q_count]["end"]
        m_ed = re.match(r"^(\d{1,2}):(\d{2})", last_ed_str)
        ed_min = (int(m_ed.group(1)) * 60 + int(m_ed.group(2))) if m_ed else (base_min + 10 + 14 * q_count)
        end_ed = f"{((ed_min + 10) // 60) % 24:02d}:{(ed_min + 10) % 60:02d}"

        cue_rows = [
            {"start": op_st, "end": op_ed, "duration": "10分", "part": "オープニング・生徒役ゲスト紹介", "q_num": None},
            *[
                {"start": q_time_map[q]["start"], "end": q_time_map[q]["end"], "duration": "14分", "part": q_time_map[q]["part"], "q_num": q}
                for q in range(1, q_count + 1)
            ],
            {"start": last_ed_str, "end": end_ed, "duration": "10分", "part": "エンディング・総括", "q_num": None},
        ]
    elif missing_qs:
        insert_pos = len(cue_rows)
        for idx_c in range(len(cue_rows) - 1, -1, -1):
            if "エンディング" in cue_rows[idx_c]["part"]:
                insert_pos = idx_c
                break
        for q in missing_qs:
            cue_rows.insert(
                insert_pos,
                {
                    "start": q_time_map[q]["start"],
                    "end": q_time_map[q]["end"],
                    "duration": "14分",
                    "part": q_time_map[q]["part"],
                    "q_num": q,
                },
            )
            insert_pos += 1

    return cue_rows, q_time_map


def parse_works_assignments(ss: gspread.Spreadsheet, q_count: int) -> Tuple[Dict[int, dict], Dict[str, List[dict]], Dict[str, List[dict]]]:
    """[作品情報まとめ] の1〜q_count問目から、問別クレジットと人物別の担当問・役割リストを抽出する"""
    works_by_q: Dict[int, dict] = {}
    by_exact: Dict[str, List[dict]] = {}
    by_base: Dict[str, List[dict]] = {}

    try:
        ws_works = ss.worksheet("作品情報まとめ")
        vals = read_works_rows(ws_works, q_count)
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

    for idx, r in enumerate(vals, start=1):
        q_str = str(r[0]).strip().translate(FW_DIGITS_MAP)
        q_num = int(q_str) if q_str.isdigit() else idx
        if q_num < 1 or q_num > q_count:
            continue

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
            "title": r[8].strip(),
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
    event_guild: Optional[discord.Guild],
) -> List[str]:
    """
    05_本番前日_個人部屋お礼テンプレ：
    [参加者名簿] × [作品情報まとめ] × [当日香盤表] を突合し、
    各参加者ごとに『見出し（個人部屋ジャンプURL付き）』＋『1クリックでコピーできる個別完成本文』のペアを人数分出力する
    """
    sym = ctx["symbol"]
    tl = ctx["title_label"]
    q_count = ctx["q_count"]
    start_time = ctx["start_time"]
    spoon_url = str(ctx.get("spoon_url", "")).strip()
    has_custom_spoon = bool(spoon_url and spoon_url.rstrip("/") != "https://www.spooncast.net/jp")

    _, q_time_map = parse_cue_sheet(ss, q_count, start_time)
    _, assign_exact, assign_base = parse_works_assignments(ss, q_count)

    s_roster = ss.worksheet("参加者名簿")
    r_rows = [pad_row(r, 11) for r in s_roster.get_all_values()[1:]]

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

        room_id = m_obj["room_id"]
        if not room_id and event_guild is not None:
            target_slug = re.sub(r"\s+", "-", name.lower())[:90]
            for cat in event_guild.categories:
                if cat.name.startswith("個人部屋（"):
                    for ch in cat.text_channels:
                        if ch.name == target_slug or norm_person_exact(name) in norm_person_exact(ch.name):
                            room_id = str(ch.id)
                            break
                if room_id:
                    break

        room_link = (
            jump_url(event_guild, int(room_id))
            if (event_guild is not None and room_id.isdigit())
            else "（個人部屋未開設）"
        )
        mention_head = f"<@{m_obj['discord_id']}>\n" if m_obj["discord_id"] else ""
        spoon_block = f"\n▼ 配信枠（Spoon ちょろりん枠）\n{spoon_url}\n" if has_custom_spoon else ""

        # --- パターンA：生徒役ゲスト専任 ---
        if ROLE_GUEST in non_ops_roles and not assigns:
            if event_guild is not None and room_id.isdigit():
                room_links_summary.append(f"・【{ROLE_GUEST}】**{name}** さん：{room_link}")

            header = f"📌 **【{ROLE_GUEST}】{name} さん 本番前日案内** ｜ 貼付先：{room_link}"
            raw_body = (
                f"{mention_head}{name}さん、いよいよ明日 **{ctx['d_event_short']} {start_time}** より『{tl}』本番生放送です！\n"
                f"生徒役ゲストをお引き受けいただき、本当にありがとうございます。\n"
                f"明日は開始10〜15分前（19:45〜19:50頃）を目安に準備を進めてまいりますので、どうぞよろしくお願いいたします。\n\n"
                f"■ 明日のご出演時間帯\n"
                f"・**{ctx['event_time']}**（全体の流れは #当日のタイムテーブル にて公開しております）\n"
                f"{spoon_block}\n"
                f"全{q_count}問、一体どんな言葉の物語が飛び出すのか、当日はリラックスして一緒に授業を楽しんでいただけたら嬉しいです！明日ご一緒できるのを楽しみにしております！"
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
            st = t_info.get("start", start_time)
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
        if event_guild is not None and room_id.isdigit():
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
    event_guild: Optional[discord.Guild],
) -> List[str]:
    """
    06_当日タイムテーブル公開用：
    [当日香盤表] × [作品情報まとめ] × [設定・マスタ] から、本番1週間前に #当日のタイムテーブル へ貼る完成本文を生成する
    （※クイズ形式のため各問の作品タイトルは非表示とし、確定問題数1〜q_countの上演時刻と制作陣クレジットのみ掲載）
    """
    sym = ctx["symbol"]
    tl = ctx["title_label"]
    q_count = ctx["q_count"]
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

    cue_rows, _ = parse_cue_sheet(ss, q_count, ctx["start_time"])
    works_by_q, _, _ = parse_works_assignments(ss, q_count)

    tt_ch = discord.utils.get(event_guild.text_channels, name="当日のタイムテーブル") if event_guild else None
    tt_link = jump_url(event_guild, tt_ch.id) if (event_guild and tt_ch) else "`#当日のタイムテーブル`"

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


def build_fallback_x11_post(q_num: int, w_info: dict, ctx: dict) -> Tuple[str, str, str]:
    """[定期文・X告知] 側に6問目以降の行が未生成でも、作品情報まとめからX_11_Q{q}を自動生成する"""
    tl = ctx["title_label"]
    wl, wr = ctx["wrap_l"], ctx["wrap_r"]
    title = w_info.get("title") or f"第{q_num}問作品"
    writer = w_info.get("writer") or "台本師"
    actors_block = format_actors_credit(w_info.get("actors", []), empty_label="演者")
    editor = w_info.get("editor") or "編集師"
    d_after = fmt_md_w(ctx["d_date"] + datetime.timedelta(days=1))

    body = (
        f"『{tl}』第{q_num}問 上演作品\n"
        f"{wl} {title} {wr}\n\n"
        f"「（ここに印象的なセリフ一節）」\n\n"
        f"台本：{writer}\n"
        f"演者：{actors_block}\n"
        f"編集：{editor}\n\n"
        f"▼ 作品単体CASTはこちら\n"
        f"（CAST_URL）"
    )
    return f"{d_after}〜", f"第{q_num}問 CAST拡散用", body


async def sync_dynamic_hq_threads(
    event_guild: Optional[discord.Guild],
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
    event_guild: Optional[discord.Guild],
    hq_guild: discord.Guild,
    ss: gspread.Spreadsheet,
    ctx: dict,
    hq_ws: Optional[dict] = None,
):
    """
    ちょろりん放送の『📋サーバーテキスト置き場』『🐦xテキスト置き場』へ最新文面を一括出力・更新する。
    ※問題数確定・企画サーバー開設前の公募期間中（event_guild=None）でも実行でき、X公募文出力とWebhook整備が可能。
    """
    ctx = build_project_context(ss)
    if hq_ws is None:
        hq_ws = await ensure_hq_workspace(hq_guild, ss, ctx, create_if_missing=True)

    f_server: discord.ForumChannel = hq_ws["f_server_text"]
    f_x: discord.ForumChannel = hq_ws["f_x_text"]
    sym = ctx["symbol"]
    tl = ctx["title_label"]
    q_count = ctx["q_count"]

    def adapt_sheet_template_text(body_text: str) -> str:
        text = body_text.replace("テスト生徒ゲスト（@guest_sample）", ctx["guest_disp"])
        text = text.replace("テスト生徒ゲスト", ctx["guest_name"])
        text = text.replace("（@guest_sample）", f"（@{ctx['guest_x']}）" if ctx["guest_x"] else "")
        if q_count != 5:
            text = text.replace("全5問", f"全{q_count}問")
            text = text.replace("5つの現代物語", f"{q_count}つの現代物語")
            text = text.replace("現代声劇5作品", f"現代声劇{q_count}作品")
            text = text.replace("5作品を届けて", f"{q_count}作品を届けて")
            text = text.replace("参加クリエイターのみなさまによる5作品", f"参加クリエイターのみなさまによる{q_count}作品")
        return text

    # 1. 01_初期チャンネル案内文（常設10ch）
    static_texts = build_static_texts(ctx, event_guild)
    init_msgs = [
        f"{sym} **『{tl}』企画サーバー 常設10チャンネル初期案内文（全{q_count}問構成）**\n"
        f"各見出しの貼付先リンクを開き、直下のメッセージをコピーして主催アカウントから投稿してください。\n\n{COPY_TIP}"
    ]
    for idx, ch_name in enumerate(COPY_INITIAL_CHANNELS, start=1):
        target_ch = discord.utils.get(event_guild.text_channels, name=ch_name) if event_guild else None
        link_str = jump_url(event_guild, target_ch.id) if (event_guild and target_ch) else f"`#{ch_name}`"
        init_msgs.append(f"📌 **【{idx}/10】`#{ch_name}` 初期文** ｜ 貼付先：{link_str}")
        init_msgs.append(static_texts[ch_name])
    await sync_hq_template_thread(f_server, "01_初期チャンネル案内文", HQ_TH_INITIAL, init_msgs)

    # 2. 02_全体お知らせ（ANN_01 〜 ANN_10）
    s_text = ss.worksheet("定期文・X告知")
    t_rows = [pad_row(r, 5) for r in s_text.get_all_values()[1:]]
    ann_ch = discord.utils.get(event_guild.text_channels, name="全体お知らせ") if event_guild else None
    ann_link = jump_url(event_guild, ann_ch.id) if (event_guild and ann_ch) else "`#全体お知らせ`"

    ann_msgs = [
        f"{sym} **『{tl}』#全体お知らせ 定期アナウンス（全10通）**\n"
        f"貼付先：{ann_link}\n各見出しの直下のメッセージをコピーして投稿してください。\n\n{COPY_TIP}"
    ]
    for r in t_rows:
        tid, _, timing, title, body = r[0].strip(), r[1].strip(), r[2].strip(), r[3].strip(), r[4].strip()
        if tid.startswith("ANN_") and body:
            clean_body = adapt_sheet_template_text(body)
            ann_msgs.append(f"📌 **【{tid}】{title}**（送信目安：{timing}）｜ 貼付先：{ann_link}")
            ann_msgs.append(linkify_discord_channels(clean_body, event_guild))
    await sync_hq_template_thread(f_server, "02_全体お知らせ", HQ_TH_ANNOUNCE, ann_msgs)

    # 3. 05_本番前日_個人部屋お礼テンプレ（参加者全員分の個別完成メッセージ）
    prev_msgs = build_prev_day_messages(ss, ctx, event_guild)
    await sync_hq_template_thread(f_server, "05_本番前日", HQ_TH_PREV_DAY, prev_msgs)

    # 4. 06_当日タイムテーブル公開用（当日香盤表・作品情報まとめ・生徒役ゲスト名から自動生成）
    tt_msgs = build_timetable_public_messages(ss, ctx, event_guild)
    await sync_hq_template_thread(f_server, "06_当日タイムテーブル", HQ_TH_TIMETABLE, tt_msgs)

    # 5. 🐦xテキスト置き場（フェーズ別4スレッド：04は確定問題数1〜q_countに自動スケール）
    works_by_q, _, _ = parse_works_assignments(ss, q_count)
    x_map = {r[0].strip(): r for r in t_rows if r[0].strip().startswith("X_")}
    for th_prefix, th_title, id_list in build_hq_x_thread_groups(q_count):
        x_msgs = [
            f"{sym} **『{tl}』X（旧Twitter）告知ポスト：{th_title}**\n"
            f"各見出しの直下のメッセージをコピーしてXへ投稿してください。\n\n{COPY_TIP}"
        ]
        for xid in id_list:
            if xid in x_map:
                r = x_map[xid]
                x_msgs.append(f"📌 **【{xid}】{r[3].strip()}**（目安：{r[2].strip()}）")
                x_msgs.append(adapt_sheet_template_text(r[4].strip()))
            elif xid.startswith("X_11_Q"):
                q_num = int(xid.replace("X_11_Q", ""))
                timing, label, fb_body = build_fallback_x11_post(q_num, works_by_q.get(q_num, {}), ctx)
                x_msgs.append(f"📌 **【{xid}】{label}**（目安：{timing}）")
                x_msgs.append(fb_body)
        await sync_hq_template_thread(f_x, th_prefix, th_title, x_msgs)

    await log_to_server(
        event_guild,
        f"{sym} `export_texts_to_hq` 完了：ちょろりん放送『{tl}』（全{q_count}問設定）のテキスト置き場・X置き場を最新化しました。",
        hq_ops_ch=hq_ws["ops_ch"],
        notify_hq=True,
    )


async def run_setup_server(
    event_guild: discord.Guild,
    hq_guild: Optional[discord.Guild],
    ss: gspread.Spreadsheet,
    ctx: dict,
):
    """確定した問題数(q_count)に基づいて企画Discordサーバーとちょろりん放送テキスト置き場を一括構築する"""
    ctx = build_project_context(ss)
    sym = ctx["symbol"]
    q_count = ctx["q_count"]

    # 問題数が既存シート行数を超えている場合は自動で不足行を補完
    ensure_question_sheet_rows(ss, q_count)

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

    for tr in get_team_roles(q_count):
        await ensure_role(event_guild, tr, hoist=False)

    # 再構築時に確定問数を超える空の「〇問目」ロールが残っていれば安全に整理
    for r_obj in list(event_guild.roles):
        m_role = re.fullmatch(r"(\d+)問目", r_obj.name)
        if m_role and int(m_role.group(1)) > q_count and len(r_obj.members) == 0:
            try:
                await r_obj.delete()
            except discord.Forbidden:
                pass

    me = event_guild.me
    bot_ow = discord.PermissionOverwrite(
        view_channel=True, send_messages=True, manage_channels=True,
        manage_threads=True, create_public_threads=True, send_messages_in_threads=True,
        attach_files=True, read_message_history=True, manage_messages=True
    )

    await ensure_text_channel(
        event_guild, LOG_CHANNEL_NAME,
        overwrites={default_role: discord.PermissionOverwrite(view_channel=False), me: bot_ow},
        initial_text=f"{sym} Bot『スズリ』管理ログを初期化しました（確定問題数：全{q_count}問）。",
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

    # 1. 常設チャンネル（インフォ7ch・コミュ4ch）は空チャンネルとして作成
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

    # 2. 提出専用スペース（フォーラム3ch）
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
    for q in range(1, q_count + 1):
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

    # 問題数を減らして再実行した場合、未提出の余剰問完成音源スレッド(> q_count)を安全に削除
    for th in await get_all_threads(f_audio):
        m_th = re.match(r"^【(\d+)問目】", th.name)
        if m_th and int(m_th.group(1)) > q_count:
            if not await thread_has_human_messages(th):
                try:
                    await th.delete()
                except Exception:
                    pass

    # 3. ちょろりん放送（HQ）側の回別カテゴリー構築・Webhook登録・全コピペテキスト出力
    if hq_guild is not None:
        hq_ws = await ensure_hq_workspace(hq_guild, ss, ctx, create_if_missing=True)
        await run_export_texts_to_hq(event_guild, hq_guild, ss, ctx, hq_ws=hq_ws)
        await log_to_server(
            event_guild,
            f"{sym} `setup_server` 完了：企画鯖（全{q_count}問構成）の骨格構築 ＋ ちょろりん放送『{ctx['title_label']}』カテゴリー生成＆Webhook登録を完了しました。",
            hq_ops_ch=hq_ws["ops_ch"],
            notify_hq=True,
        )
    else:
        await log_to_server(
            event_guild,
            f"{sym} `setup_server` 完了（企画鯖・全{q_count}問構成のみ）：`設定・マスタ` の「ちょろりん放送サーバーID」が未入力のため、"
            f"ちょろりん放送側のカテゴリー生成はスキップしました。"
        )




# =============================================================================
# モード3: collect_submissions（提出回収 → 名簿登録＆#企画運営へ速報・重複行防止版）
# =============================================================================
def parse_field(text: str, patterns: List[str]) -> str:
    for pat in patterns:
        m = re.search(rf"(?:{pat})[^:\n：]*[：:]\s*(.+)", text, flags=re.IGNORECASE)
        if m:
            return m.group(1).strip()
    return ""


def has_bot_reaction(msg: discord.Message, emoji_char: str) -> bool:
    for react in getattr(msg, "reactions", []) or []:
        if str(react.emoji) == emoji_char and getattr(react, "me", False):
            return True
    return False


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
    by_discord_id: Dict[str, Tuple[int, List[str]]] = {}
    by_norm_name: Dict[str, Tuple[int, List[str]]] = {}
    used_rows = set()

    for idx, r in enumerate(roster_rows[1:], start=2):
        if r[10].strip():
            for mid in r[10].split(","):
                if mid.strip():
                    processed_msg_ids.add(mid.strip())
        if r[2].strip():
            used_rows.add(idx)
            by_norm_name[norm_person_exact(r[2])] = (idx, r)
            if r[5].strip().isdigit():
                by_discord_id[r[5].strip()] = (idx, r)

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
        if not thread or is_thread_closed_or_completed(thread):
            continue

        async for msg in thread.history(limit=100, oldest_first=True):
            if msg.id == thread.id or msg.author.bot:
                continue
            mid_str = str(msg.id)
            if mid_str in processed_msg_ids or has_bot_reaction(msg, "📥"):
                processed_msg_ids.add(mid_str)
                continue

            formal_name = parse_field(msg.content, ["正式名称", "活動名", "お名前", "名前"])
            if not formal_name:
                first_line = msg.content.strip().splitlines()[0].strip() if msg.content.strip() else ""
                if first_line and len(first_line) <= 30 and "http" not in first_line.lower():
                    formal_name = first_line
                else:
                    formal_name = msg.author.display_name

            x_id = parse_field(msg.content, ["X ID", "X_ID", "X", "Twitter"])
            spoon_id = parse_field(msg.content, ["Spoon ID", "Spoon_ID", "Spoon", "スプーン"])
            att_url = msg.attachments[0].url if msg.attachments else ""

            # 添付画像のみ追送された場合や同一人物の別役割提出を Discord_ID 優先で名寄せ
            author_id_str = str(msg.author.id)
            existing_entry = by_discord_id.get(author_id_str) or by_norm_name.get(norm_person_exact(formal_name))

            if existing_entry:
                row_idx, existing = existing_entry
                main_r = existing[0].strip() or role_name
                sub_tokens = [x.strip() for x in re.split(r"[・／/,，、]+", existing[1]) if x.strip() and x.strip() != "なし"]
                is_new_sub_role = False
                if role_name != main_r and role_name not in sub_tokens:
                    sub_tokens.append(role_name)
                    is_new_sub_role = True
                new_sub = ",".join(sub_tokens) if sub_tokens else "なし"

                new_formal = existing[2].strip() or formal_name
                if parse_field(msg.content, ["正式名称", "活動名", "お名前", "名前"]):
                    new_formal = formal_name
                new_spoon = spoon_id or existing[3].strip()
                new_x = x_id or existing[4].strip()
                new_discord_id = existing[5].strip() or author_id_str
                new_icon = existing[8].strip() if "drive.google.com" in existing[8] else (att_url or existing[8].strip())
                merged_mids = ",".join(dict.fromkeys([m for m in f"{existing[10]},{mid_str}".split(",") if m.strip()]))

                is_complete = bool(new_formal and new_x and new_spoon and new_icon)
                if is_new_sub_role:
                    new_checked = False
                    new_bot_status = "兼任確認待ち"
                    label_note = f"{new_formal}（兼任:{role_name}）"
                else:
                    was_checked = existing[6].strip().upper() == "TRUE"
                    new_checked = was_checked
                    if was_checked and existing[7].strip() in ("挨拶出力済", "仮挨拶出力済"):
                        new_bot_status = existing[7].strip()
                    else:
                        new_bot_status = "確認待ち" if is_complete else "不足あり（要確認）"
                    label_note = f"{new_formal}（情報更新:{role_name}）"

                updated_row = [
                    main_r, new_sub, new_formal, new_spoon, new_x, new_discord_id,
                    new_checked, new_bot_status, new_icon, existing[9].strip(), merged_mids,
                ]
                s_roster.update(
                    range_name=f"A{row_idx}:K{row_idx}",
                    values=[updated_row],
                    value_input_option="USER_ENTERED",
                )
                str_row = [str(x) for x in updated_row]
                by_discord_id[new_discord_id] = (row_idx, str_row)
                by_norm_name[norm_person_exact(new_formal)] = (row_idx, str_row)
                collected_names.append(label_note)
            else:
                is_complete = bool(formal_name and x_id and spoon_id and att_url)
                initial_status = "確認待ち" if is_complete else "不足あり（要確認）"
                target_row = next_empty_row()
                new_row = [
                    role_name, "なし", formal_name, spoon_id, x_id, author_id_str,
                    False, initial_status, att_url, "", mid_str,
                ]
                s_roster.update(
                    range_name=f"A{target_row}:K{target_row}",
                    values=[new_row],
                    value_input_option="USER_ENTERED",
                )
                str_row = [str(x) for x in new_row]
                by_discord_id[author_id_str] = (target_row, str_row)
                by_norm_name[norm_person_exact(formal_name)] = (target_row, str_row)
                flag = "" if is_complete else " ⚠️項目不足"
                collected_names.append(f"{formal_name}（{role_name}{flag}）")

            processed_msg_ids.add(mid_str)
            try:
                if thread.archived and not thread.locked:
                    await thread.edit(archived=False)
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
    mids = [x.strip() for x in msg_id_str.split(",") if x.strip().isdigit()]
    if not mids:
        return None
    all_ths = await get_all_threads(f_onboard)
    for cand_id in reversed(mids):
        target_id = int(cand_id)
        for th in all_ths:
            try:
                msg = await th.fetch_message(target_id)
                if msg.attachments:
                    return msg
            except Exception:
                continue
    # 添付なしでも最新メッセージを返す
    target_id = int(mids[-1])
    for th in all_ths:
        try:
            return await th.fetch_message(target_id)
        except Exception:
            continue
    return None


async def resolve_existing_personal_room(
    event_guild: discord.Guild,
    existing_room_id: str,
    formal_name: str,
    member: Optional[discord.Member],
) -> Optional[discord.TextChannel]:
    """キャッシュ漏れによる個人部屋二重作成を防ぐため、ID fetch と既存個人部屋スキャンの両方で照合する"""
    if existing_room_id.isdigit():
        ch = event_guild.get_channel(int(existing_room_id))
        if isinstance(ch, discord.TextChannel):
            return ch
        try:
            fetched = await event_guild.fetch_channel(int(existing_room_id))
            if isinstance(fetched, discord.TextChannel):
                return fetched
        except Exception:
            pass

    ch_slug = re.sub(r"\s+", "-", formal_name.lower())[:90]
    for cat in event_guild.categories:
        if cat.name in PERSONAL_CAT_MAP.values():
            for ch in cat.text_channels:
                if member and member in ch.overwrites:
                    return ch
                if ch_slug and ch.name == ch_slug:
                    return ch
    return None


async def run_onboard_verified(
    event_guild: discord.Guild,
    hq_ws: Optional[dict],
    ss: gspread.Spreadsheet,
    ctx: dict,
):
    sym = ctx["symbol"]
    q_count = ctx["q_count"]
    f_onboard = discord.utils.get(event_guild.forums, name=FORUM_ONBOARDING)
    s_roster = ss.worksheet("参加者名簿")
    s_works = ss.worksheet("作品情報まとめ")

    roster_rows = [pad_row(r, 11) for r in s_roster.get_all_values()]
    work_rows = read_works_rows(s_works, q_count)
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
                except Exception:
                    member = None

        for r_name in [main_role] + sub_roles:
            if r_name in PERSONAL_CAT_MAP:
                role_obj = await ensure_role(event_guild, r_name, hoist=True)
                if member:
                    try:
                        await member.add_roles(role_obj)
                    except discord.Forbidden:
                        pass

        new_icon_url = existing_icon
        src_msg = await find_submission_message(f_onboard, msg_ids_str)
        if src_msg:
            if src_msg.attachments and "drive.google.com" not in existing_icon:
                att = src_msg.attachments[0]
                att_bytes = await att.read()
                safe_name = re.sub(r'[\\/:*?"<>|]', "_", f"{formal_name}_{att.filename}")
                drive_url = upload_icon_via_gas(att_bytes, safe_name, att.content_type or "image/png", main_role)
                if drive_url:
                    new_icon_url = drive_url
            try:
                if not has_bot_reaction(src_msg, "✅"):
                    await src_msg.add_reaction("✅")
            except Exception:
                pass

        # 運営・主催専任の場合は個人部屋作成をスキップ
        if main_role in ("運営", "主催") and not any(sr in PERSONAL_CAT_MAP for sr in sub_roles):
            s_roster.update(
                range_name=f"H{row_idx}:I{row_idx}",
                values=[["挨拶出力済", new_icon_url]],
                value_input_option="USER_ENTERED",
            )
            onboarded_names.append(f"{formal_name}（{main_role}）")
            continue

        p_ch = await resolve_existing_personal_room(event_guild, existing_room_id, formal_name, member)
        writer_works = [
            w for w in work_rows
            if any(norm_person_exact(wn) == norm_person_exact(formal_name) or norm_person_base(wn) == norm_person_base(formal_name) for wn in split_cell_names(w[2]))
        ]

        room_was_missing = p_ch is None
        if p_ch is None:
            cat_Key = main_role if main_role in PERSONAL_CAT_MAP else next((sr for sr in sub_roles if sr in PERSONAL_CAT_MAP), ROLE_ACTOR)
            cat_name = PERSONAL_CAT_MAP.get(cat_Key, PERSONAL_CAT_MAP[ROLE_ACTOR])
            cat_ow = {
                event_guild.default_role: discord.PermissionOverwrite(view_channel=False),
                event_guild.me: discord.PermissionOverwrite(
                    view_channel=True, send_messages=True, manage_channels=True, read_message_history=True
                ),
            }
            p_cat = await ensure_category(event_guild, cat_name, cat_ow)

            ch_slug = re.sub(r"\s+", "-", formal_name.lower())[:90] or f"room-{row_idx}"
            room_ow = dict(cat_ow)
            if member:
                room_ow[member] = discord.PermissionOverwrite(
                    view_channel=True, send_messages=True, attach_files=True, embed_links=True, read_message_history=True
                )
            p_ch = await ensure_text_channel(event_guild, ch_slug, category=p_cat, overwrites=room_ow, strict_category=True)

        # メンバー権限が未付与だった場合は確実に付与
        if member and p_ch and member not in p_ch.overwrites:
            try:
                await p_ch.set_permissions(
                    member,
                    view_channel=True, send_messages=True, attach_files=True, embed_links=True, read_message_history=True,
                )
            except Exception:
                pass

        if room_was_missing and p_ch is not None:
            mention_str = member.mention if member else (f"<@{discord_id_str}>" if discord_id_str.isdigit() else "")
            greeting = build_personal_greeting(main_role, formal_name, mention_str, ctx, event_guild, writer_works)
            dedup_prefix = f"📌 【{main_role}】**{formal_name}** さん"
            header = f"{dedup_prefix} 個人部屋初回挨拶 ｜ 貼付先：{jump_url(event_guild, p_ch.id)}"
            await append_hq_copy_pair(
                hq_ws, "f_server_text", HQ_TH_PERSONAL, header, greeting, event_guild, dedup_key=dedup_prefix
            )

        is_writer = (main_role == ROLE_WRITER or ROLE_WRITER in sub_roles)
        has_all_writer_docs = bool(writer_works and all(w[11].strip() for w in writer_works))
        new_status = "挨拶出力済" if (not is_writer or has_all_writer_docs) else "仮挨拶出力済"

        s_roster.update(
            range_name=f"H{row_idx}:J{row_idx}",
            values=[[new_status, new_icon_url, str(p_ch.id) if p_ch else existing_room_id]],
            value_input_option="USER_ENTERED",
        )
        onboarded_names.append(f"{formal_name}（{main_role}）")

    hq_ops = hq_ws["ops_ch"] if hq_ws else None
    if onboarded_names:
        await sync_dynamic_hq_threads(event_guild, hq_ws, ss)
        await log_to_server(
            event_guild,
            f"✅ 確認済メンバー **{len(onboarded_names)}名** のロール・個人部屋を反映し、`{HQ_TH_PERSONAL}`・`{HQ_TH_PREV_DAY}`・`{HQ_TH_TIMETABLE}` を更新しました：{', '.join(onboarded_names)}",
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
    q_count = ctx["q_count"]
    f_script = discord.utils.get(event_guild.forums, name=FORUM_SCRIPT)
    if not f_script:
        raise RuntimeError(f"`{FORUM_SCRIPT}` が見つかりません。先に `1. サーバー初期構築` を実行してください。")

    ensure_question_sheet_rows(ss, q_count)
    s_roster = ss.worksheet("参加者名簿")
    s_works = ss.worksheet("作品情報まとめ")

    roster = [pad_row(r, 11) for r in s_roster.get_all_values()]
    work_rows = read_works_rows(s_works, q_count)
    all_script_threads = await get_all_threads(f_script)
    existing_by_id = {str(t.id): t for t in all_script_threads}

    script_copy_tmpl = (
        "作品タイトル：\n"
        "想定上演尺：\n"
        "登場人物一覧：\n"
        "演者・編集師への申し送り："
    )

    created_or_updated = 0
    protected_count = 0

    for i, w in enumerate(work_rows):
        row_num = i + 2
        q_no = str(w[0]).strip() or str(i + 1)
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
            f"執筆が完了しましたら、**{ctx['d_script_end']}** までに下のテンプレートをコピーして作品情報をご提出ください。\n\n"
            f"▼ 提出テンプレート"
        )
        intro_text = linkify_discord_channels(raw_intro, event_guild)

        target_th = existing_by_id.get(saved_th_id) if saved_th_id else None
        if target_th is None:
            target_th = next((t for t in all_script_threads if t.name == full_title or t.name.startswith(title_prefix)), None)

        if target_th is not None:
            if is_thread_closed_or_completed(target_th) or await thread_has_human_messages(target_th):
                protected_count += 1
                # 提出コメント保護のためスレッド削除・再作成はせず、案内文のDocs URL変更のみ安全に同期
                if not getattr(target_th, "locked", False):
                    try:
                        starter = await target_th.fetch_message(target_th.id)
                        if starter.author == event_guild.me and starter.content != intro_text[:1990]:
                            if target_th.archived:
                                await target_th.edit(archived=False)
                            await starter.edit(content=intro_text[:1990])
                    except Exception:
                        pass
            else:
                target_th = await ensure_forum_thread(
                    f_script, title_prefix, full_title, intro_text,
                    copy_template=script_copy_tmpl, update_existing_initial=True,
                )
                created_or_updated += 1
        else:
            target_th = await ensure_forum_thread(
                f_script, title_prefix, full_title, intro_text,
                copy_template=script_copy_tmpl, update_existing_initial=True,
            )
            created_or_updated += 1

        if str(target_th.id) != saved_th_id:
            s_works.update_cell(row_num, 16, str(target_th.id))
            w[15] = str(target_th.id)

    # 問数縮小時に未投稿の余剰問台本スレッド(> q_count)があれば安全に削除
    for th in all_script_threads:
        m_th = re.match(r"^【(\d+)問目】", th.name)
        if m_th and int(m_th.group(1)) > q_count:
            if not is_thread_closed_or_completed(th) and not await thread_has_human_messages(th):
                try:
                    await th.delete()
                except Exception:
                    pass

    # 「仮挨拶出力済」だった台本師にDocsと提出スレッドが揃ったら、本挨拶（執筆条件入り）をHQへ出力・上書き更新
    upgraded_writers = []
    for r_idx, r in enumerate(roster[1:], start=2):
        formal_name = r[2].strip()
        bot_status = r[7].strip()
        if not formal_name or bot_status != "仮挨拶出力済":
            continue

        writer_works = [
            w for w in work_rows
            if any(norm_person_exact(wn) == norm_person_exact(formal_name) or norm_person_base(wn) == norm_person_base(formal_name) for wn in split_cell_names(w[2]))
        ]
        if not writer_works or not all(w[11].strip() for w in writer_works):
            continue

        room_id_str = r[9].strip()
        discord_id_str = r[5].strip()
        mention_str = f"<@{discord_id_str}>" if discord_id_str.isdigit() else ""
        room_link = jump_url(event_guild, int(room_id_str)) if room_id_str.isdigit() else "（個人部屋）"

        greeting = build_personal_greeting(ROLE_WRITER, formal_name, mention_str, ctx, event_guild, writer_works)
        dedup_prefix = f"📌 【{ROLE_WRITER}】**{formal_name}** さん"
        header = f"{dedup_prefix} 個人部屋初回挨拶（専用Docs・提出スレッド反映済） ｜ 貼付先：{room_link}"
        await append_hq_copy_pair(
            hq_ws, "f_server_text", HQ_TH_PERSONAL, header, greeting, event_guild, dedup_key=dedup_prefix
        )
        s_roster.update_cell(r_idx, 8, "挨拶出力済")
        upgraded_writers.append(formal_name)

    hq_ops = hq_ws["ops_ch"] if hq_ws else None
    extra_msg = f" ／ 台本師本挨拶更新: {', '.join(upgraded_writers)}" if upgraded_writers else ""
    await log_to_server(
        event_guild,
        f"📖 `setup_script_threads` 完了：台本スレッド整備 {created_or_updated}件（提出済保護 {protected_count}件）{extra_msg}",
        hq_ops_ch=hq_ops,
        notify_hq=bool(created_or_updated or upgraded_writers),
    )


# =============================================================================
# モード6: sync_submissions（台本・完成音源の提出同期 ＆ フォーラム終了判定・重複通知防止）
# =============================================================================
URL_REGEX = re.compile(r"https?://[^\s<>()\"']+")


def extract_script_submission(msg_content: str) -> Optional[dict]:
    """
    台本スレッド内の通常雑談・質問コメントを完成提出と誤判定しないよう、
    テンプレート項目または明確な完成提出キーワードが含まれる投稿のみを抽出する。
    """
    text = str(msg_content or "").strip()
    if not text:
        return None

    title = parse_field(text, ["作品タイトル", "扱う言葉", "タイトル", "題材"])
    dur_raw = parse_field(text, ["想定上演尺", "想定尺", "上演尺", "目安尺"])
    chars = parse_field(text, ["登場人物一覧", "登場人物", "キャラクター", "配役"])
    note = parse_field(text, ["演者・編集師への申し送り", "申し送り", "備考", "演出メモ"])

    if not any([title, dur_raw, chars, note]):
        return None

    dur_num = ""
    if dur_raw:
        m_num = re.search(r"(\d+(?:\.\d+)?)", dur_raw.translate(FW_DIGITS_MAP))
        dur_num = m_num.group(1) if m_num else dur_raw

    memo_parts = []
    if chars:
        memo_parts.append(f"登場人物: {chars}")
    if note:
        memo_parts.append(f"申し送り: {note}")

    return {
        "title": title,
        "duration": dur_num,
        "memo": " ／ ".join(memo_parts),
    }


def extract_audio_submission(msg: discord.Message) -> Optional[dict]:
    """
    完成音源スレッド内の連絡コメントを誤判定しないよう、
    有効な外部共有URL（ギガワタス等）または音声ファイル添付が存在する投稿のみを抽出する。
    """
    text = str(msg.content or "").strip()
    url_field = parse_field(text, ["ギガワタスURL", "音源URL", "完成音源URL", "ダウンロードURL", "URL"])
    urls = URL_REGEX.findall(url_field) if url_field else URL_REGEX.findall(text)
    audio_url = urls[0] if urls else ""

    if not audio_url and msg.attachments:
        for att in msg.attachments:
            ct = (att.content_type or "").lower()
            fn = att.filename.lower()
            if ct.startswith("audio/") or fn.endswith((".wav", ".mp3", ".m4a", ".flac", ".ogg", ".zip")):
                audio_url = att.url
                break

    if not audio_url:
        return None

    title = parse_field(text, ["作品タイトル", "タイトル"])
    dur = parse_field(text, ["再生時間", "尺", "上演時間", "時間"])
    return {
        "url": audio_url,
        "title": title,
        "duration": dur,
    }


async def run_sync_submissions(
    event_guild: discord.Guild,
    hq_ws: Optional[dict],
    ss: gspread.Spreadsheet,
    ctx: dict,
):
    sym = ctx["symbol"]
    q_count = ctx["q_count"]
    ensure_question_sheet_rows(ss, q_count)

    s_works = ss.worksheet("作品情報まとめ")
    s_prog = ss.worksheet("チーム進行表")
    work_rows = read_works_rows(s_works, q_count)
    prog_rows = read_prog_rows(s_prog, q_count)

    f_script = discord.utils.get(event_guild.forums, name=FORUM_SCRIPT)
    f_audio = discord.utils.get(event_guild.forums, name=FORUM_AUDIO)

    script_threads = await get_all_threads(f_script) if f_script else []
    audio_threads = await get_all_threads(f_audio) if f_audio else []
    script_by_id = {str(t.id): t for t in script_threads}

    synced_scripts = []
    synced_audios = []

    for i in range(q_count):
        row_num = i + 2
        w = work_rows[i]
        p = prog_rows[i]
        q_no = str(w[0]).strip() or str(i + 1)
        prefix = f"【{q_no}問目】"

        # --- 1) 台本提出の同期 ---
        saved_th_id = w[15].strip()
        s_th = script_by_id.get(saved_th_id) if saved_th_id else None
        if s_th is None:
            s_th = next((t for t in script_threads if t.name.startswith(prefix)), None)

        if s_th is not None and not is_thread_closed_or_completed(s_th):
            if str(s_th.id) != saved_th_id:
                s_works.update_cell(row_num, 16, str(s_th.id))
                w[15] = str(s_th.id)

            latest_script_msg = None
            latest_script_data = None
            async for m in s_th.history(limit=100, oldest_first=True):
                if m.id == s_th.id or m.author.bot:
                    continue
                parsed = extract_script_submission(m.content)
                if parsed:
                    latest_script_msg = m
                    latest_script_data = parsed

            if latest_script_msg and latest_script_data:
                already_marked = has_bot_reaction(latest_script_msg, "✅")
                already_in_sheet = (p[8].strip() == "提出済")
                new_title = latest_script_data["title"] or w[8].strip()
                new_dur = latest_script_data["duration"] or str(w[9]).strip()
                new_memo = latest_script_data["memo"] or w[10].strip()

                data_changed = (
                    (latest_script_data["title"] and latest_script_data["title"] != w[8].strip())
                    or (latest_script_data["duration"] and str(latest_script_data["duration"]) != str(w[9]).strip())
                    or (latest_script_data["memo"] and latest_script_data["memo"] != w[10].strip())
                )

                if not (already_marked and already_in_sheet and not data_changed):
                    s_works.update(
                        range_name=f"I{row_num}:K{row_num}",
                        values=[[new_title, new_dur, new_memo]],
                        value_input_option="USER_ENTERED",
                    )
                    s_prog.update_cell(row_num, 9, "提出済")
                    w[8], w[9], w[10] = new_title, new_dur, new_memo
                    p[8] = "提出済"

                    try:
                        if s_th.archived and not s_th.locked:
                            await s_th.edit(archived=False)
                        if not already_marked:
                            await latest_script_msg.add_reaction("✅")
                        await apply_forum_tag_if_exists(s_th, ("提出済", "確認待ち", "完了"))
                    except Exception:
                        pass
                    synced_scripts.append(f"【{q_no}問目】{new_title or '（タイトル未記入）'}")

        # --- 2) 完成音源提出の同期 ---
        a_th = next((t for t in audio_threads if t.name.startswith(prefix)), None)
        if a_th is not None:
            lufs_status = p[14].strip()  # 未確認 / 確認済 / 要修正
            # LUFS確認済 または ロック・完了タグ付与済みスレッドは原則終了扱い（ただし要修正後の再提出は拾う）
            thread_closed = is_thread_closed_or_completed(a_th)
            if not thread_closed:
                latest_audio_msg = None
                latest_audio_data = None
                async for m in a_th.history(limit=100, oldest_first=True):
                    if m.id == a_th.id or m.author.bot:
                        continue
                    parsed_a = extract_audio_submission(m)
                    if parsed_a:
                        latest_audio_msg = m
                        latest_audio_data = parsed_a

                if latest_audio_msg and latest_audio_data:
                    already_marked_a = has_bot_reaction(latest_audio_msg, "✅")
                    url_same = (latest_audio_data["url"] == w[12].strip())
                    dur_same = (not latest_audio_data["duration"] or latest_audio_data["duration"] == w[13].strip())

                    # LUFS確認済かつ同じ投稿なら終了済みとして一切再通知・再更新しない
                    if lufs_status == "確認済" and (already_marked_a or url_same):
                        await apply_forum_tag_if_exists(a_th, ("確認済", "納品完了", "完了"))
                    elif not (already_marked_a and url_same and dur_same):
                        new_url = latest_audio_data["url"]
                        new_adur = latest_audio_data["duration"] or w[13].strip()
                        s_works.update(
                            range_name=f"M{row_num}:N{row_num}",
                            values=[[new_url, new_adur]],
                            value_input_option="USER_ENTERED",
                        )
                        if latest_audio_data["title"] and not w[8].strip():
                            s_works.update_cell(row_num, 9, latest_audio_data["title"])
                            w[8] = latest_audio_data["title"]
                        # 「要修正」から再提出された場合は「未確認」へ戻して主催へ再検収を知らせる
                        if lufs_status == "要修正":
                            s_prog.update_cell(row_num, 15, "未確認")
                            p[14] = "未確認"
                        w[12], w[13] = new_url, new_adur

                        try:
                            if a_th.archived and not a_th.locked:
                                await a_th.edit(archived=False)
                            if not already_marked_a:
                                await latest_audio_msg.add_reaction("✅")
                            await apply_forum_tag_if_exists(a_th, ("確認待ち", "提出済"))
                        except Exception:
                            pass
                        synced_audios.append(f"【{q_no}問目】{w[8] or '完成音源'}")

    hq_ops = hq_ws["ops_ch"] if hq_ws else None
    if synced_scripts or synced_audios:
        await sync_dynamic_hq_threads(event_guild, hq_ws, ss)
        parts = []
        if synced_scripts:
            parts.append(f"📖 台本提出同期（{len(synced_scripts)}件）：{', '.join(synced_scripts)}")
        if synced_audios:
            parts.append(f"🎧 完成音源提出同期（{len(synced_audios)}件）：{', '.join(synced_audios)}")
        await log_to_server(
            event_guild,
            "\n".join(parts),
            hq_ops_ch=hq_ops,
            notify_hq=True,
        )
    else:
        await log_to_server(event_guild, f"{sym} `sync_submissions` 完了：新規の台本・完成音源提出はありませんでした。")


# =============================================================================
# モード7: setup_team_room（チーム部屋の順次公開・ロール付与・HQ挨拶出力）
# =============================================================================
TEAM_CH_MEETING = "打ち合わせ"
TEAM_CH_SCRIPT = "台本"
TEAM_FORUM_AUDIO_SHARE = "収録・編集音源共有"
TEAM_VC_READING = "読み合わせ"
TEAM_CH_CAST_COPY = "cast投稿コピペ用"


def resolve_member_discord_ids(names: List[str], roster_rows: List[List[str]]) -> Dict[str, str]:
    """正式名称リストから参加者名簿の Discord_ID マップを解決する"""
    exact_map: Dict[str, str] = {}
    base_map: Dict[str, str] = {}
    for r in roster_rows[1:]:
        row = pad_row(r, 11)
        nm = row[2].strip()
        did = row[5].strip()
        if nm and did.isdigit():
            exact_map[norm_person_exact(nm)] = did
            base_map[norm_person_base(nm)] = did

    resolved: Dict[str, str] = {}
    for nm in names:
        did = exact_map.get(norm_person_exact(nm)) or base_map.get(norm_person_base(nm)) or ""
        if did:
            resolved[nm] = did
    return resolved


async def position_team_category_above_personal(event_guild: discord.Guild, team_cat: discord.CategoryChannel):
    """チームカテゴリーが個人部屋カテゴリーより上に並ぶよう安全に整列する"""
    personal_cats = [c for c in event_guild.categories if c.name in PERSONAL_CAT_MAP.values()]
    if not personal_cats:
        return
    min_personal_pos = min(c.position for c in personal_cats)
    if team_cat.position > min_personal_pos:
        try:
            await team_cat.edit(position=max(0, min_personal_pos))
        except Exception:
            pass


async def run_setup_team_room(
    event_guild: discord.Guild,
    hq_ws: Optional[dict],
    ss: gspread.Spreadsheet,
    ctx: dict,
    target_question: str = "ready",
):
    sym = ctx["symbol"]
    tl = ctx["title_label"]
    q_count = ctx["q_count"]
    ensure_question_sheet_rows(ss, q_count)

    s_works = ss.worksheet("作品情報まとめ")
    s_prog = ss.worksheet("チーム進行表")
    s_roster = ss.worksheet("参加者名簿")

    work_rows = read_works_rows(s_works, q_count)
    prog_rows = read_prog_rows(s_prog, q_count)
    roster_rows = [pad_row(r, 11) for r in s_roster.get_all_values()]

    tq = str(target_question or "ready").strip().lower().translate(FW_DIGITS_MAP)
    target_indices: List[int] = []

    if tq.isdigit():
        q_num = int(tq)
        if 1 <= q_num <= q_count:
            target_indices = [q_num - 1]
        else:
            raise RuntimeError(f"指定された問番 ({q_num}) が現在の全問数 (1〜{q_count}) の範囲外です。")
    elif tq == "all":
        target_indices = list(range(q_count))
    else:
        # "ready": 台本完成=="提出済" かつ 台本師・演者1名以上・編集師 が入力済の未公開（または更新対象）チーム
        for idx in range(q_count):
            w = work_rows[idx]
            p = prog_rows[idx]
            has_writer = bool(w[2].strip())
            has_actor = any(w[c].strip() for c in (3, 4, 5, 6))
            has_editor = bool(w[7].strip())
            script_ready = (p[8].strip() == "提出済")
            already_open = (p[9].strip() == "公開済" and w[16].strip().isdigit())
            if has_writer and has_actor and has_editor and script_ready and not already_open:
                target_indices.append(idx)

    if not target_indices:
        await log_to_server(
            event_guild,
            f"{sym} `setup_team_room ({target_question})`：現在新規公開条件を満たすチームはありませんでした。",
        )
        return

    default_role = event_guild.default_role
    r_guest = discord.utils.get(event_guild.roles, name=ROLE_GUEST)
    r_staff = discord.utils.get(event_guild.roles, name="運営")
    me = event_guild.me
    bot_ow = discord.PermissionOverwrite(
        view_channel=True, send_messages=True, manage_channels=True,
        manage_threads=True, create_public_threads=True, send_messages_in_threads=True,
        attach_files=True, embed_links=True, read_message_history=True, manage_messages=True,
        connect=True, speak=True,
    )

    opened_labels = []

    for idx in target_indices:
        row_num = idx + 2
        w = work_rows[idx]
        p = prog_rows[idx]
        q_no = int(str(w[0]).strip().translate(FW_DIGITS_MAP) or (idx + 1))

        writers = split_cell_names(w[2])
        actors = []
        for c_idx in (3, 4, 5, 6):
            for an in split_cell_names(w[c_idx]):
                if an not in actors:
                    actors.append(an)
        editors = split_cell_names(w[7])
        managers = [mn for mn in split_cell_names(w[1]) if mn and mn not in ("台本師主導", "未定")]

        all_team_names = list(dict.fromkeys(writers + actors + editors + managers))
        if not all_team_names and tq == "all":
            continue

        team_role_name = f"{q_no}問目"
        team_role = await ensure_role(event_guild, team_role_name, hoist=False)

        # メンバーへのチームロール付与
        did_map = resolve_member_discord_ids(all_team_names, roster_rows)
        for person_name, did_str in did_map.items():
            member = event_guild.get_member(int(did_str))
            if member is None:
                try:
                    member = await event_guild.fetch_member(int(did_str))
                except Exception:
                    member = None
            if member and team_role not in member.roles:
                try:
                    await member.add_roles(team_role)
                except discord.Forbidden:
                    pass

        cat_ow = {
            default_role: discord.PermissionOverwrite(view_channel=False, connect=False),
            team_role: discord.PermissionOverwrite(
                view_channel=True, send_messages=True, create_public_threads=True,
                send_messages_in_threads=True, attach_files=True, embed_links=True,
                read_message_history=True, add_reactions=True, connect=True, speak=True,
            ),
            me: bot_ow,
        }
        if r_guest:
            cat_ow[r_guest] = discord.PermissionOverwrite(view_channel=False, connect=False)
        if r_staff:
            cat_ow[r_staff] = discord.PermissionOverwrite(
                view_channel=True, send_messages=True, send_messages_in_threads=True,
                attach_files=True, read_message_history=True, connect=True, speak=True,
            )

        cat_name = f"【{q_no}問目】"
        saved_cat_id = w[16].strip()
        team_cat = event_guild.get_channel(int(saved_cat_id)) if saved_cat_id.isdigit() else None
        if not isinstance(team_cat, discord.CategoryChannel):
            team_cat = await ensure_category(event_guild, cat_name, cat_ow)
        else:
            await team_cat.edit(name=cat_name, overwrites=cat_ow)

        await position_team_category_above_personal(event_guild, team_cat)

        title_disp = w[8].strip() or f"第{q_no}問作品"
        doc_url = w[11].strip() or "（専用Googleドキュメント準備中）"
        est_min = str(w[9]).strip() or "4〜6"
        script_memo = w[10].strip()

        # 1) #打ち合わせ
        ch_meeting = await ensure_text_channel(
            event_guild, TEAM_CH_MEETING, category=team_cat, overwrites=cat_ow, strict_category=True
        )

        # 2) #台本（Bot初期案内はインプレース更新で重複防止）
        script_post = (
            f"# {sym} 【{q_no}問目】『{title_disp}』台本・作品情報\n\n"
            f"- **台本**：{' ／ '.join(writers) or '―'}\n"
            f"- **演者**：{' ／ '.join(actors) or '―'}\n"
            f"- **編集**：{' ／ '.join(editors) or '―'}\n"
            f"- **想定尺目安**：約{est_min}分\n"
            + (f"- **登場人物・申し送り**：{script_memo}\n" if script_memo else "")
            + f"\n▼ **本編台本Googleドキュメント**\n{doc_url}"
        )
        await ensure_text_channel(
            event_guild, TEAM_CH_SCRIPT, category=team_cat, overwrites=cat_ow,
            initial_text=script_post, update_existing_initial=True, strict_category=True,
        )

        # 3) 収録・編集音源共有フォーラム（収録音源提出 ／ 仮組音源共有 の2スレッド）
        f_team_audio = await ensure_forum_channel(
            event_guild, TEAM_FORUM_AUDIO_SHARE, team_cat, overwrites=cat_ow,
            topic=f"【{q_no}問目】収録データおよび仮組音源の共有フォーラム（ギガワタス保持期間60日・パスなし）",
            strict_category=True,
        )
        await ensure_forum_thread(
            f_team_audio,
            "01_収録音源提出",
            "01_収録音源提出（演者→編集師）",
            f"{sym} **演者のみなさまの収録音源提出スレッド**です。\n"
            f"収録データは**ギガワタス（保持期間60日・パスワードなし）**でアップロードし、こちらへURLをご共有ください！",
        )
        await ensure_forum_thread(
            f_team_audio,
            "02_仮組音源共有",
            "02_仮組音源共有・確認（編集師⇔チーム）",
            f"{sym} **仮組音源・確認用スレッド**です。\n"
            f"最終完成した完パケ音源（LUFS調整前または調整後）は、提出専用スペースの `{FORUM_AUDIO}` 内【{q_no}問目】スレッドへもご提出をお願いいたします（最終締切：**{ctx['d_audio_end']}**）。",
        )

        # 4) 🔊読み合わせ VC
        vc = discord.utils.get(team_cat.voice_channels, name=TEAM_VC_READING)
        if vc is None:
            await event_guild.create_voice_channel(name=TEAM_VC_READING, category=team_cat, overwrites=cat_ow)
        else:
            await vc.edit(overwrites=cat_ow)

        # 5) #cast投稿コピペ用（すでに解禁済なら公開維持、未解禁なら終演後まで非公開）
        is_cast_unlocked = (p[15].strip() == "解禁済")
        cast_ow = {
            default_role: discord.PermissionOverwrite(view_channel=False),
            team_role: discord.PermissionOverwrite(
                view_channel=is_cast_unlocked,
                send_messages=False,
                read_message_history=True,
                add_reactions=True,
            ),
            me: bot_ow,
        }
        if r_guest:
            cast_ow[r_guest] = discord.PermissionOverwrite(view_channel=False)
        if r_staff:
            cast_ow[r_staff] = discord.PermissionOverwrite(
                view_channel=True, send_messages=True, read_message_history=True
            )
        ch_cast = await ensure_text_channel(
            event_guild, TEAM_CH_CAST_COPY, category=team_cat, overwrites=cast_ow, strict_category=True
        )

        # シートへチームカテゴリーID(Q列)・CASTコピペCH_ID(R列)を記録（これによりチーム進行表J列の数式が自動で「公開済」になる）
        s_works.update(
            range_name=f"Q{row_num}:R{row_num}",
            values=[[str(team_cat.id), str(ch_cast.id)]],
            value_input_option="USER_ENTERED",
        )
        w[16], w[17] = str(team_cat.id), str(ch_cast.id)
        p[9] = "公開済"

        # HQ 04_チーム公開_打ち合わせ挨拶 へ主催コピペ用挨拶文を出力（重複防止キー付き）
        def fmt_member_with_mention(nm: str) -> str:
            d = did_map.get(nm)
            return f"{nm}さん（<@{d}>）" if d else f"{nm}さん"

        writer_disp = " ／ ".join(fmt_member_with_mention(x) for x in writers) or "―"
        actor_disp = " ／ ".join(fmt_member_with_mention(x) for x in actors) or "―"
        editor_disp = " ／ ".join(fmt_member_with_mention(x) for x in editors) or "―"
        lead_writer = writers[0] if writers else "台本師"

        raw_team_greeting = (
            f"{team_role.mention}\n"
            f"【{q_no}問目】チームのみなさま、お待たせいたしました！『{tl}』第{q_no}問の制作部屋を公開いたしました。\n\n"
            f"■ 【{q_no}問目】『{title_disp}』チームメンバー\n"
            f"- 台本（進行）：{writer_disp}\n"
            f"- 演者：{actor_disp}\n"
            f"- 編集：{editor_disp}\n\n"
            f"■ チャンネルのご案内と今後の進め方\n"
            f"- 本編台本は #台本 にGoogleドキュメントを設置しております。\n"
            f"- 収録データや仮組のやり取りには 収録・編集音源共有 フォーラム、通話には 🔊読み合わせ VCをご自由にご活用ください（ギガワタス保持期間60日ルール）。\n"
            f"- 本企画は**台本師の{lead_writer}さん主導**でのチーム進行となります。まずは皆さまの簡単なご挨拶と、読み合わせ（任意）・収録スケジュールのすり合わせをよろしくお願いいたします！\n\n"
            f"完成音源の最終提出締切は **{ctx['d_audio_end']}**（{FORUM_AUDIO} の【{q_no}問目】スレッドへ提出）です。素敵な作品になるのを楽しみにしております！"
        )
        team_greeting = linkify_discord_channels(raw_team_greeting, event_guild, local_category=team_cat)
        dedup_team_key = f"📌 **【{q_no}問目】`#打ち合わせ` 公開挨拶**"
        team_header = f"{dedup_team_key} ｜ 貼付先：{jump_url(event_guild, ch_meeting.id)}"
        await append_hq_copy_pair(
            hq_ws, "f_server_text", HQ_TH_TEAM_OPEN, team_header, team_greeting, event_guild, dedup_key=dedup_team_key
        )
        opened_labels.append(f"【{q_no}問目】『{title_disp}』")

    # 最新の `#チーム編成一覧` 更新用テキストも 04_チーム公開_打ち合わせ挨拶 の末尾ブロックとして冪等更新
    roster_list_ch = discord.utils.get(event_guild.text_channels, name="チーム編成一覧")
    roster_link = jump_url(event_guild, roster_list_ch.id) if roster_list_ch else "`#チーム編成一覧`"
    roster_text = build_team_roster_text(work_rows, prog_rows, ctx)
    dedup_roster_key = "📌 **最新の `#チーム編成一覧` 更新コピペ用**"
    roster_header = f"{dedup_roster_key} ｜ 貼付先：{roster_link}"
    await append_hq_copy_pair(
        hq_ws, "f_server_text", HQ_TH_TEAM_OPEN, roster_header, roster_text, event_guild, dedup_key=dedup_roster_key
    )

    await sync_dynamic_hq_threads(event_guild, hq_ws, ss)
    hq_ops = hq_ws["ops_ch"] if hq_ws else None
    await log_to_server(
        event_guild,
        f"🚪 `setup_team_room` 完了：**{len(opened_labels)}チーム** を公開・同期し、`{HQ_TH_TEAM_OPEN}` を更新しました：{', '.join(opened_labels)}",
        hq_ops_ch=hq_ops,
        notify_hq=True,
    )


# =============================================================================
# モード8: post_progress（5段階進捗バーの生成＆投稿・短時間重複投稿ガード付き）
# =============================================================================
def render_bar(done: int, total: int, width: int = 10) -> str:
    if total <= 0:
        return "□" * width
    filled = int(round((done / total) * width))
    filled = max(0, min(width, filled))
    return ("■" * filled) + ("□" * (width - filled))


async def run_post_progress(
    event_guild: discord.Guild,
    hq_ws: Optional[dict],
    ss: gspread.Spreadsheet,
    ctx: dict,
):
    sym = ctx["symbol"]
    tl = ctx["title_label"]
    q_count = ctx["q_count"]
    s_prog = ss.worksheet("チーム進行表")
    prog_rows = read_prog_rows(s_prog, q_count)

    c_title = sum(1 for r in prog_rows if r[6].strip() == "確定済")
    c_script = sum(1 for r in prog_rows if r[8].strip() == "提出済" or r[9].strip() == "公開済")
    c_reading = sum(1 for r in prog_rows if r[10].strip() == "完了")
    c_record = sum(1 for r in prog_rows if r[11].strip() == "全員完了")
    c_master = sum(1 for r in prog_rows if r[13].strip() == "完パケ済")

    jst = datetime.timezone(datetime.timedelta(hours=9))
    today_str = fmt_md_w(datetime.datetime.now(jst).date())

    progress_msg = (
        f"# {sym} 『{tl}』全体制作進捗レポート（{today_str}時点）\n\n"
        f"1. **タイトル確定**：`[{render_bar(c_title, q_count)}]` **{c_title} / {q_count}問**\n"
        f"2. **台本完成・部屋公開**：`[{render_bar(c_script, q_count)}]` **{c_script} / {q_count}問**\n"
        f"3. **読み合わせ実施**：`[{render_bar(c_reading, q_count)}]` **{c_reading} / {q_count}問**\n"
        f"4. **収録音源提出**：`[{render_bar(c_record, q_count)}]` **{c_record} / {q_count}問**\n"
        f"5. **完成音源（完パケ）**：`[{render_bar(c_master, q_count)}]` **{c_master} / {q_count}問**\n\n"
        f"📅 完成音源の最終提出締切：**{ctx['d_audio_end']}** ／ 本番生放送：**{ctx['d_event_short']} {ctx['event_time']}**"
    )

    ann_ch = discord.utils.get(event_guild.text_channels, name="全体お知らせ")
    if not ann_ch:
        raise RuntimeError("企画サーバー内に `#全体お知らせ` が見つかりません。")

    # 重複投稿防止：直近メッセージがBotの同一内容進捗レポートであれば再送信せず編集同期にとどめる
    duplicate_found = False
    async for m in ann_ch.history(limit=3):
        if m.author == event_guild.me and "全体制作進捗レポート" in m.content:
            if m.content == progress_msg:
                duplicate_found = True
            elif f"（{today_str}時点）" in m.content:
                await m.edit(content=progress_msg)
                duplicate_found = True
            break

    if not duplicate_found:
        await ann_ch.send(progress_msg)

    hq_ops = hq_ws["ops_ch"] if hq_ws else None
    await log_to_server(
        event_guild,
        f"📊 `post_progress` 完了：`#全体お知らせ` へ全{q_count}問の制作進捗バーを反映しました（完パケ {c_master}/{q_count}）。",
        hq_ops_ch=hq_ops,
        notify_hq=True,
    )


# =============================================================================
# モード9: distribute_cast_guide（終演後：#cast投稿コピペ用を一斉解禁＆10通分割テンプレ配布）
# =============================================================================
def build_cast_10_messages(
    q_no: int,
    w_row: List[str],
    ctx: dict,
    team_role: Optional[discord.Role],
    event_guild: discord.Guild,
) -> List[str]:
    """スマホ・PC双方で1タップコピーできるよう見出しと純粋コピペ本文を分離した10通分割テンプレを構築"""
    sym = ctx["symbol"]
    tl = ctx["title_label"]
    wl, wr = ctx["wrap_l"], ctx["wrap_r"]
    host = ctx["host_name"]
    d_cast = ctx["d_cast_short"]
    common_tag = ctx["common_hashtag"].strip()

    title = w_row[8].strip() or f"第{q_no}問作品"
    writers = split_cell_names(w_row[2])
    writer_str = " ／ ".join(writers) or "―"
    actors = []
    for c_idx in (3, 4, 5, 6):
        for an in split_cell_names(w_row[c_idx]):
            if an not in actors:
                actors.append(an)
    actors_credit = format_actors_credit(actors, empty_label="―")
    editors = split_cell_names(w_row[7])
    editor_str = " ／ ".join(editors) or "―"

    audio_url = w_row[12].strip() or "（完成音源URLは主催または編集師さんにご確認ください）"
    thumb_url = w_row[14].strip() or "（CASTサムネイルは #背景・フライヤー または個人部屋のご案内をご確認ください）"

    report_ch = discord.utils.get(event_guild.text_channels, name="cast投稿報告")
    report_mention = report_ch.mention if report_ch else "`#cast投稿報告`"
    role_mention = f"{team_role.mention}\n" if team_role else ""

    tags_list = [f"#{tl}", "#辞典声劇", "#声劇"]
    if common_tag:
        for tg in common_tag.split():
            t_clean = tg if tg.startswith("#") else f"#{tg}"
            if t_clean not in tags_list:
                tags_list.append(t_clean)
    tags_line = " ".join(tags_list)

    m1 = (
        f"{role_mention}# {sym} 【{q_no}問目】『{title}』Spoon CAST投稿コピペ用ガイド\n"
        f"『{tl}』本番上演お疲れさまでした！これより皆さまご自身のアカウントでのアーカイブCAST投稿が解禁となります。\n"
        f"下のメッセージは**スマホ・PCから1タップでそのまま貼り付けられるよう項目ごとに分割**してあります。投稿後はぜひ {report_mention} へCASTのURLをご共有ください！\n\n{COPY_TIP}"
    )
    m2 = (
        f"📦 **【素材ダウンロードリンク】**\n"
        f"- **完成音源データ**：{audio_url}\n"
        f"- **専用CASTサムネイル**：{thumb_url}"
    )
    m3 = "📌 **① Spoon CAST タイトル（直下のメッセージをコピー）**"
    m4 = f"{wl} {title} {wr}"
    m5 = "📌 **② Spoon CAST 概要欄・クレジット（直下のメッセージをコピー）**"
    m6 = (
        f"{d_cast} 開催『{tl}』第{q_no}問 上演作品\n"
        f"{wl} {title} {wr}\n\n"
        f"台本：{writer_str}\n"
        f"演者：{actors_credit}\n"
        f"編集：{editor_str}\n\n"
        f"主催：{host}"
    )
    m7 = "📌 **③ Spoon CAST ハッシュタグ欄（直下のメッセージをコピー）**"
    m8 = tags_line
    m9 = "📌 **④ X（旧Twitter）CAST公開告知ポスト用（直下のメッセージをコピーしてURLを貼付）**"
    m10 = (
        f"『{tl}』第{q_no}問 上演作品\n"
        f"{wl} {title} {wr}\n\n"
        f"アーカイブCASTを公開しました！ぜひお聴きください。\n\n"
        f"台本：{writer_str}\n"
        f"演者：{actors_credit}\n"
        f"編集：{editor_str}\n\n"
        f"▼ ご視聴はこちら\n"
        f"（ここにSpoon CASTのURLを貼り付け）\n\n"
        f"{tags_line}"
    )
    return [m1, m2, m3, m4, m5, m6, m7, m8, m9, m10]


async def run_distribute_cast_guide(
    event_guild: discord.Guild,
    hq_ws: Optional[dict],
    ss: gspread.Spreadsheet,
    ctx: dict,
):
    sym = ctx["symbol"]
    q_count = ctx["q_count"]
    s_works = ss.worksheet("作品情報まとめ")
    s_prog = ss.worksheet("チーム進行表")
    work_rows = read_works_rows(s_works, q_count)

    default_role = event_guild.default_role
    r_guest = discord.utils.get(event_guild.roles, name=ROLE_GUEST)
    r_staff = discord.utils.get(event_guild.roles, name="運営")
    me = event_guild.me
    bot_ow = discord.PermissionOverwrite(
        view_channel=True, send_messages=True, manage_channels=True,
        read_message_history=True, manage_messages=True, embed_links=True,
    )

    unlocked_teams = []

    for i in range(q_count):
        row_num = i + 2
        w = work_rows[i]
        q_no = int(str(w[0]).strip().translate(FW_DIGITS_MAP) or (i + 1))

        cat_name = f"【{q_no}問目】"
        saved_cat_id = w[16].strip()
        team_cat = event_guild.get_channel(int(saved_cat_id)) if saved_cat_id.isdigit() else None
        if not isinstance(team_cat, discord.CategoryChannel):
            team_cat = discord.utils.get(event_guild.categories, name=cat_name)
        if team_cat is None:
            continue

        team_role = discord.utils.get(event_guild.roles, name=f"{q_no}問目")
        unlocked_ow = {
            default_role: discord.PermissionOverwrite(view_channel=False),
            me: bot_ow,
        }
        if team_role:
            unlocked_ow[team_role] = discord.PermissionOverwrite(
                view_channel=True, send_messages=False, read_message_history=True, add_reactions=True
            )
        if r_guest:
            unlocked_ow[r_guest] = discord.PermissionOverwrite(view_channel=False)
        if r_staff:
            unlocked_ow[r_staff] = discord.PermissionOverwrite(
                view_channel=True, send_messages=True, read_message_history=True
            )

        saved_cast_id = w[17].strip()
        ch_cast = event_guild.get_channel(int(saved_cast_id)) if saved_cast_id.isdigit() else None
        if not isinstance(ch_cast, discord.TextChannel):
            ch_cast = await ensure_text_channel(
                event_guild, TEAM_CH_CAST_COPY, category=team_cat, overwrites=unlocked_ow, strict_category=True
            )
        else:
            await ch_cast.edit(overwrites=unlocked_ow)

        if str(ch_cast.id) != saved_cast_id:
            s_works.update_cell(row_num, 18, str(ch_cast.id))

        msgs_10 = build_cast_10_messages(q_no, w, ctx, team_role, event_guild)
        # 2回実行しても20通に増殖しない冪等同期
        await sync_channel_messages(ch_cast, msgs_10)
        s_prog.update_cell(row_num, 16, "解禁済")
        unlocked_teams.append(f"【{q_no}問目】")

    hq_ops = hq_ws["ops_ch"] if hq_ws else None
    await log_to_server(
        event_guild,
        f"🎉 `distribute_cast_guide` 完了：**{len(unlocked_teams)}チーム** の `#cast投稿コピペ用`（10通分割テンプレ）を一斉解禁しました：{', '.join(unlocked_teams)}",
        hq_ops_ch=hq_ops,
        notify_hq=True,
    )


# =============================================================================
# モード10: cleanup_debug（動的チャンネル削除 dynamic_only ／ サーバー全初期化 full_reset）
# =============================================================================
async def run_cleanup_debug(
    event_guild: Optional[discord.Guild],
    hq_guild: Optional[discord.Guild],
    ss: gspread.Spreadsheet,
    ctx: dict,
    cleanup_scope: str = "dynamic_only",
):
    scope = str(cleanup_scope or "dynamic_only").strip().lower()
    sym = ctx["symbol"]
    q_count = ctx["q_count"]

    if scope == "full_reset" and not ctx["debug_allowed"]:
        raise RuntimeError(
            "誤削除防止ロック中です：`full_reset` を実行するには `[設定・マスタ]` B20「デバッグリセット許可」を TRUE（チェックON）にしてください。"
        )

    deleted_items = 0

    if event_guild is not None:
        # 1) 動的カテゴリー（【〇問目】・個人部屋）の削除（dynamic_only / full_reset 共通）
        for cat in list(event_guild.categories):
            is_team_cat = bool(re.match(r"^【\d+問目】$", cat.name))
            is_personal_cat = (cat.name in PERSONAL_CAT_MAP.values())
            is_static_cat = (cat.name in (CAT_INFO, CAT_COMM, CAT_SUBMIT))

            if is_team_cat or is_personal_cat or (scope == "full_reset" and is_static_cat):
                for ch in list(cat.channels):
                    try:
                        await ch.delete()
                        deleted_items += 1
                        await asyncio.sleep(0.2)
                    except Exception:
                        pass
                try:
                    await cat.delete()
                    deleted_items += 1
                except Exception:
                    pass

        if scope == "dynamic_only":
            # 台本提出フォーラム内のスレッド削除
            f_script = discord.utils.get(event_guild.forums, name=FORUM_SCRIPT)
            if f_script:
                for th in await get_all_threads(f_script):
                    try:
                        await th.delete()
                        deleted_items += 1
                    except Exception:
                        pass
        elif scope == "full_reset":
            # 管理ログチャンネルと企画ロールの削除
            log_ch = discord.utils.get(event_guild.text_channels, name=LOG_CHANNEL_NAME)
            if log_ch:
                try:
                    await log_ch.delete()
                    deleted_items += 1
                except Exception:
                    pass
            for r_obj in list(event_guild.roles):
                if r_obj.name in BASE_ROLE_COLORS or re.fullmatch(r"\d+問目", r_obj.name):
                    try:
                        await r_obj.delete()
                        await asyncio.sleep(0.15)
                    except Exception:
                        pass

    # full_reset 時は ちょろりん放送 内の当該回カテゴリー（例: 辞典声劇1）のみ安全に削除（他カテゴリー厳重保護）
    if scope == "full_reset" and hq_guild is not None:
        hq_cat_name = ctx["title_label"]
        if hq_cat_name and hq_cat_name.startswith("辞典声劇"):
            hq_cat = discord.utils.get(hq_guild.categories, name=hq_cat_name)
            if hq_cat:
                for ch in list(hq_cat.channels):
                    try:
                        await ch.delete()
                        deleted_items += 1
                        await asyncio.sleep(0.2)
                    except Exception:
                        pass
                try:
                    await hq_cat.delete()
                    deleted_items += 1
                except Exception:
                    pass

    # シート上のBot自動記録IDをクリアして次回再実行時の孤立ID参照を防止
    try:
        s_roster = ss.worksheet("参加者名簿")
        r_vals = s_roster.get_all_values()
        if len(r_vals) >= 2:
            n_r = len(r_vals) - 1
            if scope == "full_reset":
                empty_roster = [["", "", "", "", "", "", False, "", "", "", ""] for _ in range(n_r)]
                s_roster.update(range_name=f"A2:K{n_r + 1}", values=empty_roster, value_input_option="USER_ENTERED")
            else:
                reset_cols = [["確認待ち" if pad_row(r, 11)[2].strip() else "", pad_row(r, 11)[8], ""] for r in r_vals[1:]]
                s_roster.update(range_name=f"H2:J{n_r + 1}", values=reset_cols, value_input_option="USER_ENTERED")

        s_works = ss.worksheet("作品情報まとめ")
        w_vals = s_works.get_all_values()
        if len(w_vals) >= 2:
            n_w = min(q_count, len(w_vals) - 1)
            clear_pqr = [["", "", ""] for _ in range(n_w)]
            s_works.update(range_name=f"P2:R{n_w + 1}", values=clear_pqr, value_input_option="USER_ENTERED")

        s_prog = ss.worksheet("チーム進行表")
        p_vals = s_prog.get_all_values()
        if len(p_vals) >= 2:
            n_p = min(q_count, len(p_vals) - 1)
            for idx_p in range(n_p):
                s_prog.update_cell(idx_p + 2, 16, "未解禁")

        if scope == "full_reset":
            s_master = ss.worksheet("設定・マスタ")
            update_master_by_keys(
                s_master,
                {
                    "企画運営CH_ID（自動記録）": "",
                    "企画運営Webhook_URL（自動記録）": "",
                },
            )
    except Exception as e:
        print(f"シートIDクリア時警告: {e}")

    print(f"{sym} cleanup_debug ({scope}) 完了：削除要素数 {deleted_items}件")
    if scope == "dynamic_only" and event_guild is not None:
        await log_to_server(event_guild, f"🧹 `cleanup_debug (dynamic_only)` 完了：動的チャンネル・スレッド {deleted_items}件を整理しました。")


# =============================================================================
# エントリポイント（手動 workflow_dispatch ＆ 12:00/21:00 定時 schedule 統合制御）
# =============================================================================
def is_project_closed_for_schedule(ss: gspread.Spreadsheet, ctx: dict) -> Tuple[bool, str]:
    """
    定時cron実行（12:00 / 21:00 JST）の自動停止判定：
    1) 企画サーバーID未設定（公募期間・立ち上げ前）
    2) 開催日翌日以降かつ [設定・マスタ] B23『日次Todo通知を有効にする』が FALSE（閉幕処理済）
    3) 開催日から7日以上経過かつ全問が『CAST解禁 == 解禁済』
    いずれかに該当する場合はエラーを出さず正常スキップ（exit 0）する。
    """
    if ctx["guild_id"] == 0:
        return True, "企画DiscordサーバーIDが未設定（立ち上げ前）のため定時処理をスキップします。"

    jst = datetime.timezone(datetime.timedelta(hours=9))
    today_jst = datetime.datetime.now(jst).date()

    try:
        s_master = ss.worksheet("設定・マスタ")
        kv, _ = read_master_key_map(s_master)
        daily_todo_on = kv.get("日次Todo通知を有効にする", "TRUE").strip().upper() == "TRUE"
    except Exception:
        daily_todo_on = True

    if today_jst > ctx["d_date"] and not daily_todo_on:
        return True, f"開催日（{ctx['d_date']}）経過かつ日次Todo通知OFF（閉幕済）のため定時処理をスキップします。"

    if today_jst > (ctx["d_date"] + datetime.timedelta(days=7)):
        try:
            s_prog = ss.worksheet("チーム進行表")
            prog_rows = read_prog_rows(s_prog, ctx["q_count"])
            if prog_rows and all(r[15].strip() == "解禁済" for r in prog_rows):
                return True, "全チームのCAST解禁完了から1週間以上経過しているため定時処理をスキップします。"
        except Exception:
            pass

    return False, ""


async def execute_suzuri_job(client: discord.Client, ss: gspread.Spreadsheet, ctx: dict, event_name: str, action: str):
    event_guild = client.get_guild(ctx["guild_id"]) if ctx["guild_id"] else None
    hq_guild = client.get_guild(ctx["hq_guild_id"]) if ctx["hq_guild_id"] else None

    if event_name == "schedule":
        if event_guild is None:
            print(f"INFO: 企画サーバー(ID={ctx['guild_id']})にBotが未参加または削除済のため定時実行をスキップします。")
            return
        hq_ws = await ensure_hq_workspace(hq_guild, ss, ctx, create_if_missing=False) if hq_guild else None
        await run_collect_submissions(event_guild, hq_ws, ss, ctx)
        await run_onboard_verified(event_guild, hq_ws, ss, ctx)
        await run_sync_submissions(event_guild, hq_ws, ss, ctx)
        return

    # --- 手動実行 (workflow_dispatch) ---
    if action == "export_texts_to_hq":
        if hq_guild is None:
            raise RuntimeError(
                f"ちょろりん放送サーバー（ID: {ctx['hq_guild_id']}）が見つかりません。Bot『スズリ』が招待されているか確認してください。"
            )
        await run_export_texts_to_hq(event_guild, hq_guild, ss, ctx)
        return

    if action == "cleanup_debug":
        scope = os.environ.get("INPUT_CLEANUP_SCOPE", "dynamic_only").strip() or "dynamic_only"
        await run_cleanup_debug(event_guild, hq_guild, ss, ctx, cleanup_scope=scope)
        return

    if event_guild is None:
        raise RuntimeError(
            f"企画Discordサーバー（ID: {ctx['guild_id']}）が見つかりません。"
            f"`[設定・マスタ]` B12 のサーバーIDと、Bot『スズリ』のサーバー招待を確認してください。"
        )

    if action == "setup_server":
        await run_setup_server(event_guild, hq_guild, ss, ctx)
        return

    hq_ws = await ensure_hq_workspace(hq_guild, ss, ctx, create_if_missing=True) if hq_guild else None

    if action == "collect_submissions":
        await run_collect_submissions(event_guild, hq_ws, ss, ctx)
    elif action == "onboard_verified":
        await run_onboard_verified(event_guild, hq_ws, ss, ctx)
    elif action == "setup_script_threads":
        await run_setup_script_threads(event_guild, hq_ws, ss, ctx)
    elif action == "sync_submissions":
        await run_sync_submissions(event_guild, hq_ws, ss, ctx)
    elif action == "setup_team_room":
        tq = os.environ.get("INPUT_TARGET_QUESTION", "ready").strip() or "ready"
        await run_setup_team_room(event_guild, hq_ws, ss, ctx, target_question=tq)
    elif action == "post_progress":
        await run_post_progress(event_guild, hq_ws, ss, ctx)
    elif action == "distribute_cast_guide":
        await run_distribute_cast_guide(event_guild, hq_ws, ss, ctx)
    else:
        raise RuntimeError(f"未対応の action が指定されました: {action}")


async def run_bot_with_intents(token: str, ss: gspread.Spreadsheet, ctx: dict, event_name: str, action: str, use_members_intent: bool = True):
    intents = discord.Intents.default()
    intents.guilds = True
    intents.messages = True
    intents.message_content = True
    intents.members = use_members_intent

    client = discord.Client(intents=intents)
    job_error: List[BaseException] = []

    @client.event
    async def on_ready():
        try:
            print(f"Logged in as {client.user} (event={event_name}, action={action})")
            await execute_suzuri_job(client, ss, ctx, event_name, action)
        except BaseException as exc:
            job_error.append(exc)
        finally:
            await client.close()

    await client.start(token)
    if job_error:
        raise job_error[0]


def main():
    token = os.environ.get("DISCORD_BOT_TOKEN", "").strip()
    sheet_id = os.environ.get("SPREADSHEET_ID", "").strip()
    if not token:
        raise RuntimeError("GitHub Secrets に DISCORD_BOT_TOKEN が設定されていません。")
    if not sheet_id:
        raise RuntimeError("GitHub Secrets に SPREADSHEET_ID が設定されていません。")

    event_name = os.environ.get("EVENT_NAME", "workflow_dispatch").strip()
    action = os.environ.get("INPUT_ACTION", "setup_server").strip() or "setup_server"

    gc, _ = get_gspread_client()
    ss = gc.open_by_key(sheet_id)
    ctx = build_project_context(ss)

    if event_name == "schedule":
        closed, reason = is_project_closed_for_schedule(ss, ctx)
        if closed:
            print(f"INFO: {reason}")
            return

    try:
        asyncio.run(run_bot_with_intents(token, ss, ctx, event_name, action, use_members_intent=True))
    except discord.errors.PrivilegedIntentsRequired:
        # Server Members Intent がOFFの場合でも REST fetch_member で動作できるよう自動リトライ
        print("WARNING: Privileged Intents (Members) が未有効のため members=False で再接続します（Message Content Intent は有効化必須です）。")
        try:
            asyncio.run(run_bot_with_intents(token, ss, ctx, event_name, action, use_members_intent=False))
        except discord.errors.PrivilegedIntentsRequired as exc2:
            raise RuntimeError(
                "Discord Developer Portal の Bot 設定画面で『MESSAGE CONTENT INTENT』（および推奨で『SERVER MEMBERS INTENT』）をONにして保存してください。"
            ) from exc2


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
