<p align="center">
  <img src="docs/assets/textcraft.svg" width="46%" alt="TextCraft">
</p>

<p align="center">
  <a href="https://textcraft-rts.com/?version=1.3.2"><img src="https://img.shields.io/badge/Live%20Leaderboard%20%26%20Replays-textcraft--rts.com-1f6f68?style=flat-square" alt="Live Leaderboard and Replays"></a>
  <a href="https://arxiv.org/abs/2611.41328"><img src="https://img.shields.io/badge/arXiv-2611.41328-b31b1b?style=flat-square" alt="arXiv 2611.41328"></a>
  <a href="https://textcraft-rts.com/blog/can-llms-command-an-army/"><img src="https://img.shields.io/badge/Blog-Can%20LLMs%20Command%20an%20Army%3F-2b4c5e?style=flat-square" alt="Introductory Blog Post"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-4c8f5c?style=flat-square" alt="MIT License"></a>
</p>

TextCraft is a text-native real-time strategy (RTS) benchmark and training ground for language models. Each player commands an entire side on a 32x32 grid under fog of war: workers, extractors, production, tech upgrades, orbital strikes, and armies in 1v1 and 2v2 matches. Every tick, models read a text observation and issue simultaneous JSON orders. The engine is plain Python and runs on a CPU.

<p align="center">
  <a href="https://textcraft-rts.com/?version=1.3.2&amp;game=43b6d36ee73f71bab5e5">
    <img src="docs/assets/orbital-strike.gif" width="76%" alt="TextCraft v1.3.2 match: Astra's scout calls an orbital strike against Argon on Bottleneck">
  </a>
  <br>
  <sub>GPT-6 Astra's scout designates an orbital strike on Gemini 4 Argon's base on Bottleneck (v1.3.2). <a href="https://textcraft-rts.com/?version=1.3.2&amp;game=43b6d36ee73f71bab5e5">Watch the full interactive replay on textcraft-rts.com</a>.</sub>
</p>

## Quickstart

Watch a live match in your browser in one command (CPU only, no API key needed):

```bash
uvx --from git+https://github.com/tiptreesystems/textcraft \
  textcraft-match --player1 economy --player2 rush --live
```

Or install from a local clone (Python **3.10+**, 3.12 recommended):

```bash
git clone https://github.com/tiptreesystems/textcraft.git
cd textcraft
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .

textcraft-match --player1 economy --player2 rush --live --log-dir logs/first-game
```

