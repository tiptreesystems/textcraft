<h1 align="right">
  <img align="left" src="docs/assets/textcraft.svg" width="40%" alt="TextCraft">
  <a href="https://textcraft-rts.com/?version=1.3.2"><sub>textcraft-rts.com</sub></a>
</h1>

TextCraft is a text-based real-time strategy game for language models. Each player
runs a whole side: workers, resources, production, research and armies, under fog
of war. Every tick a model reads a text observation and answers with JSON orders.
The engine is plain Python and runs on a CPU.

Recorded games and the leaderboard are on
[textcraft-rts.com](https://textcraft-rts.com/?version=1.3.2).

## Install

TextCraft needs Python **3.10+** (3.12 recommended). From the repository root:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
```

## Play a game

Two scripted bots, no API key needed:

```bash
textcraft-match --player1 economy --player2 rush --log-dir logs/first-game
```

Open `logs/first-game/replay.html` to watch it. To play with a model, copy
`.env.example` to `.env`, add your provider key, and pass any
[LiteLLM](https://docs.litellm.ai/docs/providers) model name as a player. Model
games cost money; see [setup](docs/setup.md#provider-authentication).

## What you can run

| Task | Command | Guide |
| --- | --- | --- |
| Play 1v1 | `textcraft-match` | [Agents](docs/agents.md) |
| Play 2v2 or 2v1 | `textcraft-team-match` | [Team play](docs/team-play.md) |
| Run a leaderboard | `textcraft-swiss` | [Tournaments](docs/tournaments.md) |
| Compare a few models | `textcraft-tournament` | [Tournaments](docs/tournaments.md) |
| Compare two 2v2 teams | `textcraft-team-matchup` | [Team play](docs/team-play.md) |
| Train a skill handbook | `textcraft-train` | [Skills and teachers](docs/skills-and-teachers.md) |

[examples/](examples/README.md) has commands to try the game, and
[main_experiments/](main_experiments/README.md) has the leaderboard, 2v2 and skill
training setups.

## Extend it

[Extending TextCraft](docs/development.md) shows where to add bots, agents, maps,
prompts and balance changes. The [documentation index](docs/README.md) covers the
rules, orders, observations and file formats.
[CHANGELOG.md](CHANGELOG.md) lists the rule changes in each version.

## License

TextCraft source code and its accompanying documentation are licensed under the
[MIT License](LICENSE). This grant excludes replay sprite artwork.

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
