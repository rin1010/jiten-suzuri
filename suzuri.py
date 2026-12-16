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
# 定数・ロール・チャンネル定義
# =============================================================================
ROLE_GUEST = "生徒役ゲスト"
ROLE_WRITER = "台本師"
ROLE_EDITOR = "編集師"
ROLE_ACTOR = "演者"
TEAM_ROLES = [f"{i}問目" for i in range(1, 6)]

LOG_CHANNEL_NAME = "スズリ管理ログ"
CAT_INFO = "インフォメーション"
CAT_COMM = "コミュニケーション"
CAT_SUBMIT = "提出専用スペース"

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

WEEKDAYS_JP = ["月", "火", "水", "木", "金", "土", "日"]


# =============================================================================
# Google Sheets ＆ 設定・マスタ読込ヘルパー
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


def fmt_md_w(dt: datetime.date) -> str:
    return f"{dt.month}月{dt.day}日（{WEEKDAYS_JP[dt.weekday()]}）"


def fmt_cast_date(dt: datetime.date) -> str:
    return f"{dt.month}月{dt.day}日({WEEKDAYS_JP[dt.weekday()]})"


def fmt_full_date(dt: datetime.date) -> str:
    return f"{dt.year}年{dt.month}月{dt.day}日（{WEEKDAYS_JP[dt.weekday()]}）"


def build_project_context(ss: gspread.Spreadsheet) -> dict:
    s_master = ss.worksheet("設定・マスタ")
    vals = s_master.get("B2:B20")

    def v(idx: int, default: str = "") -> str:
        return str(vals[idx][0]).strip() if idx < len(vals) and vals[idx] else default

    d_date = parse_jp_date(v(0, "2027/03/09"))
    edition = v(1, "1")
    m1 = (d_date - datetime.timedelta(days=60)).month
    m2 = (d_date - datetime.timedelta(days=30)).month
    m3 = d_date.month

    guild_str = v(10, "0")
    guild_id = int(guild_str) if guild_str.isdigit() else 0

    return {
        "d_date": d_date,
        "edition": edition,
        "title_label": v(2, f"辞典声劇{edition}"),
        "event_time": v(3, "20:00〜21:30"),
        "host_name": v(4, "✪ᴿ*:ちょろりん"),
        "guest_name": v(5, "（ゲスト未定）"),
        "guest_x": v(6, ""),
        "wrap_l": v(7, "▌") or "▌",
        "wrap_r": v(8, "▐") or "▐",
        "common_hashtag": v(9, ""),
        "guild_id": guild_id,
        "spoon_url": v(11, ""),
        "ring_url": v(12, ""),
        "replay_url": v(13, ""),
        "debug_allowed": v(18, "FALSE").upper() == "TRUE",
        "d_writers_join": fmt_md_w(d_date - datetime.timedelta(days=56)),
        "d_check": fmt_md_w(d_date - datetime.timedelta(days=49)),
        "d_script_end": fmt_md_w(d_date - datetime.timedelta(days=35)),
        "d_flyer": fmt_md_w(d_date - datetime.timedelta(days=14)),
        "d_audio_end": fmt_md_w(d_date - datetime.timedelta(days=9)),
        "d_ring": fmt_md_w(d_date - datetime.timedelta(days=7)),
        "d_event_full": fmt_full_date(d_date),
        "d_event_short": fmt_md_w(d_date),
        "d_cast_short": fmt_cast_date(d_date),
        "phase1_months": f"{m1}月〜{m2}月" if m1 != m2 else f"{m1}月",
        "phase2_months": f"{m2}月後半〜{m3}月" if m2 != m3 else f"{m2}月",
        "event_month": f"{m3}月",
    }


def pad_row(row: List[str], size: int) -> List[str]:
    return row + [""] * max(0, size - len(row))


# =============================================================================
# Discord ユーティリティ
# =============================================================================
async def get_all_threads(forum: discord.ForumChannel) -> List[discord.Thread]:
    threads = {t.id: t for t in forum.threads}
    async for t in forum.archived_threads(limit=100):
        threads[t.id] = t
    return list(threads.values())


async def ensure_role(guild: discord.Guild, name: str, hoist: bool = False) -> discord.Role:
    role = discord.utils.get(guild.roles, name=name)
    if role is None:
        role = await guild.create_role(name=name, hoist=hoist, mentionable=True)
    elif role.hoist != hoist:
        try:
            await role.edit(hoist=hoist)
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
) -> discord.TextChannel:
    ch = discord.utils.get(guild.text_channels, name=name, category=category) if category else discord.utils.get(guild.text_channels, name=name)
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
        has_msg = False
        if not created:
            async for _ in ch.history(limit=1):
                has_msg = True
        if not has_msg:
            await ch.send(initial_text)
    return ch


async def ensure_forum_channel(
    guild: discord.Guild,
    name: str,
    category: discord.CategoryChannel,
    overwrites: dict,
    topic: str = "",
) -> discord.ForumChannel:
    forum = discord.utils.get(guild.forums, name=name, category=category) or discord.utils.get(guild.forums, name=name)
    if forum is None:
        try:
            forum = await guild.create_forum(name=name, category=category, overwrites=overwrites, topic=topic)
        except discord.HTTPException as e:
            raise RuntimeError(
                f"フォーラム『{name}』の作成に失敗しました。サーバー設定で「コミュニティ機能」を有効にしてください。詳細: {e}"
            ) from e
    else:
        await forum.edit(category=category, overwrites=overwrites, topic=topic)
    return forum


async def ensure_forum_thread(forum: discord.ForumChannel, title_prefix: str, full_title: str, content: str) -> discord.Thread:
    all_threads = await get_all_threads(forum)
    for t in all_threads:
        if t.name == full_title or t.name.startswith(title_prefix):
            if t.archived:
                await t.edit(archived=False)
            if t.name != full_title:
                await t.edit(name=full_title)
            return t
    res = await forum.create_thread(name=full_title, content=content)
    return res.thread


async def log_to_server(guild: discord.Guild, msg: str):
    print(msg)
    ch = discord.utils.get(guild.text_channels, name=LOG_CHANNEL_NAME)
    if ch:
        try:
            await ch.send(msg[:1990])
        except Exception:
            pass


