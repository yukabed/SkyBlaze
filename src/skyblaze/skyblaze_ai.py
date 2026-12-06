"""SkyBlaze AI and machine-learning systems.

This module contains the adaptive enemy model, boss reinforcement learner,
player-movement prediction, boss dodging policy, and fair-aim controller.
It deliberately has no dependency on turtle, tkinter, or the game renderer.

Keep this file beside skyblaze_game.py.
"""

import json
import math
import random

# Shared AI sampling configuration. The game loop imports SAMPLE/NB/MEMORY_KEEP.
SAMPLE = 0.1
NB = 24
MEMORY_KEEP = 0.5

# Enemy movement-prediction tuning.
STREAK_MIN = 3
STREAK_FULL = 6
LEAD_MAX_TIME = 1.2

# Boss dodge-policy tuning.
THREAT_HORIZON = 1.1
DODGE_MARGIN = 26.0
BOSS_DODGE_TIME = 0.30
REACT_DELAY = (0.10, 0.26)
STAMINA_COST = 0.34
STAMINA_REGEN = 0.22
WALL_NEAR = 110.0


def clamp(value, low, high):
    """Clamp a numeric value to the inclusive [low, high] range."""
    return low if value < low else high if value > high else value


class PlayerModel:
    """Everything the enemies have learned about the player.

    * pos_heat  - where the player likes to stand
    * shot_heat - from which lanes he shoots
    * kill_heat - from which lanes he actually scores kills
    * counts    - an order-2 Markov model of his actions (move left / right /
                  idle, fire) used to predict where he will be next
    All statistics decay over time (half-life = difficulty "memory"), so the
    enemies keep adapting if the player changes his tactics.
    """

    def __init__(self):
        self.x_lo = -300.0
        self.span = 600.0
        self.decay = 0.99
        self.reset()

    def reset(self):
        self.pos_heat = [0.0] * NB
        self.shot_heat = [0.0] * NB
        self.kill_heat = [0.0] * NB
        self.counts = [[0.0] * 6 for _ in range(36)]
        self.hist = []
        self.accuracy = 0.0
        self.samples = 0
        self.camp_x = 0.0
        self.camp = 0.0
        self.shot_conc = 0.0
        self.read = 0.0

    def configure(self, x_lo, x_hi):
        self.x_lo = x_lo
        self.span = x_hi - x_lo

    def begin_round(self, half_life, keep):
        """New round: keep part of the old knowledge, forget the rest."""
        self.decay = 0.5 ** (SAMPLE / half_life)
        self.pos_heat = [v * keep for v in self.pos_heat]
        self.shot_heat = [v * keep for v in self.shot_heat]
        self.kill_heat = [v * keep for v in self.kill_heat]
        self.counts = [[v * keep for v in row] for row in self.counts]
        self.samples = int(self.samples * keep)
        self.hist = []
        self.camp = self.shot_conc = self.read = 0.0

    # -- lanes -------------------------------------------------------------
    def bin_of(self, x):
        b = int((x - self.x_lo) / self.span * NB)
        return 0 if b < 0 else NB - 1 if b >= NB else b

    def x_of_bin(self, b):
        return self.x_lo + (b + 0.5) * self.span / NB

    @staticmethod
    def _bump(arr, b, amount):
        arr[b] += amount
        if b > 0:
            arr[b - 1] += amount * 0.5
        if b < NB - 1:
            arr[b + 1] += amount * 0.5

    # -- learning ----------------------------------------------------------
    def observe(self, x, move, fired):
        """Called every SAMPLE seconds. move: 0 idle, 1 left, 2 right."""
        d = self.decay
        self.pos_heat = [v * d for v in self.pos_heat]
        self.shot_heat = [v * d for v in self.shot_heat]
        self.kill_heat = [v * d for v in self.kill_heat]
        self.counts = [[v * d for v in row] for row in self.counts]
        self._bump(self.pos_heat, self.bin_of(x), 1.0)

        token = move * 2 + (1 if fired else 0)
        if len(self.hist) >= 2:
            row = self.counts[self.hist[-2] * 6 + self.hist[-1]]
            best = max(range(6), key=row.__getitem__)
            if row[best] >= 0.5:        # the model had an opinion: score it
                hit = 1.0 if best == token else 0.0
                self.accuracy += 0.08 * (hit - self.accuracy)
            row[token] += 1.0
        self.hist.append(token)
        if len(self.hist) > 2:
            del self.hist[0]
        self.samples += 1

        self.camp, ci = self._concentration(self.pos_heat, 30.0)
        self.camp_x = self.x_of_bin(ci)
        self.shot_conc, _ = self._concentration(self.shot_heat, 12.0)
        self.read = max(self.predictability(), self.camp, self.shot_conc)

    def record_shot(self, x):
        self._bump(self.shot_heat, self.bin_of(x), 1.0)

    def record_kill(self, x):
        self._bump(self.kill_heat, self.bin_of(x), 1.0)

    # -- knowledge ---------------------------------------------------------
    @staticmethod
    def _concentration(arr, evidence):
        """How strongly the heat is piled into one spot (0..1) and where."""
        total = sum(arr)
        if total <= 1e-6:
            return 0.0, NB // 2
        best, best_i = -1.0, 0
        for i in range(NB):
            s = arr[i]
            if i > 0:
                s += arr[i - 1]
            if i < NB - 1:
                s += arr[i + 1]
            if s > best:
                best, best_i = s, i
        base = 3.0 / NB
        c = clamp((best / total - base) / (0.6 - base), 0.0, 1.0)
        return c * min(1.0, total / evidence), best_i

    def predictability(self):
        """0..1 - how well the Markov model can foresee the player's actions."""
        return clamp((self.accuracy - 0.30) / 0.50, 0.0, 1.0) * min(1.0, self.samples / 40.0)

    @staticmethod
    def _fam(arr, b, evidence):
        total = sum(arr)
        if total <= 1e-6:
            return 0.0
        share = arr[b] / total * NB           # 1.0 = perfectly even spread
        return clamp((share - 1.5) / 2.5, 0.0, 1.0) * min(1.0, total / evidence)

    def lane_familiarity(self, x):
        """0..1 - how well the enemies know a bullet coming from lane x."""
        b = self.bin_of(x)
        return max(0.85 * self._fam(self.shot_heat, b, 12.0),
                   self._fam(self.kill_heat, b, 6.0))

    def predict_x(self, x, steps, speed):
        """Roll the Markov chain forward and return the player's likely x."""
        if self.samples < 20 or len(self.hist) < 2:
            return x
        a, b = self.hist[-2], self.hist[-1]
        for _ in range(steps):
            row = self.counts[a * 6 + b]
            best = max(range(6), key=row.__getitem__)
            if row[best] < 0.5:
                break
            m = best // 2
            if m == 1:
                x -= speed * SAMPLE
            elif m == 2:
                x += speed * SAMPLE
            a, b = b, best
        return clamp(x, self.x_lo, self.x_lo + self.span)

    def spawn_weights(self, avoid):
        """Lane weights for new enemies: they avoid the lanes the player favours."""
        tot_p, tot_k = sum(self.pos_heat), sum(self.kill_heat)
        max_p, max_k = max(self.pos_heat), max(self.kill_heat)
        ep = min(1.0, tot_p / 30.0)
        ek = min(1.0, tot_k / 6.0)
        weights = []
        for i in range(NB):
            h = 0.0
            if max_p > 1e-9:
                h += 0.4 * ep * self.pos_heat[i] / max_p
            if max_k > 1e-9:
                h += 0.6 * ek * self.kill_heat[i] / max_k
            weights.append(max(0.08, 1.0 - avoid * h))
        return weights


