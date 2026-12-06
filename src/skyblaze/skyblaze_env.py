"""SkyBlaze headless duel environment (no window, no turtle, no tkinter).

The FINAL DUEL of the game (last boss vs. the player) as a Gymnasium-style
environment.  The AGENT controls the PLAYER; the boss is the game's own scripted
AI (patrol, Markov + momentum aiming, fairness governor, dodging).

    env = SkyBlazeDuelEnv(difficulty=1)          # 0 Easy, 1 Medium, 2 Hard
    obs, info = env.reset(seed=0)
    obs, reward, terminated, truncated, info = env.step(action)

Actions (Discrete 6): (move, fire) with move in {left, stay, right}
    0 left       1 left+fire     2 stay     3 stay+fire     4 right    5 right+fire
    -> index = (move + 1) * 2 + fire     (move = -1 / 0 / +1)

Observation (25 floats, roughly in -1..1):
    0 player x            1 boss x            2 boss hp          3 player hp
    4 own bullet ready    5 own bullet y      6 own bullet x - boss x
    7 player invulnerable 8 boss x-velocity
    9.. the 4 nearest boss bullets, 4 numbers each: dx, dy, vx, vy
        (relative to the player; missing bullets are zeros)

It works with plain Python.  If numpy / gymnasium are installed it returns numpy
arrays and defines action_space / observation_space, so it can be given to
Stable-Baselines3 etc.  (The gymnasium path could not be tested where this file
was written - run `python skyblaze_env.py` and then your trainer once to check.)

Run `python skyblaze_env.py [episodes]` for a quick self-test: it plays a random
and a simple scripted player on every difficulty and prints win rates.

Layout = the game on a 1000 x 700 screen (all speed scales are 1.0).  Numbers
come from skyblaze_core.py, the same module the game imports.
"""
import math
import random
import sys

from skyblaze_core import (
    BOSS_DMG, BOSS_DODGE_SPEED, BOSS_DODGE_TIME, BOSS_HP, BOSS_RADIUS,
    BOSS_SHOT_R, BOSS_SHOT_SPEED, DIFFICULTIES, DODGE_MARGIN, DUEL_MIN_HP,
    DUEL_TUNING, INVULN, MEMORY_KEEP, PLAYER_BOSS_DMG, PLAYER_DUEL_HP,
    PLAYER_HIT_R, REACT_DELAY, SAMPLE, STAMINA_COST, STAMINA_REGEN, STEP,
    STREAK_FULL, STREAK_MIN, THREAT_HORIZON, TURN_TIME, WALL_NEAR,
    Shot, clamp,
)
from skyblaze_ai import FairnessGovernor, PlayerModel

try:                                   # optional
    import numpy as np
except ImportError:
    np = None
try:
    import gymnasium as gym
    from gymnasium import spaces
except ImportError:
    gym = spaces = None

# --- the virtual screen (same formulas as Game._build_layout, 1000 x 700) -------
W, H = 1000.0, 700.0
HW, HH = W / 2.0, H / 2.0
PLAYER_Y = -HH + 60
PLAYER_LIM = HW - 40
ARENA_L, ARENA_R = -HW + 60, HW - 60
DUEL_Y = HH - 130
TOP_Y = HH - 25
PLAYER_SPEED = 360.0
BULLET_SPEED = 650.0

ACTIONS = ((-1, 0), (-1, 1), (0, 0), (0, 1), (1, 0), (1, 1))
MAX_SHOTS = 4                          # boss bullets shown to the agent
OBS_DIM = 9 + 4 * MAX_SHOTS

DEFAULT_REWARDS = {
    "boss_hit": 1.0,                   # your bullet hit the boss
    "win": 10.0,
    "player_hit": -3.0,                # a boss bullet hit you
    "lose": -10.0,
    "step": -0.002,                    # tiny time pressure per decision
}

_Base = gym.Env if gym is not None else object