# =============================================================================
# 初期案内・個人部屋挨拶テキスト生成
# =============================================================================
def build_static_texts(ctx: dict) -> Dict[str, str]:
    tl = ctx["title_label"]
    return {
        "全体お知らせ": (
            f"# ⍟ 『{tl}』企画サーバーへようこそ！\n\n"
            f"ご参加いただきありがとうございます！主催のちょろりんです。\n"
            f"入室された方は、最初に以下の3ステップをお願いします。\n"
            f"1. `#企画概要・ルール` と `#制作スケジュール` の確認（確認後リアクションをお願いします）\n"
            f"2. `#入室` でのひとこと挨拶と、`{FORUM_ONBOARDING}` 内の**ご自身の役割スレッドへの返信提出**\n"
            f"3. サーバー下部に自動作成されるあなた専用の「個人部屋」の確認\n\n"
            f"また、大事な連絡を見逃さないよう、本サーバーの通知設定は「@mentionsのみ」にしておくことを推奨いたします。本番までどうぞよろしくお願いいたします！"
        ),
        "企画概要・ルール": (
            f"# ⍟ 企画概要・ルール\n\n"
            f"## ■ 企画概要\n"
            f"「言葉の意味や語源を、物語で体感する」\n"
            f"ちょろりん先生（MC）と生徒役ゲストによる授業形式の生放送（約90分）の中で、全5問（5作品）のオリジナル声劇を上演し、言葉の本来の意味や由来を楽しく紐解いていく企画です。\n\n"
            f"- **企画名**：{tl}\n"
            f"- **開催日時**：{ctx['d_event_full']} {ctx['event_time']}（Spoon ちょろりん枠）\n\n"
            f"---\n\n"
            f"## ■ 作品・執筆ルール\n"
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
            f"- **提出先**：チーム内のやり取りは各チームの `📂収録・編集音源共有` を使用し、完成音源は `{FORUM_AUDIO}` 内の該当スレッドへご提出ください。提出後に主催側でラウドネス確認を行います。\n\n"
            f"---\n\n"
            f"## ■ 情報管理・注意事項\n"
            f"- **情報解禁前の口外禁止**：公式告知前のチーム編成、担当する題材ワード、作品内容などをSNSや配信等で口外しないようお願いします。\n"
            f"- **サーバー内でのネタバレ配慮**：`#雑談ルーム` など全体が見えるチャンネルでは題材ワードや物語の核心に触れないようご配慮ください。\n"
            f"- **個別相談**：スケジュール上の懸念や体調不良など、困ったことがあれば早めに「個人部屋」にてご相談ください。"
        ),
        "制作スケジュール": (
            f"# ⍟ 制作スケジュール\n\n"
            f"台本と編成が決まったチームから順次チーム部屋を公開し、台本師さん主導で制作を進めていただきます。\n\n"
            f"## ■ {ctx['phase1_months']}：台本執筆・順次チーム公開\n"
            f"- **{ctx['d_writers_join']}**：全5名の台本師確定・個人部屋および専用ドキュメントでの執筆開始\n"
            f"- **{ctx['d_check']}**：題材ワード・構成・手配方針の確認\n"
            f"- **台本完成次第（順次）**：演者・編集師の合流・確定した組から順次チーム部屋を公開し制作開始\n"
            f"- **{ctx['d_script_end']}**：**【最終締切】完成台本・作品情報の提出**（`{FORUM_SCRIPT}` の担当スレッドへ提出／全チーム部屋公開完了）\n\n"
            f"## ■ {ctx['phase2_months']}：収録・編集・完パケ提出\n"
            f"- **チーム部屋公開後〜**：台本師主導での顔合わせ・読み合わせ・音声収録・仮組確認\n"
            f"- **{ctx['d_audio_end']}**：**【最終締切】完成音源の提出**（`{FORUM_AUDIO}` の担当スレッドへ提出）\n\n"
            f"## ■ {ctx['event_month']}：情報解禁・本番生放送\n"
            f"- **{ctx['d_flyer']}〜**：全体フライヤー公開・生徒役ゲスト紹介\n"
            f"- **{ctx['d_ring']}**：アイコンリング配布・当日のタイムテーブル案内\n"
            f"- **{ctx['d_event_short']} {ctx['event_time']}**：**『{tl}』本番生放送**\n"
            f"  ※本番終了後、各チームカテゴリーに `#cast投稿コピペ用` が公開され、各自のアカウントでのCAST投稿が可能になります。"
        ),
        "当日のタイムテーブル": f"# ⍟ 当日のタイムテーブル\n当日の詳細タイムテーブルは **{ctx['d_ring']}** 頃にこちらへ公開いたします。",
        "背景・フライヤー": f"# ⍟ 背景・フライヤー\n公式告知フライヤーおよび配信背景は **{ctx['d_flyer']}** 以降にこちらへ共有いたします。",
        "チーム編成一覧": "# ⍟ チーム編成一覧\nチームカテゴリーの順次公開に合わせてこちらを更新いたします。",
        "アイコンリング": f"# ⍟ アイコンリング\n参加者用アイコンリング素材は **{ctx['d_ring']}** にこちらへ配布いたします。",
        "入室": (
            f"# ⍟ 入室のご挨拶\n"
            f"サーバーへのご参加ありがとうございます！\n"
            f"まずはひとことご挨拶のうえ、`{FORUM_ONBOARDING}` 内のご自身の役割スレッドにて基本情報とアイコン画像のご提出をお願いします（確認後、ロール付与と個人部屋のご案内をお送りします）。"
        ),
        "雑談ルーム": (
            "# ⍟ 雑談ルーム\n"
            "参加者のみなさんが自由に交流できる雑談チャンネルです！\n"
            "（※生徒役ゲストの方も閲覧できるため、担当ワードや作品内容のネタバレのみご注意ください！）"
        ),
        "枠シェア・告知": (
            "# ⍟ 枠シェア・告知\n"
            "参加者のみなさんの個人Spoon配信（LIVE・CAST）や企画の宣伝スペースです！いつでも自由にURLを貼ってご活用ください。"
        ),
        "cast投稿報告": (
            "# ⍟ CAST投稿報告\n"
            "本番終了後、各チームカテゴリーに公開される `#cast投稿コピペ用` の案内を使ってSpoon CASTを投稿された際は、こちらのチャンネルにURLをご共有ください！主催のXでも拡散させていただきます。"
        ),
    }


