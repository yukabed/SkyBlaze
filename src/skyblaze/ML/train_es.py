"""Train a small neural-network PLAYER on the headless SkyBlaze duel.

Only numpy is needed (no torch, no gymnasium).  Method: evolution strategies
(OpenAI-ES style).  Each generation we try many slightly-mutated copies of the
network, play duels with them, and move the network towards the mutations that
scored better.  This works well for small networks and needs no gradients.

    python train_es.py                 # train (about 10-15 minutes), saves results
    python train_es.py --quick         # 1 minute smoke test

Outputs (next to this file):
    player_policy.json   the trained network (weights)
    training_log.csv     score per generation
    learning_curve.png   the learning curve   (needs matplotlib)
    results.csv          win rates: trained vs random vs scripted player
"""
import csv
import json
import os
import random
import sys
import time

import numpy as np

from skyblaze_env import (OBS_DIM, SkyBlazeDuelEnv, evaluate, heuristic_policy,
                          random_policy, ACTIONS)

HERE = os.path.dirname(os.path.abspath(__file__))
HIDDEN = 32
N_ACT = len(ACTIONS)
SHAPES = [(OBS_DIM, HIDDEN), (HIDDEN,), (HIDDEN, HIDDEN), (HIDDEN,), (HIDDEN, N_ACT), (N_ACT,)]
N_PARAMS = sum(int(np.prod(s)) for s in SHAPES)


def unpack(theta):
    out, i = [], 0
    for s in SHAPES:
        n = int(np.prod(s))
        out.append(theta[i:i + n].reshape(s))
        i += n
    return out


class MLPPolicy:
    """obs -> 2 hidden layers (tanh) -> best of 6 actions."""

    def __init__(self, theta):
        self.W1, self.b1, self.W2, self.b2, self.W3, self.b3 = unpack(np.asarray(theta, dtype=np.float64))

    def __call__(self, obs):
        h = np.tanh(obs @ self.W1 + self.b1)
        h = np.tanh(h @ self.W2 + self.b2)
        return int(np.argmax(h @ self.W3 + self.b3))

    def save(self, path):
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"obs_dim": OBS_DIM, "hidden": HIDDEN, "actions": N_ACT,
                       "weights": [w.tolist() for w in (self.W1, self.b1, self.W2, self.b2, self.W3, self.b3)]}, f)

    @staticmethod
    def load(path):
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        return MLPPolicy(np.concatenate([np.asarray(w).ravel() for w in d["weights"]]))


def play(env, policy, seed):
    obs, _ = env.reset(seed=seed)
    total, done = 0.0, False
    while not done:
        obs, r, term, trunc, info = env.step(policy(obs))
        total += r
        done = term or trunc
    return total


def fitness(envs, theta, seeds):
    """Mean reward over the same seeds on every difficulty."""
    pol = MLPPolicy(theta)
    return float(np.mean([play(e, pol, s) for e in envs for s in seeds]))


def centered_ranks(x):
    r = np.empty(len(x))
    r[np.argsort(x)] = np.arange(len(x))
    return r / (len(x) - 1) - 0.5


def train(generations, pairs, episodes, sigma=0.12, lr=0.06, seed=0, log=print):
    rng = np.random.RandomState(seed)
    envs = [SkyBlazeDuelEnv(d) for d in range(3)]         # trained on all 3 difficulties
    theta = rng.randn(N_PARAMS) * 0.15
    m = np.zeros(N_PARAMS)
    v = np.zeros(N_PARAMS)
    rows, best_theta, best_score = [], theta.copy(), -1e9
    t0 = time.time()
    for g in range(generations):
        seeds = [10_000 + g * 97 + i for i in range(episodes)]   # same duels for every candidate
        noise = rng.randn(pairs, N_PARAMS)
        scores = np.empty(2 * pairs)
        for i in range(pairs):
            scores[2 * i] = fitness(envs, theta + sigma * noise[i], seeds)
            scores[2 * i + 1] = fitness(envs, theta - sigma * noise[i], seeds)
        w = centered_ranks(scores)
        w = w[0::2] - w[1::2]
        grad = (w[:, None] * noise).sum(axis=0) / (2 * pairs * sigma)
        grad -= 0.005 * theta                                       # tiny weight decay
        m = 0.9 * m + 0.1 * grad                                    # Adam
        v = 0.999 * v + 0.001 * grad * grad
        theta = theta + lr * (m / (1 - 0.9 ** (g + 1))) / (np.sqrt(v / (1 - 0.999 ** (g + 1))) + 1e-8)
        cur = fitness(envs, theta, [777_000 + i for i in range(6)])  # fixed check duels
        if cur > best_score:
            best_score, best_theta = cur, theta.copy()
        rows.append((g, float(scores.mean()), float(scores.max()), cur))
        log("gen %3d  population mean %7.2f  best candidate %7.2f  current net %7.2f   (%.0fs)"
            % (g, scores.mean(), scores.max(), cur, time.time() - t0))
    return best_theta, rows


def main():
    quick = "--quick" in sys.argv
    gens, pairs, eps = (4, 4, 1) if quick else (int(os.environ.get("GENS", 60)), 12, 2)
    random.seed(0)
    theta, rows = train(gens, pairs, eps)

    pol = MLPPolicy(theta)
    pol.save(os.path.join(HERE, "player_policy.json"))
    with open(os.path.join(HERE, "training_log.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["generation", "population_mean", "best_candidate", "current_net"])
        w.writerows(rows)

    n_eval = 10 if quick else 100
    print("\nfinal test: %d new duels per row (seeds never used in training)" % n_eval)
    print("%-8s %-9s %6s %6s %8s %9s" % ("level", "player", "win", "lose", "timeout", "hp left"))
    results = []
    for level, name in enumerate(("EASY", "MEDIUM", "HARD")):
        for pname, p in (("random", random_policy), ("scripted", heuristic_policy), ("trained", pol)):
            r = evaluate(p, level, n_eval, seed=500_000)
            results.append((name, pname, r["win_rate"], r["lose_rate"], r["timeout_rate"],
                            r["avg_player_hp_left"]))
            print("%-8s %-9s %5.0f%% %5.0f%% %7.0f%% %9.2f" % (
                name, pname, 100 * r["win_rate"], 100 * r["lose_rate"],
                100 * r["timeout_rate"], r["avg_player_hp_left"]))
    with open(os.path.join(HERE, "results.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["level", "player", "win_rate", "lose_rate", "timeout_rate", "avg_hp_left"])
        w.writerows(results)

    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        g = [r[0] for r in rows]
        plt.figure(figsize=(7, 4))
        plt.plot(g, [r[1] for r in rows], label="population mean", alpha=0.6)
        plt.plot(g, [r[3] for r in rows], label="current network", linewidth=2)
        plt.xlabel("generation")
        plt.ylabel("average reward per duel")
        plt.title("SkyBlaze duel: learning curve (evolution strategies)")
        plt.legend()
        plt.grid(alpha=0.3)
        plt.tight_layout()
        plt.savefig(os.path.join(HERE, "learning_curve.png"), dpi=140)
        print("saved learning_curve.png")
    except ImportError:
        print("matplotlib not installed: learning_curve.png skipped")


if __name__ == "__main__":
    main()