class DodgeBrain:
    """Reinforcement learning (tabular Q-learning, gamma = 0) shared by all bosses.

    State  : (escape side, bullet axis, urgency, wall-blocked, aligned)
    Actions: 0 stay, 1 right, 2 left, 3 up, 4 down
    Reward : +1 the bullet passed me, -1 it hit me, +0.3 it was absorbed elsewhere
    The table starts with a small common-sense prior (step away from the
    bullet's line), is improved by every dodge, explores less over time and is
    saved to disk, so the bosses get smarter from game to game.
    """
    ACTIONS = ((0, 0), (1, 0), (-1, 0), (0, 1), (0, -1))
    OPPOSITE = {1: 2, 2: 1, 3: 4, 4: 3}

    def __init__(self):
        self.q = {}
        self.alpha = 0.20
        self.epsilon = 0.12
        self.updates = 0

    def _row(self, state):
        row = self.q.get(state)
        if row is None:
            esc = state[0]
            row = [0.0, -0.15, -0.15, -0.15, -0.15]
            row[esc] = 0.35
            row[self.OPPOSITE[esc]] = -0.45
            self.q[state] = row
        return row

    def choose(self, state, allowed):
        """Epsilon-greedy choice among the allowed actions."""
        if random.random() < self.epsilon:
            return random.choice(allowed)
        row = self._row(state)
        return max(allowed, key=row.__getitem__)

    def learn(self, state, action, reward):
        row = self._row(state)
        row[action] += self.alpha * (reward - row[action])
        self.updates += 1
        self.epsilon = max(0.04, self.epsilon * 0.998)

    def save(self, path):
        try:
            data = {"updates": self.updates, "epsilon": self.epsilon,
                    "q": {",".join(map(str, k)): v for k, v in self.q.items()}}
            with open(path, "w") as f:
                json.dump(data, f)
        except Exception:
            pass

    def load(self, path):
        try:
            with open(path) as f:
                data = json.load(f)
            self.updates = int(data.get("updates", 0))
            self.epsilon = float(data.get("epsilon", 0.12))
            for k, v in data.get("q", {}).items():
                key = tuple(int(p) for p in k.split(","))
                if len(key) == 5 and len(v) == 5:
                    self.q[key] = [float(x) for x in v]
        except Exception:
            pass