def build_personal_greeting(role_name: str, person_name: str, ctx: dict, work_row: Optional[List[str]] = None) -> str:
    tl = ctx["title_label"]
    if role_name == ROLE_WRITER:
        if work_row:
            w = pad_row(work_row, 19)
            q_no = w[0]
            word = w[9].strip() or "（ご相談の上決定）"
            doc_url = w[12].strip() or "（準備でき次第共有いたします）"
            return (
                f"{person_name}さん、改めまして『{tl}』へのご参加ありがとうございます！\n"
                f"こちらは{person_name}さん専用の個人部屋です。執筆や進行に関するご相談は、いつでもこちらにお送りください。\n\n"
                f"さっそくですが、本作の執筆条件と専用ドキュメントをご案内いたします。\n\n"
                f"■ 執筆条件・専用ドキュメント\n"
                f"- 担当枠：【{q_no}問目】\n"
                f"- 題材ワード：『{word}』\n"
                f"- 舞台設定：現代舞台\n"
                f"- 作品尺目安：**4〜6分**（約1,200〜1,800文字）\n"
                f"- 出演人数：2〜4名（兼ね役可）\n"
                f"- 執筆用Googleドキュメント：{doc_url}\n"
                f"（※ `{FORUM_SCRIPT}` フォーラム内の専用スレッドにも同じリンクを設置しております。完成後はそちらのスレッドへ作品情報をご返信ください）\n\n"
                f"■ 演者・編集師の手配と制作進行について\n"
                f"本企画では、チーム部屋公開後の日程調整・読み合わせ・役柄や演出イメージの共有など、**台本師である{person_name}さん主導**でチーム制作を進めていただく形をとっております。\n"
                f"つきましては、**{ctx['d_check']}** を目安に以下の手配ご希望をこちらのお部屋でお知らせください！\n"
                f"- 演者・編集師の手配：（ご自身でお誘いしたい方がいる ／ 主催にお任せ ／ 一部のみ指定したい）\n\n"
                f"台本と編成が固まり次第、順次チーム部屋を公開して制作スタートとなります（台本の最終締切は **{ctx['d_script_end']}** です）。どうぞよろしくお願いいたします！"
            )
        return (
            f"{person_name}さん、改めまして『{tl}』へのご参加ありがとうございます！\n"
            f"こちらは{person_name}さん専用の個人部屋です。\n"
            f"まもなく担当枠および執筆用の専用Googleドキュメントをこちらにご案内いたしますので、今しばらくお待ちください！"
        )

    if role_name == ROLE_ACTOR:
        return (
            f"{person_name}さん、改めまして『{tl}』へのご参加ありがとうございます！\n"
            f"こちらは{person_name}さん専用の個人部屋です。制作期間中のご質問や個別のご相談は、いつでもこちらにお送りください。\n\n"
            f"本企画では、台本と編成が確定したチームから順次「【〇問目】チームカテゴリー」を公開し、公開後は**各チームの台本師さん主導**で日程調整や読み合わせ・収録を進めてまいります。\n"
            f"{person_name}さんの担当チームの準備が整い次第、ロール付与とともにチャンネルが表示されますので今しばらくお待ちください。\n\n"
            f"本番当日まで、どうぞよろしくお願いいたします！"
        )

    if role_name == ROLE_EDITOR:
        return (
            f"{person_name}さん、改めまして『{tl}』へのご参加ありがとうございます！\n"
            f"こちらは{person_name}さん専用の個人部屋です。編集作業にあたっての確認事項やスケジュールのご相談は、いつでもこちらにお送りください。\n\n"
            f"本企画では、台本と編成が固まった組から順次「【〇問目】チームカテゴリー」を公開し、**各チームの台本師さん主導**で収録や演出イメージのすり合わせを進めてまいります。\n"
            f"チーム部屋公開後、`📂収録・編集音源共有` にて収録データの受け取りや仮組の共有をお願いいたします（ギガワタス保持期間60日ルールで統一しております）。\n\n"
            f"完成音源（4〜6分尺）の最終提出締切は **{ctx['d_audio_end']}** です。お力添えいただき本当に心強いです。どうぞよろしくお願いいたします！"
        )

    return (
        f"{person_name}さん、改めまして『{tl}』生徒役ゲストのご快諾、本当にありがとうございます！\n"
        f"こちらは{person_name}さん専用の個人部屋です。当日までのご連絡や打ち合わせ日程の調整は、すべてこちらで行わせていただきます。\n\n"
        f"当日の授業パートで「どんな言葉が題材なのか」「どんな物語なのか」を新鮮なリアクションで楽しんでいただけるよう、本サーバー内では各作品の台本や制作部屋が{person_name}さんからは見えない設定になっております。\n"
        f"{ctx['event_month']}に入りましたら、当日の大まかな進行流れの確認と、数分程度の事前音声チェックの日程をご相談させてください。\n\n"
        f"当日ご一緒できるのを楽しみにしております。どうぞよろしくお願いいたします！"
    )


