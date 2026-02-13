import os
import random
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone, timedelta
from typing import Dict, List, Optional, Tuple

import discord
from discord import app_commands
from discord.ext import commands
from dotenv import load_dotenv


load_dotenv()

TOKEN = os.getenv("DISCORD_TOKEN")

if not TOKEN:
    raise SystemExit("DISCORD_TOKEN is missing in your environment or .env file.")


DB_PATH = os.path.join(os.path.dirname(__file__), "fishing.db")


RARITY_EMOJIS = {
    "Common": "⚪",
    "Rare": "🟦",
    "Epic": "🟪",
    "Legendary": "🟧",
    "Mythical": "🔴",
    "Secret": "⚫",
}

RARITY_COLORS = {
    "Common": discord.Color.light_grey(),
    "Rare": discord.Color.blue(),
    "Epic": discord.Color.purple(),
    "Legendary": discord.Color.orange(),
    "Mythical": discord.Color.red(),
    "Secret": discord.Color.from_rgb(0, 0, 0),  # Pure black
}


@dataclass
class VariantConfig:
    key: str
    label: str
    emoji: str
    # cumulative probability thresholds for roll (0–1)
    threshold: float
    xp_multiplier: float
    gold_multiplier: float


# Order by increasing rarity in probability space:
# Golden (most common special), Shiny, Diamond, Rainbow (rarest)
VARIANT_TABLE: List[VariantConfig] = [
    VariantConfig(
        key="GOLDEN",
        label="Golden",
        emoji="🟡",
        threshold=0.015,
        xp_multiplier=1.2,
        gold_multiplier=2.0,
    ),
    VariantConfig(
        key="SHINY",
        label="Shiny",
        emoji="✨",
        threshold=0.025,
        xp_multiplier=1.5,
        gold_multiplier=3.0,
    ),
    VariantConfig(
        key="DIAMOND",
        label="Diamond",
        emoji="💎",
        threshold=0.03,
        xp_multiplier=2.0,
        gold_multiplier=4.0,
    ),
    VariantConfig(
        key="RAINBOW",
        label="Rainbow",
        emoji="🌈",
        threshold=0.032,
        xp_multiplier=2.5,
        gold_multiplier=5.0,
    ),
]


VARIANT_ORDER_FOR_INDEX: List[Tuple[str, str]] = [
    ("NONE", "Normal"),
    ("GOLDEN", "Golden"),
    ("SHINY", "Shiny"),
    ("DIAMOND", "Diamond"),
    ("RAINBOW", "Rainbow"),
]


@dataclass
class QuestDef:
    code: str
    kind: str          # 'daily', 'weekly', 'lifetime'
    description: str
    target: int
    metric: str        # 'catches' or 'sell_fish'


QUESTS: List[QuestDef] = [
    # Daily quests
    QuestDef(
        code="DAILY_CATCH_25",
        kind="daily",
        description="Catch 25 fish today.",
        target=25,
        metric="catches",
    ),
    QuestDef(
        code="DAILY_SELL_50",
        kind="daily",
        description="Sell 50 fish today.",
        target=50,
        metric="sell_fish",
    ),
    # Weekly quests
    QuestDef(
        code="WEEKLY_CATCH_200",
        kind="weekly",
        description="Catch 200 fish this week.",
        target=200,
        metric="catches",
    ),
    QuestDef(
        code="WEEKLY_SELL_200",
        kind="weekly",
        description="Sell 200 fish this week.",
        target=200,
        metric="sell_fish",
    ),
    # Lifetime quests – based on total catches, we compute via stats
    QuestDef(
        code="LIFETIME_CATCH_500",
        kind="lifetime",
        description="Reach a total of 500 catches.",
        target=500,
        metric="catches",
    ),
]

QUESTS_BY_KIND: Dict[str, List[QuestDef]] = {"daily": [], "weekly": [], "lifetime": []}
for q in QUESTS:
    QUESTS_BY_KIND.setdefault(q.kind, []).append(q)


# Biomes and fish tables (weights are relative, not direct percentages)
BIOMES: Dict[str, dict] = {
    "Pond": {
        "level_required": 1,
        "emoji": "🏞️",
        "fish": [
            # Baseline biome - weights adjusted for proper rarity
            # Epic: ~1 in 25 (4%), Legendary: ~1 in 100 (1%)
            {"name": "Common Carp", "rarity": "Common", "xp": 5, "value": 2, "weight": 3500},
            {"name": "River Trout", "rarity": "Common", "xp": 5, "value": 2, "weight": 3000},
            {"name": "Silver Herring", "rarity": "Common", "xp": 6, "value": 3, "weight": 2000},
            {"name": "Golden Koi", "rarity": "Rare", "xp": 15, "value": 15, "weight": 800},
            {"name": "Crystal Pike", "rarity": "Rare", "xp": 18, "value": 18, "weight": 400},
            {"name": "Shadow Salmon", "rarity": "Epic", "xp": 40, "value": 60, "weight": 400},  # ~1 in 25
            {"name": "Mythic Leviathan", "rarity": "Legendary", "xp": 100, "value": 250, "weight": 100},  # ~1 in 100
        ],
    },
    "River": {
        "level_required": 5,
        "emoji": "🌊",
        "fish": [
            # Slightly higher rewards than Pond (about 1.5x on average)
            {"name": "Rocky Chub", "rarity": "Common", "xp": 11, "value": 5, "weight": 3000},
            {"name": "Striped Bass", "rarity": "Common", "xp": 12, "value": 6, "weight": 2500},
            {"name": "Steelhead Trout", "rarity": "Rare", "xp": 30, "value": 30, "weight": 1000},
            {"name": "River Catfish", "rarity": "Rare", "xp": 33, "value": 36, "weight": 600},
            {"name": "Thunder Salmon", "rarity": "Epic", "xp": 68, "value": 120, "weight": 400},  # ~1 in 25
            {"name": "Ancient Sturgeon", "rarity": "Legendary", "xp": 180, "value": 450, "weight": 100},  # ~1 in 100
        ],
    },
    "Ocean": {
        "level_required": 10,
        "emoji": "🌅",
        "fish": [
            # Highest rewards (roughly 2x Pond baseline)
            {"name": "Coral Snapper", "rarity": "Common", "xp": 18, "value": 8, "weight": 2500},
            {"name": "Lagoon Tuna", "rarity": "Common", "xp": 20, "value": 10, "weight": 2500},
            {"name": "Sailfin Marlin", "rarity": "Rare", "xp": 50, "value": 60, "weight": 1000},
            {"name": "Moonlight Mackerel", "rarity": "Rare", "xp": 52, "value": 64, "weight": 600},
            {"name": "Tempest Swordfish", "rarity": "Epic", "xp": 110, "value": 200, "weight": 400},  # ~1 in 25
            {"name": "Tidal Leviathan", "rarity": "Legendary", "xp": 300, "value": 800, "weight": 100},  # ~1 in 100
            {"name": "Kraken", "rarity": "Mythical", "xp": 500, "value": 1500, "weight": 10},  # ~1 in 1000
        ],
    },
    "Deep Sea": {
        "level_required": 15,
        "emoji": "🌑",
        "fish": [
            {"name": "Abyssal Angler", "rarity": "Common", "xp": 25, "value": 12, "weight": 2500},
            {"name": "Void Viper", "rarity": "Common", "xp": 28, "value": 14, "weight": 2500},
            {"name": "Phantom Ray", "rarity": "Rare", "xp": 70, "value": 85, "weight": 1000},
            {"name": "Shadowfin Shark", "rarity": "Rare", "xp": 75, "value": 90, "weight": 600},
            {"name": "Abyss Serpent", "rarity": "Epic", "xp": 150, "value": 300, "weight": 400},  # ~1 in 25
            {"name": "Void Leviathan", "rarity": "Legendary", "xp": 400, "value": 1200, "weight": 100},  # ~1 in 100
            {"name": "Elder Abyssal", "rarity": "Mythical", "xp": 750, "value": 2500, "weight": 10},  # ~1 in 1000
            {"name": "The Forgotten One", "rarity": "Secret", "xp": 1500, "value": 5000, "weight": 1},  # ~1 in 10,000
        ],
    },
    "Cosmic Reef": {
        "level_required": 25,
        "emoji": "✨",
        "fish": [
            {"name": "Stardust Minnow", "rarity": "Common", "xp": 35, "value": 18, "weight": 2500},
            {"name": "Nebula Guppy", "rarity": "Common", "xp": 38, "value": 20, "weight": 2500},
            {"name": "Comet Carp", "rarity": "Rare", "xp": 95, "value": 120, "weight": 1000},
            {"name": "Galaxy Grouper", "rarity": "Rare", "xp": 100, "value": 130, "weight": 600},
            {"name": "Solar Serpent", "rarity": "Epic", "xp": 200, "value": 450, "weight": 400},  # ~1 in 25
            {"name": "Nova Whale", "rarity": "Legendary", "xp": 550, "value": 1800, "weight": 100},  # ~1 in 100
            {"name": "Celestial Dragon", "rarity": "Mythical", "xp": 1000, "value": 4000, "weight": 10},  # ~1 in 1000
            {"name": "The Primordial", "rarity": "Secret", "xp": 2500, "value": 10000, "weight": 1},  # ~1 in 10,000
        ],
    },
}


RODS: Dict[str, dict] = {
    "Old Rod": {
        "cost": 0,
        "min_level": 1,
        "rarity_bonus": {"Common": 1.0, "Rare": 1.0, "Epic": 1.0, "Legendary": 1.0, "Mythical": 1.0, "Secret": 1.0},
        "xp_multiplier": 1.0,
        "gold_multiplier": 1.0,
    },
    "Steel Rod": {
        "cost": 500,
        "min_level": 3,
        "rarity_bonus": {"Common": 0.9, "Rare": 1.1, "Epic": 1.15, "Legendary": 1.2, "Mythical": 1.25, "Secret": 1.3},
        "xp_multiplier": 1.1,
        "gold_multiplier": 1.05,
    },
    "Crystal Rod": {
        "cost": 2000,
        "min_level": 8,
        "rarity_bonus": {"Common": 0.8, "Rare": 1.2, "Epic": 1.3, "Legendary": 1.4, "Mythical": 1.5, "Secret": 1.6},
        "xp_multiplier": 1.2,
        "gold_multiplier": 1.15,
    },
    "Titanium Rod": {
        "cost": 5000,
        "min_level": 12,
        "rarity_bonus": {"Common": 0.7, "Rare": 1.3, "Epic": 1.5, "Legendary": 1.7, "Mythical": 1.9, "Secret": 2.1},
        "xp_multiplier": 1.35,
        "gold_multiplier": 1.25,
    },
    "Mythril Rod": {
        "cost": 20000,
        "min_level": 20,
        "rarity_bonus": {"Common": 0.6, "Rare": 1.4, "Epic": 1.7, "Legendary": 2.0, "Mythical": 2.3, "Secret": 2.6},
        "xp_multiplier": 1.5,
        "gold_multiplier": 1.4,
    },
    "Legendary Rod": {
        "cost": 50000,
        "min_level": 40,
        "rarity_bonus": {"Common": 0.5, "Rare": 1.5, "Epic": 2.0, "Legendary": 2.5, "Mythical": 3.0, "Secret": 3.5},
        "xp_multiplier": 1.75,
        "gold_multiplier": 1.6,
    },
}