class FairnessGovernor:
    """Adaptive balance controller for the aim of one shooter.

    It watches the shooter's recent hit rate (moving average) and widens the
    random aim error when the rate is above the target and narrows it when it is
    below - so bullets neither all hit nor all miss, whatever the situation.
    """

    def __init__(self, target, sigma=7.0, lo=2.5, hi=20.0):
        self.target = target
        self.sigma = sigma           # aim error in degrees (std. deviation)
        self.lo, self.hi = lo, hi
        self.rate = target

    def report(self, hit):
        self.rate += 0.15 * ((1.0 if hit else 0.0) - self.rate)
        self.sigma = clamp(self.sigma + 8.0 * (self.rate - self.target), self.lo, self.hi)

    def noise(self):
        return math.radians(random.gauss(0.0, self.sigma))


class EnemyAI:
    """Coordinates player modelling and predictions for adaptive enemies."""

    def __init__(self):
        self.model = PlayerModel()
        self.last_dir = 0
        self.streak = 0
        self.fired_flag = False
        self.aim_x = 0.0

    def configure(self, x_lo, x_hi):
        self.model.configure(x_lo, x_hi)

    def begin_round(self, half_life, keep=MEMORY_KEEP):
        """Retain part of prior observations while resetting short-term habits."""
        self.model.begin_round(half_life, keep)
        self.reset_tracking()

    def reset_tracking(self):
        self.last_dir = 0
        self.streak = 0
        self.fired_flag = False
        self.aim_x = 0.0

    def record_shot(self, x):
        self.model.record_shot(x)
        self.fired_flag = True

    def record_kill(self, x):
        self.model.record_kill(x)

    def sample(self, player_x, direction, player_speed, player_limit, difficulty):
        """Learn one movement sample and refresh the predicted enemy aim point.

        direction is -1 for left, 0 for idle, and +1 for right.
        """
        move = 1 if direction < 0 else 2 if direction > 0 else 0
        if direction != 0 and direction == self.last_dir:
            self.streak += 1
        elif direction != 0:
            self.streak = 1
        else:
            self.streak = 0
        self.last_dir = direction
        self.model.observe(player_x, move, self.fired_flag)
        self.fired_flag = False
        self.aim_x = self.compute_aim(player_x, player_speed, player_limit, difficulty)
        return self.aim_x

    def compute_aim(self, player_x, player_speed, player_limit, difficulty):
        """Blend Markov movement prediction with the player's favourite lane."""
        model = self.model
        weight = difficulty["predict"] * model.predictability()
        target = player_x
        if weight > 0.01:
            predicted = model.predict_x(
                player_x, int(0.9 / SAMPLE), player_speed
            )
            target += (predicted - player_x) * weight
        camp_weight = difficulty["predict"] * model.camp
        if camp_weight > 0.01:
            target += (model.camp_x - target) * camp_weight
        return clamp(target, -player_limit, player_limit)

    def momentum_confidence(self):
        """Return confidence (0..1) that the player will continue moving."""
        if self.streak < STREAK_MIN or self.last_dir == 0:
            return 0.0
        return clamp(
            (self.streak - STREAK_MIN + 1.0)
            / (STREAK_FULL - STREAK_MIN + 1.0),
            0.0,
            1.0,
        )

    def dive_target(
        self, invader_y, player_x, player_y, dive_speed,
        player_speed, player_limit, difficulty,
    ):
        """Predict where a diving invader should lead the player's movement."""
        target = self.aim_x
        confidence = self.momentum_confidence() * (
            0.5 + 0.5 * difficulty["predict"]
        )
        if confidence > 0.0:
            travel_time = clamp(
                (invader_y - player_y) / dive_speed, 0.0, LEAD_MAX_TIME
            )
            lead = clamp(
                player_x + self.last_dir * player_speed * travel_time,
                -player_limit,
                player_limit,
            )
            target += (lead - target) * confidence
        return clamp(target, -player_limit, player_limit)

    def boss_aim_target(
        self, player_x, player_y, boss_x, boss_y,
        player_speed, player_limit, boss_shot_speed, momentum_weight=0.7,
    ):
        """Predict the player's horizontal position when a boss shot arrives."""
        travel_time = clamp(
            (boss_y - player_y) / boss_shot_speed, 0.2, 1.6
        )
        target = self.aim_x
        confidence = self.momentum_confidence() * momentum_weight
        if confidence > 0.0:
            lead = clamp(
                player_x + self.last_dir * player_speed * travel_time,
                -player_limit,
                player_limit,
            )
            target += (lead - target) * confidence
        return clamp(target, -player_limit, player_limit)