# =============================================================================
# モード1: setup_server
# =============================================================================
async def run_setup_server(guild: discord.Guild, ss: gspread.Spreadsheet, ctx: dict):
    default_role = guild.default_role
    perms = default_role.permissions
    if perms.mention_everyone:
        perms.update(mention_everyone=False)
        try:
            await default_role.edit(permissions=perms)
        except discord.Forbidden:
            pass

    r_guest = await ensure_role(guild, ROLE_GUEST, hoist=True)
    r_writer = await ensure_role(guild, ROLE_WRITER, hoist=True)
    r_editor = await ensure_role(guild, ROLE_EDITOR, hoist=True)
    await ensure_role(guild, ROLE_ACTOR, hoist=True)
    for tr in TEAM_ROLES:
        await ensure_role(guild, tr, hoist=False)

    me = guild.me
    bot_ow = discord.PermissionOverwrite(
        view_channel=True, send_messages=True, manage_channels=True,
        manage_threads=True, create_public_threads=True, send_messages_in_threads=True,
        attach_files=True, read_message_history=True, manage_messages=True
    )

    await ensure_text_channel(
        guild, LOG_CHANNEL_NAME,
        overwrites={default_role: discord.PermissionOverwrite(view_channel=False), me: bot_ow},
        initial_text="⍟ Bot『スズリ』（統一8タブ規格版）管理ログを初期化しました。"
    )

    texts = build_static_texts(ctx)

    info_ow = {
        default_role: discord.PermissionOverwrite(view_channel=True, send_messages=False, add_reactions=True, read_message_history=True),
        me: bot_ow,
    }
    cat_info = await ensure_category(guild, CAT_INFO, info_ow)
    for ch_name in ["全体お知らせ", "企画概要・ルール", "制作スケジュール", "当日のタイムテーブル", "背景・フライヤー", "チーム編成一覧", "アイコンリング"]:
        await ensure_text_channel(guild, ch_name, category=cat_info, initial_text=texts[ch_name])

    comm_ow = {
        default_role: discord.PermissionOverwrite(view_channel=True, send_messages=True, attach_files=True, embed_links=True, read_message_history=True),
        me: bot_ow,
    }
    cat_comm = await ensure_category(guild, CAT_COMM, comm_ow)
    for ch_name in ["入室", "雑談ルーム", "枠シェア・告知", "cast投稿報告"]:
        await ensure_text_channel(guild, ch_name, category=cat_comm, initial_text=texts[ch_name])

    cat_sub = await ensure_category(guild, CAT_SUBMIT, {default_role: discord.PermissionOverwrite(view_channel=False), me: bot_ow})
    reply_only = discord.PermissionOverwrite(
        view_channel=True, send_messages=False, create_public_threads=False,
        send_messages_in_threads=True, attach_files=True, embed_links=True, read_message_history=True
    )
    read_only = discord.PermissionOverwrite(
        view_channel=True, send_messages=False, create_public_threads=False,
        send_messages_in_threads=False, read_message_history=True
    )
    hidden = discord.PermissionOverwrite(view_channel=False)

    f_onboard = await ensure_forum_channel(
        guild, FORUM_ONBOARDING, cat_sub,
        overwrites={default_role: reply_only, me: bot_ow},
        topic="ご自身の担当役割スレッドを開き、返信する形で正式名称・各ID・アイコン画像をご提出ください。"
    )
    onboard_body = (
        "ご自身の担当スレッドであるこちらに返信する形で、以下の情報とアイコン画像をご提出ください！\n\n"
        "- 正式名称（クレジット表記名）：\n"
        "- Spoon ID（またはプロフィールURL）：\n"
        "- X（旧Twitter）ID：\n"
        "- アイコン画像：（頭や左右が見切れていない高画質画像を添付してください）"
    )
    for th_title, _ in ONBOARDING_THREADS:
        await ensure_forum_thread(f_onboard, th_title, th_title, onboard_body)

    await ensure_forum_channel(
        guild, FORUM_SCRIPT, cat_sub,
        overwrites={default_role: hidden, r_guest: hidden, r_writer: reply_only, me: bot_ow},
        topic="各台本師専用スレッド内のGoogleドキュメントへ執筆し、完成後に同スレッドへ作品情報をご返信ください。"
    )

    f_audio = await ensure_forum_channel(
        guild, FORUM_AUDIO, cat_sub,
        overwrites={default_role: hidden, r_guest: hidden, r_writer: read_only, r_editor: reply_only, me: bot_ow},
        topic="各問スレッドに返信する形で、完成音源のギガワタスURL（保持期間60日）をご提出ください。"
    )
    for q in range(1, 6):
        t_name = f"【{q}問目】完成音源"
        audio_body = (
            f"【{q}問目】の完成音源提出スレッドです。\n"
            f"編集が完了しましたら、**{ctx['d_audio_end']}** までにこちらのスレッドへ以下の項目をご返信ください。\n\n"
            f"- 作品タイトル：\n"
            f"- 編集師名：\n"
            f"- 再生時間（目安4〜6分）：〇分〇〇秒\n"
            f"- ギガワタスURL（※保持期間「60日」・パスワードなしでアップロードしてください）：\n"
            f"- 備考（音量感や演出上の申し送りがあれば）："
        )
        await ensure_forum_thread(f_audio, f"【{q}問目】", t_name, audio_body)

    await log_to_server(guild, "✅ `setup_server` 完了：固定15chおよび提出フォーラムの事前スレッドを構築しました。")


# =============================================================================
# モード2: collect_onboarding（参加者名簿 A〜K列へ回収＆役割別Drive保存＆個人部屋開設）
# =============================================================================
def parse_field(text: str, patterns: List[str]) -> str:
    for pat in patterns:
        m = re.search(rf"(?:{pat})[^:\n：]*[：:]\s*(.+)", text)
        if m:
            return m.group(1).strip()
    return ""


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


async def run_collect_onboarding(guild: discord.Guild, ss: gspread.Spreadsheet, ctx: dict):
    f_onboard = discord.utils.get(guild.forums, name=FORUM_ONBOARDING)
    if not f_onboard:
        raise RuntimeError(f"`{FORUM_ONBOARDING}` が見つかりません。")

    s_roster = ss.worksheet("参加者名簿")
    s_works = ss.worksheet("作品情報まとめ")
    roster_rows = [pad_row(r, 11) for r in s_roster.get_all_values()]
    work_rows = [pad_row(r, 19) for r in s_works.get_all_values()[1:6]]

    processed_msg_ids = {r[10] for r in roster_rows[1:] if r[10]}
    by_formal_name: Dict[str, Tuple[int, List[str]]] = {}
    for idx, r in enumerate(roster_rows[1:], start=2):
        if r[2].strip():
            by_formal_name[r[2].strip()] = (idx, r)

    all_threads = await get_all_threads(f_onboard)
    new_count = 0

    for th_title, role_name in ONBOARDING_THREADS:
        thread = next((t for t in all_threads if t.name == th_title), None)
        if not thread:
            continue
        role_obj = await ensure_role(guild, role_name, hoist=True)

        async for msg in thread.history(limit=100, oldest_first=True):
            if msg.id == thread.id or msg.author.bot or str(msg.id) in processed_msg_ids:
                continue

            formal_name = parse_field(msg.content, ["正式名称", "活動名", "お名前", "名前"])
            if not formal_name:
                first_line = msg.content.strip().splitlines()[0].strip() if msg.content.strip() else ""
                formal_name = first_line if (first_line and len(first_line) <= 30) else msg.author.display_name

            spoon_id = parse_field(msg.content, ["Spoon", "スプーン"])
            x_id = parse_field(msg.content, ["X", "Twitter"])

            icon_url = ""
            if msg.attachments:
                att = msg.attachments[0]
                att_bytes = await att.read()
                safe_name = re.sub(r'[\\/:*?"<>|]', "_", f"{formal_name}_{att.filename}")
                icon_url = upload_icon_via_gas(att_bytes, safe_name, att.content_type or "image/png", role_name) or att.url

            member = guild.get_member(msg.author.id)
            if member is None:
                try:
                    member = await guild.fetch_member(msg.author.id)
                except discord.NotFound:
                    member = None
            if member:
                try:
                    await member.add_roles(role_obj)
                except discord.Forbidden:
                    pass

            if formal_name in by_formal_name:
                row_idx, existing = by_formal_name[formal_name]
                main_r, sub_r = existing[0], existing[1]
                if role_name != main_r and role_name not in sub_r:
                    new_sub = f"{sub_r},{role_name}".strip(",")
                    s_roster.update_cell(row_idx, 2, new_sub)
                if icon_url and not existing[8]:
                    s_roster.update_cell(row_idx, 9, icon_url)
            else:
                cat_name = PERSONAL_CAT_MAP[role_name]
                cat_ow = {
                    guild.default_role: discord.PermissionOverwrite(view_channel=False),
                    guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, manage_channels=True, read_message_history=True),
                }
                p_cat = await ensure_category(guild, cat_name, cat_ow)

                ch_slug = re.sub(r"\s+", "-", formal_name.lower())[:90] or f"room-{msg.author.id}"
                room_ow = dict(cat_ow)
                if member:
                    room_ow[member] = discord.PermissionOverwrite(
                        view_channel=True, send_messages=True, attach_files=True, embed_links=True, read_message_history=True
                    )
                p_ch = await ensure_text_channel(guild, ch_slug, category=p_cat, overwrites=room_ow)

                writer_work = next((w for w in work_rows if w[2].strip() == formal_name), None)
                greeting = build_personal_greeting(role_name, formal_name, ctx, writer_work)
                mention_head = f"{member.mention}\n" if member else ""
                await p_ch.send(mention_head + greeting)

                bot_status = "挨拶送信済" if (role_name != ROLE_WRITER or (writer_work and writer_work[12].strip())) else "仮挨拶済"
                new_row = [
                    role_name, "", formal_name, spoon_id, x_id, str(msg.author.id),
                    "TRUE", bot_status, icon_url, str(p_ch.id), str(msg.id)
                ]
                s_roster.append_row(new_row, value_input_option="USER_ENTERED")
                by_formal_name[formal_name] = (len(roster_rows) + new_count + 1, new_row)
                new_count += 1

            processed_msg_ids.add(str(msg.id))
            try:
                await msg.add_reaction("✅")
            except Exception:
                pass

    await log_to_server(guild, f"✅ `collect_onboarding` 完了：新規個人部屋 {new_count} 件を開設し、`参加者名簿` を更新しました。")