def init_db() -> None:
    """Create or upgrade tables as needed."""
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()

    # Users table
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY,
            xp INTEGER NOT NULL DEFAULT 0,
            level INTEGER NOT NULL DEFAULT 1,
            gold INTEGER NOT NULL DEFAULT 0,
            current_biome TEXT NOT NULL DEFAULT 'Pond',
            current_rod TEXT NOT NULL DEFAULT 'Old Rod',
            total_catches INTEGER NOT NULL DEFAULT 0,
            total_gold_earned INTEGER NOT NULL DEFAULT 0
        )
        """
    )

    # Inventory table
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS inventory (
            user_id INTEGER NOT NULL,
            fish_name TEXT NOT NULL,
            rarity TEXT NOT NULL,
            variant TEXT NOT NULL DEFAULT 'NONE',
            count INTEGER NOT NULL DEFAULT 0,
            locked INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (user_id, fish_name, variant)
        )
        """
    )

    # If an older schema exists where the PRIMARY KEY was only (user_id, fish_name),
    # migrate it to the new schema that also includes variant.
    cur.execute(
        """
        SELECT sql FROM sqlite_master
        WHERE type = 'table' AND name = 'inventory'
        """
    )
    row = cur.fetchone()
    if row and "PRIMARY KEY (user_id, fish_name)" in row[0]:
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS inventory_new (
                user_id INTEGER NOT NULL,
                fish_name TEXT NOT NULL,
                rarity TEXT NOT NULL,
                variant TEXT NOT NULL DEFAULT 'NONE',
                count INTEGER NOT NULL DEFAULT 0,
                locked INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (user_id, fish_name, variant)
            )
            """
        )
        cur.execute(
            """
            INSERT OR IGNORE INTO inventory_new (user_id, fish_name, rarity, variant, count, locked)
            SELECT
                user_id,
                fish_name,
                rarity,
                COALESCE(variant, 'NONE'),
                COALESCE(count, 0),
                COALESCE(locked, 0)
            FROM inventory
            """
        )
        cur.execute("DROP TABLE inventory")
        cur.execute("ALTER TABLE inventory_new RENAME TO inventory")

    # Best-effort migrations for older schemas (add columns if missing)
    for stmt in [
        "ALTER TABLE users ADD COLUMN gold INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE users ADD COLUMN current_biome TEXT NOT NULL DEFAULT 'Pond'",
        "ALTER TABLE users ADD COLUMN current_rod TEXT NOT NULL DEFAULT 'Old Rod'",
        "ALTER TABLE users ADD COLUMN total_catches INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE users ADD COLUMN total_gold_earned INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE users ADD COLUMN last_daily_claim INTEGER",
        "ALTER TABLE users ADD COLUMN daily_streak INTEGER NOT NULL DEFAULT 0",
    ]:
        try:
            cur.execute(stmt)
        except sqlite3.OperationalError:
            pass

    for stmt in [
        "ALTER TABLE inventory ADD COLUMN variant TEXT NOT NULL DEFAULT 'NONE'",
        "ALTER TABLE inventory ADD COLUMN locked INTEGER NOT NULL DEFAULT 0",
    ]:
        try:
            cur.execute(stmt)
        except sqlite3.OperationalError:
            pass

    # Ensure we have a UNIQUE constraint on (user_id, fish_name, variant)
    # so the ON CONFLICT clause in add_fish_to_inventory works even on old schemas.
    try:
        cur.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS idx_inventory_user_fish_variant
            ON inventory(user_id, fish_name, variant)
            """
        )
    except sqlite3.OperationalError:
        # If this fails for some reason, we still continue; it just means
        # the index or an equivalent constraint already exists.
        pass

    # Track which fish a user has ever caught so index entries persist
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS caught_fish (
            user_id INTEGER NOT NULL,
            fish_name TEXT NOT NULL,
            variant TEXT NOT NULL DEFAULT 'NONE',
            PRIMARY KEY (user_id, fish_name, variant)
        )
        """
    )

    # Seed caught_fish from current inventory so existing players keep their index entries
    cur.execute(
        """
        INSERT OR IGNORE INTO caught_fish (user_id, fish_name, variant)
        SELECT user_id, fish_name, COALESCE(variant, 'NONE') FROM inventory
        """
    )

    # Images per fish (for catch embeds)
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS fish_images (
            fish_name TEXT PRIMARY KEY,
            image_url TEXT NOT NULL
        )
        """
    )

    # Activity log for time-based leaderboards
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS activity_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            kind TEXT NOT NULL, -- 'FISH' or 'SELL'
            xp_gain INTEGER NOT NULL DEFAULT 0,
            gold_gain INTEGER NOT NULL DEFAULT 0,
            created_at INTEGER NOT NULL
        )
        """
    )

    # Quest progress tracking
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS quest_progress (
            user_id INTEGER NOT NULL,
            quest_code TEXT NOT NULL,
            kind TEXT NOT NULL,          -- 'daily', 'weekly', 'lifetime'
            period_key INTEGER NOT NULL, -- e.g. YYYYMMDD for daily, YYYYWW for weekly, 0 for lifetime
            progress INTEGER NOT NULL DEFAULT 0,
            completed INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (user_id, quest_code, period_key)
        )
        """
    )

    # Variant-specific images
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS fish_variant_images (
            fish_name TEXT NOT NULL,
            variant TEXT NOT NULL,
            image_url TEXT NOT NULL,
            PRIMARY KEY (fish_name, variant)
        )
        """
    )

    # Owned rods tracking
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS owned_rods (
            user_id INTEGER NOT NULL,
            rod_name TEXT NOT NULL,
            PRIMARY KEY (user_id, rod_name)
        )
        """
    )
    
    # Seed owned_rods with Old Rod for all existing users (it's free)
    cur.execute(
        """
        INSERT OR IGNORE INTO owned_rods (user_id, rod_name)
        SELECT user_id, 'Old Rod' FROM users
        """
    )

    conn.commit()
    conn.close()


def get_connection():
    # Small timeout helps avoid "database is locked" errors when multiple
    # commands hit the DB at nearly the same time.
    return sqlite3.connect(DB_PATH, timeout=5.0)


def _current_period_key(kind: str) -> int:
    """Return an integer key for the current period for the given quest kind."""
    now = datetime.now(timezone.utc)
    if kind == "daily":
        return int(now.strftime("%Y%m%d"))
    if kind == "weekly":
        iso_year, iso_week, _ = now.isocalendar()
        return iso_year * 100 + iso_week
    # lifetime quests share a single period key
    return 0


def _increment_quest_progress(user_id: int, quest: QuestDef, amount: int) -> None:
    """Increment progress for a quest for this user."""
    if amount <= 0:
        return

    conn = get_connection()
    cur = conn.cursor()

    period_key = _current_period_key(quest.kind)

    cur.execute(
        """
        INSERT OR IGNORE INTO quest_progress (user_id, quest_code, kind, period_key, progress, completed)
        VALUES (?, ?, ?, ?, 0, 0)
        """,
        (user_id, quest.code, quest.kind, period_key),
    )

    cur.execute(
        """
        SELECT progress, completed
        FROM quest_progress
        WHERE user_id = ? AND quest_code = ? AND period_key = ?
        """,
        (user_id, quest.code, period_key),
    )
    row = cur.fetchone()
    if not row:
        conn.close()
        return
    progress, completed = row
    if completed:
        conn.close()
        return

    progress = int(progress) + amount
    done = 1 if progress >= quest.target else 0

    cur.execute(
        """
        UPDATE quest_progress
        SET progress = ?, completed = ?
        WHERE user_id = ? AND quest_code = ? AND period_key = ?
        """,
        (progress, done, user_id, quest.code, period_key),
    )

    conn.commit()
    conn.close()


def update_quests_on_fish(user_id: int, fish_caught: int) -> None:
    """Update daily/weekly quests that track catches."""
    for kind in ("daily", "weekly"):
        for quest in QUESTS_BY_KIND.get(kind, []):
            if quest.metric == "catches":
                _increment_quest_progress(user_id, quest, fish_caught)


def update_quests_on_sell(user_id: int, fish_sold: int) -> None:
    """Update daily/weekly quests that track fish sold."""
    if fish_sold <= 0:
        return
    for kind in ("daily", "weekly"):
        for quest in QUESTS_BY_KIND.get(kind, []):
            if quest.metric == "sell_fish":
                _increment_quest_progress(user_id, quest, fish_sold)


def get_quest_status_for_user(user_id: int) -> Dict[str, List[Tuple[QuestDef, int, bool]]]:
    """
    Return quest status grouped by kind.
    For each quest, returns (QuestDef, progress, completed).
    """
    results: Dict[str, List[Tuple[QuestDef, int, bool]]] = {
        "daily": [],
        "weekly": [],
        "lifetime": [],
    }

    now = datetime.now(timezone.utc)
    current_daily = _current_period_key("daily")
    current_weekly = _current_period_key("weekly")

    conn = get_connection()
    cur = conn.cursor()

    cur.execute(
        """
        SELECT quest_code, kind, period_key, progress, completed
        FROM quest_progress
        WHERE user_id = ?
        """,
        (user_id,),
    )
    rows = cur.fetchall()
    conn.close()

    progress_map: Dict[Tuple[str, int], Tuple[int, bool, str]] = {}
    for quest_code, kind, period_key, progress, completed in rows:
        key = (quest_code, period_key)
        progress_map[key] = (int(progress), bool(completed), kind)

    for kind, quests in QUESTS_BY_KIND.items():
        for quest in quests:
            if quest.kind == "daily":
                period_key = current_daily
            elif quest.kind == "weekly":
                period_key = current_weekly
            else:  # lifetime – base it on total_catches directly
                # For lifetime, derive progress from total_catches so it
                # stays in sync even if quests were added later.
                total_catches = get_total_catches(user_id)
                progress = min(total_catches, quest.target)
                completed = progress >= quest.target
                results[kind].append((quest, progress, completed))
                continue

            progress, completed, _ = progress_map.get(
                (quest.code, period_key), (0, False, kind)
            )
            results[kind].append((quest, progress, completed))

    return results


