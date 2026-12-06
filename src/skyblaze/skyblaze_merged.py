"""SkyBlaze arcade game: rendering, controls, entities, and gameplay.

Merged version of skyblaze_game.py + useful parts from SkyBlaze_test_4.py:
  - Predict / bet system + allies (from game.py)
  - DataLogger for ML training data (from test_4)
  - decoy_minion design fallback (from test_4)
  - clean window-close handling

Adaptive enemy and boss AI algorithms live in the companion skyblaze_ai.py.
Keep skyblaze_ai.py next to this file and run this file to launch the game.
"""

# ======================  THE GAME IN PLAIN WORDS  ======================
# 1) Menu: you pick a difficulty (easy / medium / hard).
# 2) wave: enemies come from the top and you shoot them. They learn your habits
#    (which lanes you use, how still you stay) and get smarter.
#    At 200 points you move on.
# 3) wipe: the enemies that are left blow up by themselves.
# 4) intro + predict: three bosses arrive. You have 10 seconds to guess who wins.
# 5) brawl: the bosses fight each other. Each has a hidden power
#    (freeze, decoys, shield, heal).
# 6) handover + duel: the last boss alive duels you.
#    If your guess was right, 2 allies help you. You have 5 lives.
# 7) victory: the boss explodes and you win.
# You lose if an enemy touches you, too many enemies get past you (missed),
# or you run out of lives in the duel.
# =======================================================================

import base64
import csv
import io
import math
import os
import random
import subprocess
import sys
import time
import tkinter as tk
import turtle

# The enemy and boss brains live in a separate file, skyblaze_ai.py.
# It must sit next to this file.
from skyblaze_ai import (
    BossAI, EnemyAI, FairnessGovernor, MEMORY_KEEP, NB, SAMPLE,
    pick_brawl_target,
)

try:
    import winsound
except ImportError:
    winsound = None

try:
    from PIL import Image
except ImportError:
    Image = None

# The game runs at 60 steps per second; one physics step = 1/60 of a second.
# SPEED_CAP: enemies speed up as you kill them, but never more than 3x.
STEP = 1.0 / 60.0
SPEED_CAP = 3.0

# The three enemy states: drifting in the group / shaking before an attack / diving at you.
FORMATION, WINDUP, DIVE = 0, 1, 2

# Distances are kept squared (25*25) so hit checks can skip the square root. It's faster.
ENEMY_RADIUS_SQ = 25 * 25
PLAYER_RADIUS_SQ = 30 * 30
# If an enemy thinks a bullet will hit it, it makes a short, quick sidestep.
DODGE_TRIGGER = 30.0
DODGE_SPEED = 480.0
DODGE_TIME = 0.16

TURN_TIME = (1.5, 4.5)
SPEED_JITTER = (0.75, 1.25)

BULLET_GIF = "bullet.gif"
EXPLOSION_GIF = "explosion.gif"
BULLET_FPS = 12.0
EXPLOSION_FPS = 24.0
EXPLOSION_TIME = 0.45

MOVE_LEFT = ("Left", "a", "A")
MOVE_RIGHT = ("Right", "d", "D")
LEFT_SET = frozenset(MOVE_LEFT)
RIGHT_SET = frozenset(MOVE_RIGHT)

# On Linux, holding a key makes the system spam "released / pressed" events.
# This 35 ms wait stops the movement from stuttering.
RELEASE_GRACE_MS = 35 if sys.platform.startswith("linux") else 0

# Settings for each difficulty; a bigger number usually means harder. A few of them:
#   memory      = how many seconds enemies remember your habits
#   dodge_max   = the highest chance an enemy dodges
#   windup      = seconds an enemy shakes before it dives
#   homing      = how hard a diving enemy steers toward you
#   commit      = closer than this, a diver stops changing its path
#   spawn_avoid = how much new enemies avoid the lanes you like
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

# 200 = normal play; set to 10 only while testing the boss sequence quickly
BOSS_SCORE = 200
BOSS_HP = 100
BOSS_RADIUS = 52
WIPE_TIME = 1.7
INTRO_FLY = 1.8
INTRO_TOTAL = 4.8
HANDOVER_GLIDE = 1.8
HANDOVER_TOTAL = 2.7

BOSS_SHOT_SPEED = 520.0
BOSS_SHOT_R = 6
BOSS_DMG = 8
ICE_DMG = 4
DECOY_DMG = 3
DECOY_HP = 10
DECOY_R = 25
BOSS_FIRE_GAP = (0.8, 1.5)
BOSS_ROAM = 130.0
BOSS_DODGE_SPEED = 430.0
BRAWL_HIT_TARGET = 0.40

# Four hidden powers. Each boss gets one, and the player doesn't know whose is whose.
POWERS = ("freeze", "decoy", "shield", "heal")
FREEZE_TIME = 3.0
FREEZE_CD = 6.0
FREEZE_IMMUNE = 4.0
SHIELD_HP = 30
SHIELD_EVERY = 5.0
SHIELD_PAD = 14
HEAL_BELOW = 50
HEAL_TO = 80
HEAL_RATE = 28.0

DUEL_MIN_HP = 50
PLAYER_DUEL_HP = 5
PLAYER_BOSS_DMG = 8
PLAYER_HIT_R = 24
INVULN = 1.2

# Final duel settings per difficulty (easy, medium, hard).
# hit_target = share of shots that should hit, notice = chance the boss sees your shot
# and dodges, fan = chance of a 3-shot spread.
DUEL_TUNING = [
    {"fire_gap": (2.0, 3.2), "speed": 110, "hit_target": 0.12, "notice": 0.55, "fan": 0.05},
    {"fire_gap": (1.5, 2.6), "speed": 150, "hit_target": 0.20, "notice": 0.70, "fan": 0.12},
    {"fire_gap": (1.1, 2.0), "speed": 200, "hit_target": 0.30, "notice": 0.85, "fan": 0.20},
]

# The bet: if you guess the winning boss, you get two allies in the final duel.
PREDICT_TIME = 10.0
PRED_ICON = 84
ALLY_COUNT = 2
ALLY_HP = 3
ALLY_DMG = 3
ALLY_FIRE_GAP = (1.4, 2.4)
ALLY_AIM_SIGMA = 7.0
ALLY_OFFSET = 85.0
ALLY_COLOR = "#8dff7a"
BOSS_BRAIN_FILE = "boss_brain.json"

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

def asset(name):
    """Full path of a game file (next to the script, or in the working dir)."""
    path = os.path.join(BASE_DIR, name)
    return path if os.path.exists(path) else os.path.join(os.getcwd(), name)

def clamp(value, low, high):
    return low if value < low else high if value > high else value

_sound_procs = []
_sound_enabled = True