# =============================================================================
# モード3: setup_script_threads（台本師別スレッド作成＆専用Docs案内）
# =============================================================================
async def run_setup_script_threads(guild: discord.Guild, ss: gspread.Spreadsheet, ctx: dict):
    f_script = discord.utils.get(guild.forums, name=FORUM_SCRIPT)
    if not f_script:
        raise RuntimeError(f"`{FORUM_SCRIPT}` が見つかりません。")

    s_roster = ss.worksheet("参加者名簿")
    s_works = ss.worksheet("作品情報まとめ")
    s_prog = ss.worksheet("チーム進行表")

    roster = [pad_row(r, 11) for r in s_roster.get_all_values()]
    work_rows = [pad_row(r, 19) for r in s_works.get_all_values()[1:6]]

    count = 0
    for i, w in enumerate(work_rows):
        row_num = i + 2
        q_no = w[0] or str(i + 1)
        writer_name = w[2].strip()
        doc_url = w[12].strip()
        if not writer_name:
            continue

        title_prefix = f"【{q_no}問目】"
        full_title = f"【{q_no}問目】台本（{writer_name}）"
        body = (
            f"{writer_name}さん専用の台本執筆・提出スレッドです。\n"
            f"台本は以下の専用Googleドキュメントへ直接ご執筆ください！\n\n"
            f"▼ 執筆用Googleドキュメント\n"
            f"{doc_url or '（※主催よりリンク設置後にお知らせします）'}\n\n"
            f"台本が完成しましたら（最終締切：**{ctx['d_script_end']}**／完成次第いつでも提出可）、こちらのスレッドに以下の作品情報を返信して提出完了としてください。確認後、メンバーが揃い次第チーム部屋を公開いたします！\n\n"
            f"- 題材ワード：\n"
            f"- 作品タイトル：\n"
            f"- 想定上演尺（目安4〜6分／文字数）：約〇分（約〇〇〇〇文字）\n"
            f"- 登場人物一覧（役名・人数・性別目安・簡単な役柄）：\n"
            f"- 演者・編集師への申し送り（もしあれば）："
        )
        thread = await ensure_forum_thread(f_script, title_prefix, full_title, body)
        s_works.update_cell(row_num, 17, str(thread.id))  # Q列: 台本スレッドID
        if doc_url:
            s_prog.update_cell(row_num, 8, "共有済")       # H列: 専用Docs共有
        count += 1

        # 個人部屋が「仮挨拶済」の台本師に正式な執筆条件＆専用Docsを送信
        for r_idx, r_data in enumerate(roster[1:], start=2):
            if r_data[2].strip() == writer_name and r_data[7] == "仮挨拶済" and doc_url:
                p_ch = guild.get_channel(int(r_data[9])) if r_data[9].isdigit() else None
                if p_ch:
                    await p_ch.send(build_personal_greeting(ROLE_WRITER, writer_name, ctx, w))
                    s_roster.update_cell(r_idx, 8, "挨拶送信済")

    await log_to_server(guild, f"✅ `setup_script_threads` 完了：{count} 問分の台本提出スレッドを設置しました。")