def claim_daily_reward(user_id: int) -> Tuple[bool, str]:
    """
    Claim the daily reward for a user.
    Returns (success, message_for_user).
    Daily reward grants XP only; gold still only comes from selling fish.
    """
    conn = get_connection()
    cur = conn.cursor()

    ensure_user(user_id)

    cur.execute(
        "SELECT last_daily_claim, daily_streak FROM users WHERE user_id = ?",
        (user_id,),
    )
    row = cur.fetchone()

    today = datetime.now(timezone.utc).date()
    today_key = int(today.strftime("%Y%m%d"))

    last_claim_key = None
    streak = 0
    if row:
        last_claim_key, streak = row
        streak = int(streak or 0)

    if last_claim_key == today_key:
        conn.close()
        return False, "✅ You have already claimed your daily reward today."

    # Determine if this is a consecutive day
    if last_claim_key is not None:
        last_date = datetime.strptime(str(last_claim_key), "%Y%m%d").date()
        if (today - last_date).days == 1:
            streak += 1
        else:
            streak = 1
    else:
        streak = 1

    # Simple XP reward scaling with streak (original balance)
    base_xp = 50
    bonus_per_streak = 10
    capped_streak = min(streak, 10)
    xp_reward = base_xp + bonus_per_streak * (capped_streak - 1)

    cur.execute(
        "UPDATE users SET last_daily_claim = ?, daily_streak = ? WHERE user_id = ?",
        (today_key, streak, user_id),
    )
    conn.commit()
    conn.close()

    new_xp, new_level, leveled_up = add_xp(user_id, xp_reward)

    parts = [
        f"🎁 You claimed your daily reward and gained **{xp_reward} XP**.",
        f"🔥 Daily streak: **{streak}** day(s).",
        f"🎣 Level: **{new_level}** ({new_xp}/{new_level * 100} XP to next level)",
    ]
    if leveled_up:
        parts.append(f"🌟 You leveled up to **level {new_level}**!")

    return True, "\n".join(parts)


def ensure_user(user_id: int) -> Tuple[int, int, int, str, str]:
    """Return (xp, level, gold, biome, rod) for a user, creating default if needed."""
    conn = get_connection()
    cur = conn.cursor()

    cur.execute(
        """
        INSERT OR IGNORE INTO users (user_id, xp, level, gold, current_biome, current_rod)
        VALUES (?, 0, 1, 0, 'Pond', 'Old Rod')
        """,
        (user_id,),
    )
    # Make sure Old Rod is owned for new users
    cur.execute(
        "INSERT OR IGNORE INTO owned_rods (user_id, rod_name) VALUES (?, 'Old Rod')",
        (user_id,),
    )
    # Make sure the inserted default row is actually saved so that other
    # connections (like in separate commands) can see it.
    conn.commit()
    cur.execute(
        "SELECT xp, level, gold, current_biome, current_rod FROM users WHERE user_id = ?",
        (user_id,),
    )
    xp, level, gold, biome, rod = cur.fetchone()
    conn.close()
    return xp, level, gold, biome, rod


def add_xp(user_id: int, amount: int) -> Tuple[int, int, bool]:
    """Add XP and handle level-ups. Returns (new_xp, new_level, leveled_up)."""
    conn = get_connection()
    cur = conn.cursor()
    xp, level, gold, biome, rod = ensure_user(user_id)

    xp += amount
    leveled_up = False

    # Original XP requirement per level: level * 100
    while xp >= level * 100:
        xp -= level * 100
        level += 1
        leveled_up = True

    cur.execute(
        "UPDATE users SET xp = ?, level = ? WHERE user_id = ?",
        (xp, level, user_id),
    )
    conn.commit()
    conn.close()
    return xp, level, leveled_up


def add_gold(user_id: int, amount: int) -> int:
    """Add gold to the user and return new balance."""
    conn = get_connection()
    cur = conn.cursor()
    xp, level, gold, biome, rod = ensure_user(user_id)
    gold += amount
    cur.execute(
        """
        UPDATE users
        SET gold = ?, total_gold_earned = COALESCE(total_gold_earned, 0) + ?
        WHERE user_id = ?
        """,
        (gold, amount, user_id),
    )
    conn.commit()
    conn.close()
    return gold


def increment_catches(user_id: int, amount: int = 1) -> None:
    """Increment total catches for a user (used for leaderboards)."""
    conn = get_connection()
    cur = conn.cursor()
    ensure_user(user_id)
    cur.execute(
        "UPDATE users SET total_catches = COALESCE(total_catches, 0) + ? WHERE user_id = ?",
        (amount, user_id),
    )
    conn.commit()
    conn.close()


def get_gold(user_id: int) -> int:
    xp, level, gold, biome, rod = ensure_user(user_id)
    return gold


def get_total_gold_earned(user_id: int) -> int:
    """Return total gold earned for a user."""
    conn = get_connection()
    cur = conn.cursor()
    cur.execute(
        "SELECT total_gold_earned FROM users WHERE user_id = ?",
        (user_id,),
    )
    row = cur.fetchone()
    conn.close()
    if not row or row[0] is None:
        return 0
    return int(row[0])


def get_total_catches(user_id: int) -> int:
    """Return total catches for a user."""
    conn = get_connection()
    cur = conn.cursor()
    cur.execute(
        "SELECT total_catches FROM users WHERE user_id = ?",
        (user_id,),
    )
    row = cur.fetchone()
    conn.close()
    if not row or row[0] is None:
        return 0
    return int(row[0])


def set_biome(user_id: int, biome: str) -> None:
    conn = get_connection()
    cur = conn.cursor()
    ensure_user(user_id)
    cur.execute("UPDATE users SET current_biome = ? WHERE user_id = ?", (biome, user_id))
    conn.commit()
    conn.close()


def set_rod(user_id: int, rod: str) -> None:
    conn = get_connection()
    cur = conn.cursor()
    ensure_user(user_id)
    cur.execute("UPDATE users SET current_rod = ? WHERE user_id = ?", (rod, user_id))
    conn.commit()
    conn.close()


def get_stats(user_id: int) -> Tuple[int, int, int, str, str]:
    """Return (xp, level, gold, biome, rod)."""
    return ensure_user(user_id)


def get_owned_rods(user_id: int) -> List[str]:
    """Return list of rod names owned by the user."""
    conn = get_connection()
    cur = conn.cursor()
    cur.execute(
        "SELECT rod_name FROM owned_rods WHERE user_id = ?",
        (user_id,),
    )
    rows = cur.fetchall()
    conn.close()
    return [row[0] for row in rows]


def add_owned_rod(user_id: int, rod_name: str) -> None:
    """Add a rod to the user's owned rods."""
    conn = get_connection()
    cur = conn.cursor()
    cur.execute(
        "INSERT OR IGNORE INTO owned_rods (user_id, rod_name) VALUES (?, ?)",
        (user_id, rod_name),
    )
    conn.commit()
    conn.close()


def has_owned_rod(user_id: int, rod_name: str) -> bool:
    """Check if user owns a rod."""
    conn = get_connection()
    cur = conn.cursor()
    cur.execute(
        "SELECT 1 FROM owned_rods WHERE user_id = ? AND rod_name = ?",
        (user_id, rod_name),
    )
    result = cur.fetchone()
    conn.close()
    return result is not None


def add_fish_to_inventory(
    user_id: int, fish_name: str, rarity: str, variant: str
) -> int:
    """Add a fish to the user's inventory and return the new count for that fish+variant."""
    conn = get_connection()
    cur = conn.cursor()

    cur.execute(
        """
        INSERT INTO inventory (user_id, fish_name, rarity, variant, count, locked)
        VALUES (?, ?, ?, ?, 1, 0)
        ON CONFLICT(user_id, fish_name, variant) DO UPDATE SET count = count + 1
        """,
        (user_id, fish_name, rarity, variant),
    )

    cur.execute(
        """
        SELECT count FROM inventory
        WHERE user_id = ? AND fish_name = ? AND variant = ?
        """,
        (user_id, fish_name, variant),
    )
    (count,) = cur.fetchone()

    conn.commit()
    conn.close()
    return count


def get_inventory(user_id: int) -> List[Tuple[str, str, str, int, int]]:
    """Return list of (fish_name, rarity, variant, count, locked) for user."""
    conn = get_connection()
    cur = conn.cursor()
    cur.execute(
        """
        SELECT fish_name, rarity, variant, count, locked
        FROM inventory
        WHERE user_id = ?
        ORDER BY rarity, fish_name, variant
        """,
        (user_id,),
    )
    rows = cur.fetchall()
    conn.close()
    return rows


def lock_fish(user_id: int, fish_name: str, lock: bool) -> int:
    """Lock or unlock all variants of a given fish. Returns number of records updated."""
    conn = get_connection()
    cur = conn.cursor()
    cur.execute(
        "UPDATE inventory SET locked = ? WHERE user_id = ? AND fish_name = ?",
        (1 if lock else 0, user_id, fish_name),
    )
    changed = cur.rowcount
    conn.commit()
    conn.close()
    return changed


def find_fish_definition(fish_name: str) -> Optional[dict]:
    for biome_data in BIOMES.values():
        for fish in biome_data["fish"]:
            if fish["name"] == fish_name:
                return fish
    return None


def mark_caught(user_id: int, fish_name: str, variant: str) -> None:
    """Record that the user has caught this fish+variant at least once."""
    conn = get_connection()
    cur = conn.cursor()
    cur.execute(
        """
        INSERT OR IGNORE INTO caught_fish (user_id, fish_name, variant)
        VALUES (?, ?, ?)
        """,
        (user_id, fish_name, variant),
    )
    conn.commit()
    conn.close()


def get_fish_image(fish_name: str, variant: str = "NONE") -> Optional[str]:
    """
    Return image URL for a fish.
    - If a variant-specific image is set, prefer that.
    - Otherwise fall back to the base fish image.
    """
    conn = get_connection()
    cur = conn.cursor()

    # Variant-specific image, if any
    if variant != "NONE":
        cur.execute(
            """
            SELECT image_url FROM fish_variant_images
            WHERE fish_name = ? AND variant = ?
            """,
            (fish_name, variant),
        )
        row = cur.fetchone()
        if row:
            conn.close()
            return row[0]

    # Base fish image
    cur.execute(
        "SELECT image_url FROM fish_images WHERE fish_name = ?",
        (fish_name,),
    )
    row = cur.fetchone()
    conn.close()
    if row:
        return row[0]
    return None


