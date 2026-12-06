"""SkyBlaze core: pure game logic and shared constants, no turtle / tkinter / window.

Everything here can run headless. Adaptive enemy / boss AI lives in skyblaze_ai.py
so the logic is not duplicated. The game (skyblaze_merged.py) and the training
environment (skyblaze_env.py) both import numbers from here.
"""
import math
import random


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
STEP = 1.0 / 60.0            # fixed physics step (seconds)
SAMPLE = 0.1                 # how often the enemy AI "watches" the player (s)
NB = 24                      # number of horizontal lanes the AI memorises
MEMORY_KEEP = 0.5            # share of the AI's knowledge kept between rounds
SPEED_CAP = 3.0              # enemies never get faster than 3x their base speed

FORMATION, WINDUP, DIVE = 0, 1, 2     # enemy modes

ENEMY_RADIUS_SQ = 25 * 25    # bullet <-> enemy collision (same 25 px as before)
PLAYER_RADIUS_SQ = 30 * 30   # player <-> enemy collision (same 30 px as before)
DODGE_TRIGGER = 30.0         # how close to the bullet's lane an enemy must be
DODGE_SPEED = 480.0          # px/s of a sidestep
DODGE_TIME = 0.16            # seconds a sidestep lasts

# --- independent invader movement ---------------------------------------------
TURN_TIME = (1.5, 4.5)       # seconds between random direction flips of ONE invader
SPEED_JITTER = (0.75, 1.25)  # every invader gets its own random speed factor

# --- smart diver: momentum prediction -----------------------------------------
STREAK_MIN = 3               # samples (0.1 s each) in one direction before it predicts
STREAK_FULL = 6              # streak at which the prediction has full strength
LEAD_MAX_TIME = 1.2          # never look further ahead than this (seconds)

# Per-difficulty settings.
#   enemies / speed / speed_gain / step_down / max_missed : classic game rules
#   memory      : half-life (s) of what the enemy AI remembers about you
#   dodge_max   : max chance that an enemy dodges a bullet fired from a lane
#                 it has learned (scaled by how predictable your lane is)
#   dive_gap    : seconds between enemy dive attacks (min, max)
#   max_divers  : enemies allowed to dive at the same time
#   windup      : seconds an enemy wiggles (warning) before it dives
#   dive_speed / homing / commit : dive fall speed, sideways homing speed and the
#                 distance to the player at which it stops homing (dodgeable)
#   predict     : how much the AI trusts its prediction of your next moves
#   spawn_avoid : how strongly new enemies avoid the lanes you favour
DIFFICULTIES = [
    {"name": "EASY", "color": "#3ddc84",
     "desc": ["Slow, forgetful enemies that rarely dodge or dive.",
              "8 invaders  -  you may miss up to 8."],
     "enemies": 8, "speed": 80, "speed_gain": 0.04, "step_down": 28,
     "max_missed": 8, "memory": 6.0, "dodge_max": 0.20, "dive_gap": (7.0, 11.0),
     "max_divers": 1, "windup": 0.90, "dive_speed": 170, "homing": 90,
     "commit": 300, "predict": 0.30, "spawn_avoid": 0.35},
    {"name": "MEDIUM", "color": "#ffc107",
     "desc": ["Enemies learn your lanes and habits within seconds.",
              "10 invaders  -  you may miss up to 5."],
     "enemies": 10, "speed": 115, "speed_gain": 0.07, "step_down": 34,
     "max_missed": 5, "memory": 12.0, "dodge_max": 0.40, "dive_gap": (4.5, 7.5),
     "max_divers": 2, "windup": 0.70, "dive_speed": 230, "homing": 140,
     "commit": 230, "predict": 0.60, "spawn_avoid": 0.60},
    {"name": "HARD", "color": "#ff5252",
     "desc": ["Long memory, sharp predictions, up to 3 divers at once.",
              "14 invaders  -  you may miss only 3."],
     "enemies": 14, "speed": 160, "speed_gain": 0.10, "step_down": 40,
     "max_missed": 3, "memory": 20.0, "dodge_max": 0.65, "dive_gap": (2.5, 4.5),
     "max_divers": 3, "windup": 0.50, "dive_speed": 300, "homing": 200,
     "commit": 170, "predict": 0.90, "spawn_avoid": 0.85},
]
MAX_ENEMIES = max(d["enemies"] for d in DIFFICULTIES)