# =============================================================================
# モード4: sync_submissions（作品情報まとめ ＆ チーム進行表 への提出同期）
# =============================================================================
async def run_sync_submissions(guild: discord.Guild, ss: gspread.Spreadsheet, ctx: dict):
    s_works = ss.worksheet("作品情報まとめ")
    s_prog = ss.worksheet("チーム進行表")
    work_rows = [pad_row(r, 19) for r in s_works.get_all_values()[1:6]]
    prog_rows = [pad_row(r, 17) for r in s_prog.get_all_values()[1:6]]

    script_updates = 0
    audio_updates = 0

    f_script = discord.utils.get(guild.forums, name=FORUM_SCRIPT)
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
                word = parse_field(msg.content, ["題材ワード", "題材"])
                title = parse_field(msg.content, ["作品タイトル", "タイトル", "作品名"])
                dur = parse_field(msg.content, ["想定上演尺", "想定尺", "上演尺"])
                chars = parse_field(msg.content, ["登場人物", "申し送り"])

                if title or "タイトル" in msg.content or prog_rows[i][8] != "提出済":
                    if title:
                        s_works.update_cell(row_num, 9, title)   # I列: 作品タイトル
                    if word:
                        s_works.update_cell(row_num, 10, word)   # J列: 題材ワード
                    if dur:
                        m_num = re.search(r"(\d+)", dur)
                        s_works.update_cell(row_num, 11, m_num.group(1) if m_num else dur)
                    if chars:
                        s_works.update_cell(row_num, 12, chars)  # L列: 登場人物・執筆メモ

                    s_prog.update_cell(row_num, 7, "確定済")      # G列: ワード確定
                    if prog_rows[i][8] != "提出済":
                        s_prog.update_cell(row_num, 9, "提出済")  # I列: 台本完成
                        script_updates += 1
                    try:
                        await msg.add_reaction("✅")
                    except Exception:
                        pass
                    break

    f_audio = discord.utils.get(guild.forums, name=FORUM_AUDIO)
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
                url_m = re.search(r"(https?://\S+)", msg.content)
                dur = parse_field(msg.content, ["再生時間", "尺", "時間"])
                if url_m:
                    s_works.update_cell(row_num, 14, url_m.group(1))  # N列: 完成音源URL
                    if dur:
                        s_works.update_cell(row_num, 15, dur)         # O列: 再生時間
                    if prog_rows[i][13] != "完パケ済":
                        s_prog.update_cell(row_num, 14, "完パケ済")    # N列: 完成音源提出
                        audio_updates += 1
                    try:
                        await msg.add_reaction("✅")
                    except Exception:
                        pass
                    break

    await log_to_server(guild, f"✅ `sync_submissions` 完了：台本提出 {script_updates} 件 ／ 完成音源 {audio_updates} 件を `チーム進行表` と `作品情報まとめ` に反映しました。")


# =============================================================================
# モード5: setup_team_room（チームカテゴリー順次公開）
# =============================================================================
async def update_team_roster_channel(guild: discord.Guild, work_rows: List[List[str]], prog_rows: List[List[str]], ctx: dict):
    ch = discord.utils.get(guild.text_channels, name="チーム編成一覧")
    if not ch:
        return
    lines = [f"# ⍟ 『{ctx['title_label']}』チーム編成一覧\n"]
    for i, w in enumerate(work_rows):
        q_no = w[0] or str(i + 1)
        pub = prog_rows[i][9] if i < len(prog_rows) else "未公開"
        if pub != "公開済":
            lines.append(f"## 【{q_no}問目】（準備中）\n")
            continue
        title = w[8].strip() or "（タイトル未定）"
        writer = w[2].strip() or "―"
        actors = " ／ ".join([w[idx].strip() for idx in (3, 4, 5, 6) if w[idx].strip()]) or "―"
        editor = w[7].strip() or "―"
        lines.append(f"## 【{q_no}問目】『{title}』\n- 台本：{writer}\n- 演者：{actors}\n- 編集：{editor}\n")

    content = "\n".join(lines)
    edited = False
    async for m in ch.history(limit=5, oldest_first=True):
        if m.author == guild.me:
            await m.edit(content=content)
            edited = True
            break
    if not edited:
        await ch.send(content)