def set_fish_image(fish_name: str, image_url: str) -> None:
    """Set or update the image URL for a fish name."""
    conn = get_connection()
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO fish_images (fish_name, image_url)
        VALUES (?, ?)
        ON CONFLICT(fish_name) DO UPDATE SET image_url = excluded.image_url
        """,
        (fish_name, image_url),
    )
    conn.commit()
    conn.close()


def clear_fish_image(fish_name: str) -> int:
    """Remove the image for a fish. Returns number of rows deleted."""
    conn = get_connection()
    cur = conn.cursor()
    cur.execute(
        "DELETE FROM fish_images WHERE fish_name = ?",
        (fish_name,),
    )
    deleted = cur.rowcount
    conn.commit()
    conn.close()
    return deleted


def set_fish_variant_image(fish_name: str, variant: str, image_url: str) -> None:
    """Set or update the image URL for a specific fish variant."""
    conn = get_connection()
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO fish_variant_images (fish_name, variant, image_url)
        VALUES (?, ?, ?)
        ON CONFLICT(fish_name, variant) DO UPDATE SET image_url = excluded.image_url
        """,
        (fish_name, variant, image_url),
    )
    conn.commit()
    conn.close()


def clear_fish_variant_image(fish_name: str, variant: str) -> int:
    """Remove the image for a specific fish variant."""
    conn = get_connection()
    cur = conn.cursor()
    cur.execute(
        "DELETE FROM fish_variant_images WHERE fish_name = ? AND variant = ?",
        (fish_name, variant),
    )
    deleted = cur.rowcount
    conn.commit()
    conn.close()
    return deleted


def log_activity(user_id: int, kind: str, xp_gain: int, gold_gain: int) -> None:
    """Append an entry to the activity log for leaderboards."""
    conn = get_connection()
    cur = conn.cursor()
    now_ts = int(datetime.now(timezone.utc).timestamp())
    cur.execute(
        """
        INSERT INTO activity_log (user_id, kind, xp_gain, gold_gain, created_at)
        VALUES (?, ?, ?, ?, ?)
        """,
        (user_id, kind, xp_gain, gold_gain, now_ts),
    )
    conn.commit()
    conn.close()


def sell_all_fish(user_id: int) -> Tuple[int, int]:
    """
    Sell all unlocked fish.
    Returns (total_gold_gained, total_fish_sold).
    """
    conn = get_connection()
    cur = conn.cursor()

    cur.execute(
        """
        SELECT fish_name, rarity, variant, count
        FROM inventory
        WHERE user_id = ? AND locked = 0
        """,
        (user_id,),
    )
    rows = cur.fetchall()

    if not rows:
        conn.close()
        return 0, 0

    total_gold = 0
    total_fish = 0

    # Precompute variant multipliers
    variant_multipliers = {v.key: v.gold_multiplier for v in VARIANT_TABLE}

    for fish_name, rarity, variant, count in rows:
        base = find_fish_definition(fish_name)
        if not base:
            continue
        base_value = base["value"]
        mult = variant_multipliers.get(variant, 1.0)
        value_per = int(base_value * mult)
        total_gold += value_per * count
        total_fish += count

    # Delete sold fish
    cur.execute(
        "DELETE FROM inventory WHERE user_id = ? AND locked = 0",
        (user_id,),
    )
    conn.commit()
    conn.close()

    if total_gold > 0:
        add_gold(user_id, total_gold)
        log_activity(user_id, "SELL", 0, total_gold)

        # Update quests that depend on fish sold
        update_quests_on_sell(user_id, total_fish)

    return total_gold, total_fish


def sell_specific_fish(
    user_id: int, fish_name: str, variant: Optional[str] = None, amount: Optional[int] = None
) -> Tuple[int, int, str]:
    """
    Sell specific fish from inventory.
    Returns (total_gold_gained, total_fish_sold, message).
    If variant is None, sells all variants of the fish name.
    If amount is None, sells all available of that fish/variant.
    """
    conn = get_connection()
    cur = conn.cursor()

    # Find matching fish (case-insensitive fish name, optionally match variant)
    cur.execute(
        """
        SELECT fish_name, rarity, variant, count, locked
        FROM inventory
        WHERE user_id = ? AND locked = 0
        """,
        (user_id,),
    )
    all_rows = cur.fetchall()

    # Case-insensitive matching for fish name
    matching_rows = []
    for row in all_rows:
        inv_fish_name, rarity, inv_variant, count, locked = row
        if inv_fish_name.lower() == fish_name.lower():
            if variant is None or inv_variant.upper() == variant.upper():
                matching_rows.append((inv_fish_name, rarity, inv_variant, count))

    if not matching_rows:
        conn.close()
        return 0, 0, f"❌ You don't have any unlocked **{fish_name}**" + (
            f" ({variant})" if variant else ""
        ) + " in your inventory."

    # Calculate total available
    total_available = sum(count for _, _, _, count in matching_rows)
    
    # Determine how many to sell
    sell_count = amount if amount is not None else total_available
    
    if sell_count <= 0:
        conn.close()
        return 0, 0, "❌ Amount must be greater than 0."
    
    if sell_count > total_available:
        conn.close()
        return 0, 0, f"❌ You only have **{total_available}** of that fish. You tried to sell **{sell_count}**."

    # Precompute variant multipliers
    variant_multipliers = {v.key: v.gold_multiplier for v in VARIANT_TABLE}
    
    total_gold = 0
    remaining_to_sell = sell_count
    sold_details = []

    # Sell fish, starting with the first matching entries
    for inv_fish_name, rarity, inv_variant, count in matching_rows:
        if remaining_to_sell <= 0:
            break
        
        base = find_fish_definition(inv_fish_name)
        if not base:
            continue
        
        base_value = base["value"]
        mult = variant_multipliers.get(inv_variant, 1.0)
        value_per = int(base_value * mult)
        
        # How many of this variant to sell
        sell_from_this = min(remaining_to_sell, count)
        gold_from_this = value_per * sell_from_this
        
        total_gold += gold_from_this
        remaining_to_sell -= sell_from_this
        
        # Update inventory
        new_count = count - sell_from_this
        if new_count > 0:
            cur.execute(
                """
                UPDATE inventory
                SET count = ?
                WHERE user_id = ? AND fish_name = ? AND variant = ?
                """,
                (new_count, user_id, inv_fish_name, inv_variant),
            )
        else:
            # Delete if count reaches 0
            cur.execute(
                """
                DELETE FROM inventory
                WHERE user_id = ? AND fish_name = ? AND variant = ?
                """,
                (user_id, inv_fish_name, inv_variant),
            )
        
        # Track what was sold for the message
        variant_display = get_variant_display(inv_variant)
        variant_label = variant_display[1] if variant_display[1] != "Normal" else ""
        display_name = f"{variant_label} {inv_fish_name}".strip() if variant_label else inv_fish_name
        sold_details.append(f"{sell_from_this}x {display_name}")

    conn.commit()
    conn.close()

    if total_gold > 0:
        add_gold(user_id, total_gold)
        log_activity(user_id, "SELL", 0, total_gold)
        update_quests_on_sell(user_id, sell_count)
        
        detail_text = ", ".join(sold_details)
        return total_gold, sell_count, f"💰 Sold **{detail_text}** for **{total_gold} gold**. You now have **{get_gold(user_id)} gold**."

    return 0, 0, "❌ No fish were sold."


def get_rarest_fish(user_id: int) -> Optional[Tuple[str, str, str]]:
    """
    Return (fish_name, rarity, variant_key) for the rarest fish the user has ever caught,
    based on caught_fish entries. If none, return None.
    """
    # Load caught fish for this user
    conn = get_connection()
    cur = conn.cursor()
    cur.execute(
        """
        SELECT fish_name, variant
        FROM caught_fish
        WHERE user_id = ?
        """,
        (user_id,),
    )
    rows = cur.fetchall()
    conn.close()

    if not rows:
        return None

    rarity_rank = {"Common": 1, "Rare": 2, "Epic": 3, "Legendary": 4, "Mythical": 5, "Secret": 6}
    variant_rank = {"NONE": 0, "GOLDEN": 1, "SHINY": 2, "DIAMOND": 3, "RAINBOW": 4}

    best: Optional[Tuple[int, int, str, str, str]] = None

    for fish_name, variant in rows:
        fish_def = find_fish_definition(fish_name)
        if not fish_def:
            continue
        rarity = fish_def["rarity"]
        r_rank = rarity_rank.get(rarity, 0)
        v_rank = variant_rank.get(variant, 0)
        score = (r_rank, v_rank)
        if best is None or score > (best[0], best[1]):
            best = (r_rank, v_rank, fish_name, rarity, variant)

    if best is None:
        return None
    _, _, fish_name, rarity, variant = best
    return fish_name, rarity, variant


def get_leaderboard_rows(
    metric: str, scope: str = "all", limit: int = 10
) -> List[Tuple[int, int, int]]:
    """
    Return a list of (user_id, primary_value, secondary_value) for leaderboards.
    - metric == 'catches': primary = total_catches, secondary = level
    - metric == 'gold': primary = gold, secondary = level
    - metric == 'level': primary = level, secondary = xp
    """
    conn = get_connection()
    cur = conn.cursor()

    # Determine time window
    now = datetime.now(timezone.utc)
    cutoff_ts: Optional[int] = None
    if scope == "week":
        cutoff_ts = int((now - timedelta(days=7)).timestamp())
    elif scope == "month":
        cutoff_ts = int((now - timedelta(days=30)).timestamp())
    elif scope == "year":
        cutoff_ts = int((now - timedelta(days=365)).timestamp())

    if metric == "catches":
        # All-time uses users.total_catches directly so everyone with stats appears.
        if cutoff_ts is None:
            cur.execute(
                """
                SELECT user_id, total_catches, level
                FROM users
                WHERE total_catches > 0
                ORDER BY total_catches DESC, level DESC
                LIMIT ?
                """,
                (limit,),
            )
        else:
            # Windowed scopes use the activity log.
            cur.execute(
                """
                SELECT u.user_id, COUNT(a.id) AS catches, u.level
                FROM users u
                LEFT JOIN activity_log a
                    ON a.user_id = u.user_id
                    AND a.kind = 'FISH'
                    AND a.created_at >= ?
                GROUP BY u.user_id
                HAVING catches > 0
                ORDER BY catches DESC, u.level DESC
                LIMIT ?
                """,
                (cutoff_ts, limit),
            )
    elif metric == "gold":
        # All-time uses users.total_gold_earned directly.
        if cutoff_ts is None:
            cur.execute(
                """
                SELECT user_id, total_gold_earned, level
                FROM users
                WHERE total_gold_earned > 0
                ORDER BY total_gold_earned DESC, level DESC
                LIMIT ?
                """,
                (limit,),
            )
        else:
            # Windowed scopes use the activity log.
            cur.execute(
                """
                SELECT u.user_id, COALESCE(SUM(a.gold_gain), 0) AS gold_earned, u.level
                FROM users u
                LEFT JOIN activity_log a
                    ON a.user_id = u.user_id
                    AND a.gold_gain > 0
                    AND a.created_at >= ?
                GROUP BY u.user_id
                HAVING gold_earned > 0
                ORDER BY gold_earned DESC, u.level DESC
                LIMIT ?
                """,
                (cutoff_ts, limit),
            )
    else:  # level leaderboard is inherently all-time; scope ignored
        cur.execute(
            """
            SELECT user_id, level, xp
            FROM users
            ORDER BY level DESC, xp DESC
            LIMIT ?
            """,
            (limit,),
        )

    rows = cur.fetchall()
    conn.close()
    return rows