# --- boss battle ---------------------------------------------------------------
# BOSS_SCORE points -> invaders explode -> player leaves -> 3-boss cutscene and
# free-for-all -> the last boss duels the returning player -> winner / game over.
BOSS_SCORE = 10
BOSS_HP = 100
BOSS_RADIUS = 52             # boss hit-box radius (invader = 25 px -> 2.08x bigger)
WIPE_TIME = 1.7              # seconds the invader explosions take
INTRO_FLY = 1.8              # bosses fly in to their spawn points (s)
INTRO_TOTAL = 4.8            # whole cutscene (s)
HANDOVER_GLIDE = 1.8         # last boss glides to the top (s)
HANDOVER_TOTAL = 2.7         # until the duel starts (s)

BOSS_SHOT_SPEED = 520.0      # scaled by screen size
BOSS_SHOT_R = 6
BOSS_DMG = 8                 # normal boss bullet
ICE_DMG = 4                  # freeze bullet (less damage, but freezes)
DECOY_DMG = 3                # bullet of a decoy invader
DECOY_HP = 10
DECOY_R = 25
BOSS_FIRE_GAP = (0.8, 1.5)   # seconds between two shots of one boss (random)
BOSS_ROAM = 130.0            # roaming speed of a boss (px/s, scaled)
BOSS_DODGE_SPEED = 430.0     # speed of a dodge move
BOSS_DODGE_TIME = 0.30
THREAT_HORIZON = 1.1         # bullets further away (in time) than this are ignored
DODGE_MARGIN = 26.0
REACT_DELAY = (0.10, 0.26)   # human-like reaction time before a dodge starts
STAMINA_COST = 0.34          # a dodge costs stamina -> no endless dodge spam
STAMINA_REGEN = 0.22
WALL_NEAR = 110.0
BRAWL_HIT_TARGET = 0.40      # fairness: share of boss bullets that should hit

# the 4 hidden powers (never shown on screen)
POWERS = ("freeze", "decoy", "shield", "heal")
FREEZE_TIME = 3.0            # frozen boss can neither move nor shoot
FREEZE_CD = 6.0              # a freeze bullet is available every 6 s
FREEZE_IMMUNE = 4.0          # after thawing a boss cannot be frozen again for 4 s
SHIELD_HP = 30
SHIELD_EVERY = 5.0           # a new shield appears 3 s after the old one is gone
SHIELD_PAD = 14              # shield ring is this much bigger than the hit-box
HEAL_BELOW = 50              # heal activates under 50 HP ...
HEAL_TO = 80                 # ... and regenerates up to 80 HP (once)
HEAL_RATE = 28.0             # HP per second while regenerating

# --- last boss vs. player -------------------------------------------------------
DUEL_MIN_HP = 50             # the last boss starts the duel with at least this HP
PLAYER_DUEL_HP = 5
PLAYER_BOSS_DMG = 8          # damage of one player bullet on a boss
PLAYER_HIT_R = 24
INVULN = 1.2                 # player invulnerability after being hit (s)
# per difficulty (Easy / Medium / Hard)
DUEL_TUNING = [
    {"fire_gap": (2.0, 3.2), "speed": 110, "hit_target": 0.12, "notice": 0.55, "fan": 0.05},
    {"fire_gap": (1.5, 2.6), "speed": 150, "hit_target": 0.20, "notice": 0.70, "fan": 0.12},
    {"fire_gap": (1.1, 2.0), "speed": 200, "hit_target": 0.30, "notice": 0.85, "fan": 0.20},
]
BOSS_BRAIN_FILE = "boss_brain.json"   # what the bosses learned is saved here


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def clamp(value, low, high):
    return low if value < low else high if value > high else value


class Shot:
    __slots__ = ("x", "y", "vx", "vy", "team", "dmg", "kind", "r", "gov", "item", "alive")

    def __init__(self, x, y, vx, vy, team, dmg, kind, r, gov=None, item=None):
        self.x, self.y, self.vx, self.vy = x, y, vx, vy
        self.team = team             # boss index of the shooter (-1 = player)
        self.dmg = dmg
        self.kind = kind             # "boss", "ice", "player"
        self.r = r
        self.gov = gov
        self.item = item             # canvas item id (None for the player's bullet)
        self.alive = True


# ---------------------------------------------------------------------------
# Brawl tactics (boss vs boss)
# ---------------------------------------------------------------------------
SHIELD_DMG_FACTOR = 0.5      # while a shield is up, each bullet does this share of its damage to HP
BRAWL_TARGET_CHANCE = 0.85   # chance a boss shoots the strongest rival (else a random other one)