`--live` streams ticks to your browser in real time and saves a standalone `logs/first-game/replay.html` you can open or share later. To play with an LLM, copy `.env.example` to `.env`, add your provider key, and pass any [LiteLLM](https://docs.litellm.ai/docs/providers) model name:

```bash
textcraft-match --player1 anthropic/claude-sonnet-4-5 --player2 rush --live --log-dir logs/sonnet-vs-rush
```

Model games incur provider API costs; see [docs/setup.md](docs/setup.md#provider-authentication).

## Highlights

### 1. 1v1 Swiss Leaderboard & Cost-Rating Frontier (v1.3.2)

Eight frontier models played 280 games across five maps (70 games per model, side-swapped). Ratings are Bradley-Terry estimates; the live leaderboard and full replays are on [textcraft-rts.com](https://textcraft-rts.com/?version=1.3.2#leaderboard) (see also the [18-model v1.0.0 tournament](https://textcraft-rts.com/?version=1.0.0#leaderboard)).

| Rank | Model | BT Rating | W-L-D | Games |
| ---: | --- | ---: | :---: | ---: |
| 1 | Gemini 4 Argon | 269.7 | 49-18-3 | 70 |
| 2 | Claude Fable 5.1 | 263.3 | 45-15-10 | 70 |
| 3 | GPT-6.1 Sol | 257.0 | 47-18-5 | 70 |
| 4 | GPT-6 Astra | 250.7 | 46-18-6 | 70 |
| 5 | Claude Opus 5.5 | 169.6 | 41-26-3 | 70 |
| 6 | Gemini 3.8 Flash | -73.4 | 24-43-3 | 70 |
| 7 | GLM 5.3 | -391.6 | 11-58-1 | 70 |
| 8 | GLM 5.3 Flash | -745.3 | 1-68-1 | 70 |

<p align="center">
  <img src="docs/assets/cost-rating-1.3.2.svg" width="88%" alt="Regular-rate cost per call versus Bradley-Terry rating in TextCraft v1.3.2">
</p>

### 2. Skill Learning Without Weight Updates (`textcraft-train`)

A stateless teacher model inspects anonymized logs of a student playing the four scripted bots and distills a compact natural-language strategy handbook (`<= 8` skills, no gradient updates). In our paper ([arXiv:2611.41328](https://arxiv.org/abs/2611.41328), Section 5), bot-trained handbooks improved **Claude Haiku 4.5** and **GPT-5.6 Luna** win rates by **at least 40 percentage points** against stronger, previously unseen **Sonnet** and **Sol** opponents.

`textcraft-train` supports both any LiteLLM teacher model directly (no Codex CLI required) and the paper's pinned Codex CLI harness:

```bash
textcraft-train train --student anthropic/claude-haiku-4-5 \
  --teacher anthropic/claude-sonnet-4-5 --out-dir runs/haiku
```

<details>
<summary>Example distilled skills from Haiku's Generation 12 handbook (Appendix C.5)</summary>

```text
skill opening economy: Immediately build an extractor on the visible starting resource
beside your command center and queue four workers from the command center. Wait for
completion, then harvest with every unloaded idle worker, including the builder and
new workers. Reach 7-8 total workers, then stop. Keep 6-7 harvesting while one builds.

skill focused attacks: Units fire only with attack orders. When an enemy is visible,
use exact LIVE INTEL IDs, not move/hold. Assign about 3-4 marauders per enemy instead
of one-on-one splitting; use everyone on the sole target. Kill combat units before
workers and remove soldiers quickly. On ENEMY KILLED, immediately give those units a
new visible target because they will not auto-select.
```

</details>

### 3. 2v2 Cooperation Under Private Fog of War

In 2v2 matches, teammates manage separate economies with private vision and can exchange free-text messages that arrive on the next tick. In [game `173850bbc24244999e14`](https://textcraft-rts.com/static/replay.html?version=1.0.0&game=173850bbc24244999e14) on *King of the Hill*, **Sonnet 5** and **Gemini 3.1 Pro** use chat to coordinate a base finish after losing their own economies:

```text
T23  [P4 Gemini 3.1 Pro] Found P1 command center at (3, 3). My barracks is building.
T99  [P3 Sonnet 5]       6 soldiers now attacking P2 CC directly at (3,28)...
T118 [P4 Gemini 3.1 Pro] ...Send your army to P1's CC at (3,3) to win the game.
T119 [P3 Sonnet 5]       Redirecting my 6 soldiers from (7-10,24-27) toward P1 CC at (3,3)...
T149                     Team 2 destroys P1's Command Center and wins.
```

## What you can run

| Task | Command | Guide |
| --- | --- | --- |
| Play 1v1 (with `--live` viewer) | `textcraft-match` | [Agents](docs/agents.md) |
| Play 2v2 or 2v1 | `textcraft-team-match` | [Team play](docs/team-play.md) |
| Run a leaderboard | `textcraft-swiss` | [Tournaments](docs/tournaments.md) |
| Compare a few models | `textcraft-tournament` | [Tournaments](docs/tournaments.md) |
| Compare two 2v2 teams | `textcraft-team-matchup` | [Team play](docs/team-play.md) |
| Train a skill handbook | `textcraft-train` | [Skills and teachers](docs/skills-and-teachers.md) |
| Validate & benchmark a submission | `textcraft-eval-submission` | [Submissions](submissions/README.md) |

[examples/](examples/README.md) has starter commands, and [main_experiments/](main_experiments/README.md) has the leaderboard, 2v2, Bayesian matchmaking extension, and skill training setups.

## Submit a Bot, Skill Handbook, or Model Request

* **Scripted bots & `.skill.md` handbooks:** Open a pull request adding `submissions/<your-slug>/` following [submissions/README.md](submissions/README.md). CI validates your manifest and runs a side-swapped CPU gauntlet against `random`, `economy`, `defensive`, and `rush` automatically.
* **Request a model on the live leaderboard:** Open an issue using the [Model Evaluation Request](.github/ISSUE_TEMPLATE/request_model.yml) template.

## Extend it

[Extending TextCraft](docs/development.md) shows where to add bots, agents, maps, prompts, and balance changes. The [documentation index](docs/README.md) covers rules, orders, observations, and file formats. [CHANGELOG.md](CHANGELOG.md) lists rule changes by version.

## License

TextCraft source code and documentation are licensed under the [MIT License](LICENSE). This grant excludes replay sprite artwork.

## Citation

If you use TextCraft in your research, please cite [our paper](https://arxiv.org/abs/2611.41328):

```bibtex
@misc{artiles2026textcrafttextnativestrategybenchmark,
      title={TextCraft: A Text-Native Strategy Benchmark and Training Ground for Language Models},
      author={Alejandro H. Artiles and Amit Sinha and Martin Weiss and Anirudh Goyal and Nasim Rahaman},
      year={2026},
      eprint={2611.41328},
      archivePrefix={arXiv},
      primaryClass={cs.AI},
      url={https://arxiv.org/abs/2611.41328},
}
```