def roll_variant() -> str:
    r = random.random()
    for variant in VARIANT_TABLE:
        if r < variant.threshold:
            return variant.key
    return "NONE"


def get_variant_display(variant: str) -> Tuple[str, str]:
    if variant == "NONE":
        return "", "Normal"
    for v in VARIANT_TABLE:
        if v.key == variant:
            return v.emoji, v.label
    return "", "Normal"


def get_variant_multipliers(variant: str) -> Tuple[float, float]:
    if variant == "NONE":
        return 1.0, 1.0
    for v in VARIANT_TABLE:
        if v.key == variant:
            return v.xp_multiplier, v.gold_multiplier
    return 1.0, 1.0


def choose_fish_for_biome(biome: str, rod_name: str) -> dict:
    biome_data = BIOMES[biome]
    fish_list = biome_data["fish"]

    rod = RODS.get(rod_name, RODS["Old Rod"])
    rarity_bonus = rod["rarity_bonus"]

    weights: List[float] = []
    for fish in fish_list:
        rarity = fish["rarity"]
        base_weight = fish["weight"]
        mod = rarity_bonus.get(rarity, 1.0)
        weights.append(base_weight * mod)

    total = sum(weights)
    r = random.uniform(0, total)
    accum = 0.0
    for fish, w in zip(fish_list, weights):
        accum += w
        if r <= accum:
            return fish
    return fish_list[-1]


COOLDOWN_SECONDS = 1


class FishingBot(commands.Bot):
    def __init__(self) -> None:
        intents = discord.Intents.default()
        intents.message_content = False
        intents.guilds = True

        super().__init__(command_prefix="!", intents=intents)

        # in-memory cooldown tracking: user_id -> last_fish_time
        self.fish_cooldowns: Dict[int, datetime] = {}

    async def setup_hook(self) -> None:
        await self.tree.sync()
        print("Slash commands synced.")


bot = FishingBot()


@bot.event
async def on_ready():
    print(f"Logged in as {bot.user} (ID: {bot.user.id})")
    print("------")


@bot.tree.command(name="fish", description="Go fishing and see what you catch!")
async def fish(interaction: discord.Interaction):
    user_id = interaction.user.id
    now = datetime.now(timezone.utc)

    last_time = bot.fish_cooldowns.get(user_id)
    if last_time:
        delta = (now - last_time).total_seconds()
        if delta < COOLDOWN_SECONDS:
            remaining = int(COOLDOWN_SECONDS - delta)
            await interaction.response.send_message(
                f"⏳ You must wait **{remaining}** more seconds before fishing again.",
                ephemeral=True,
            )
            return

    xp_before, level_before, gold_before, biome, rod_name = ensure_user(user_id)

    bot.fish_cooldowns[user_id] = now

    fish_data = choose_fish_for_biome(biome, rod_name)
    fish_name = fish_data["name"]
    rarity = fish_data["rarity"]
    base_xp = fish_data["xp"]
    base_value = fish_data["value"]

    variant_key = roll_variant()
    variant_emoji, variant_label = get_variant_display(variant_key)
    variant_xp_mult, variant_gold_mult = get_variant_multipliers(variant_key)

    rod = RODS.get(rod_name, RODS["Old Rod"])
    xp_gain = int(base_xp * variant_xp_mult * rod["xp_multiplier"])
    # Gold is now only earned by selling fish, not from catching.
    gold_gain = 0

    new_count = add_fish_to_inventory(user_id, fish_name, rarity, variant_key)
    # Remember that the user has caught this fish/variant for the index,
    # even if they later sell all copies.
    mark_caught(user_id, fish_name, variant_key)
    xp, level, leveled_up = add_xp(user_id, xp_gain)
    increment_catches(user_id, 1)
    update_quests_on_fish(user_id, 1)

    log_activity(user_id, "FISH", xp_gain, 0)

    rarity_emoji = RARITY_EMOJIS.get(rarity, "")
    title = f"You went fishing in {BIOMES[biome]['emoji']} {biome}!"

    catch_line = f"{rarity_emoji} **{fish_name}**"
    if variant_key != "NONE":
        catch_line = f"{variant_emoji} **{variant_label} {fish_name}**"

    desc_lines = [
        f"🎣 You cast your line with your **{rod_name}** and caught {catch_line}!",
        f"Rarity: **{rarity}**",
        f"It was added to your inventory (you now have **{new_count}** of this variant).",
        "",
        f"✨ Rewards: **{xp_gain} XP**.",
        "💰 Gold is earned by selling fish with `/sell all`.",
        f"🎣 Level: **{level}** ({xp}/{level * 100} XP to next level)",
    ]

    if leveled_up and level > level_before:
        desc_lines.append(f"\n🌟 You leveled up to **level {level}**!")

    embed = discord.Embed(
        title=title,
        description="\n".join(desc_lines),
        color=RARITY_COLORS.get(rarity, discord.Color.blurple()),
    )

    # Attach image if one is configured for this fish / variant
    image_url = get_fish_image(fish_name, variant_key)
    if image_url:
        embed.set_image(url=image_url)

    await interaction.response.send_message(embed=embed)


@bot.tree.command(name="inventory", description="View your caught fish.")
async def inventory(interaction: discord.Interaction):
    user_id = interaction.user.id
    items = get_inventory(user_id)

    if not items:
        await interaction.response.send_message(
            "You don't have any fish yet. Try `/fish` to catch something!", ephemeral=True
        )
        return

    lines: List[str] = []
    for fish_name, rarity, variant, count, locked in items:
        rarity_emoji = RARITY_EMOJIS.get(rarity, "")
        variant_emoji, variant_label = get_variant_display(variant)
        lock_emoji = "🔒" if locked else ""
        label = (
            f"{variant_emoji} {variant_label} {fish_name}"
            if variant != "NONE"
            else f"{fish_name}"
        )
        lines.append(
            f"- {lock_emoji} {rarity_emoji} **{label}** ({rarity}) × {count}"
        )

    embed = discord.Embed(
        title=f"{interaction.user.display_name}'s Inventory",
        description="\n".join(lines),
        color=discord.Color.green(),
    )
    await interaction.response.send_message(embed=embed, ephemeral=True)


@bot.tree.command(name="stats", description="View your fishing stats.")
async def stats(interaction: discord.Interaction):
    user_id = interaction.user.id
    xp, level, gold, biome, rod_name = get_stats(user_id)
    total_catches = get_total_catches(user_id)
    total_gold_earned = get_total_gold_earned(user_id)
    rarest = get_rarest_fish(user_id)

    if rarest is None:
        rarest_line = "Rarest catch: _none yet_"
    else:
        fish_name, rarity, variant = rarest
        rarity_emoji = RARITY_EMOJIS.get(rarity, "")
        variant_emoji, variant_label = get_variant_display(variant)
        if variant == "NONE":
            display = f"{rarity_emoji} **{fish_name}** ({rarity})"
        else:
            display = f"{variant_emoji} **{variant_label} {fish_name}** ({rarity})"
        rarest_line = f"Rarest catch: {display}"

    embed = discord.Embed(
        title=f"{interaction.user.display_name}'s Fishing Stats",
        description=(
            f"🎣 Level: **{level}**\n"
            f"✨ XP: **{xp}** / **{level * 100}** to next level\n"
            f"💰 Gold: **{gold}**\n"
            f"💰 Total gold earned: **{total_gold_earned}**\n"
            f"📍 Biome: {BIOMES[biome]['emoji']} **{biome}**\n"
            f"🪝 Rod: **{rod_name}**\n"
            f"🐟 Total catches: **{total_catches}**\n"
            f"{rarest_line}"
        ),
        color=discord.Color.gold(),
    )
    await interaction.response.send_message(embed=embed, ephemeral=True)


@bot.tree.command(name="debug_user", description="Debug: show raw DB row for you.")
async def debug_user(interaction: discord.Interaction):
    """Temporary debug command to inspect your raw row in the users table."""
    user_id = interaction.user.id
    conn = get_connection()
    cur = conn.cursor()
    cur.execute(
        "SELECT user_id, xp, level, gold, total_catches, total_gold_earned "
        "FROM users WHERE user_id = ?",
        (user_id,),
    )
    row = cur.fetchone()
    conn.close()

    await interaction.response.send_message(
        f"user_id={user_id}\nrow={row!r}",
        ephemeral=True,
    )


@bot.tree.command(name="bank", description="Check your gold balance.")
async def bank(interaction: discord.Interaction):
    user_id = interaction.user.id
    gold = get_gold(user_id)
    await interaction.response.send_message(
        f"💰 You currently have **{gold} gold** in your bank.", ephemeral=True
    )


@bot.tree.command(name="daily", description="Claim your daily reward (XP with streak bonuses).")
async def daily_cmd(interaction: discord.Interaction):
    user_id = interaction.user.id
    success, message = claim_daily_reward(user_id)
    await interaction.response.send_message(message, ephemeral=True)


@bot.tree.command(name="quests", description="View your daily, weekly, and lifetime quests.")
async def quests_cmd(interaction: discord.Interaction):
    user_id = interaction.user.id
    status = get_quest_status_for_user(user_id)

    def format_section(kind: str, title: str) -> str:
        entries = status.get(kind, [])
        if not entries:
            return "_No quests defined._"
        lines: List[str] = []
        for quest, progress, completed in entries:
            bar = f"{progress}/{quest.target}"
            prefix = "✅" if completed else "❏"
            lines.append(f"{prefix} **{quest.description}** — `{bar}`")
        return "\n".join(lines)

    embed = discord.Embed(
        title=f"{interaction.user.display_name}'s Quests",
        color=discord.Color.dark_green(),
    )
    embed.add_field(name="Daily Quests", value=format_section("daily", "Daily"), inline=False)
    embed.add_field(name="Weekly Quests", value=format_section("weekly", "Weekly"), inline=False)
    embed.add_field(
        name="Lifetime Quests", value=format_section("lifetime", "Lifetime"), inline=False
    )

    await interaction.response.send_message(embed=embed, ephemeral=True)