class _Boss:
    """The duel boss (a trimmed copy of what the game keeps in Boss)."""

    def __init__(self, hp):
        self.x, self.y = 0.0, DUEL_Y
        self.vx = 0.0
        self.hp = float(hp)
        self.dir = random.choice((-1, 1))
        self.turn = random.uniform(*TURN_TIME)
        self.spd_f = random.uniform(0.8, 1.25)
        self.fire_cd = random.uniform(1.0, 1.8)
        self.stamina = 1.0
        self.queued = None             # [reaction delay, direction]
        self.dodge_t = 0.0
        self.dodge_dir = 0
        self.seen = None               # last player bullet it already judged


class SkyBlazeDuelEnv(_Base):
    metadata = {"render_modes": []}

    def __init__(self, difficulty=1, frame_skip=6, max_seconds=90.0,
                 boss_hp=None, persist_model=False, rewards=None):
        """difficulty : 0/1/2 or "EASY"/"MEDIUM"/"HARD"
        frame_skip : physics steps (1/60 s) per agent decision; 6 = 0.1 s, the
                     same rate at which the game's enemy AI watches the player
        boss_hp    : fixed boss HP, or None = random between DUEL_MIN_HP and BOSS_HP
        persist_model : keep what the boss learned about the player between
                     episodes (like the game does between rounds)
        """
        if isinstance(difficulty, str):
            difficulty = [d["name"] for d in DIFFICULTIES].index(difficulty.upper())
        self.difficulty = int(difficulty)
        self.diff = DIFFICULTIES[self.difficulty]
        self.tune = DUEL_TUNING[self.difficulty]
        self.frame_skip = int(frame_skip)
        self.max_steps = int(max_seconds / (STEP * self.frame_skip))
        self.boss_hp = boss_hp
        self.persist_model = persist_model
        self.rewards = dict(DEFAULT_REWARDS, **(rewards or {}))
        self.model = None
        if gym is not None:
            self.observation_space = spaces.Box(-3.0, 3.0, shape=(OBS_DIM,), dtype=np.float32)
            self.action_space = spaces.Discrete(len(ACTIONS))
        self.reset()

    # ------------------------------------------------------------- Gym API
    def reset(self, seed=None, options=None):
        if seed is not None:
            random.seed(seed)
        if gym is not None:
            super().reset(seed=seed)
        if self.model is None or not self.persist_model:
            self.model = PlayerModel()
            self.model.configure(-PLAYER_LIM, PLAYER_LIM)
        self.model.begin_round(self.diff["memory"], MEMORY_KEEP)

        self.t = 0.0
        self.steps = 0
        self.player_x = 0.0
        self.p_hp = PLAYER_DUEL_HP
        self.p_inv = 0.0
        self.bullet_state = "ready"
        self.bx = self.by = 0.0
        self.pshot = None
        self.shots = []
        self.streak = 0
        self.last_dir = 0
        self.sample_acc = 0.0
        self.aim_x = 0.0
        self.fired_flag = False
        hp = self.boss_hp if self.boss_hp is not None else random.uniform(DUEL_MIN_HP, BOSS_HP)
        self.boss = _Boss(hp)
        self.gov = FairnessGovernor(self.tune["hit_target"], 8.0, 2.5, 22.0)
        self.shots_fired = 0
        self.shots_hit = 0
        self.result = None
        return self._obs(), self._info()

    def step(self, action):
        move, fire = ACTIONS[int(action)]
        r = self.rewards
        reward = r["step"]
        if fire:
            self._fire()
        for _ in range(self.frame_skip):
            boss_hit, player_hit = self._physics(STEP, move)
            reward += r["boss_hit"] * boss_hit + r["player_hit"] * player_hit
            if self.boss.hp <= 0.0:
                self.result = "win"
                reward += r["win"]
                break
            if self.p_hp <= 0:
                self.result = "lose"
                reward += r["lose"]
                break
        self.steps += 1
        terminated = self.result is not None
        truncated = (not terminated) and self.steps >= self.max_steps
        if truncated:
            self.result = "timeout"
        return self._obs(), reward, terminated, truncated, self._info()

    def _info(self):
        return {"result": self.result, "boss_hp": self.boss.hp, "player_hp": self.p_hp,
                "time": self.t, "boss_shots_fired": self.shots_fired,
                "boss_shots_hit": self.shots_hit}

    # ------------------------------------------------------- observation
    def _obs(self):
        b, px = self.boss, self.player_x
        firing = self.bullet_state == "fire"
        o = [px / PLAYER_LIM,
             clamp(b.x / ARENA_R, -1.0, 1.0),
             clamp(b.hp / BOSS_HP, 0.0, 1.0),
             self.p_hp / PLAYER_DUEL_HP,
             0.0 if firing else 1.0,
             (self.by - PLAYER_Y) / (TOP_Y - PLAYER_Y) if firing else 0.0,
             (self.bx - b.x) / HW if firing else 0.0,
             1.0 if self.p_inv > 0.0 else 0.0,
             b.vx / BOSS_DODGE_SPEED]
        near = sorted((s for s in self.shots if s.alive),
                      key=lambda s: (s.x - px) ** 2 + (s.y - PLAYER_Y) ** 2)[:MAX_SHOTS]
        for s in near:
            o += [(s.x - px) / HW, (s.y - PLAYER_Y) / HH,
                  s.vx / BOSS_SHOT_SPEED, s.vy / BOSS_SHOT_SPEED]
        o += [0.0] * (OBS_DIM - len(o))
        return np.asarray(o, dtype=np.float32) if np is not None else o

    # ----------------------------------------------------------- physics
    def _fire(self):
        if self.bullet_state != "ready":
            return
        self.bullet_state = "fire"
        self.bx = self.player_x
        self.by = PLAYER_Y + 10
        self.model.record_shot(self.bx)
        self.fired_flag = True
        self.pshot = Shot(self.bx, self.by, 0.0, BULLET_SPEED, -1,
                          PLAYER_BOSS_DMG, "player", 6)

    def _reset_bullet(self):
        self.bullet_state = "ready"
        if self.pshot is not None:
            self.pshot.alive = False
            self.pshot = None

    def _sample(self, mv):
        """The boss AI watches the player (same as Game.sample, every 0.1 s)."""
        move = 1 if mv < 0 else 2 if mv > 0 else 0
        if mv != 0 and mv == self.last_dir:
            self.streak += 1
        elif mv != 0:
            self.streak = 1
        else:
            self.streak = 0
        self.last_dir = mv
        fired = self.fired_flag
        self.model.observe(self.player_x, move, fired)
        self.fired_flag = False
        # aim point: Markov prediction + favourite spot (Game.compute_aim)
        m, d, px = self.model, self.diff, self.player_x
        target = px
        w = d["predict"] * m.predictability()
        if w > 0.01:
            target += (m.predict_x(px, int(0.9 / SAMPLE), PLAYER_SPEED) - px) * w
        c = d["predict"] * m.camp
        if c > 0.01:
            target += (m.camp_x - target) * c
        self.aim_x = clamp(target, -PLAYER_LIM, PLAYER_LIM)

    def _momentum_conf(self):
        if self.streak < STREAK_MIN or self.last_dir == 0:
            return 0.0
        return clamp((self.streak - STREAK_MIN + 1.0) / (STREAK_FULL - STREAK_MIN + 1.0),
                     0.0, 1.0)

    def _boss_dodge(self, dt):
        """Rule-based dodge (the game uses a learned Q-table here).  True while a
        dodge move is running.  Same reaction delay / stamina / notice chance."""
        b = self.boss
        b.stamina = min(1.0, b.stamina + STAMINA_REGEN * dt)
        if b.queued is not None:
            b.queued[0] -= dt
            if b.queued[0] <= 0.0:
                b.dodge_dir = b.queued[1]
                b.queued = None
                b.dodge_t = BOSS_DODGE_TIME
                b.stamina -= STAMINA_COST
        if b.dodge_t > 0.0:
            b.dodge_t -= dt
            return True
        if b.queued is not None:
            return False
        s = self.pshot
        if s is None or not s.alive or s is b.seen:
            return False
        rx, ry = b.x - s.x, b.y - s.y
        v2 = s.vx * s.vx + s.vy * s.vy
        if v2 <= 0.0:
            return False
        tstar = (rx * s.vx + ry * s.vy) / v2
        if tstar <= 0.0 or tstar > THREAT_HORIZON:
            return False
        cx, cy = rx - s.vx * tstar, ry - s.vy * tstar
        dist = math.hypot(cx, cy)
        if dist > BOSS_RADIUS + DODGE_MARGIN + s.r:
            return False
        b.seen = s                                       # decide once per bullet
        if b.stamina < STAMINA_COST or random.random() > self.tune["notice"]:
            return False
        side = (1 if cx > 0 else -1) if dist >= 12.0 else random.choice((-1, 1))
        if ((side > 0 and b.x > ARENA_R - WALL_NEAR) or
                (side < 0 and b.x < ARENA_L + WALL_NEAR)):
            side = -side                                  # do not run into the wall
        b.queued = [random.uniform(*REACT_DELAY), side]
        return False

    def _boss_fire(self):
        """Same as Game._duel_fire: aim with the model + momentum, add noise."""
        b = self.boss
        px = self.player_x
        t = clamp((b.y - PLAYER_Y) / BOSS_SHOT_SPEED, 0.2, 1.6)
        tx = self.aim_x
        conf = self._momentum_conf() * 0.7
        if conf > 0.0:
            lead = clamp(px + self.last_dir * PLAYER_SPEED * t, -PLAYER_LIM, PLAYER_LIM)
            tx += (lead - tx) * conf
        base = math.atan2(PLAYER_Y - b.y, tx - b.x)
        angles = [base]
        if random.random() < self.tune["fan"]:
            angles = [base - 0.16, base, base + 0.16]
        for a in angles:
            a += self.gov.noise()
            self.shots.append(Shot(b.x, b.y - BOSS_RADIUS * 0.6,
                                   math.cos(a) * BOSS_SHOT_SPEED, math.sin(a) * BOSS_SHOT_SPEED,
                                   0, 1, "boss", BOSS_SHOT_R, self.gov))
            self.shots_fired += 1

    def _physics(self, dt, mv):
        """One 1/60 s step (same order as Game.step_duel).
        Returns (hits on the boss, hits on the player)."""
        boss_hit = player_hit = 0
        b = self.boss
        self.t += dt
        if mv:
            self.player_x = clamp(self.player_x + mv * PLAYER_SPEED * dt,
                                  -PLAYER_LIM, PLAYER_LIM)
        self.sample_acc += dt
        if self.sample_acc >= SAMPLE:
            self.sample_acc -= SAMPLE
            self._sample(mv)
        if self.p_inv > 0.0:
            self.p_inv -= dt

        # the player's bullet
        if self.bullet_state == "fire":
            self.by += BULLET_SPEED * dt
            ps = self.pshot
            if ps is not None:
                ps.x, ps.y = self.bx, self.by
            dx, dy = b.x - self.bx, b.y - self.by
            rr = BOSS_RADIUS + 6.0
            if ps is not None and dx * dx + dy * dy < rr * rr:
                b.hp -= ps.dmg
                self._reset_bullet()
                boss_hit = 1
            elif self.by > TOP_Y:
                self._reset_bullet()

        # the boss: patrol, dodge, shoot
        if self._boss_dodge(dt):
            vx = b.dodge_dir * BOSS_DODGE_SPEED
        else:
            vx = self.tune["speed"] * b.spd_f * b.dir
            b.turn -= dt
            if b.turn <= 0.0:
                b.dir = -b.dir
                b.turn = random.uniform(*TURN_TIME)
                b.spd_f = random.uniform(0.8, 1.25)
        b.x = clamp(b.x + vx * dt, ARENA_L, ARENA_R)
        if (b.x >= ARENA_R and b.dir > 0) or (b.x <= ARENA_L and b.dir < 0):
            b.dir = -b.dir
        b.vx = vx
        b.fire_cd -= dt
        if b.fire_cd <= 0.0 and self.t > 0.8:
            b.fire_cd = random.uniform(*self.tune["fire_gap"])
            self._boss_fire()

        # boss bullets
        lim_x, lim_y = HW + 30.0, HH + 30.0
        px = self.player_x
        keep = []
        for s in self.shots:
            s.x += s.vx * dt
            s.y += s.vy * dt
            if abs(s.x) > lim_x or abs(s.y) > lim_y:
                s.gov.report(False)
                continue
            if self.p_inv <= 0.0:
                rr = PLAYER_HIT_R + s.r
                if (s.x - px) ** 2 + (s.y - PLAYER_Y) ** 2 < rr * rr:
                    s.gov.report(True)
                    self.p_hp -= 1
                    self.p_inv = INVULN
                    self.shots_hit += 1
                    player_hit += 1
                    continue
            keep.append(s)
        self.shots = keep
        return boss_hit, player_hit