async def run_setup_team_room(guild: discord.Guild, ss: gspread.Spreadsheet, ctx: dict, target_q: str):
    s_roster = ss.worksheet("参加者名簿")
    s_works = ss.worksheet("作品情報まとめ")
    s_prog = ss.worksheet("チーム進行表")

    roster_map = {
        r[2].strip(): int(r[5].strip())
        for r in [pad_row(x, 11) for x in s_roster.get_all_values()[1:]]
        if r[2].strip() and r[5].strip().isdigit()
    }
    work_rows = [pad_row(r, 19) for r in s_works.get_all_values()[1:6]]
    prog_rows = [pad_row(r, 17) for r in s_prog.get_all_values()[1:6]]

    r_guest = await ensure_role(guild, ROLE_GUEST, hoist=True)
    published_now = []

    for i, w in enumerate(work_rows):
        row_num = i + 2
        q_no = str(w[0]).strip() or str(i + 1)
        writer_name = w[2].strip()
        actor_names = [w[idx].strip() for idx in (3, 4, 5, 6) if w[idx].strip()]
        editor_name = w[7].strip()
        title = w[8].strip()
        est_min = w[10].strip() or "5"
        doc_url = w[12].strip()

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

        team_role = await ensure_role(guild, f"{q_no}問目", hoist=False)

        writer_id = roster_map.get(writer_name)
        actor_ids = [roster_map.get(a) for a in actor_names]
        editor_id = roster_map.get(editor_name)

        for mid in set(mid for mid in ([writer_id] + actor_ids + [editor_id]) if mid):
            mem = guild.get_member(mid)
            if mem is None:
                try:
                    mem = await guild.fetch_member(mid)
                except discord.NotFound:
                    mem = None
            if mem:
                try:
                    await mem.add_roles(team_role)
                except discord.Forbidden:
                    pass

        cat_title = f"【{q_no}問目】{title}" if title else f"【{q_no}問目】"
        team_ow = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            r_guest: discord.PermissionOverwrite(view_channel=False),
            team_role: discord.PermissionOverwrite(
                view_channel=True, send_messages=True, connect=True, speak=True,
                attach_files=True, embed_links=True, create_public_threads=True,
                send_messages_in_threads=True, read_message_history=True
            ),
            guild.me: discord.PermissionOverwrite(
                view_channel=True, send_messages=True, manage_channels=True,
                manage_threads=True, connect=True, read_message_history=True
            ),
        }

        existing_cat = next((c for c in guild.categories if c.name.startswith(f"【{q_no}問目】")), None)
        if existing_cat:
            await existing_cat.edit(name=cat_title, overwrites=team_ow)
            t_cat = existing_cat
        else:
            t_cat = await guild.create_category(name=cat_title, overwrites=team_ow)

        personal_positions = [c.position for c in guild.categories if c.name.startswith("個人部屋（")]
        if personal_positions:
            target_pos = max(0, min(personal_positions))
            if t_cat.position >= target_pos:
                try:
                    await t_cat.edit(position=target_pos)
                except Exception:
                    pass

        actor_names_str = " ／ ".join(actor_names) or "（未定）"
        writer_mention = f"<@{writer_id}>" if writer_id else f"**{writer_name}**"
        actor_mentions = " ".join([f"<@{aid}>" for aid in actor_ids if aid]) or actor_names_str
        editor_mention = f"<@{editor_id}>" if editor_id else (editor_name or "（未定）")

        script_msg = (
            f"{team_role.mention}\n"
            f"【{q_no}問目】『{title or '（タイトル未定）'}』のチーム部屋を公開しました！\n"
            f"本作の台本および作品情報は以下の通りです。\n\n"
            f"- **作品タイトル**：{title or '（未定）'}\n"
            f"- **台本師**：{writer_name}\n"
            f"- **演者**：{actor_names_str}\n"
            f"- **編集師**：{editor_name or '（未定）'}\n"
            f"- **想定上演尺**：約{est_min}分\n"
            f"- **台本Googleドキュメント**：{doc_url or '（後ほど共有）'}\n\n"
            f"（※題材ワードおよび作品内容は、公式の情報解禁および本番上演まで外部へ口外しないようお願いいたします）"
        )
        await ensure_text_channel(guild, "台本置き場", category=t_cat, initial_text=script_msg)

        meet_msg = (
            f"{team_role.mention}\n"
            f"こちらは【{q_no}問目】チームの打ち合わせチャンネルです！\n"
            f"本企画では、**台本師の {writer_mention} さん主導**でチームの制作進行（読み合わせの日程調整、役柄・演出イメージの共有、収録スケジュールの目安決めなど）を進めていただきます。\n\n"
            f"まずはメンバー全員の簡単な自己紹介からスタートし、{writer_mention} さんの案内に沿ってスケジュール調整を進めてください！\n\n"
            f"完成音源（4〜6分目安）の最終提出締切は **{ctx['d_audio_end']}** です。素敵な作品になるよう、楽しく進めていきましょう！"
        )
        await ensure_text_channel(guild, "打ち合わせ", category=t_cat, initial_text=meet_msg)

        f_share = await ensure_forum_channel(
            guild, "📂収録・編集音源共有", t_cat, overwrites=team_ow,
            topic="収録データの提出および仮組・リテイク音源の共有フォーラム（ギガワタス保持期間60日）"
        )
        share_msg = (
            f"演者：{actor_mentions}\n"
            f"編集師：{editor_mention}\n\n"
            f"収録データの提出および仮組・リテイク音源の共有はこちらのフォーラムで行ってください！\n\n"
            f"■ ファイル共有ルール\n"
            f"- アップロード先は**「ギガワタス」**を使用し、保持期間は**「60日」**に設定してください（パスワード不要）。\n"
            f"- ファイル名は編集師さんが判別しやすいよう `【{q_no}問目】役名_演者名.wav`（または `.mp3`）の形式で統一をお願いします。\n"
            f"- 音源や仮組をアップロードした際は、確認してほしい相手（台本師・演者・編集師）へメンションを付けて投稿してください。\n"
            f"- 最終完成した音源は、編集師さんより提出専用スペースの `{FORUM_AUDIO}` 内「【{q_no}問目】完成音源」スレッドへご提出をお願いします（最終締切：**{ctx['d_audio_end']}**）。"
        )
        await ensure_forum_thread(f_share, "収録・仮組共有", "収録・仮組共有スレッド", share_msg)

        cast_ow = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            r_guest: discord.PermissionOverwrite(view_channel=False),
            team_role: discord.PermissionOverwrite(view_channel=False),
            guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, manage_channels=True, attach_files=True),
        }
        cast_ch = await ensure_text_channel(guild, "cast投稿コピペ用", category=t_cat, overwrites=cast_ow)

        if discord.utils.get(t_cat.voice_channels, name="読み合わせ") is None:
            await guild.create_voice_channel(name="読み合わせ", category=t_cat)

        s_prog.update_cell(row_num, 10, "公開済")               # J列: 部屋公開
        s_works.update_cell(row_num, 18, str(t_cat.id))        # R列: チームカテゴリーID
        s_works.update_cell(row_num, 19, str(cast_ch.id))      # S列: CASTコピペCH_ID
        prog_rows[i][9] = "公開済"
        published_now.append(f"【{q_no}問目】")

    await update_team_roster_channel(guild, work_rows, prog_rows, ctx)
    summary = "、".join(published_now) if published_now else "該当なし（条件未達または公開済）"
    await log_to_server(guild, f"✅ `setup_team_room` (target={target_q}) 完了：公開チーム → {summary}")


# =============================================================================
# モード6 & 7: post_announcement / post_progress
# =============================================================================
async def run_post_announcement(guild: discord.Guild, ss: gspread.Spreadsheet, ann_id: str):
    s_text = ss.worksheet("定期文・X告知")
    rows = s_text.get_all_values()[1:]
    body = next((r[4] for r in rows if len(r) > 4 and r[0].strip().upper() == ann_id.strip().upper()), "")
    if not body:
        raise RuntimeError(f"`定期文・X告知` シートに ID `{ann_id}` が見つかりません。")

    ch = discord.utils.get(guild.text_channels, name="全体お知らせ")
    if not ch:
        raise RuntimeError("`#全体お知らせ` チャンネルが見つかりません。")
    await ch.send(body)
    await log_to_server(guild, f"✅ `post_announcement` 完了：`{ann_id}` を `#全体お知らせ` へ送信しました。")


async def run_post_progress(guild: discord.Guild, ss: gspread.Spreadsheet, ctx: dict):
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
        step, bar, label = 2, "[■■□□□]", "全台本FIX・各チーム読み合わせ＆収録フェーズ"
    else:
        step, bar, label = 1, "[■□□□□]", "台本執筆＆順次チーム公開フェーズ"

    msg = (
        f"## ⍟ 『{ctx['title_label']}』現在の制作進捗\n"
        f"**{bar} Step {step}/5：{label}**\n"
        f"- 完成台本提出：{scripts_done} / 5 問（最終締切：{ctx['d_script_end']}）\n"
        f"- チーム部屋公開：{teams_pub} / 5 問\n"
        f"- 完成音源提出：{audios_done} / 5 問（最終締切：{ctx['d_audio_end']}）"
    )
    ch = discord.utils.get(guild.text_channels, name="全体お知らせ")
    if ch:
        await ch.send(msg)
    await log_to_server(guild, f"✅ `post_progress` 完了：Step {step}/5 進捗バーを投稿しました。")