@bot.tree.command(name="biomes", description="View available fishing biomes.")
async def biomes(interaction: discord.Interaction):
    user_id = interaction.user.id
    xp, level, gold, current_biome, rod_name = get_stats(user_id)

    lines: List[str] = []
    for name, data in BIOMES.items():
        req = data["level_required"]
        emoji = data["emoji"]
        status = "✅ Unlocked" if level >= req else "🔒 Locked"
        marker = " (current)" if name == current_biome else ""
        lines.append(
            f"{emoji} **{name}** — requires level **{req}** — {status}{marker}"
        )

    embed = discord.Embed(
        title="Available Biomes",
        description="\n".join(lines),
        color=discord.Color.teal(),
    )
    await interaction.response.send_message(embed=embed, ephemeral=True)


@bot.tree.command(name="set_biome", description="Change your current fishing biome.")
@app_commands.describe(biome="Biome to fish in")
async def set_biome_cmd(interaction: discord.Interaction, biome: str):
    user_id = interaction.user.id
    xp, level, gold, current_biome, rod_name = get_stats(user_id)

    # Case-insensitive biome matching
    biome_lower = biome.lower()
    matched_biome = None
    for biome_key in BIOMES.keys():
        if biome_key.lower() == biome_lower:
            matched_biome = biome_key
            break

    if matched_biome is None:
        await interaction.response.send_message(
            f"Unknown biome `{biome}`. Use `/biomes` to see available options.",
            ephemeral=True,
        )
        return

    data = BIOMES[matched_biome]
    if level < data["level_required"]:
        await interaction.response.send_message(
            f"🔒 You need to be at least level **{data['level_required']}** to fish in {data['emoji']} **{matched_biome}**.",
            ephemeral=True,
        )
        return

    set_biome(user_id, matched_biome)
    await interaction.response.send_message(
        f"📍 You will now fish in {data['emoji']} **{matched_biome}**.", ephemeral=True
    )


@bot.tree.command(name="shop", description="View rods available for purchase.")
async def shop(interaction: discord.Interaction):
    user_id = interaction.user.id
    xp, level, gold, biome, current_rod = get_stats(user_id)
    owned_rods = set(get_owned_rods(user_id))

    lines: List[str] = []
    rod_entries = []
    
    for name, data in RODS.items():
        owned = name in owned_rods
        status_parts = []
        if name == current_rod:
            status_parts.append("equipped")
        if owned:
            status_parts.append("owned")
        if not owned:
            if level < data["min_level"]:
                status_parts.append(f"requires level {data['min_level']}")
            if gold < data["cost"]:
                status_parts.append("not enough gold")
            if not status_parts:
                status_parts.append("available")
        else:
            if not status_parts:
                status_parts.append("available to equip")

        status = ", ".join(status_parts)

        # Build cleaner bonus description with better formatting
        bonus_lines = []
        
        # General bonuses (XP and gold)
        general_bonuses = []
        if data["xp_multiplier"] != 1.0:
            general_bonuses.append(f"✨ {data['xp_multiplier']}x XP")
        if data["gold_multiplier"] != 1.0:
            general_bonuses.append(f"💰 {data['gold_multiplier']}x gold")
        
        if general_bonuses:
            bonus_lines.append("  " + " • ".join(general_bonuses))
        
        # Rarity bonuses (only show if they differ from 1.0)
        rarity_bonuses = []
        for rarity, mult in data["rarity_bonus"].items():
            if mult != 1.0:
                rarity_bonuses.append(f"{rarity}: {mult}x")
        
        if rarity_bonuses:
            bonus_lines.append("  🎣 Rarity: " + ", ".join(rarity_bonuses))

        # Make rod name stand out more with prominent formatting
        rod_entry = []
        # Make the rod name line prominent and clear
        rod_entry.append(f"**🪝 {name}**")
        if owned:
            rod_entry.append(f"Level: **{data['min_level']}** • Status: *{status}*")
        else:
            rod_entry.append(f"Cost: **{data['cost']} gold** • Level: **{data['min_level']}** • Status: *{status}*")
        
        if bonus_lines:
            rod_entry.append("")  # Blank line before bonuses
            rod_entry.extend(bonus_lines)
        
        rod_entries.append("\n".join(rod_entry))

    # Join rod entries with blank lines for better separation
    description = "\n\n".join(rod_entries)

    embed = discord.Embed(
        title="Rod Shop",
        description=description,
        color=discord.Color.dark_blue(),
    )
    await interaction.response.send_message(embed=embed, ephemeral=True)


class BuyRodView(discord.ui.View):
    def __init__(self, user_id: int):
        super().__init__(timeout=60)
        self.user_id = user_id

        xp, level, gold, biome, current_rod = get_stats(user_id)

        owned_rods = set(get_owned_rods(user_id))
        options: List[discord.SelectOption] = []
        for name, data in RODS.items():
            owned = name in owned_rods
            status_parts = []
            if name == current_rod:
                status_parts.append("Equipped")
            if owned:
                status_parts.append("Owned")
            
            if owned and name != current_rod:
                label = f"{name} (Switch - Owned)"
                description = "Click to equip"
            elif owned:
                label = f"{name} (Equipped)"
                description = None
            else:
                label = f"{name} ({data['cost']} gold, lvl {data['min_level']}+)"
                description = ", ".join(status_parts) if status_parts else None
            
            options.append(
                discord.SelectOption(
                    label=label,
                    value=name,
                    description=description,
                )
            )

        self.select = discord.ui.Select(
            placeholder="Select a rod to buy...",
            min_values=1,
            max_values=1,
            options=options[:25],
        )
        self.select.callback = self.on_select  # type: ignore
        self.add_item(self.select)

    async def on_select(self, interaction: discord.Interaction):
        user_id = interaction.user.id
        rod_name = self.select.values[0]
        xp, level, gold, biome, current_rod = get_stats(user_id)

        if rod_name not in RODS:
            await interaction.response.send_message(
                "That rod does not exist. Try again.", ephemeral=True
            )
            return

        rod = RODS[rod_name]
        owned_rods = set(get_owned_rods(user_id))
        already_owned = rod_name in owned_rods

        if level < rod["min_level"]:
            await interaction.response.send_message(
                f"🔒 You must be level **{rod['min_level']}** to use **{rod_name}**.",
                ephemeral=True,
            )
            return

        # If already owned, just switch to it
        if already_owned:
            conn = get_connection()
            cur = conn.cursor()
            cur.execute(
                "UPDATE users SET current_rod = ? WHERE user_id = ?",
                (rod_name, user_id),
            )
            conn.commit()
            conn.close()
            
            await interaction.response.edit_message(
                content=f"✅ Switched to **{rod_name}**!",
                embed=None,
                view=None,
            )
            return

        # Otherwise, purchase it
        if gold < rod["cost"]:
            await interaction.response.send_message(
                f"💰 You need **{rod['cost']} gold** to buy **{rod_name}**, but you only have **{gold}**.",
                ephemeral=True,
            )
            return

        conn = get_connection()
        cur = conn.cursor()
        new_gold = gold - rod["cost"]
        cur.execute(
            "UPDATE users SET gold = ?, current_rod = ? WHERE user_id = ?",
            (new_gold, rod_name, user_id),
        )
        conn.commit()
        conn.close()
        
        # Add to owned rods
        add_owned_rod(user_id, rod_name)

        await interaction.response.edit_message(
            content=(
                f"✅ You bought and equipped **{rod_name}**! Remaining gold: **{new_gold}**."
            ),
            embed=None,
            view=None,
        )


@bot.tree.command(name="buy", description="Buy a new fishing rod from a menu.")
async def buy(interaction: discord.Interaction):
    user_id = interaction.user.id
    view = BuyRodView(user_id)
    await interaction.response.send_message(
        "Select a rod to buy:", view=view, ephemeral=True
    )


@bot.tree.command(name="rod", description="View your current rod.")
async def rod(interaction: discord.Interaction):
    user_id = interaction.user.id
    xp, level, gold, biome, rod_name = get_stats(user_id)
    rod = RODS.get(rod_name, RODS["Old Rod"])
    embed = discord.Embed(
        title="Current Rod",
        description=(
            f"🪝 **{rod_name}**\n"
            f"Min level: **{rod['min_level']}**\n"
            f"XP multiplier: **{rod['xp_multiplier']}x**\n"
            f"Gold multiplier: **{rod['gold_multiplier']}x**"
        ),
        color=discord.Color.dark_teal(),
    )
    await interaction.response.send_message(embed=embed, ephemeral=True)


@bot.tree.command(name="help", description="Show all fishing bot commands and what they do.")
async def help_cmd(interaction: discord.Interaction):
    embed = discord.Embed(
        title="Fishing Bot Help",
        description="Here are the available commands and what they do.",
        color=discord.Color.blurple(),
    )

    embed.add_field(
        name="Core",
        value=(
            "`/fish` — Go fishing and earn XP + gold.\n"
            "`/inventory` — View your caught fish (including variants and locks).\n"
            "`/stats` — View your level, XP, gold, biome, and rod.\n"
            "`/bank` — Check how much gold you have."
        ),
        inline=False,
    )

    embed.add_field(
        name="Biomes & Exploration",
        value=(
            "`/biomes` — See available biomes and which ones are unlocked.\n"
            "`/set_biome <biome>` — Change your current fishing biome.\n"
            "`/index [biome]` — View the fish index for a biome, with variant tabs."
        ),
        inline=False,
    )

    embed.add_field(
        name="Shop & Economy",
        value=(
            "`/shop` — View rods available for purchase.\n"
            "`/buy` — Open a menu to buy and equip a rod.\n"
            "`/rod` — View your currently equipped rod.\n"
            "`/sell all` — Sell all **unlocked** fish in your inventory.\n"
            "`/sell fish <fish_name> [variant] [amount]` — Sell specific fish (case-insensitive).\n"
            "`/lock <fish_name>` / `/unlock <fish_name>` — Protect specific fish from `/sell all`."
        ),
        inline=False,
    )

    embed.add_field(
        name="Extras",
        value=(
            "`/leaderboard` — View leaderboards (catches, gold, level) with buttons."
        ),
        inline=False,
    )

    await interaction.response.send_message(embed=embed, ephemeral=True)