# ------------------------------------------------------------------- baselines
def random_policy(obs):
    return random.randrange(len(ACTIONS))


def heuristic_policy(obs):
    """A simple scripted player that only looks at the observation: step out of
    the way of bullets that will pass close, otherwise lead the boss and shoot."""
    px = obs[0] * PLAYER_LIM
    boss_x = obs[1] * ARENA_R
    ready = obs[4] > 0.5
    boss_vx = obs[8] * BOSS_DODGE_SPEED
    danger = None
    for i in range(MAX_SHOTS):
        dx, dy, vx, vy = (float(v) for v in obs[9 + 4 * i: 13 + 4 * i])
        if vy >= 0.0 or dy <= 0.0:
            continue                                      # empty slot or going away
        t = dy * HH / (-vy * BOSS_SHOT_SPEED)             # seconds until it is level with us
        lateral = dx * HW + vx * BOSS_SHOT_SPEED * t      # where it passes (0 = on us)
        if t < 0.9 and abs(lateral) < 48.0 and (danger is None or t < danger[0]):
            danger = (t, lateral)
    if danger is not None:
        move = -1 if danger[1] > 0 else 1
        if (move < 0 and px < -PLAYER_LIM + 20) or (move > 0 and px > PLAYER_LIM - 20):
            move = -move
        return (move + 1) * 2
    target = clamp(boss_x + boss_vx * 0.75, -PLAYER_LIM, PLAYER_LIM)
    move = -1 if px > target + 12 else 1 if px < target - 12 else 0
    fire = 1 if ready and abs(px - target) < 30 else 0
    return (move + 1) * 2 + fire