# Sound must never break the game. After one error, sound stays off for the whole session.
def play_sound(name):
    """Play a wav file asynchronously on Windows / macOS / Linux (never crashes)."""
    global _sound_enabled
    if not _sound_enabled:
        return
    path = asset(name)
    if not os.path.exists(path):
        return
    try:
        if winsound is not None:
            winsound.PlaySound(path, winsound.SND_ASYNC | winsound.SND_FILENAME)
            return
        _sound_procs[:] = [p for p in _sound_procs if p.poll() is None]
        if len(_sound_procs) > 8:
            return
        player = "afplay" if sys.platform == "darwin" else "aplay"
        args = [player, path] if player == "afplay" else [player, "-q", path]
        _sound_procs.append(subprocess.Popen(
            args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
    except Exception:
        _sound_enabled = False


# ---------------------------------------------------------------------------
# Data logger (from SkyBlaze_test_4): records games as CSV for future ML
# ---------------------------------------------------------------------------
LOG_ENABLED = True
LOG_DIR = "logs"


# This class only records data (for training an AI later). It does not affect gameplay.
# Set LOG_ENABLED to False if you don't want it.
class DataLogger:
    """Writes two kinds of CSV files into LOG_DIR (never crashes the game).

    samples_<time>_<difficulty>.csv : one row every SAMPLE seconds of a game
    sessions.csv                    : one row per game (result, score, ...)
    Positions are normalised so logs from different screen sizes can be mixed.
    """
    SAMPLE_COLS = ("t", "phase", "player_x", "move", "fired", "bullet_active",
                   "score", "missed", "p_hp", "n_enemies", "n_divers",
                   "near_kind", "near_dx", "near_dy", "boss_x", "boss_hp",
                   "aim_x", "model_read", "streak")
    SESSION_COLS = ("session", "difficulty", "result", "final_phase", "score",
                    "missed", "duration_s", "samples", "screen_w", "screen_h")

    def __init__(self):
        self.dir = os.path.join(BASE_DIR, LOG_DIR)
        self.active = False
        self.f = None
        self.w = None
        self.rows = 0
        self.session = ""
        self.difficulty = ""

    def begin(self, difficulty):
        self.finish_quietly()
        if not LOG_ENABLED:
            return
        self.active = True
        self.rows = 0
        self.difficulty = difficulty
        self.session = time.strftime("%Y%m%d_%H%M%S")
        try:
            os.makedirs(self.dir, exist_ok=True)
            path = os.path.join(self.dir, "samples_%s_%s.csv" % (self.session, difficulty))
            self.f = open(path, "w", newline="", encoding="utf-8")
            self.w = csv.writer(self.f)
            self.w.writerow(self.SAMPLE_COLS)
        except OSError:
            self.f = self.w = None

    def row(self, values):
        if not self.active or self.w is None:
            return
        try:
            self.w.writerow(values)
            self.rows += 1
            if self.rows % 50 == 0:
                self.f.flush()
        except (OSError, ValueError):
            self.f = self.w = None

    def finish(self, result, game):
        if not self.active:
            return
        self.active = False
        self._close_file()
        try:
            os.makedirs(self.dir, exist_ok=True)
            path = os.path.join(self.dir, "sessions.csv")
            new = not os.path.exists(path) or os.path.getsize(path) == 0
            with open(path, "a", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                if new:
                    w.writerow(self.SESSION_COLS)
                w.writerow((self.session, self.difficulty, result, game.phase,
                            game.score, game.missed, round(game.time, 1),
                            self.rows, int(game.W), int(game.H)))
        except OSError:
            pass

    def finish_quietly(self):
        self.active = False
        self._close_file()

    def _close_file(self):
        if self.f is not None:
            try:
                self.f.close()
            except OSError:
                pass
        self.f = self.w = None


# ---- DECOY minion (from test_4): own picture or built-in design -------------
DECOY_GIF = "decoy_minion.gif"


def design_decoy_minion(shape):
    """Built-in fallback look of the decoy minion (cyan diamond ship)."""
    shape.addcomponent([(0, -24), (-22, 0), (0, 22), (22, 0)], "#0e7490", "#67e8f9")
    shape.addcomponent([(-7, 4), (0, -8), (7, 4), (0, 10)], "#ecfeff", "#ffffff")


class Invader:
    __slots__ = ("t", "x", "y", "mode", "timer", "dv", "dt", "react",
                 "dir", "spd", "turn")

    def __init__(self, turtle_obj):
        self.t = turtle_obj
        self.x = 0.0
        self.y = 0.0
        self.mode = FORMATION
        self.timer = 0.0
        self.dv = 0.0
        self.dt = 0.0
        self.react = -1
        self.dir = 1
        self.spd = 1.0
        self.turn = 0.0

def design_boss_vortex(shape):
    """BOSS 1 - VORTEX (red).  Edit this function to redesign the boss."""
    shape.addcomponent([(-52, 8), (-34, 34), (34, 34), (52, 8), (30, -30), (-30, -30)],
                       "#b3123a", "#ff8fa3")
    shape.addcomponent([(-20, -30), (0, -52), (20, -30)], "#ff4d6d", "#ffd0d8")
    shape.addcomponent([(-14, 14), (-14, -6), (14, -6), (14, 14)], "#1a0008", "#ff8fa3")

def design_boss_titan(shape):
    """BOSS 2 - TITAN (blue steel, twin cannons).  Edit to redesign the boss."""
    shape.addcomponent([(-48, 36), (48, 36), (48, -18), (26, -44), (-26, -44), (-48, -18)],
                       "#1e3a8a", "#93c5fd")
    shape.addcomponent([(-40, -14), (-28, -14), (-28, -52), (-40, -52)], "#475569", "#e2e8f0")
    shape.addcomponent([(28, -14), (40, -14), (40, -52), (28, -52)], "#475569", "#e2e8f0")
    shape.addcomponent([(-16, 16), (16, 16), (16, -10), (-16, -10)], "#0ea5e9", "#e0f2fe")

def design_boss_phantom(shape):
    """BOSS 3 - PHANTOM (purple, swept wings).  Edit to redesign the boss."""
    shape.addcomponent([(0, -50), (-52, 34), (-22, 18), (0, 38), (22, 18), (52, 34)],
                       "#4c1d95", "#c4b5fd")
    shape.addcomponent([(0, -22), (-10, 0), (0, 14), (10, 0)], "#f0abfc", "#fdf4ff")

BOSS_DESIGNS = [
    {"name": "VORTEX", "gif": "boss_vortex.gif", "builder": design_boss_vortex,
     "color": "#ff4d6d", "bullet": "#ff8fa3"},
    {"name": "TITAN", "gif": "boss_titan.gif", "builder": design_boss_titan,
     "color": "#4aa3ff", "bullet": "#9ccbff"},
    {"name": "PHANTOM", "gif": "boss_phantom.gif", "builder": design_boss_phantom,
     "color": "#b57bff", "bullet": "#e0c8ff"},
]
ICE_COLOR = "#7fdcff"

# A fake "shape" that just notes down the polygons of a boss design,
# so the same drawing can be reused in the bet menu.
class _PolyRecorder:
    """Stands in for a turtle Shape: records the polygons of a design_boss_*()
    function so the same drawing can be shown in the bet menu."""

    def __init__(self):
        self.parts = []

    def addcomponent(self, poly, fill, outline=None):
        self.parts.append((list(poly), fill, outline or fill))

# team says who owns the bullet: a boss number (0, 1, 2), or -1 for the player's side.
class Shot:
    __slots__ = ("x", "y", "vx", "vy", "team", "dmg", "kind", "r", "gov", "item", "alive")

    def __init__(self, x, y, vx, vy, team, dmg, kind, r, gov=None, item=None):
        self.x, self.y, self.vx, self.vy = x, y, vx, vy
        self.team = team
        self.dmg = dmg
        self.kind = kind
        self.r = r
        self.gov = gov
        self.item = item
        self.alive = True

class Decoy:
    __slots__ = ("t", "owner", "side", "x", "y", "hp", "alive", "fire_cd")

    def __init__(self, turtle_obj, owner, side):
        self.t = turtle_obj
        self.owner = owner
        self.side = side
        self.x = self.y = 0.0
        self.hp = float(DECOY_HP)
        self.alive = True
        self.fire_cd = 1.5

class Boss:
    def __init__(self, idx, design, turtle_obj):
        self.idx = idx
        self.design = design
        self.name = design["name"]
        self.t = turtle_obj
        self.power = None
        self.alive = True
        self.hp = float(BOSS_HP)
        self.x = self.y = 0.0
        self.sx = self.sy = 0.0
        self.tx = self.ty = 0.0
        self.hx = self.hy = 0.0
        self.vx = self.vy = 0.0
        self.wpx = self.wpy = 0.0
        self.wp_t = 0.0
        self.spd_f = 1.0
        self.dir = 1
        self.turn = 2.0
        self.fire_cd = 1.5
        self.focus = 0.0
        self.est = {}
        # "Fairness referee": it is told whether this boss's shots hit, and adjusts the aim error
        # so the hit rate stays near a target. (Details are in skyblaze_ai.py)
        self.gov = FairnessGovernor(BRAWL_HIT_TARGET, 6.0, 2.5, 18.0)

        self.frozen = 0.0
        self.immune = 0.0
        self.freeze_cd = 3.0
        self.shield_hp = 0.0
        self.shield_cd = SHIELD_EVERY
        self.heal_used = False
        self.healing = False

        self.stamina = 1.0
        self.pending = {}
        self.seen = set()
        self.queued = None
        self.dodge_t = 0.0
        self.dodge_dir = (0, 0)

        self.hurt = 0.0
        self.vis = True
        self.ui = []
        self.last_col = None
        self.last_txt = None
        self.sh_vis = False
        self.ice_vis = False

class Game:
    def __init__(self):
        self.enemy_ai = EnemyAI()
        self.model = self.enemy_ai.model
        self.state = "menu"
        self.selected = 1
        self.diff = DIFFICULTIES[1]
        self.held = set()
        self.release_token = {}
        self.loop_token = 0
        self.active = []
        self.buttons = []
        self.score = 0
        self.missed = 0
        self.time = 0.0
        self._hud_key = None
        self._drawn_px = None
        self.end_ready = False
        self.win_ready = False
        self.explosions = []

        self.phase = "wave"
        self.phase_t = 0.0
        self.bosses = []
        self.shots = []
        self.decoys = []
        self.pshot = None
        self.duel_boss = None
        self.wipe_queue = []
        self.banner = None
        self.intro_stage = 0
        self._boss_ui_ready = False
        self.duel_player_shown = False
        self.vic_step = 0
        self.p_hp = PLAYER_DUEL_HP
        self.p_inv = 0.0
        self._p_vis = True
        self.predicted = None
        self.predict_ok = False
        self.fight_t = None
        self._pred_sec = None
        self.boss_icons = []
        self.pred_items = []
        self.pred_rows = []
        self.pred_row_ids = []
        self.pred_skip = None
        self.pred_skip_id = None
        self.pred_time_id = None
        self.pred_hover = None
        self.allies = []
        self.boss_ai = BossAI()
        self.boss_ai.load(os.path.join(BASE_DIR, BOSS_BRAIN_FILE))
        self.gov_duel = FairnessGovernor(0.2)
        self.bullet_shapes = []
        self.expl_frames = []
        self._bullet_frame = 0
        self.logger = DataLogger()
        self.last_dir = 0
        self.streak = 0
        self.fired_flag = False
        self.aim_x = 0.0

        # The order matters: screen first, then sizes, backdrop, pens, sprites, and finally keys and menu.
        self._setup_screen()
        self._build_layout()
        self._build_backdrop()
        self._build_pens()
        self._build_sprites()
        self._bind_input()
        self.show_menu()

    def _setup_screen(self):
        wn = turtle.Screen()
        self.wn = wn
        wn.title("SkyBlaze")
        wn.bgcolor("black")
        try:
            wn.setup(width=1.0, height=1.0)
        except Exception:
            pass
        cv = wn.getcanvas()
        self.canvas = getattr(cv, "_canvas", cv)
        self.root = cv.winfo_toplevel()
        self.root.protocol("WM_DELETE_WINDOW", self.quit)
        self._go_fullscreen()
        self.W, self.H = self._measure_canvas()
        try:
            wn.screensize(self.W, self.H)
        except Exception:
            pass
        # Turn off turtle's automatic drawing; we call wn.update() ourselves once per frame.
        # Without this the game is very slow.
        wn.tracer(0, 0)

    def _go_fullscreen(self):
        root = self.root
        try:
            root.attributes("-fullscreen", True)
        except tk.TclError:
            try:
                root.state("zoomed")
            except tk.TclError:
                pass
        try:
            root.update()
        except tk.TclError:
            pass

    def _measure_canvas(self):
        """Wait until the window manager has finished going full-screen."""
        cv, root = self.canvas, self.root
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        last = None
        size = (sw, sh)
        for _ in range(60):
            root.update()
            size = (cv.winfo_width(), cv.winfo_height())
            if (size == last and size[0] >= 0.9 * sw and size[1] >= 0.8 * sh):
                break
            last = size
            time.sleep(0.02)
        w, h = size
        if w < 300 or h < 300:
            w, h = sw, sh
        return int(w), int(h)

    def _build_layout(self):
        W, H = self.W, self.H
        self.HW, self.HH = W / 2.0, H / 2.0
        # The game was designed for a ~1000x700 screen. On bigger screens,
        # speeds and distances are scaled up with these factors (SX, SY).
        self.SX = min(max(W / 1000.0, 1.0), 2.0)
        self.SY = min(max(H / 700.0, 0.8), 1.8)
        self.player_y = -self.HH + 60
        self.player_lim = self.HW - 40
        self.edge_x = self.HW - 45
        self.hard_x = self.HW - 25
        self.lose_y = -self.HH + 15
        self.top_y = self.HH - 25

        self.spawn_x = self.HW * 0.5
        self.spawn_y_hi = self.HH - 100
        self.spawn_y_lo = self.spawn_y_hi - 150 * self.SY
        self.player_speed = 360.0 * self.SX
        self.bullet_speed = 1500.0* self.SY
        # An enemy only reacts to a bullet closer than this (about 0.28 s before it arrives).
        self.react_dist = 0.28 * self.bullet_speed

        self.SC = (self.SX + self.SY) / 2.0
        self.arena_l = -self.HW + 60
        self.arena_r = self.HW - 60
        self.arena_b = -self.HH + 80
        self.arena_t = self.HH - 150
        self.duel_y = self.HH - 130
        self.boss_shot_speed = BOSS_SHOT_SPEED * self.SC
        self.boss_roam = BOSS_ROAM * self.SC
        self.boss_dodge = BOSS_DODGE_SPEED * self.SC
        self.enemy_ai.configure(-self.player_lim, self.player_lim)

        # The screen is cut into NB vertical lanes; the AI model learns which lanes you favor.
        # Here we keep only the lanes where enemies are allowed to appear.
        self.spawn_lanes = [b for b in range(NB)
                            if abs(self.model.x_of_bin(b)) <= self.spawn_x]

    def _load_image(self, name, mode):
        """Return a tk.PhotoImage fitted to the screen, or None.

        mode 'cover'   : fill the whole screen (background)
        mode 'contain' : fit inside the screen keeping the aspect ratio
        """
        path = asset(name)
        if not os.path.exists(path):
            return None
        W, H = self.W, self.H
        try:
            if Image is not None:
                with Image.open(path) as im:
                    im = im.convert("RGB")
                    iw, ih = im.size
                    scale = (max(W / iw, H / ih) if mode == "cover"
                             else min(W / iw, H / ih))
                    nw, nh = max(1, round(iw * scale)), max(1, round(ih * scale))
                    resample = getattr(Image, "Resampling", Image).LANCZOS
                    im = im.resize((nw, nh), resample)
                    if mode == "cover" and (nw > W or nh > H):
                        left, top = (nw - W) // 2, (nh - H) // 2
                        im = im.crop((left, top, left + W, top + H))
                    buf = io.BytesIO()
                    im.save(buf, "PNG")
                data = base64.b64encode(buf.getvalue()).decode("ascii")
                return tk.PhotoImage(master=self.canvas, data=data)
            src = tk.PhotoImage(master=self.canvas, file=path)
            if mode == "cover":
                big = tk.PhotoImage(master=self.canvas, width=W, height=H)
                big.tk.call(big.name, "copy", src.name, "-to", 0, 0, W, H)
                return big
            return src
        except Exception:
            return None

    def _load_gif_frames(self, name):
        """All frames of a (possibly animated) GIF as tk.PhotoImage objects."""
        path = asset(name)
        if not os.path.exists(path):
            return []
        frames = []
        try:
            for i in range(300):
                frames.append(tk.PhotoImage(master=self.canvas, file=path,
                                            format="gif -index %d" % i))
        except tk.TclError:
            pass
        return frames

    def _register_frames(self, name, prefix):
        """Register every GIF frame as a turtle shape; return the shape names."""
        shapes = []
        for i, img in enumerate(self._load_gif_frames(name)):
            shape_name = "%s%d" % (prefix, i)
            try:
                self.wn.register_shape(shape_name, turtle.Shape("image", img))
            except Exception:
                break
            # Keep the images in a list, otherwise Python deletes them and they vanish from the screen
            # (a well-known tkinter gotcha).
            self._images.append(img)
            shapes.append(shape_name)
        return shapes

    def _build_backdrop(self):
        cv = self.canvas
        # This list must be created first, because later functions store their images in it.
        self._images = []
        bg = self._load_image("background.gif", "cover")
        if bg is not None:
            self._images.append(bg)
            cv.create_image(0, 0, image=bg, tags="backdrop")
        else:
            for _ in range(160):
                x = random.randint(-int(self.HW), int(self.HW))
                y = random.randint(-int(self.HH), int(self.HH))
                s = random.choice((1, 1, 2, 3))
                cv.create_rectangle(x, y, x + s, y + s, outline="",
                                    fill=random.choice(("white", "#9fb4ff", "#ffe9a8")),
                                    tags="backdrop")
        end = self._load_image("end.gif", "contain")
        if end is not None:
            self._images.append(end)
            cv.create_image(0, 0, image=end, tags="end", state="hidden")
            self.end_ready = True
            cv.tag_lower("end")
        win = self._load_image("winner.gif", "contain")
        if win is not None:
            self._images.append(win)
            cv.create_image(0, 0, image=win, tags="winner", state="hidden")
            self.win_ready = True
            cv.tag_lower("winner")
        cv.tag_lower("backdrop")

    @staticmethod
    def _make_pen():
        t = turtle.Turtle(visible=False)
        t.setundobuffer(None)
        t.speed(0)
        t.penup()
        t.hideturtle()
        return t

    def _build_pens(self):

        border = self._make_pen()
        border.color("white")
        border.pensize(3)
        m = 12
        border.goto(-self.HW + m, -self.HH + m)
        border.setheading(0)
        border.pendown()
        for _ in range(2):
            border.fd(self.W - 2 * m)
            border.lt(90)
            border.fd(self.H - 2 * m)
            border.lt(90)
        border.penup()
        self.hud = self._make_pen()
        self.ui = self._make_pen()
        self.msg = self._make_pen()

    def _register(self, name):
        path = asset(name)
        if not os.path.exists(path):
            return None
        try:
            self.wn.register_shape(path)
            return path
        except Exception:
            return None

    def _make_boss_icon(self, design):
        """Picture of a boss for the bet menu: ("img", PhotoImage) from the gif,
        or ("poly", parts) from the built-in drawing."""
        frames = self._load_gif_frames(design["gif"])
        if frames:
            img = frames[0]
            big = max(img.width(), img.height())
            if big > PRED_ICON:
                img = img.subsample(int(math.ceil(big / float(PRED_ICON))))
            self._images.append(img)
            return ("img", img)
        rec = _PolyRecorder()
        design["builder"](rec)
        return ("poly", rec.parts)

    def _build_sprites(self):
        player_shape = self._register("player1.gif")
        enemy_shape = self._register("invader3.gif")
        # Prefer decoy_minion.gif (test_4), then decoy.gif, then built-in design
        decoy_shape = self._register(DECOY_GIF) or self._register("decoy.gif")
        if decoy_shape is None:
            decoy_shape = "decoy_builtin"
            comp = turtle.Shape("compound")
            design_decoy_minion(comp)
            self.wn.register_shape(decoy_shape, comp)

        self.player = turtle.Turtle(visible=False)
        self.player.setundobuffer(None)
        if player_shape:
            self.player.shape(player_shape)
        else:
            self.player.shape("triangle")
            self.player.color("cyan")
        self.player.penup()
        self.player.speed(0)
        self.player.setposition(0, self.player_y)
        self.player.setheading(90)

        self.bullet = turtle.Turtle(visible=False)
        self.bullet.setundobuffer(None)
        self.bullet_shapes = self._register_frames(BULLET_GIF, "bullet_frame_")
        if self.bullet_shapes:
            self.bullet.shape(self.bullet_shapes[0])
        else:
            self.bullet.color("yellow")
            self.bullet.shape("triangle")
            self.bullet.shapesize(0.5, 0.5)
        self.bullet.penup()
        self.bullet.speed(0)
        self.bullet.setheading(90)
        self.bullet.hideturtle()

        self.expl_frames = self._load_gif_frames(EXPLOSION_GIF)
        self._images.extend(self.expl_frames)

        self.boss_turtles = []
        for i, design in enumerate(BOSS_DESIGNS):
            shape = self._register(design["gif"])
            if shape is None:
                shape = "boss_builtin_%d" % i
                comp = turtle.Shape("compound")
                design["builder"](comp)
                self.wn.register_shape(shape, comp)
            bt = turtle.Turtle(visible=False)
            bt.setundobuffer(None)
            bt.shape(shape)
            bt.penup()
            bt.speed(0)
            bt.setheading(90)
            bt.hideturtle()
            self.boss_turtles.append(bt)
        self.boss_icons = [self._make_boss_icon(d) for d in BOSS_DESIGNS]

        self.decoy_turtles = []
        for _ in range(2):
            dt_ = turtle.Turtle(visible=False)
            dt_.setundobuffer(None)
            dt_.shape(decoy_shape)
            dt_.setheading(90)
            dt_.penup()
            dt_.speed(0)
            dt_.hideturtle()
            self.decoy_turtles.append(dt_)

        self.pool = []
        for _ in range(MAX_ENEMIES):
            t = turtle.Turtle(visible=False)
            t.setundobuffer(None)
            if enemy_shape:
                t.shape(enemy_shape)
            else:
                t.shape("circle")
                t.color("red")
            t.penup()
            t.speed(0)
            self.pool.append(Invader(t))

    def _bind_input(self):
        wn = self.wn
        for k in MOVE_LEFT + MOVE_RIGHT:
            # "k=k" is needed; without it every key would use the last value of the loop
            # (a classic Python trap).
            wn.onkeypress(lambda k=k: self.key_down(k), k)
            wn.onkeyrelease(lambda k=k: self.key_up(k), k)
        wn.onkeypress(self.on_action, "space")
        wn.onkeypress(self.on_enter, "Return")
        wn.onkeypress(self.on_enter, "KP_Enter")
        for k in ("Up", "w", "W"):
            wn.onkeypress(lambda: self.move_selection(-1), k)
        for k in ("Down", "s", "S"):
            wn.onkeypress(lambda: self.move_selection(1), k)
        for i, k in enumerate(("1", "2", "3")):
            wn.onkeypress(lambda i=i: self.quick_start(i), k)
        for k in ("n", "N"):
            wn.onkeypress(lambda: self.on_predict(None), k)
        wn.onkeypress(self.toggle_pause, "p")
        wn.onkeypress(self.toggle_pause, "P")
        wn.onkeypress(self.on_escape, "Escape")
        wn.onclick(self.on_click)
        try:
            self.canvas.bind("<Motion>", self.on_motion, add="+")
        except Exception:
            pass
        try:
            self.canvas.bind("<FocusOut>", lambda e: self.held.clear(), add="+")
        except Exception:
            pass
        wn.listen()

    # Each key has a counter (release_token). When a key is released we wait a few ms;
    # if it was pressed again meanwhile (the counter changed), we ignore that release.
    def key_down(self, key):
        self.release_token[key] = self.release_token.get(key, 0) + 1
        self.held.add(key)

    def key_up(self, key):
        tok = self.release_token.get(key, 0) + 1
        self.release_token[key] = tok
        if RELEASE_GRACE_MS <= 0:
            self.held.discard(key)
        else:
            self.wn.ontimer(lambda: self._finish_release(key, tok), RELEASE_GRACE_MS)

    def _finish_release(self, key, tok):
        if self.release_token.get(key) == tok:
            self.held.discard(key)

    def move_dir(self):
        held = self.held
        left = bool(held & LEFT_SET)
        right = bool(held & RIGHT_SET)
        return (1 if right else 0) - (1 if left else 0)

    def on_action(self):
        if self.state == "playing":
            self.fire_bullet()
        else:
            self.on_enter()

    def on_enter(self):
        if self.state == "menu":
            self.start_game(self.selected)
        elif self.state == "gameover":
            self.show_menu()

    def move_selection(self, delta):
        if self.state == "menu":
            self.selected = (self.selected + delta) % len(DIFFICULTIES)
            self.draw_menu()
            self.wn.update()

    def quick_start(self, index):
        if self.state == "menu":
            self.start_game(index)
        elif self.state == "playing":
            self.on_predict(index)

    def on_click(self, x, y):
        if self.state == "playing" and self.phase == "predict" and self.fight_t is None:
            hit = self._pred_hit(x, y)
            if hit == "skip":
                self.on_predict(None)
            elif hit is not None:
                self.on_predict(hit)
            return
        if self.state != "menu":
            return
        for i, (cx, cy, w, h) in enumerate(self.buttons):
            if abs(x - cx) <= w / 2 and abs(y - cy) <= h / 2:
                self.start_game(i)
                return

    def on_escape(self):
        if self.state in ("playing", "paused"):
            self.show_menu()
        elif self.state in ("menu", "gameover"):
            self.quit()

    def toggle_pause(self):
        if self.state == "playing":
            self.state = "paused"
            self.loop_token += 1
            self.msg.clear()
            self.msg.color("white")
            self.msg.goto(0, 0)
            self.msg.write("PAUSED", False, align="center", font=("Arial", 48, "bold"))
            self.msg.goto(0, -40)
            self.msg.write("P: resume   Esc: menu", False, align="center",
                           font=("Arial", 16, "normal"))
            self.wn.update()
        elif self.state == "paused":
            self._draw_banner()
            self.state = "playing"
            self.start_loop()

    def quit(self):
        self.logger.finish("quit", self)
        self.save_brain()
        self.state = "quit"
        self.loop_token += 1
        try:
            self.wn.bye()
        except Exception:
            pass

    @staticmethod
    def _rect(t, cx, cy, w, h, fill, outline):
        t.penup()
        t.goto(cx - w / 2.0, cy - h / 2.0)
        t.setheading(0)
        t.color(outline, fill)
        t.pensize(3)
        t.pendown()
        t.begin_fill()
        for _ in range(2):
            t.fd(w)
            t.lt(90)
            t.fd(h)
            t.lt(90)
        t.end_fill()
        t.penup()

    def draw_menu(self):
        ui = self.ui
        ui.clear()
        ui.color("white")
        ui.goto(0, 170)
        ui.write("SKYBLAZE", False, align="center", font=("Arial", 54, "bold"))
        ui.color("#9fb4ff")
        ui.goto(0, 130)
        ui.color("white")
        ui.goto(0, 85)
        ui.write("Choose your difficulty", False, align="center",
                 font=("Arial", 18, "normal"))

        bw, bh, gap = 380, 64, 22
        self.buttons = []
        for i, d in enumerate(DIFFICULTIES):
            cy = 20 - i * (bh + gap)
            self.buttons.append((0, cy, bw, bh))
            if i == self.selected:
                self._rect(ui, 0, cy, bw, bh, "#23305e", d["color"])
                ui.color(d["color"])
            else:
                self._rect(ui, 0, cy, bw, bh, "#0d1126", "#5a6285")
                ui.color("#c8cce0")
            ui.goto(0, cy - 15)
            ui.write("%d   %s" % (i + 1, d["name"]), False, align="center",
                     font=("Arial", 22, "bold"))

        sel = DIFFICULTIES[self.selected]
        ui.color(sel["color"])
        for j, line in enumerate(sel["desc"]):
            ui.goto(0, -225 - j * 26)
            ui.write(line, False, align="center", font=("Arial", 14, "normal"))
        ui.color("#8a90ad")
        ui.goto(0, -self.HH + 45)
        ui.write("Up/Down + Enter or 1/2/3 or click   |   in game: Left/Right or A/D, "
                 "Space = fire, P = pause, Esc = menu   |   Esc here = quit",
                 False, align="center", font=("Arial", 12, "normal"))

    def show_menu(self):
        self.logger.finish("quit", self)  # no-op unless a game was running
        self.loop_token += 1
        self.state = "menu"
        self.held.clear()
        self.player.hideturtle()
        self.bullet.hideturtle()
        for inv in self.pool:
            inv.t.hideturtle()
        self.active = []
        self._clear_explosions()
        self._clear_boss_stuff()
        self.phase = "wave"
        self.banner = None
        self.hud.clear()
        self.msg.clear()
        self._set_end_image(False)
        self.draw_menu()
        self.wn.update()

    def _set_end_image(self, show, which="end"):
        for tag, ready in (("end", self.end_ready), ("winner", self.win_ready)):
            if ready:
                try:
                    self.canvas.itemconfigure(
                        tag, state="normal" if (show and tag == which) else "hidden")
                except Exception:
                    pass

    def start_game(self, index):
        if self.state != "menu":
            return
        self.selected = index
        self.diff = d = DIFFICULTIES[index]
        self.ui.clear()
        self.msg.clear()
        self._set_end_image(False)
        self._clear_explosions()

        self.score = 0
        self.missed = 0
        self.speed_mult = 1.0
        self.last_dir = 0
        self.streak = 0
        self.fired_flag = False
        self.aim_x = 0.0
        self.base_speed = d["speed"] * self.SX
        self.dive_speed = d["dive_speed"] * self.SY
        self.homing = d["homing"] * self.SX
        self.commit = d["commit"] * self.SY
        self.step_px = d["step_down"] * self.SY
        self.time = 0.0
        self.sample_acc = 0.0
        self.player_x = 0.0
        self._drawn_px = None
        self.bullet_state = "ready"
        self.bx = self.by = 0.0
        self.shot_id = 0
        self.dodge_p = 0.0
        self.dive_timer = random.uniform(*d["dive_gap"])
        self.held.clear()

        self.enemy_ai.begin_round(d["memory"], MEMORY_KEEP)
        self.logger.begin(d["name"])

        self.phase = "wave"
        self.phase_t = 0.0
        self.banner = None
        self._clear_boss_stuff()
        self.p_hp = PLAYER_DUEL_HP
        self.p_inv = 0.0
        self._p_vis = True

        self.active = []
        for i, inv in enumerate(self.pool):
            if i < d["enemies"]:
                inv.mode = FORMATION
                inv.dt = inv.dv = inv.timer = 0.0
                inv.react = -1
                self.active.append(inv)
                self.place_invader(inv)
                inv.t.showturtle()
            else:
                inv.t.hideturtle()
        self.player.setposition(0, self.player_y)
        self.player.showturtle()
        self.bullet.hideturtle()

        self._hud_key = None
        self.state = "playing"
        self.render()
        self.start_loop()

    # loop_token is like a ticket for the game loop. Whenever the game pauses or restarts it changes,
    # and an old loop holding the old ticket stops itself. Without it, two loops would run the game at double speed.
    def start_loop(self):
        self.loop_token += 1
        token = self.loop_token
        self.last_time = time.perf_counter()
        self.acc = 0.0
        self.wn.ontimer(lambda: self.tick(token), 6)

    def tick(self, token):
        if token != self.loop_token or self.state != "playing":
            return
        # We add up real time and advance the physics in fixed 1/60 s steps,
        # so the game speed stays the same even on a slow computer.
        # The caps (0.1 s, 6 steps) stop the game from jumping forward after a lag spike.
        now = time.perf_counter()
        self.acc += min(now - self.last_time, 0.1)
        self.last_time = now
        steps = 0
        while self.acc >= STEP and steps < 6:
            self.acc -= STEP
            self.step(STEP)
            steps += 1
            if self.state != "playing":
                return
        if self.acc > STEP:
            self.acc = 0.0
        if steps:
            self.render()
        if token == self.loop_token and self.state == "playing":
            self.wn.ontimer(lambda: self.tick(token), 6)

    def end_game(self):
        if self.state != "playing":
            return
        self.state = "gameover"
        self.loop_token += 1
        self.player.hideturtle()
        self.bullet.hideturtle()
        for inv in self.pool:
            inv.t.hideturtle()
        self.hud.clear()
        self._clear_explosions()
        self._clear_boss_stuff()
        self.banner = None
        self.logger.finish("lose", self)
        self.save_brain()
        self._set_end_image(True)
        m = self.msg
        m.clear()
        m.color("white")
        if not self.end_ready:
            m.goto(0, 40)
            m.write("GAME OVER", False, align="center", font=("Arial", 64, "bold"))
        m.color(self.diff["color"])
        m.goto(0, -self.HH + 120)
        m.write("%s  -  Final score: %d" % (self.diff["name"], self.score), False,
                align="center", font=("Arial", 24, "bold"))
        m.color("white")
        m.goto(0, -self.HH + 80)
        m.write("Enter: main menu     Esc: quit", False, align="center",
                font=("Arial", 16, "normal"))
        self.wn.update()

    def place_invader(self, inv):
        """Put an enemy at the top - away from the lanes the player favours."""
        model = self.model
        weights = model.spawn_weights(self.diff["spawn_avoid"])
        lanes = self.spawn_lanes
        lane_w = [weights[b] for b in lanes]
        lane_span = model.span / NB
        x = y = 0.0
        # Tries up to 20 times to find a spot that doesn't overlap another enemy
        # (closer than 60 px, i.e. 3600 squared).
        for _ in range(20):
            b = random.choices(lanes, lane_w)[0]
            x = clamp(model.x_lo + (b + random.random()) * lane_span,
                      -self.spawn_x, self.spawn_x)
            y = random.uniform(self.spawn_y_lo, self.spawn_y_hi)
            free = True
            for o in self.active:
                if o is not inv:
                    ddx, ddy = o.x - x, o.y - y
                    if ddx * ddx + ddy * ddy < 3600.0:
                        free = False
                        break
            if free:
                break
        inv.x, inv.y = x, y
        inv.mode = FORMATION
        inv.dt = inv.dv = inv.timer = 0.0
        inv.react = -1
        inv.dir = random.choice((-1, 1))
        inv.spd = random.uniform(*SPEED_JITTER)
        inv.turn = random.uniform(*TURN_TIME)

    def fire_bullet(self):

        if self.state != "playing" or self.bullet_state != "ready":
            return
        if self.phase not in ("wave", "duel"):
            return
        self.bullet_state = "fire"
        play_sound("laser.wav")
        self.bx = self.player_x
        self.by = self.player_y + 10
        self.shot_id += 1

        # Dodge chance = the difficulty's cap x how familiar enemies are with the lane you shot from.
        # So if you always shoot from the same place, they dodge more.
        self.dodge_p = self.diff["dodge_max"] * self.model.lane_familiarity(self.bx)
        self.enemy_ai.record_shot(self.bx)
        self.fired_flag = True
        if self.phase == "duel":
            self.pshot = Shot(self.bx, self.by, 0.0, self.bullet_speed, -1,
                              PLAYER_BOSS_DMG, "player", 6)
        self.bullet.setposition(self.bx, self.by)
        self.bullet.showturtle()

    def reset_bullet(self):
        self.bullet.hideturtle()
        self.bullet_state = "ready"
        if self.pshot is not None:
            self.pshot.alive = False
            self.pshot = None

    def register_miss(self):
        self.missed += 1
        if self.missed >= self.diff["max_missed"]:
            self.end_game()

    def compute_aim(self):
        return self.enemy_ai.compute_aim(
            self.player_x, self.player_speed, self.player_lim, self.diff
        )

    def sample(self):
        """Enemy AI watches the player; also writes one training-log row."""
        d = self.move_dir()
        move = 1 if d < 0 else 2 if d > 0 else 0
        # Capture "fired this sample window" before EnemyAI consumes its flag.
        fired = self.fired_flag or self.enemy_ai.fired_flag
        self.fired_flag = False
        self.enemy_ai.sample(
            self.player_x, d, self.player_speed,
            self.player_lim, self.diff
        )
        # Mirror tracking fields used by the logger (EnemyAI is source of truth).
        self.last_dir = self.enemy_ai.last_dir
        self.streak = self.enemy_ai.streak
        self.aim_x = self.enemy_ai.aim_x
        self._log_sample(move, fired)

    def _log_sample(self, move, fired):
        """One CSV row for ML training (from SkyBlaze_test_4)."""
        lg = self.logger
        if not lg.active:
            return
        px, py = self.player_x, self.player_y
        hw, hh = self.HW, self.HH
        kind, ndx, ndy = "none", 0.0, 0.0
        best = 1e18
        if self.phase == "duel":
            for s in self.shots:
                if s.alive:
                    dx, dy = s.x - px, s.y - py
                    d2 = dx * dx + dy * dy
                    if d2 < best:
                        best, kind, ndx, ndy = d2, "boss_shot", dx, dy
        else:
            for inv in self.active:
                dx, dy = inv.x - px, inv.y - py
                d2 = dx * dx + dy * dy
                if d2 < best:
                    best, kind, ndx, ndy = d2, "enemy", dx, dy
        divers = sum(1 for inv in self.active if inv.mode != FORMATION)
        boss = self.duel_boss if self.phase == "duel" else None
        aim = self.enemy_ai.aim_x
        lim = self.player_lim or 1.0
        lg.row((round(self.time, 2), self.phase, round(px / lim, 4),
                move, int(bool(fired)), int(self.bullet_state == "fire"),
                self.score, self.missed, self.p_hp, len(self.active), divers,
                kind, round(ndx / hw, 4) if hw else 0, round(ndy / hh, 4) if hh else 0,
                round(boss.x / hw, 4) if boss and hw else "",
                round(boss.hp, 1) if boss else "",
                round(aim / lim, 4),
                round(self.model.read, 3), self.enemy_ai.streak))

    def momentum_conf(self):
        return self.enemy_ai.momentum_confidence()

    def dive_target(self, inv):
        return self.enemy_ai.dive_target(
            inv.y, self.player_x, self.player_y, self.dive_speed,
            self.player_speed, self.player_lim, self.diff
        )

    def spawn_explosion(self, x, y, scale=1.0):
        """Start an explosion at game position (x, y): explosion.gif or built-in."""
        # Important: in turtle, up = positive y, but in the raw tkinter canvas, up = negative y.
        # So whenever we draw straight on the canvas, we flip y.
        cv, cy = self.canvas, -y
        if len(self.explosions) >= 16:
            self._delete_items(self.explosions.pop(0)[0])
        if self.expl_frames:
            items = [cv.create_image(x, cy, image=self.expl_frames[0])]
        else:
            items = [cv.create_oval(x, cy, x, cy, outline="", fill="#ff9800"),
                     cv.create_oval(x, cy, x, cy, outline="", fill="#fff59d")]
            for _ in range(8):
                items.append(cv.create_line(x, cy, x, cy, fill="#fff3b0", width=2))
        self.explosions.append((items, x, cy, self.time, scale))

    def _delete_items(self, items):
        for it in items:
            try:
                self.canvas.delete(it)
            except Exception:
                pass

    def _clear_explosions(self):
        for ex in self.explosions:
            self._delete_items(ex[0])
        self.explosions = []

    def _update_explosions(self):
        if not self.explosions:
            return
        cv = self.canvas
        alive = []
        for ex in self.explosions:
            items, x, cy, t0, sc = ex
            age = self.time - t0
            if self.expl_frames:
                n = len(self.expl_frames)
                dur = max(n / EXPLOSION_FPS, 0.3)
                if age >= dur:
                    self._delete_items(items)
                    continue
                cv.itemconfigure(items[0], image=self.expl_frames[min(n - 1, int(age / dur * n))])
            else:
                p = age / EXPLOSION_TIME
                if p >= 1.0:
                    self._delete_items(items)
                    continue
                ci = min(4, int(p * 5))
                r = (8.0 + 40.0 * p) * sc
                cv.coords(items[0], x - r, cy - r, x + r, cy + r)
                cv.itemconfigure(items[0], fill=self._EXPL_OUTER[ci])
                r2 = r * 0.55 * (1.0 - 0.6 * p)
                cv.coords(items[1], x - r2, cy - r2, x + r2, cy + r2)
                cv.itemconfigure(items[1], fill=self._EXPL_INNER[ci])
                for k in range(8):
                    ang = k * math.pi / 4.0 + 0.4
                    c, sn = math.cos(ang), math.sin(ang)
                    d1, d2 = r * 0.8, r * 0.8 + 14.0 * sc * (1.0 - p)
                    cv.coords(items[2 + k], x + c * d1, cy + sn * d1,
                              x + c * d2, cy + sn * d2)
            alive.append(ex)
        self.explosions = alive

    _EXPL_OUTER = ("#ff9800", "#ff6d00", "#e64a19", "#bf360c", "#5d4037")
    _EXPL_INNER = ("#fff59d", "#ffe082", "#ffb74d", "#ff8a65", "#8d6e63")

    def try_start_dive(self):
        d = self.diff
        busy = 0
        for inv in self.active:
            if inv.mode != FORMATION:
                busy += 1
        if busy >= d["max_divers"]:
            return
        # Picks the enemy that will dive: the one closest to where you are predicted to go (aim_x),
        # plus a bit of luck. Enemies already very low (near you) are not picked.
        min_y = self.player_y + 260 * self.SY
        best, best_s = None, 1e18
        for inv in self.active:
            if inv.mode == FORMATION and inv.y > min_y:
                s = abs(inv.x - self.enemy_ai.aim_x) + random.uniform(0.0, 160.0)
                if s < best_s:
                    best, best_s = inv, s
        if best is not None:
            best.mode = WINDUP
            best.timer = d["windup"]
            best.dt = 0.0

    def drop_invader(self, inv):
        """ONE invader hit a wall: it turns around and moves down on its own."""
        inv.dir = -inv.dir
        inv.turn = random.uniform(*TURN_TIME)
        inv.y -= self.step_px
        # The enemy reached the bottom = it got past you: count one miss and respawn it at the top.
        if inv.y < self.lose_y:
            self.register_miss()
            if self.state == "playing":
                self.place_invader(inv)

    def step_wave(self, dt):
        d = self.diff
        self.time += dt

        mv = self.move_dir()
        if mv:
            self.player_x = clamp(self.player_x + mv * self.player_speed * dt,
                                  -self.player_lim, self.player_lim)

        self.sample_acc += dt
        if self.sample_acc >= SAMPLE:
            self.sample_acc -= SAMPLE
            self.sample()

        # Bullet vs enemy: the bullet is so fast it can jump over an enemy in one frame.
        # So we check the whole path it travelled this frame (y0 to y1), not just the end point.
        if self.bullet_state == "fire":
            y0 = self.by
            self.by = y0 + self.bullet_speed * dt
            y1 = self.by
            bx = self.bx
            for inv in self.active:
                ddx = inv.x - bx
                if ddx * ddx >= ENEMY_RADIUS_SQ:
                    continue
                cy = inv.y if y0 <= inv.y <= y1 else (y0 if inv.y < y0 else y1)
                ddy = inv.y - cy
                if ddx * ddx + ddy * ddy < ENEMY_RADIUS_SQ:
                    play_sound("explosion-e+b.wav")
                    self.reset_bullet()
                    self.enemy_ai.record_kill(bx)
                    self.spawn_explosion(inv.x, inv.y)
                    self.place_invader(inv)
                    self.speed_mult = min(SPEED_CAP, self.speed_mult + d["speed_gain"])
                    self.score += 10
                    break
            if self.bullet_state == "fire" and self.by > self.top_y:
                self.reset_bullet()

        if self.score >= BOSS_SCORE:
            self.begin_wipe()
            return

        fire = self.bullet_state == "fire"
        speed = self.base_speed * self.speed_mult
        for inv in self.active:
            mode = inv.mode
            if mode == FORMATION:
                vel = speed * inv.spd * inv.dir
                # Enemy dodging: if a bullet is close, it predicts where it will be when the bullet arrives.
                # If that is within 30 px of the bullet's path, it sidesteps with probability dodge_p.
                # inv.react = shot_id means each enemy decides only once per bullet.
                if fire and inv.react != self.shot_id:
                    gap = inv.y - self.by
                    if 0.0 < gap < self.react_dist:
                        t_hit = gap / self.bullet_speed
                        px = inv.x + vel * t_hit
                        if abs(px - self.bx) < DODGE_TRIGGER:
                            inv.react = self.shot_id
                            if random.random() < self.dodge_p:
                                side = 1.0 if px >= self.bx else -1.0
                                if abs(inv.x + side * 80.0) > self.edge_x - 10.0:
                                    side = -side
                                inv.dv = side * DODGE_SPEED
                                inv.dt = DODGE_TIME
                if inv.dt > 0.0:
                    vx = inv.dv
                    inv.dt -= dt
                else:
                    vx = vel
                    inv.turn -= dt
                    if inv.turn <= 0.0:
                        inv.dir = -inv.dir
                        inv.turn = random.uniform(*TURN_TIME)
                x = clamp(inv.x + vx * dt, -self.hard_x, self.hard_x)
                inv.x = x
                if (x > self.edge_x and inv.dir > 0) or (x < -self.edge_x and inv.dir < 0):
                    self.drop_invader(inv)
                    if self.state != "playing":
                        return
            elif mode == WINDUP:
                inv.timer -= dt
                if inv.timer <= 0.0:
                    inv.mode = DIVE
            else:
                inv.y -= self.dive_speed * dt
                # While far from you, a diver steers toward you; once close, its path is fixed.
                # That's what lets you dodge it by moving at the right time.
                if inv.y - self.player_y > self.commit:
                    gap_x = self.dive_target(inv) - inv.x
                    mx = self.homing * dt
                    inv.x += mx if gap_x > mx else -mx if gap_x < -mx else gap_x
                if inv.y < self.lose_y:
                    self.place_invader(inv)

        self.dive_timer -= dt
        if self.dive_timer <= 0.0:
            lo, hi = d["dive_gap"]
            # The better enemies know your pattern (model.read), the shorter the gap between dives (up to 35%).
            self.dive_timer = random.uniform(lo, hi) * (1.0 - 0.35 * self.model.read)
            self.try_start_dive()

        px, py = self.player_x, self.player_y
        for inv in self.active:
            ddx, ddy = inv.x - px, inv.y - py
            if ddx * ddx + ddy * ddy < PLAYER_RADIUS_SQ:
                self.end_game()
                return

    def step(self, dt):
        """One physics step.  Phases: wave -> wipe -> intro -> brawl ->
        handover -> duel -> victory."""
        ph = self.phase
        if ph == "wave":
            self.step_wave(dt)
            return
        self.time += dt
        self.phase_t += dt
        if ph == "wipe":
            self.step_wipe(dt)
        elif ph == "intro":
            self.step_intro(dt)
        elif ph == "predict":
            self.step_predict(dt)
        elif ph == "brawl":
            self.step_brawl(dt)
        elif ph == "handover":
            self.step_handover(dt)
        elif ph == "duel":
            self.step_duel(dt)
        elif ph == "victory":
            self.step_victory(dt)

    def _move_player(self, dt):
        mv = self.move_dir()
        if mv:
            self.player_x = clamp(self.player_x + mv * self.player_speed * dt,
                                  -self.player_lim, self.player_lim)

    def set_banner(self, title, sub=""):
        self.banner = (title, sub) if title else None
        self._draw_banner()

    def _draw_banner(self):
        m = self.msg
        m.clear()
        if not self.banner:
            return
        title, sub = self.banner
        m.color(self.diff["color"])
        m.goto(0, 20)
        m.write(title, False, align="center", font=("Arial", 44, "bold"))
        if sub:
            m.color("white")
            m.goto(0, -24)
            m.write(sub, False, align="center", font=("Arial", 16, "normal"))

    def save_brain(self):
        self.boss_ai.save(os.path.join(BASE_DIR, BOSS_BRAIN_FILE))

    def _boom(self, x, y, scale=1.0):
        self.spawn_explosion(x, y, scale)
        play_sound("explosion-e+b.wav")

    def begin_wipe(self):
        """200 points: every remaining invader explodes by itself."""
        self.phase = "wipe"
        self.phase_t = 0.0
        self.reset_bullet()
        # Each enemy explodes at a random moment (within 0.8 s).
        # i is in the tuple so that if two times are equal, Python won't try to compare Invader objects (error).
        self.wipe_queue = sorted(
            (self.time + random.uniform(0.0, 0.8), i, inv)
            for i, inv in enumerate(self.active))

    def step_wipe(self, dt):
        while self.wipe_queue and self.wipe_queue[0][0] <= self.time:
            _, _, inv = self.wipe_queue.pop(0)
            if inv in self.active:
                self.active.remove(inv)
            self._boom(inv.x, inv.y)
            inv.t.hideturtle()
        if not self.wipe_queue and self.phase_t >= WIPE_TIME:
            self.player.hideturtle()
            self.begin_intro()

    def boss_spots(self):
        """Three spawn points as far from each other as the arena allows
        (two on one side, one on the opposite side); layout is randomised."""
        xl, xr = self.arena_l + 30, self.arena_r - 30
        yt, yb = self.arena_t - 10, self.arena_b + 20
        if random.random() < 0.5:
            yt, yb = yb, yt
        spots = [(xl, yt), (xr, yt), (0.0, yb)]
        random.shuffle(spots)
        return spots

    def begin_intro(self):
        self.phase = "intro"
        self.phase_t = 0.0
        self.intro_stage = 0
        self._boss_ui_ready = False
        self.predicted = None
        self.predict_ok = False
        self.fight_t = None
        self.msg.clear()
        spots = self.boss_spots()
        # Powers are handed out randomly. Bosses start off-screen
        # (far = farther than the screen corner) and fly in to their spots.
        powers = random.sample(POWERS, len(BOSS_DESIGNS))
        far = math.hypot(self.HW, self.HH) + 160.0
        self.bosses = []
        for i, design in enumerate(BOSS_DESIGNS):
            b = Boss(i, design, self.boss_turtles[i])
            b.power = powers[i]
            b.tx, b.ty = spots[i]
            d = math.hypot(b.tx, b.ty) or 1.0
            b.sx, b.sy = b.tx / d * far, b.ty / d * far
            b.x, b.y = b.sx, b.sy
            b.t.setposition(b.x, b.y)
            b.t.showturtle()
            self.bosses.append(b)

    def step_intro(self, dt):
        t = self.phase_t
        p = clamp(t / INTRO_FLY, 0.0, 1.0)
        e = 1.0 - (1.0 - p) ** 3
        for b in self.bosses:
            b.x = b.sx + (b.tx - b.sx) * e
            b.y = b.sy + (b.ty - b.sy) * e
        if not self._boss_ui_ready and t >= 1.2:
            self._boss_ui_ready = True
            for b in self.bosses:
                self._make_boss_ui(b)
        if self.intro_stage == 0 and t >= INTRO_FLY + 0.1:
            self.intro_stage = 1
            self.set_banner("BOSS BATTLE", "Three bosses enter. Only one will face you.")
        elif self.intro_stage == 1 and t >= INTRO_TOTAL - 0.9:
            self.intro_stage = 2
            self.begin_predict()

    def _pred_hit(self, x, y):
        """Which part of the bet menu is at (x, y): boss index, "skip" or None."""
        for i, (cx, cy, w, h) in enumerate(self.pred_rows):
            if abs(x - cx) <= w / 2.0 and abs(y - cy) <= h / 2.0:
                return i
        if self.pred_skip:
            cx, cy, w, h = self.pred_skip
            if abs(x - cx) <= w / 2.0 and abs(y - cy) <= h / 2.0:
                return "skip"
        return None

    def on_motion(self, event):
        if not self.pred_rows:
            return
        try:
            x = self.canvas.canvasx(event.x)
            y = -self.canvas.canvasy(event.y)
        except Exception:
            return
        hit = self._pred_hit(x, y)
        if hit != self.pred_hover:
            self.pred_hover = hit
            self._paint_predict_menu()

    def _paint_predict_menu(self):
        cv = self.canvas
        for i, (card, btn) in enumerate(self.pred_row_ids):
            hot = (self.pred_hover == i)
            col = BOSS_DESIGNS[i]["color"]
            cv.itemconfigure(card, fill="#1a2447" if hot else "#111833",
                             outline=col if hot else "#3a4470")
            cv.itemconfigure(btn, fill="#2c3b70" if hot else "#0b1022")
        if self.pred_skip_id is not None:
            hot = (self.pred_hover == "skip")
            cv.itemconfigure(self.pred_skip_id, fill="#2c3b70" if hot else "#0b1022")
        try:
            cv.configure(cursor="hand2" if self.pred_hover is not None else "arrow")
        except Exception:
            pass

    def _open_predict_menu(self):
        """Bet menu: a picture of every fighting boss on the left, its name on the
        right.  The player clicks the name of the boss he bets on."""
        self._close_predict_menu()
        cv = self.canvas
        # Everything in this menu gets the tag predpanel, so it can be raised or deleted all at once.
        tag = "predpanel"
        items = self.pred_items

        def add(item):
            items.append(item)
            return item

        n = len(BOSS_DESIGNS)
        gap, head, foot = 14, 118, 82
        row_h = clamp((self.H - 150 - head - foot - (n - 1) * gap) / float(n), 90.0, 112.0)
        pw = min(660.0, self.W - 60.0)
        ph = head + foot + n * row_h + (n - 1) * gap
        cx, cy = 0.0, -8.0
        left, right = cx - pw / 2.0, cx + pw / 2.0
        top, bottom = cy + ph / 2.0, cy - ph / 2.0

        add(cv.create_rectangle(left, -top, right, -bottom, fill="#0b1022",
                                outline="#9fb4ff", width=3, tags=tag))
        add(cv.create_text(cx, -(top - 36), text="WHO WILL WIN?", fill="white",
                           font=("Arial", 34, "bold"), tags=tag))
        add(cv.create_text(cx, -(top - 80),
                           text="Click the name of the boss you bet on",
                           fill="#9fb4ff", font=("Arial", 15, "normal"), tags=tag))
        add(cv.create_text(cx, -(top - 102),
                           text="Right bet = %d allies help you in the final duel" % ALLY_COUNT,
                           fill="#8dff7a", font=("Arial", 12, "normal"), tags=tag))
        self.pred_time_id = add(cv.create_text(right - 28, -(top - 36), text="", fill="#ffd54f",
                                               font=("Arial", 22, "bold"), anchor="e", tags=tag))

        self.pred_rows = []
        self.pred_row_ids = []
        y = top - head
        for i, d in enumerate(BOSS_DESIGNS):
            ry = y - row_h / 2.0
            rx0, rx1 = left + 24.0, right - 24.0
            card = add(cv.create_rectangle(rx0, -(ry + row_h / 2.0), rx1, -(ry - row_h / 2.0),
                                           fill="#111833", outline="#3a4470", width=2, tags=tag))

            ix = rx0 + 70.0
            kind, data = self.boss_icons[i]
            if kind == "img":
                add(cv.create_image(ix, -ry, image=data, tags=tag))
            else:
                k = PRED_ICON / 104.0
                for poly, fill, outline in data:
                    pts = []
                    for px, py in poly:
                        pts += [ix + px * k, -(ry + py * k)]
                    add(cv.create_polygon(pts, fill=fill, outline=outline, width=2, tags=tag))

            bx0, bx1 = rx0 + 140.0, rx1 - 14.0
            bh = row_h - 26.0
            btn = add(cv.create_rectangle(bx0, -(ry + bh / 2.0), bx1, -(ry - bh / 2.0),
                                          fill="#0b1022", outline=d["color"], width=3, tags=tag))
            add(cv.create_text(bx0 + 22, -ry, text="%d" % (i + 1), fill="#8a90ad",
                               font=("Arial", 16, "bold"), tags=tag))
            add(cv.create_text((bx0 + bx1) / 2.0 + 10, -ry, text=d["name"], fill=d["color"],
                               font=("Arial", 28, "bold"), tags=tag))
            # For click detection we store turtle-style coordinates here (up = positive y), not canvas ones.
            self.pred_rows.append((cx, ry, rx1 - rx0, row_h))
            self.pred_row_ids.append((card, btn))
            y -= row_h + gap

        sy = bottom + foot / 2.0
        sw, sh = 300.0, 44.0
        self.pred_skip = (cx, sy, sw, sh)
        self.pred_skip_id = add(cv.create_rectangle(cx - sw / 2, -(sy + sh / 2), cx + sw / 2,
                                                    -(sy - sh / 2), fill="#0b1022",
                                                    outline="#5a6285", width=2, tags=tag))
        add(cv.create_text(cx, -sy, text="N   Skip (no bet)", fill="#c8cce0",
                           font=("Arial", 16, "bold"), tags=tag))
        self.pred_hover = None
        cv.tag_raise(tag)

    def _close_predict_menu(self):
        self._delete_items(self.pred_items)
        self.pred_items = []
        self.pred_rows = []
        self.pred_row_ids = []
        self.pred_skip = None
        self.pred_skip_id = None
        self.pred_time_id = None
        if self.pred_hover is not None:
            try:
                self.canvas.configure(cursor="arrow")
            except Exception:
                pass
        self.pred_hover = None

    def _predict_banner(self):
        """Update the countdown of the bet menu."""
        left = max(0, int(math.ceil(PREDICT_TIME - self.phase_t)))
        if self.pred_time_id is not None:
            try:
                self.canvas.itemconfigure(self.pred_time_id, text="%d s" % left)
            except Exception:
                pass

    def begin_predict(self):
        self.phase = "predict"
        self.phase_t = 0.0
        self.predicted = None
        self.fight_t = None
        self._pred_sec = None
        self.set_banner(None)
        self._open_predict_menu()
        self._predict_banner()

    def on_predict(self, idx):
        """Player bets on a boss (idx) or skips (None)."""
        if self.state != "playing" or self.phase != "predict" or self.fight_t is not None:
            return
        if idx is not None:
            if idx >= len(self.bosses):
                return
            self.predicted = idx
        self._start_fight_banner()

    def _start_fight_banner(self):
        self._close_predict_menu()
        self.fight_t = self.phase_t
        if self.predicted is not None:
            sub = "You bet on %s" % BOSS_DESIGNS[self.predicted]["name"]
        else:
            sub = "No prediction"
        self.set_banner("FIGHT!", sub)

    # Two cases: 1) no bet yet: a 10 s countdown; when it ends the fight starts with no bet.
    # 2) fight_t is set: show the FIGHT! banner for 1.2 s, then the brawl begins.
    def step_predict(self, dt):
        if self.fight_t is None:
            left = PREDICT_TIME - self.phase_t
            sec = int(math.ceil(left))
            if sec != self._pred_sec:
                self._pred_sec = sec
                self._predict_banner()
            if left <= 0.0:
                self._start_fight_banner()
        elif self.phase_t - self.fight_t >= 1.2:
            self.set_banner(None)
            self.begin_brawl()

    # Each boss's health bar, name, shield and ice are drawn straight on the canvas.
    # They are created once and then only moved or shown/hidden (re-creating them is slow).
    def _make_boss_ui(self, b):
        cv = self.canvas
        bg = cv.create_rectangle(0, 0, 0, 0, fill="#101420", outline="white")
        fg = cv.create_rectangle(0, 0, 0, 0, fill="#3ddc84", outline="")
        txt = cv.create_text(0, 0, text=b.name, fill=b.design["color"],
                             font=("Arial", 12, "bold"))
        sh = cv.create_oval(0, 0, 0, 0, outline="#4dd0e1", width=3, state="hidden")
        ice = cv.create_oval(0, 0, 0, 0, outline="#e1f5fe", width=4, dash=(6, 3),
                             state="hidden")
        b.ui = [bg, fg, txt, sh, ice]

    def _drop_boss_ui(self, b):
        self._delete_items(b.ui)
        b.ui = []

    def begin_brawl(self):
        self.phase = "brawl"
        self.phase_t = 0.0
        for b in self.bosses:
            b.fire_cd = random.uniform(0.9, 2.2)
            b.wp_t = 0.0
            b.shield_cd = SHIELD_EVERY
            b.freeze_cd = random.uniform(2.0, 4.0)
            if b.power == "decoy":
                self._spawn_decoys(b)

    def _spawn_decoys(self, b):
        """DECOY power: two invaders join the boss's team."""
        for k, side in enumerate((-1, 1)):
            t = self.decoy_turtles[k]
            d = Decoy(t, b, side)
            d.x = b.x + side * (BOSS_RADIUS + 50.0)
            d.y = b.y
            t.setposition(d.x, d.y)
            t.showturtle()
            self.decoys.append(d)

    # The three bosses fight each other. Order each frame: status and powers -> movement
    # -> pushing apart -> shooting -> moving bullets -> hits -> removing dead bullets.
    def step_brawl(self, dt):
        alive = [b for b in self.bosses if b.alive]
        for b in alive:
            self._boss_status(b, dt)
        for b in alive:
            self._boss_move(b, dt, alive)
        self._separate(alive)
        for b in alive:
            self._boss_shoot(b, dt, alive)
        self._update_decoys(dt)
        self._advance_shots(dt)
        self._collide_shots_brawl(alive)
        self._sweep_shots()
        dead = [b for b in alive if b.hp <= 0.0]
        if dead:
            # If every boss died in the same frame, the one with the most HP stays alive with 1 HP,
            # so there is always a winner for the duel.
            if len(dead) >= len(alive):
                spare = max(dead, key=lambda q: q.hp)
                spare.hp = 1.0
                dead.remove(spare)
            for b in dead:
                self._kill_boss(b)
        left = [b for b in self.bosses if b.alive]
        if len(left) <= 1:
            self.begin_handover(left[0])

    def _boss_status(self, b, dt):
        """Timers + the passive effects of the hidden powers."""
        b.hurt = max(0.0, b.hurt - dt)
        b.focus = max(0.0, b.focus - 0.4 * dt)
        b.seen = {s for s in b.seen if s.alive}
        if b.freeze_cd > 0.0:
            b.freeze_cd -= dt
        if b.frozen > 0.0:
            b.frozen -= dt
            if b.frozen <= 0.0:
                b.frozen = 0.0
                b.immune = FREEZE_IMMUNE
        elif b.immune > 0.0:
            b.immune -= dt
        if b.power == "shield" and b.shield_hp <= 0.0:
            b.shield_cd -= dt
            if b.shield_cd <= 0.0:
                b.shield_hp = float(SHIELD_HP)
                b.shield_cd = SHIELD_EVERY
        if b.power == "heal":
            if not b.heal_used and b.hp < HEAL_BELOW:
                b.heal_used = True
                b.healing = True
            if b.healing:
                b.hp = min(float(HEAL_TO), b.hp + HEAL_RATE * dt)
                if b.hp >= HEAL_TO:
                    b.healing = False

    def _pick_waypoint(self, b, alive):
        far = 260.0 * self.SC
        x = y = 0.0
        for _ in range(10):
            x = random.uniform(self.arena_l, self.arena_r)
            y = random.uniform(self.arena_b, self.arena_t)
            if all(o is b or (o.x - x) ** 2 + (o.y - y) ** 2 > far * far for o in alive):
                break
        b.wpx, b.wpy = x, y
        b.wp_t = random.uniform(1.2, 3.2)
        b.spd_f = random.uniform(0.7, 1.25)

    def _boss_move(self, b, dt, alive):
        if b.frozen > 0.0:
            b.vx = b.vy = 0.0
            return
        # A boss only sees bullets that aren't its own. If it notices one it dodges,
        # otherwise it roams to a random waypoint.
        hostile = [s for s in self.shots if s.alive and s.team != b.idx]
        if self._dodge(b, dt, hostile, (0, 1, 2, 3, 4), 0.75):
            vx = b.dodge_dir[0] * self.boss_dodge
            vy = b.dodge_dir[1] * self.boss_dodge
        else:
            b.wp_t -= dt
            dx, dy = b.wpx - b.x, b.wpy - b.y
            d = math.hypot(dx, dy)
            if b.wp_t <= 0.0 or d < 20.0:
                self._pick_waypoint(b, alive)
                dx, dy = b.wpx - b.x, b.wpy - b.y
                d = math.hypot(dx, dy)
            sp = self.boss_roam * b.spd_f
            if d > 1.0:
                vx, vy = dx / d * sp, dy / d * sp
            else:
                vx = vy = 0.0
        b.vx, b.vy = vx, vy
        b.x = clamp(b.x + vx * dt, self.arena_l, self.arena_r)
        b.y = clamp(b.y + vy * dt, self.arena_b, self.arena_t)

    @staticmethod
    def _separate(alive):
        gap = 2.0 * BOSS_RADIUS + 30.0
        for i in range(len(alive)):
            for j in range(i + 1, len(alive)):
                a, b = alive[i], alive[j]
                dx, dy = b.x - a.x, b.y - a.y
                d = math.hypot(dx, dy)
                if d < gap:
                    if d < 1e-6:
                        dx, dy, d = 1.0, 0.0, 1.0
                    push = (gap - d) / 2.0
                    ux, uy = dx / d, dy / d
                    a.x -= ux * push
                    a.y -= uy * push
                    b.x += ux * push
                    b.y += uy * push

    def _dodge(self, b, dt, hostile, allowed, notice_p):
        return self.boss_ai.dodge(
            b, dt, hostile, allowed, notice_p,
            (self.arena_l, self.arena_r, self.arena_b, self.arena_t),
            self.SC, BOSS_RADIUS,
        )

    def _add_shot(self, x, y, ang, team, dmg, kind, r, gov, color, speed=None):
        sp = speed or self.boss_shot_speed
        cy = -y
        item = self.canvas.create_oval(x - r, cy - r, x + r, cy + r, fill=color,
                                       outline="white" if kind == "ice" else "")
        s = Shot(x, y, math.cos(ang) * sp, math.sin(ang) * sp, team, dmg, kind, r, gov, item)
        self.shots.append(s)
        return s

    def _boss_shoot(self, b, dt, alive):
        others = [o for o in alive if o is not b]
        # est = a smoothed guess of each rival's speed, so the boss aims slightly ahead of the target.
        for o in others:
            est = b.est.setdefault(o.idx, [0.0, 0.0])
            est[0] += 0.1 * (o.vx - est[0])
            est[1] += 0.1 * (o.vy - est[1])
        if b.frozen > 0.0 or not others:
            return
        b.fire_cd -= dt
        if b.fire_cd > 0.0:
            return
        b.fire_cd = random.uniform(*BOSS_FIRE_GAP)
        kind, cand = "boss", others
        if b.power == "freeze" and b.freeze_cd <= 0.0:
            icable = [o for o in others if o.frozen <= 0.0 and o.immune <= 0.0]
            if icable:
                kind, cand = "ice", icable

        # Prefer the strongest rival (from skyblaze_core); fall back to focus bias
        best_idx = pick_brawl_target([(o.idx, o.hp) for o in cand])
        tgt = next((o for o in cand if o.idx == best_idx), cand[0])
        tgt.focus += 1.0
        est = b.est[tgt.idx]
        t = math.hypot(tgt.x - b.x, tgt.y - b.y) / self.boss_shot_speed
        px = clamp(tgt.x + est[0] * t * 0.85, self.arena_l, self.arena_r)
        py = clamp(tgt.y + est[1] * t * 0.85, self.arena_b, self.arena_t)
        ang = math.atan2(py - b.y, px - b.x) + b.gov.noise()
        ca, sa = math.cos(ang), math.sin(ang)
        if kind == "ice":
            b.freeze_cd = FREEZE_CD
            self._add_shot(b.x + ca * (BOSS_RADIUS + 8), b.y + sa * (BOSS_RADIUS + 8), ang,
                           b.idx, ICE_DMG, "ice", BOSS_SHOT_R + 1, b.gov, ICE_COLOR)
        else:
            self._add_shot(b.x + ca * (BOSS_RADIUS + 8), b.y + sa * (BOSS_RADIUS + 8), ang,
                           b.idx, BOSS_DMG, "boss", BOSS_SHOT_R, b.gov, b.design["bullet"])
        for d in self.decoys:
            if d.alive and d.owner is b:
                a2 = ang + math.radians(random.uniform(-2.0, 2.0))
                self._add_shot(d.x + math.cos(a2) * 30, d.y + math.sin(a2) * 30, a2,
                               b.idx, DECOY_DMG, "boss", BOSS_SHOT_R - 1, b.gov,
                               b.design["bullet"])

    def _update_decoys(self, dt):
        k = min(1.0, 5.0 * dt)
        for d in self.decoys:
            if d.alive:
                d.x += (d.owner.x + d.side * (BOSS_RADIUS + 50.0) - d.x) * k
                d.y += (d.owner.y + 6.0 - d.y) * k

    def _kill_decoy(self, d):
        d.alive = False
        self._boom(d.x, d.y, 0.8)
        d.t.hideturtle()
        if d in self.decoys:
            self.decoys.remove(d)

    def _kill_boss(self, b):
        b.alive = False
        for _ in range(3):
            self._boom(b.x + random.uniform(-35, 35), b.y + random.uniform(-35, 35), 1.7)
        b.t.hideturtle()
        self._drop_boss_ui(b)
        for d in list(self.decoys):
            if d.owner is b:
                self._kill_decoy(d)

    def _advance_shots(self, dt):
        lim_x, lim_y = self.HW + 30.0, self.HH + 30.0
        for s in self.shots:
            if not s.alive:
                continue
            s.x += s.vx * dt
            s.y += s.vy * dt
            if abs(s.x) > lim_x or abs(s.y) > lim_y:
                s.alive = False
                if s.gov:
                    s.gov.report(False)

    # A bullet with alive=False is only marked; here it is really removed from the list and canvas.
    # (We don't edit the list in the middle of a loop, so this is done separately.)
    def _sweep_shots(self):
        keep = []
        for s in self.shots:
            if s.alive:
                keep.append(s)
            elif s.item is not None:
                self._delete_items([s.item])
        self.shots = keep

    def _hit_boss(self, b, s):
        """A bullet hurts a boss (also used for the player's bullet)."""
        b.hp -= s.dmg
        b.hurt = 0.18
        if s.kind == "ice" and b.frozen <= 0.0 and b.immune <= 0.0:
            b.frozen = FREEZE_TIME
            b.queued = None
            b.dodge_t = 0.0
        if s in b.pending:
            self.boss_ai.resolve_outcome(b, s, -1.0)
        if s.gov:
            s.gov.report(True)
        s.alive = False

    def _collide_shots_brawl(self, alive):
        for s in self.shots:
            if not s.alive:
                continue
            for b in alive:
                if b.idx == s.team or b.hp <= 0.0:
                    continue
                dx, dy = b.x - s.x, b.y - s.y
                d2 = dx * dx + dy * dy
                # The shield is a bigger ring around the boss; bullets hit it first and reduce the shield, not the boss HP.
                ring = BOSS_RADIUS + SHIELD_PAD + s.r
                if b.shield_hp > 0.0 and d2 < ring * ring:
                    b.shield_hp = max(0.0, b.shield_hp - s.dmg)
                    if s in b.pending:
                        self.boss_ai.resolve_outcome(b, s, 0.3)
                    if s.gov:
                        s.gov.report(True)
                    s.alive = False
                    break
                rr = BOSS_RADIUS + s.r
                if d2 < rr * rr:
                    self._hit_boss(b, s)
                    break
            if not s.alive:
                continue
            for d in self.decoys:
                if not d.alive or d.owner.idx == s.team:
                    continue
                dx, dy = d.x - s.x, d.y - s.y
                rr = DECOY_R + s.r
                if dx * dx + dy * dy < rr * rr:
                    d.hp -= s.dmg
                    s.alive = False
                    if s.gov:
                        s.gov.report(True)
                    if d.hp <= 0.0:
                        self._kill_decoy(d)
                    break

    # Only one boss is left: bullets and decoys are cleared, powers are switched off,
    # its HP is at least 50, and we check whether the player's guess was right (predict_ok).
    def begin_handover(self, boss):
        self.phase = "handover"
        self.phase_t = 0.0
        self.duel_boss = boss
        for s in self.shots:
            s.alive = False
        self._sweep_shots()
        for d in list(self.decoys):
            d.alive = False
            d.t.hideturtle()
        self.decoys = []
        boss.shield_hp = 0.0
        boss.frozen = boss.immune = 0.0
        boss.healing = False
        boss.queued = None
        boss.dodge_t = 0.0
        boss.pending.clear()
        boss.seen.clear()
        boss.hp = max(boss.hp, float(DUEL_MIN_HP))
        boss.hx, boss.hy = boss.x, boss.y
        self.player_x = 0.0
        self._drawn_px = None
        self.p_hp = PLAYER_DUEL_HP
        self.p_inv = 0.0
        self.enemy_ai.reset_tracking()
        self.sample_acc = 0.0
        self.duel_player_shown = False
        tune = DUEL_TUNING[self.selected]
        self.gov_duel = FairnessGovernor(tune["hit_target"], 8.0, 2.5, 22.0)
        self.predict_ok = (self.predicted is not None and self.predicted == boss.idx)
        if self.predicted is None:
            sub = "%s faces you!" % boss.name
        elif self.predict_ok:
            sub = "Right prediction! %d allies will help you against %s" % (ALLY_COUNT, boss.name)
        else:
            sub = "Wrong prediction - you face %s alone" % boss.name
        self.set_banner("LAST BOSS STANDING", sub)

    def step_handover(self, dt):
        t = self.phase_t
        b = self.duel_boss
        p = clamp(t / HANDOVER_GLIDE, 0.0, 1.0)
        e = p * p * (3.0 - 2.0 * p)
        b.x = b.hx + (0.0 - b.hx) * e
        b.y = b.hy + (self.duel_y - b.hy) * e
        b.vx = b.vy = 0.0
        b.hurt = max(0.0, b.hurt - dt)
        if not self.duel_player_shown and t >= 0.6:
            self.duel_player_shown = True
            self.player.setposition(self.player_x, self.player_y)
            self.player.showturtle()
            if self.predict_ok:
                self._spawn_allies()
        if self.duel_player_shown:
            self._move_player(dt)
            self._update_allies(dt)
        if t >= HANDOVER_TOTAL:
            self.begin_duel()

    def _spawn_allies(self):
        for k in range(ALLY_COUNT):
            side = -1 if k % 2 == 0 else 1
            # Allies reuse the same turtles as the boss decoys;
            # the difference is owner=None and lower HP.
            t = self.decoy_turtles[k]
            a = Decoy(t, None, side)
            a.hp = float(ALLY_HP)
            a.x = clamp(self.player_x + side * ALLY_OFFSET * self.SX,
                        -self.player_lim, self.player_lim)
            a.y = self.player_y
            a.fire_cd = random.uniform(1.0, 2.0)
            t.setposition(a.x, a.y)
            t.showturtle()
            self.allies.append(a)

    def _update_allies(self, dt):
        k = min(1.0, 6.0 * dt)
        for a in self.allies:
            tx = clamp(self.player_x + a.side * ALLY_OFFSET * self.SX,
                       -self.player_lim, self.player_lim)
            a.x += (tx - a.x) * k
            a.y = self.player_y

    def _kill_ally(self, a):
        self._boom(a.x, a.y, 0.8)
        a.t.hideturtle()
        if a in self.allies:
            self.allies.remove(a)

    def begin_duel(self):
        self.phase = "duel"
        self.phase_t = 0.0
        self.set_banner(None)
        b = self.duel_boss
        b.x, b.y = 0.0, self.duel_y
        b.dir = random.choice((-1, 1))
        b.turn = random.uniform(*TURN_TIME)
        b.spd_f = random.uniform(0.8, 1.25)
        b.fire_cd = random.uniform(1.0, 1.8)
        b.stamina = 1.0
        self.sample_acc = 0.0

    def step_duel(self, dt):
        tune = DUEL_TUNING[self.selected]
        b = self.duel_boss
        self._move_player(dt)
        self.sample_acc += dt
        if self.sample_acc >= SAMPLE:
            self.sample_acc -= SAMPLE
            self.sample()
        if self.p_inv > 0.0:
            self.p_inv -= dt
        b.hurt = max(0.0, b.hurt - dt)

        # In the duel the player's bullet is tracked twice: bullet (what you see),
        # and pshot (what the boss dodges and what hit checks use).
        if self.bullet_state == "fire":
            self.by += self.bullet_speed * dt
            ps = self.pshot
            if ps is not None:
                ps.x, ps.y = self.bx, self.by
            dx, dy = b.x - self.bx, b.y - self.by
            rr = BOSS_RADIUS + 6.0
            if ps is not None and dx * dx + dy * dy < rr * rr:
                play_sound("explosion-e+b.wav")
                self._hit_boss(b, ps)
                self.reset_bullet()
            elif self.by > self.top_y:
                self.reset_bullet()

        hostile = [s for s in self.shots if s.alive and s.team == -1]
        if self.pshot is not None and self.pshot.alive:
            hostile.append(self.pshot)
        if self._dodge(b, dt, hostile, (0, 1, 2), tune["notice"]):
            vx = b.dodge_dir[0] * self.boss_dodge
        else:
            vx = tune["speed"] * self.SX * b.spd_f * b.dir
            b.turn -= dt
            if b.turn <= 0.0:
                b.dir = -b.dir
                b.turn = random.uniform(*TURN_TIME)
                b.spd_f = random.uniform(0.8, 1.25)
        b.x = clamp(b.x + vx * dt, self.arena_l, self.arena_r)
        if (b.x >= self.arena_r and b.dir > 0) or (b.x <= self.arena_l and b.dir < 0):
            b.dir = -b.dir
        b.y = self.duel_y
        b.vx, b.vy = vx, 0.0
        b.fire_cd -= dt
        if b.fire_cd <= 0.0 and self.phase_t > 0.8:
            b.fire_cd = random.uniform(*tune["fire_gap"])
            self._duel_fire(b, tune)

        self._update_allies(dt)
        for a in self.allies:
            a.fire_cd -= dt
            if a.fire_cd <= 0.0 and self.phase_t > 0.3:
                a.fire_cd = random.uniform(*ALLY_FIRE_GAP)
                tt = math.hypot(b.x - a.x, b.y - a.y) / self.boss_shot_speed
                ang = math.atan2(b.y - a.y, b.x + b.vx * tt * 0.7 - a.x)
                ang += math.radians(random.gauss(0.0, ALLY_AIM_SIGMA))
                self._add_shot(a.x, a.y + 28, ang, -1, ALLY_DMG, "ally",
                               BOSS_SHOT_R - 1, None, ALLY_COLOR)

        self._advance_shots(dt)
        for s in self.shots:
            if s.alive and s.team == -1:
                dx, dy = b.x - s.x, b.y - s.y
                rr = BOSS_RADIUS + s.r
                if dx * dx + dy * dy < rr * rr:
                    self._hit_boss(b, s)
        for s in self.shots:
            if not s.alive or s.team == -1:
                continue
            for a in list(self.allies):
                dx, dy = a.x - s.x, a.y - s.y
                rr = DECOY_R + s.r
                if dx * dx + dy * dy < rr * rr:
                    a.hp -= s.dmg
                    s.alive = False
                    if s.gov:
                        s.gov.report(False)
                    if a.hp <= 0.0:
                        self._kill_ally(a)
                    break
        px, py = self.player_x, self.player_y
        for s in self.shots:
            if not s.alive or s.team == -1 or self.p_inv > 0.0:
                continue
            rr = PLAYER_HIT_R + s.r
            if (s.x - px) ** 2 + (s.y - py) ** 2 < rr * rr:
                s.alive = False
                if s.gov:
                    s.gov.report(True)
                # After each hit you are invulnerable for 1.2 s (INVULN) and blink in render.
                self.p_hp -= 1
                self.p_inv = INVULN
                self._boom(px, py, 0.7)
                if self.p_hp <= 0:
                    self.end_game()
                    return
        self._sweep_shots()
        if b.hp <= 0.0:
            self._begin_victory()

    def _duel_fire(self, b, tune):
        """Aim with the Markov model of the player + momentum, then add the
        random aim error chosen by the fairness governor."""
        px, py = self.player_x, self.player_y
        tx = self.enemy_ai.boss_aim_target(
            px, py, b.x, b.y, self.player_speed, self.player_lim,
            self.boss_shot_speed, momentum_weight=0.7,
        )
        base = math.atan2(py - b.y, tx - b.x)
        angles = [base]
        if random.random() < tune["fan"]:
            angles = [base - 0.16, base, base + 0.16]
        for a in angles:
            a += self.gov_duel.noise()
            self._add_shot(b.x, b.y - BOSS_RADIUS * 0.6, a, b.idx, 1, "boss",
                           BOSS_SHOT_R, self.gov_duel, b.design["bullet"])

    def _begin_victory(self):
        self.phase = "victory"
        self.phase_t = 0.0
        self.vic_step = 0
        self.reset_bullet()
        for s in self.shots:
            s.alive = False
        self._sweep_shots()
        self.p_inv = 0.0

    def step_victory(self, dt):
        b = self.duel_boss
        t = self.phase_t
        while self.vic_step < 3 and t >= self.vic_step * 0.35:
            self.vic_step += 1
            self._boom(b.x + random.uniform(-30, 30), b.y + random.uniform(-30, 30), 1.7)
        if b.alive and t >= 0.9:
            b.alive = False
            b.t.hideturtle()
            self._drop_boss_ui(b)
        if t >= 2.4:
            self.end_win()

    def end_win(self):
        if self.state != "playing":
            return
        self.state = "gameover"
        self.loop_token += 1
        self.player.hideturtle()
        self.bullet.hideturtle()
        for inv in self.pool:
            inv.t.hideturtle()
        self._clear_boss_stuff()
        self.banner = None
        self.hud.clear()
        self._clear_explosions()
        self._set_end_image(True, "winner")
        self.logger.finish("win", self)
        self.save_brain()
        m = self.msg
        m.clear()
        m.color("#ffd54f")
        if not self.win_ready:
            m.goto(0, 40)
            m.write("YOU WIN!", False, align="center", font=("Arial", 64, "bold"))
        m.color(self.diff["color"])
        m.goto(0, -self.HH + 120)
        m.write("%s  -  Final score: %d" % (self.diff["name"], self.score), False,
                align="center", font=("Arial", 24, "bold"))
        m.color("white")
        m.goto(0, -self.HH + 80)
        m.write("Enter: main menu     Esc: quit", False, align="center",
                font=("Arial", 16, "normal"))
        self.wn.update()

    def _clear_boss_stuff(self):
        self._close_predict_menu()
        for b in self.bosses:
            self._drop_boss_ui(b)
        for s in self.shots:
            if s.item is not None:
                self._delete_items([s.item])
        self.bosses = []
        self.shots = []
        self.decoys = []
        self.allies = []
        self.pshot = None
        self.duel_boss = None
        self.wipe_queue = []
        for t in self.boss_turtles:
            t.hideturtle()
        for t in self.decoy_turtles:
            t.hideturtle()

    def render_boss(self):
        cv = self.canvas
        t = self.time
        for b in self.bosses:
            if not b.alive:
                continue
            x, y = b.x, b.y
            b.t.setposition(x, y)
            vis = not (b.hurt > 0.0 and (int(t * 30.0) & 1))
            if vis != b.vis:
                b.vis = vis
                if vis:
                    b.t.showturtle()
                else:
                    b.t.hideturtle()
            if not b.ui:
                continue
            bg, fg, txt, sh, ice = b.ui
            bar_w = 100.0
            bx0 = x - bar_w / 2.0
            by = -min(y + BOSS_RADIUS + 18.0, self.HH - 40.0)
            ratio = clamp(b.hp / BOSS_HP, 0.0, 1.0)
            cv.coords(bg, bx0 - 2, by - 7, bx0 + bar_w + 2, by + 7)
            cv.coords(fg, bx0, by - 5, bx0 + bar_w * ratio, by + 5)
            # Color and text are only re-set when they change; touching the canvas every frame is slow.
            col = "#3ddc84" if ratio > 0.5 else "#ffc107" if ratio > 0.25 else "#ff5252"
            if col != b.last_col:
                b.last_col = col
                cv.itemconfigure(fg, fill=col)
            tag = ""
            if self.phase == "predict" and self.fight_t is None:
                tag = "[%d] " % (b.idx + 1)
            if self.predicted == b.idx and self.phase != "duel":
                tag += "\u2605 "
            label = "%s%s  %d" % (tag, b.name, int(math.ceil(max(b.hp, 0.0))))
            cv.coords(txt, x, by - 18)
            if label != b.last_txt:
                b.last_txt = label
                cv.itemconfigure(txt, text=label)
            r = BOSS_RADIUS + SHIELD_PAD
            has_shield = b.shield_hp > 0.0
            if has_shield:
                cv.coords(sh, x - r, -y - r, x + r, -y + r)
                cv.itemconfigure(sh, width=2 + int(4 * b.shield_hp / SHIELD_HP))
            if has_shield != b.sh_vis:
                b.sh_vis = has_shield
                cv.itemconfigure(sh, state="normal" if has_shield else "hidden")
            frozen = b.frozen > 0.0
            if frozen:
                r2 = BOSS_RADIUS + 4
                cv.coords(ice, x - r2, -y - r2, x + r2, -y + r2)
            if frozen != b.ice_vis:
                b.ice_vis = frozen
                cv.itemconfigure(ice, state="normal" if frozen else "hidden")
        for d in self.decoys:
            if d.alive:
                d.t.setposition(d.x, d.y)
        for a in self.allies:
            a.t.setposition(a.x, a.y)
        for s in self.shots:
            if s.item is not None:
                r = s.r
                cv.coords(s.item, s.x - r, -s.y - r, s.x + r, -s.y + r)
        if self.phase in ("duel", "victory"):
            show = not (self.p_inv > 0.0 and (int(t * 14.0) & 1))
            if show != self._p_vis:
                self._p_vis = show
                if show:
                    self.player.showturtle()
                else:
                    self.player.hideturtle()

    def draw_hud(self):
        d = self.diff
        pct = int(self.model.read * 100.0 + 0.5)
        ph = self.phase
        left = sum(1 for b in self.bosses if b.alive)
        # The HUD is rewritten only when one of these values changes; writing text in turtle is heavy.
        key = (self.score, self.missed, pct, ph, left, self.p_hp)
        if key == self._hud_key:
            return
        self._hud_key = key
        hud = self.hud
        hud.clear()
        y = self.HH - 52
        hud.color("white")
        hud.goto(-self.HW + 30, y)
        hud.write("Score: %s" % self.score, False, align="left",
                  font=("Arial", 18, "normal"))
        if ph in ("wave", "wipe"):
            right = "Missed: %d / %d" % (self.missed, d["max_missed"])
            center = "%s   |   Enemy adaptation: %d%%" % (d["name"], pct)
        elif ph in ("intro", "predict", "brawl"):
            right = "Bosses left: %d" % left
            center = "%s   |   BOSS BATTLE" % d["name"]
        else:
            right = "Lives: %d / %d" % (max(self.p_hp, 0), PLAYER_DUEL_HP)
            center = "%s   |   FINAL DUEL" % d["name"]
        hud.goto(self.HW - 30, y)
        hud.write(right, False, align="right", font=("Arial", 18, "normal"))
        hud.color(d["color"])
        hud.goto(0, y)
        hud.write(center, False, align="center", font=("Arial", 14, "normal"))

    def render(self):
        px = self.player_x
        if px != self._drawn_px:
            self.player.setx(px)
            self._drawn_px = px
        if self.bullet_state == "fire":
            self.bullet.setposition(self.bx, self.by)
            if len(self.bullet_shapes) > 1:
                f = int(self.time * BULLET_FPS) % len(self.bullet_shapes)
                if f != self._bullet_frame:
                    self._bullet_frame = f
                    self.bullet.shape(self.bullet_shapes[f])
        # Enemies in WINDUP shake left and right 24 times a second, which means "I'm about to dive".
        wob = 6.0 if (int(self.time * 24.0) & 1) else -6.0
        for inv in self.active:
            x = inv.x + wob if inv.mode == WINDUP else inv.x
            inv.t.setposition(x, inv.y)
        if self.phase != "wave":
            self.render_boss()
        if self.pred_items:
            self.canvas.tag_raise("predpanel")
        self.draw_hud()
        self._update_explosions()
        # The only place where the screen is really redrawn (because tracer is off).
        self.wn.update()

    def run(self):
        self.wn.mainloop()

def main():
    game = Game()
    game.run()

if __name__ == "__main__":
    # Closing the window mid-game raises these errors; we ignore them quietly.
    try:
        main()
    except (turtle.Terminator, tk.TclError):
        pass