class BossAI:
    """Q-learning policy and encounter bookkeeping for boss dodging."""

    def __init__(self):
        self.brain = DodgeBrain()

    def load(self, path):
        self.brain.load(path)

    def save(self, path):
        self.brain.save(path)

    def resolve_outcome(self, boss, shot, reward):
        """Apply a reward when a previously predicted bullet encounter resolves."""
        pending = boss.pending.pop(shot, None)
        if pending is not None:
            self.brain.learn(pending[0], pending[1], reward)

    @staticmethod
    def _dodge_state(boss, shot, tstar, cx, cy, distance,
                     arena_bounds, screen_scale):
        arena_left, arena_right, arena_bottom, arena_top = arena_bounds
        aligned = 0
        if distance < 12.0:
            aligned = 1
            cx, cy = -shot.vy, shot.vx
            if random.random() < 0.5:
                cx, cy = -cx, -cy
        if abs(cx) >= abs(cy):
            escape = 1 if cx > 0 else 2
        else:
            escape = 3 if cy > 0 else 4
        axis = 0 if abs(shot.vx) >= abs(shot.vy) else 1
        urgency = 0 if tstar < 0.35 else 1 if tstar < 0.7 else 2
        near_wall = WALL_NEAR * screen_scale
        blocked = int(
            (escape == 1 and boss.x > arena_right - near_wall)
            or (escape == 2 and boss.x < arena_left + near_wall)
            or (escape == 3 and boss.y > arena_top - near_wall)
            or (escape == 4 and boss.y < arena_bottom + near_wall)
        )
        return (escape, axis, urgency, blocked, aligned)

    def dodge(
        self, boss, dt, hostile_shots, allowed_actions, notice_probability,
        arena_bounds, screen_scale, boss_radius,
    ):
        """Update the Q-learning dodge policy; return True while dodging."""
        boss.stamina = min(1.0, boss.stamina + STAMINA_REGEN * dt)
        if boss.seen:
            boss.seen = {shot for shot in boss.seen if shot.alive}

        # Learn from completed encounters: passed shots are positive outcomes;
        # shots absorbed elsewhere give a smaller reward.
        for shot in list(boss.pending):
            state, action = boss.pending[shot]
            if not shot.alive:
                self.brain.learn(state, action, 0.3)
                del boss.pending[shot]
            elif ((boss.x - shot.x) * shot.vx
                  + (boss.y - shot.y) * shot.vy) < 0.0:
                self.brain.learn(state, action, 1.0)
                del boss.pending[shot]

        # A selected action waits for a short reaction delay.
        if boss.queued is not None:
            boss.queued[0] -= dt
            if boss.queued[0] <= 0.0:
                action = boss.queued[1]
                boss.queued = None
                if action != 0:
                    boss.dodge_dir = self.brain.ACTIONS[action]
                    boss.dodge_t = BOSS_DODGE_TIME
                    boss.stamina -= STAMINA_COST
        if boss.dodge_t > 0.0:
            boss.dodge_t -= dt
            return True
        if boss.queued is not None:
            return False

        # Find the nearest predicted collision.
        best = None
        collision_limit = boss_radius + DODGE_MARGIN
        for shot in hostile_shots:
            if shot in boss.seen:
                continue
            rx, ry = boss.x - shot.x, boss.y - shot.y
            velocity_sq = shot.vx * shot.vx + shot.vy * shot.vy
            if velocity_sq <= 1e-12:
                continue
            tstar = (rx * shot.vx + ry * shot.vy) / velocity_sq
            if tstar <= 0.0 or tstar > THREAT_HORIZON:
                continue
            cx = rx - shot.vx * tstar
            cy = ry - shot.vy * tstar
            distance = math.hypot(cx, cy)
            if distance > collision_limit + shot.r:
                continue
            if best is None or tstar < best[0]:
                best = (tstar, shot, cx, cy, distance)

        if best is None:
            return False
        tstar, shot, cx, cy, distance = best
        boss.seen.add(shot)
        if (boss.stamina < STAMINA_COST
                or random.random() > notice_probability):
            return False

        state = self._dodge_state(
            boss, shot, tstar, cx, cy, distance, arena_bounds, screen_scale
        )
        action = self.brain.choose(state, allowed_actions)
        boss.pending[shot] = (state, action)
        boss.queued = [random.uniform(*REACT_DELAY), action]
        return False


# ---------------------------------------------------------------------------
# Brawl tactics (from skyblaze_core) — used when bosses fight each other
# ---------------------------------------------------------------------------
SHIELD_DMG_FACTOR = 0.5      # while shielded, HP still takes this share of each hit
BRAWL_TARGET_CHANCE = 0.85   # shoot the strongest rival most of the time


def pick_brawl_target(candidates, rng=random):
    """candidates: list of (boss_idx, hp). Returns the boss_idx to shoot.

    Mostly the boss with the MOST HP; sometimes a random other one.
    """
    if not candidates:
        return None
    strongest = max(candidates, key=lambda c: c[1])
    if len(candidates) == 1 or rng.random() < BRAWL_TARGET_CHANCE:
        return strongest[0]
    others = [c for c in candidates if c is not strongest]
    return rng.choice(others)[0]
