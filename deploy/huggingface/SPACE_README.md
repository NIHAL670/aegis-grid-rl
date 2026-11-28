---
title: AEGIS Grid RL
emoji: ⚡
colorFrom: blue
colorTo: indigo
sdk: docker
app_port: 7860
pinned: false
short_description: Adversarial power-grid RL platform with verification
---

# AEGIS · Grid RL research & verification platform

Live deployment of [NIHAL670/aegis-grid-rl](https://github.com/NIHAL670/aegis-grid-rl).

AEGIS is a reinforcement-learning platform for a long-horizon, partially
observable, adversarial power-grid control task. An independent oracle
re-derives every episode from the seed and action log, so scores can't be
faked.

**Signing in.** Use an API key issued by the owner. Keys are exchanged for a
short-lived JWT; roles are admin, researcher and verifier.

**Data.** This free Space uses an ephemeral SQLite database, so stored
episodes reset when the Space restarts or sleeps.

Author: **Nihal Yadav** · [@NIHAL670](https://github.com/NIHAL670)