# =============================================================================
# モード8: distribute_cast_guide（#cast投稿コピペ用 解禁＆10通分割送信）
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
    guild: discord.Guild, ss: gspread.Spreadsheet, creds: Credentials, ctx: dict, target_q: str
):
    s_works = ss.worksheet("作品情報まとめ")
    s_prog = ss.worksheet("チーム進行表")
    work_rows = [pad_row(r, 19) for r in s_works.get_all_values()[1:6]]
    sent_teams = []

    for i, w in enumerate(work_rows):
        row_num = i + 2
        q_no = str(w[0]).strip() or str(i + 1)
        if target_q.isdigit() and q_no != target_q:
            continue

        team_role = discord.utils.get(guild.roles, name=f"{q_no}問目")
        cast_ch_id = w[18].strip()
        cast_ch = guild.get_channel(int(cast_ch_id)) if cast_ch_id.isdigit() else None
        if cast_ch is None:
            t_cat = next((c for c in guild.categories if c.name.startswith(f"【{q_no}問目】")), None)
            if t_cat:
                cast_ch = discord.utils.get(t_cat.text_channels, name="cast投稿コピペ用")
        if cast_ch is None or team_role is None:
            continue

        await cast_ch.set_permissions(team_role, view_channel=True, send_messages=False, read_message_history=True)

        already_sent = False
        async for _ in cast_ch.history(limit=1):
            already_sent = True
        if already_sent:
            continue

        writer = w[2].strip() or "（台本師）"
        actors = [w[idx].strip() for idx in (3, 4, 5, 6) if w[idx].strip()]
        editor = w[7].strip() or "（編集師）"
        title = w[8].strip() or f"第{q_no}問作品"
        thumb_ref = w[15].strip()
        wl, wr = ctx["wrap_l"], ctx["wrap_r"]

        actors_block = actors[0] if actors else "（演者）"
        if len(actors) > 1:
            actors_block += "\n" + "\n".join(f"   {a}" for a in actors[1:])

        hashtag_line = f"{ctx['common_hashtag']} #声劇".strip() if ctx["common_hashtag"] else "#声劇"
        comment_text = (
            f"{wl} {title} {wr}\n"
            f"台本：{writer}\n"
            f"演者：{actors_block}\n"
            f"編集：{editor}\n\n"
            f"『{ctx['title_label']}』\n"
            f"主催 ：{ctx['host_name']}\n"
            f"ゲスト：{ctx['guest_name']}\n"
            f"開催日：{ctx['d_cast_short']}20:00~"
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

        for m_text in messages_1_to_9:
            await cast_ch.send(m_text)
            await asyncio.sleep(0.35)

        thumb_data = download_thumbnail(thumb_ref, creds)
        if thumb_data:
            img_bytes, fname = thumb_data
            await cast_ch.send(file=discord.File(io.BytesIO(img_bytes), filename=fname))

        s_prog.update_cell(row_num, 16, "解禁済")  # P列: CAST解禁
        sent_teams.append(f"【{q_no}問目】")

    await log_to_server(guild, f"✅ `distribute_cast_guide` 完了：解禁＆10通分割送信 → {'、'.join(sent_teams) or '対象なし'}")


# =============================================================================
# モード9: cleanup_debug（デバッグ専用リセット）
# =============================================================================
async def run_cleanup_debug(guild: discord.Guild, ss: gspread.Spreadsheet, ctx: dict, scope: str):
    if not ctx["debug_allowed"]:
        raise RuntimeError("`設定・マスタ` B20「デバッグリセット許可」が FALSE のためリセットを中止しました。")

    deleted_ch = 0
    for cat in list(guild.categories):
        is_dynamic = cat.name.startswith("【") or cat.name.startswith("個人部屋（")
        is_fixed = cat.name in (CAT_INFO, CAT_COMM, CAT_SUBMIT)
        if is_dynamic or (scope == "full_reset" and is_fixed):
            for ch in list(cat.channels):
                await ch.delete()
                deleted_ch += 1
            await cat.delete()

    if scope == "full_reset":
        for r_name in [ROLE_GUEST, ROLE_WRITER, ROLE_EDITOR, ROLE_ACTOR] + TEAM_ROLES:
            r = discord.utils.get(guild.roles, name=r_name)
            if r:
                try:
                    await r.delete()
                except discord.Forbidden:
                    pass

    s_roster = ss.worksheet("参加者名簿")
    if len(s_roster.get_all_values()) > 1:
        s_roster.batch_clear(["A2:K100"])

    s_prog = ss.worksheet("チーム進行表")
    for r in range(2, 7):
        s_prog.update(f"I{r}:P{r}", [["未提出", "未公開", "未実施", "未提出", "未確認", "未提出", "未確認", "未解禁"]])

    s_works = ss.worksheet("作品情報まとめ")
    for r in range(2, 7):
        s_works.update(f"N{r}:O{r}", [["", ""]])
        s_works.update(f"Q{r}:S{r}", [["", "", ""]])

    await log_to_server(guild, f"🧪 `cleanup_debug` ({scope}) 完了：{deleted_ch} チャンネル削除、`参加者名簿` と `チーム進行表` のステータスを初期化しました。")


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
    ann_id = os.environ.get("INPUT_ANNOUNCEMENT_ID", "ANN_01").strip()
    cleanup_scope = os.environ.get("INPUT_CLEANUP_SCOPE", "dynamic_only").strip()

    gc, creds = get_gspread_client()
    ss = gc.open_by_key(sheet_id)
    ctx = build_project_context(ss)
    if not ctx["guild_id"]:
        print("エラー: `設定・マスタ` B12 に DiscordサーバーID を入力してください。", file=sys.stderr)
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
        guild = client.get_guild(ctx["guild_id"])
        try:
            if guild is None:
                raise RuntimeError(f"Botがサーバー (ID: {ctx['guild_id']}) に参加していません。")

            if action == "setup_server":
                await run_setup_server(guild, ss, ctx)
            elif action == "collect_onboarding":
                await run_collect_onboarding(guild, ss, ctx)
            elif action == "setup_script_threads":
                await run_setup_script_threads(guild, ss, ctx)
            elif action == "sync_submissions":
                await run_sync_submissions(guild, ss, ctx)
            elif action == "setup_team_room":
                await run_setup_team_room(guild, ss, ctx, target_q)
            elif action == "post_announcement":
                await run_post_announcement(guild, ss, ann_id)
            elif action == "post_progress":
                await run_post_progress(guild, ss, ctx)
            elif action == "distribute_cast_guide":
                await run_distribute_cast_guide(guild, ss, creds, ctx, target_q)
            elif action == "cleanup_debug":
                await run_cleanup_debug(guild, ss, ctx, cleanup_scope)
            elif action == "cron_sync":
                await run_collect_onboarding(guild, ss, ctx)
                await run_sync_submissions(guild, ss, ctx)
        except Exception as e:
            exit_code = 1
            err_msg = f"❌ エラー発生 ({action}): {e}"
            print(err_msg, file=sys.stderr)
            if guild:
                await log_to_server(guild, err_msg)
        finally:
            await client.close()

    client.run(token)
    sys.exit(exit_code)


if __name__ == "__main__":
    main()