def evaluate(policy, difficulty=1, episodes=50, seed=0, **env_kwargs):
    """Play `episodes` duels and return summary numbers."""
    env = SkyBlazeDuelEnv(difficulty=difficulty, **env_kwargs)
    counts = {"win": 0, "lose": 0, "timeout": 0}
    secs = hp_left = fired = hit = 0.0
    for ep in range(episodes):
        obs, info = env.reset(seed=seed + ep)
        done = False
        while not done:
            obs, _, term, trunc, info = env.step(policy(obs))
            done = term or trunc
        counts[info["result"]] += 1
        secs += info["time"]
        hp_left += info["player_hp"]
        fired += info["boss_shots_fired"]
        hit += info["boss_shots_hit"]
    n = float(episodes)
    return {"win_rate": counts["win"] / n, "lose_rate": counts["lose"] / n,
            "timeout_rate": counts["timeout"] / n, "avg_seconds": secs / n,
            "avg_player_hp_left": hp_left / n,
            "boss_bullet_hit_rate": hit / fired if fired else 0.0}


def main():
    episodes = int(sys.argv[1]) if len(sys.argv) > 1 else 30
    print("episodes per row: %d   (boss bullet hit rate target: Easy .12 / Medium .20 / Hard .30)"
          % episodes)
    print("%-8s %-10s %6s %6s %8s %8s %9s %9s" % (
        "level", "player", "win", "lose", "timeout", "seconds", "hp left", "bullet%"))
    for level, d in enumerate(DIFFICULTIES):
        for name, pol in (("random", random_policy), ("scripted", heuristic_policy)):
            r = evaluate(pol, level, episodes)
            print("%-8s %-10s %5.0f%% %5.0f%% %7.0f%% %8.1f %9.2f %8.0f%%" % (
                d["name"], name, 100 * r["win_rate"], 100 * r["lose_rate"],
                100 * r["timeout_rate"], r["avg_seconds"], r["avg_player_hp_left"],
                100 * r["boss_bullet_hit_rate"]))


if __name__ == "__main__":
    main()