class SellGroup(app_commands.Group):
    def __init__(self):
        super().__init__(name="sell", description="Sell your caught fish.")

    @app_commands.command(name="all", description="Sell all unlocked fish in your inventory.")
    async def sell_all(self, interaction: discord.Interaction):
        user_id = interaction.user.id
        total_gold, total_fish = sell_all_fish(user_id)
        if total_fish == 0:
            await interaction.response.send_message(
                "You have no unlocked fish to sell.", ephemeral=True
            )
            return

        new_gold = get_gold(user_id)
        await interaction.response.send_message(
            f"💰 Sold **{total_fish}** fish for **{total_gold} gold**. "
            f"You now have **{new_gold} gold**.",
            ephemeral=True,
        )

    @app_commands.command(name="fish", description="Sell specific fish from your inventory.")
    @app_commands.describe(
        fish_name="Name of the fish to sell (case-insensitive)",
        variant="Optional: Variant to sell (Normal, Golden, Shiny, Diamond, Rainbow). If not specified, sells all variants.",
        amount="Optional: Number of fish to sell. If not specified, sells all available.",
    )
    async def sell_fish(
        self,
        interaction: discord.Interaction,
        fish_name: str,
        variant: Optional[str] = None,
        amount: Optional[int] = None,
    ):
        user_id = interaction.user.id
        
        # Normalize variant if provided
        normalized_variant = None
        if variant:
            variant_upper = variant.upper()
            valid_variants = ["NONE", "GOLDEN", "SHINY", "DIAMOND", "RAINBOW"]
            # Map common names to variant keys
            variant_map = {
                "NORMAL": "NONE",
                "NONE": "NONE",
                "GOLDEN": "GOLDEN",
                "SHINY": "SHINY",
                "DIAMOND": "DIAMOND",
                "RAINBOW": "RAINBOW",
            }
            normalized_variant = variant_map.get(variant_upper)
            if normalized_variant is None:
                await interaction.response.send_message(
                    f"❌ Invalid variant `{variant}`. Valid variants: Normal, Golden, Shiny, Diamond, Rainbow.",
                    ephemeral=True,
                )
                return
        
        total_gold, total_fish, message = sell_specific_fish(
            user_id, fish_name, normalized_variant, amount
        )
        await interaction.response.send_message(message, ephemeral=True)


bot.tree.add_command(SellGroup())


@bot.tree.command(name="lock", description="Lock a fish so it won't be sold.")
@app_commands.describe(fish_name="Exact name of the fish to lock")
async def lock_cmd(interaction: discord.Interaction, fish_name: str):
    user_id = interaction.user.id
    updated = lock_fish(user_id, fish_name, True)
    if updated == 0:
        await interaction.response.send_message(
            "I couldn't find that fish in your inventory. Check `/inventory` for exact names.",
            ephemeral=True,
        )
    else:
        await interaction.response.send_message(
            f"🔒 Locked **{fish_name}** ({updated} variant record(s)).",
            ephemeral=True,
        )


@bot.tree.command(name="unlock", description="Unlock a fish so it can be sold.")
@app_commands.describe(fish_name="Exact name of the fish to unlock")
async def unlock_cmd(interaction: discord.Interaction, fish_name: str):
    user_id = interaction.user.id
    updated = lock_fish(user_id, fish_name, False)
    if updated == 0:
        await interaction.response.send_message(
            "I couldn't find that fish in your inventory. Check `/inventory` for exact names.",
            ephemeral=True,
        )
    else:
        await interaction.response.send_message(
            f"🔓 Unlocked **{fish_name}** ({updated} variant record(s)).",
            ephemeral=True,
        )


class FishImageSelectView(discord.ui.View):
    def __init__(self, image_url: str, set_variant: bool = False):
        super().__init__(timeout=60)
        self.image_url = image_url
        self.set_variant = set_variant
        self.fish_name: Optional[str] = None
        self.variant: str = "NONE"

        # Populate fish names from all biomes
        options: List[discord.SelectOption] = []
        seen: set[str] = set()
        for biome in BIOMES.values():
            for fish in biome["fish"]:
                name = fish["name"]
                if name in seen:
                    continue
                seen.add(name)
                options.append(discord.SelectOption(label=name, value=name))

        self.fish_select = discord.ui.Select(
            placeholder="Select a fish species...",
            min_values=1,
            max_values=1,
            options=options[:25],  # Discord limit
        )
        self.fish_select.callback = self.on_fish_selected  # type: ignore
        self.add_item(self.fish_select)

        if set_variant:
            self.variant_select = discord.ui.Select(
                placeholder="Select a variant...",
                min_values=1,
                max_values=1,
                options=[
                    discord.SelectOption(label="Normal", value="NONE"),
                    discord.SelectOption(label="Golden", value="GOLDEN"),
                    discord.SelectOption(label="Shiny", value="SHINY"),
                    discord.SelectOption(label="Diamond", value="DIAMOND"),
                    discord.SelectOption(label="Rainbow", value="RAINBOW"),
                ],
            )
            self.variant_select.callback = self.on_variant_selected  # type: ignore
            self.add_item(self.variant_select)

    async def on_fish_selected(self, interaction: discord.Interaction):
        self.fish_name = self.fish_select.values[0]
        await interaction.response.defer()

    async def on_variant_selected(self, interaction: discord.Interaction):
        self.variant = self.variant_select.values[0]
        await interaction.response.defer()

    @discord.ui.button(label="Save Image", style=discord.ButtonStyle.success)
    async def save_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self.fish_name:
            await interaction.response.send_message(
                "Please select a fish first.", ephemeral=True
            )
            return

        # Simple URL validation
        if not (self.image_url.startswith("http://") or self.image_url.startswith("https://")):
            await interaction.response.send_message(
                "The image URL must start with `http://` or `https://`.",
                ephemeral=True,
            )
            return

        if not find_fish_definition(self.fish_name):
            await interaction.response.send_message(
                "I couldn't find that fish name in any biome. "
                "Make sure you use the exact name shown in `/index` (without variant words).",
                ephemeral=True,
            )
            return

        if self.set_variant:
            set_fish_variant_image(self.fish_name, self.variant, self.image_url)
            variant_emoji, variant_label = get_variant_display(self.variant)
            await interaction.response.edit_message(
                content=(
                    f"✅ Image set for {variant_emoji} **{variant_label} {self.fish_name}**."
                ),
                embed=None,
                view=None,
            )
        else:
            set_fish_image(self.fish_name, self.image_url)
            await interaction.response.edit_message(
                content=f"✅ Image set for **{self.fish_name}**.",
                embed=None,
                view=None,
            )


class FishImageClearView(discord.ui.View):
    def __init__(self, clear_variant: bool = False):
        super().__init__(timeout=60)
        self.clear_variant = clear_variant
        self.fish_name: Optional[str] = None
        self.variant: str = "NONE"

        options: List[discord.SelectOption] = []
        seen: set[str] = set()
        for biome in BIOMES.values():
            for fish in biome["fish"]:
                name = fish["name"]
                if name in seen:
                    continue
                seen.add(name)
                options.append(discord.SelectOption(label=name, value=name))

        self.fish_select = discord.ui.Select(
            placeholder="Select a fish species...",
            min_values=1,
            max_values=1,
            options=options[:25],
        )
        self.fish_select.callback = self.on_fish_selected  # type: ignore
        self.add_item(self.fish_select)

        if clear_variant:
            self.variant_select = discord.ui.Select(
                placeholder="Select a variant to clear...",
                min_values=1,
                max_values=1,
                options=[
                    discord.SelectOption(label="Normal", value="NONE"),
                    discord.SelectOption(label="Golden", value="GOLDEN"),
                    discord.SelectOption(label="Shiny", value="SHINY"),
                    discord.SelectOption(label="Diamond", value="DIAMOND"),
                    discord.SelectOption(label="Rainbow", value="RAINBOW"),
                ],
            )
            self.variant_select.callback = self.on_variant_selected  # type: ignore
            self.add_item(self.variant_select)

    async def on_fish_selected(self, interaction: discord.Interaction):
        self.fish_name = self.fish_select.values[0]
        await interaction.response.defer()

    async def on_variant_selected(self, interaction: discord.Interaction):
        self.variant = self.variant_select.values[0]
        await interaction.response.defer()

    @discord.ui.button(label="Clear Image", style=discord.ButtonStyle.danger)
    async def clear_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self.fish_name:
            await interaction.response.send_message(
                "Please select a fish first.", ephemeral=True
            )
            return

        if self.clear_variant:
            deleted = clear_fish_variant_image(self.fish_name, self.variant)
            if deleted == 0:
                await interaction.response.edit_message(
                    content="There was no image configured for that fish variant.",
                    embed=None,
                    view=None,
                )
            else:
                variant_emoji, variant_label = get_variant_display(self.variant)
                await interaction.response.edit_message(
                    content=(
                        f"🗑️ Cleared the image for {variant_emoji} **{variant_label} {self.fish_name}**."
                    ),
                    embed=None,
                    view=None,
                )
        else:
            deleted = clear_fish_image(self.fish_name)
            if deleted == 0:
                await interaction.response.edit_message(
                    content="There was no base image configured for that fish.",
                    embed=None,
                    view=None,
                )
            else:
                await interaction.response.edit_message(
                    content=f"🗑️ Cleared the base image for **{self.fish_name}**.",
                    embed=None,
                    view=None,
                )


@app_commands.checks.has_permissions(administrator=True)
@bot.tree.command(
    name="set_fish_image",
    description="Set an image URL for a fish (optionally for a specific variant).",
)
@app_commands.describe(
    image_url="Direct image URL (https://...)",
    variant_only="If true, set only a specific variant image (Normal/Golden/etc).",
)
async def set_fish_image_cmd(
    interaction: discord.Interaction, image_url: str, variant_only: Optional[bool] = False
):
    view = FishImageSelectView(image_url=image_url, set_variant=bool(variant_only))
    await interaction.response.send_message(
        "Select the fish (and variant, if applicable) to apply this image to:",
        view=view,
        ephemeral=True,
    )


@app_commands.checks.has_permissions(administrator=True)
@bot.tree.command(
    name="clear_fish_image",
    description="Clear a fish image (base or specific variant).",
)
@app_commands.describe(
    variant_only="If true, clear only a specific variant image instead of the base image."
)
async def clear_fish_image_cmd(
    interaction: discord.Interaction, variant_only: Optional[bool] = False
):
    view = FishImageClearView(clear_variant=bool(variant_only))
    await interaction.response.send_message(
        "Select the fish (and variant, if applicable) whose image you want to clear:",
        view=view,
        ephemeral=True,
    )


