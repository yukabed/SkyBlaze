"""Check skyblaze_env.py against the REAL gymnasium library.

    pip install gymnasium numpy
    python check_gymnasium.py

It runs gymnasium's own environment checker and then plays one short episode.
If everything is fine you will see "ALL OK" at the end.  Warnings about
"render" are normal (this environment has no window on purpose).
"""
import sys

try:
    import gymnasium as gym
    from gymnasium.utils.env_checker import check_env
except ImportError:
    sys.exit("gymnasium is not installed:  pip install gymnasium numpy")

import skyblaze_env as E

print("gymnasium version:", gym.__version__)
assert E.gym is not None, "skyblaze_env did not find gymnasium (check your Python environment)"

for level in (0, 1, 2):
    env = E.SkyBlazeDuelEnv(difficulty=level)
    check_env(env)                                  # raises an error if the API is wrong
    print("difficulty %d: check_env passed" % level)

env = E.SkyBlazeDuelEnv(difficulty=1)
obs, info = env.reset(seed=0)
steps, done = 0, False
while not done:
    obs, reward, terminated, truncated, info = env.step(env.action_space.sample())
    steps += 1
    done = terminated or truncated
print("one random episode: %d steps, result = %s" % (steps, info["result"]))
print("ALL OK")