def biome_fish_weights(biome_name: str) -> Tuple[List[dict], List[float]]:
    biome = BIOMES[biome_name]
    fish_list = biome["fish"]
    weights = [f["weight"] for f in fish_list]
    return fish_list, weights


def variant_probabilities() -> Dict[str, float]:
    """Approximate per-roll probabilities for each variant key."""
    last = 0.0
    probs: Dict[str, float] = {"NONE": 1.0 - VARIANT_TABLE[-1].threshold}
    for v in VARIANT_TABLE:
        prob = v.threshold - last
        probs[v.key] = prob
        last = v.threshold
    return probs


class IndexView(discord.ui.View):
    def __init__(self, user_id: int, biome: str, current_variant: str = "NONE"):
        super().__init__(timeout=60)
        self.user_id = user_id
        self.biome = biome
        self.current_variant = current_variant

    async def update_message(self, interaction: discord.Interaction, variant: str):
        self.current_variant = variant
        _, _, _, _, rod_name = get_stats(self.user_id)
        embed = build_index_embed(self.user_id, self.biome, variant, rod_name)
        await interaction.response.edit_message(embed=embed, view=self)

    @discord.ui.button(label="Normal", style=discord.ButtonStyle.secondary)
    async def normal_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.update_message(interaction, "NONE")

    @discord.ui.button(label="Golden", style=discord.ButtonStyle.secondary)
    async def golden_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.update_message(interaction, "GOLDEN")

    @discord.ui.button(label="Shiny", style=discord.ButtonStyle.secondary)
    async def shiny_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.update_message(interaction, "SHINY")

    @discord.ui.button(label="Diamond", style=discord.ButtonStyle.secondary)
    async def diamond_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.update_message(interaction, "DIAMOND")

    @discord.ui.button(label="Rainbow", style=discord.ButtonStyle.secondary)
    async def rainbow_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.update_message(interaction, "RAINBOW")


def build_index_embed(user_id: int, biome: str, variant_filter: str, rod_name: Optional[str] = None) -> discord.Embed:
    fish_list, weights = biome_fish_weights(biome)
    prob_by_variant = variant_probabilities()

    # Get user's current rod if not specified
    if rod_name is None:
        _, _, _, _, rod_name = get_stats(user_id)
    
    rod = RODS.get(rod_name, RODS["Old Rod"])
    rarity_bonus = rod["rarity_bonus"]

    # Apply rod rarity bonuses to weights (same as choose_fish_for_biome)
    adjusted_weights: List[float] = []
    for fish, base_weight in zip(fish_list, weights):
        rarity = fish["rarity"]
        mod = rarity_bonus.get(rarity, 1.0)
        adjusted_weights.append(base_weight * mod)
    
    total_weight = float(sum(adjusted_weights)) or 1.0

    # Load which fish the user has ever caught from caught_fish,
    # so selling inventory does not remove entries from the index.
    conn = get_connection()
    cur = conn.cursor()
    cur.execute(
        """
        SELECT fish_name, variant
        FROM caught_fish
        WHERE user_id = ?
        """,
        (user_id,),
    )
    rows = cur.fetchall()
    conn.close()

    caught_map: Dict[Tuple[str, str], bool] = {}
    for fish_name, variant in rows:
        key = (fish_name, variant)
        caught_map[key] = True

    # Check if all non-Mythical, non-Secret fish in this biome have been caught
    # (at least one variant of each fish name, regardless of variant type)
    biome_fish_names = {fish["name"]: fish["rarity"] for fish in fish_list}
    non_mythical_secret_fish = {
        name for name, rarity in biome_fish_names.items()
        if rarity not in ("Mythical", "Secret")
    }
    
    # Check if user has caught at least one variant of each non-Mythical/Secret fish
    # (checking caught_map keys - fish_name is the first element)
    caught_fish_set = {fish_name for fish_name, _ in caught_map.keys()}
    all_non_secret_caught = all(
        fish_name in caught_fish_set
        for fish_name in non_mythical_secret_fish
    )

    lines: List[str] = []
    for fish, adjusted_weight in zip(fish_list, adjusted_weights):
        name = fish["name"]
        rarity = fish["rarity"]
        
        # Hide Secret fish until all non-Mythical fish are caught
        if rarity == "Secret" and not all_non_secret_caught:
            continue
        
        rarity_emoji = RARITY_EMOJIS.get(rarity, "")

        # Calculate probability with rod multipliers
        base_prob = adjusted_weight / total_weight
        if variant_filter == "NONE":
            overall_prob = base_prob * prob_by_variant["NONE"]
            key = (name, "NONE")
        else:
            overall_prob = base_prob * prob_by_variant.get(variant_filter, 0.0)
            key = (name, variant_filter)

        caught = caught_map.get(key, False)
        display_name = name if caught else "???"

        # Convert to "1 in X" format
        if overall_prob > 0:
            one_in = 1.0 / overall_prob
            if one_in >= 1000:
                lines.append(f"{rarity_emoji} **{display_name}** — 1 in **{int(one_in):,}**")
            elif one_in >= 100:
                lines.append(f"{rarity_emoji} **{display_name}** — 1 in **{int(one_in)}**")
            else:
                lines.append(f"{rarity_emoji} **{display_name}** — 1 in **{one_in:.1f}**")
        else:
            lines.append(f"{rarity_emoji} **{display_name}** — _extremely rare_")

    variant_label = next(
        (label for key, label in VARIANT_ORDER_FOR_INDEX if key == variant_filter),
        "Unknown",
    )

    title = f"{BIOMES[biome]['emoji']} {biome} Index — {variant_label}"
    embed = discord.Embed(
        title=title,
        description="\n".join(lines) if lines else "No fish defined for this biome yet.",
        color=discord.Color.dark_green(),
    )
    return embed


class LeaderboardView(discord.ui.View):
    def __init__(self, metric: str = "catches", scope: str = "all"):
        super().__init__(timeout=60)
        self.metric = metric
        self.scope = scope

    async def update_message(self, interaction: discord.Interaction, metric: Optional[str] = None, scope: Optional[str] = None):
        if metric is not None:
            self.metric = metric
        if scope is not None:
            self.scope = scope
        embed = await build_leaderboard_embed(interaction, self.metric, self.scope)
        await interaction.response.edit_message(embed=embed, view=self)

    @discord.ui.button(label="Most Catches", style=discord.ButtonStyle.secondary, row=0)
    async def catches_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.update_message(interaction, metric="catches")

    @discord.ui.button(label="Most Gold Earned", style=discord.ButtonStyle.secondary, row=0)
    async def gold_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.update_message(interaction, metric="gold")

    @discord.ui.button(label="Highest Level", style=discord.ButtonStyle.secondary, row=0)
    async def level_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.update_message(interaction, metric="level")

    @discord.ui.button(label="All Time", style=discord.ButtonStyle.primary, row=1)
    async def all_time_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.update_message(interaction, scope="all")

    @discord.ui.button(label="Weekly", style=discord.ButtonStyle.secondary, row=1)
    async def weekly_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.update_message(interaction, scope="week")

    @discord.ui.button(label="Monthly", style=discord.ButtonStyle.secondary, row=1)
    async def monthly_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.update_message(interaction, scope="month")

    @discord.ui.button(label="Yearly", style=discord.ButtonStyle.secondary, row=1)
    async def yearly_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.update_message(interaction, scope="year")


async def build_leaderboard_embed(
    interaction: discord.Interaction, metric: str, scope: str
) -> discord.Embed:
    if metric not in {"catches", "gold", "level"}:
        metric = "catches"

    rows = get_leaderboard_rows(metric, scope=scope, limit=10)
    if not rows:
        description = "No data yet. Go fish a bit first!"
    else:
        lines: List[str] = []
        for idx, (user_id, primary, secondary) in enumerate(rows, start=1):
            user = interaction.client.get_user(user_id)
            if user is None:
                try:
                    user = await interaction.client.fetch_user(user_id)
                except Exception:
                    user = None
            name = user.display_name if isinstance(user, discord.Member) else getattr(user, "name", f"User {user_id}")

            if metric == "catches":
                line = f"`#{idx}` **{name}** — {primary} catches (level {secondary})"
            elif metric == "gold":
                line = f"`#{idx}` **{name}** — {primary} gold earned (level {secondary})"
            else:  # level (all-time)
                line = f"`#{idx}` **{name}** — level {primary} ({secondary} XP)"
            lines.append(line)

        description = "\n".join(lines)

    title_map = {
        "catches": "Leaderboard — Most Catches",
        "gold": "Leaderboard — Most Gold Earned",
        "level": "Leaderboard — Highest Level",
    }
    scope_label = {
        "all": "All Time",
        "week": "Last 7 Days",
        "month": "Last 30 Days",
        "year": "Last 365 Days",
    }.get(scope, "All Time")
    embed = discord.Embed(
        title=f"{title_map.get(metric, 'Leaderboard')} ({scope_label})",
        description=description,
        color=discord.Color.dark_gold(),
    )
    return embed


@bot.tree.command(name="leaderboard", description="View leaderboards for catches, gold, and levels.")
async def leaderboard_cmd(interaction: discord.Interaction):
    view = LeaderboardView(metric="catches", scope="all")
    embed = await build_leaderboard_embed(interaction, "catches", "all")
    await interaction.response.send_message(embed=embed, view=view, ephemeral=True)


@bot.tree.command(
    name="index",
    description="View the fish index for a biome. Uncaught fish are hidden as ???.",
)
@app_commands.describe(biome="Biome to show the index for (defaults to your current biome).")
async def index_cmd(interaction: discord.Interaction, biome: Optional[str] = None):
    user_id = interaction.user.id
    xp, level, gold, current_biome, rod_name = get_stats(user_id)

    if biome is None:
        biome = current_biome

    if biome not in BIOMES:
        await interaction.response.send_message(
            f"Unknown biome `{biome}`. Use `/biomes` to see valid options.",
            ephemeral=True,
        )
        return

    required = BIOMES[biome]["level_required"]
    if level < required:
        await interaction.response.send_message(
            f"🔒 You must be level **{required}** to view the index for {BIOMES[biome]['emoji']} **{biome}**.",
            ephemeral=True,
        )
        return

    view = IndexView(user_id, biome, "NONE")
    embed = build_index_embed(user_id, biome, "NONE", rod_name)
    await interaction.response.send_message(embed=embed, view=view, ephemeral=True)


if __name__ == "__main__":
    init_db()
    bot.run(TOKEN)