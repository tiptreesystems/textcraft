# Setup

[Documentation index](README.md)

## One environment for the repository

Use Python 3.10 or later. Python 3.12 is recommended. From the repository root:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
```

On Linux, if `venv` reports missing `ensurepip`, install the operating system's Python
venv package for your Python version first (for example `python3-venv` on Debian).

For a standard installation, use `python -m pip install .`. The `dev` extra
adds the tools for [building the package](development.md).

## Check the install without API calls

```bash
python -m pip check
textcraft-match --ticks 20 --log-dir logs/quickstart
```

This plays two random bots. Open `logs/quickstart/replay.html` to watch the game.
`textcraft-team-match` also defaults to random bots in all four seats. For
available map and player options, run `textcraft-match --help` or
`textcraft-team-match --help`.

The round-robin and Swiss commands use a default roster that includes
model providers. For a bot-only tournament, pass `--models random economy`.
See [tournaments](tournaments.md) for scheduling and [replays](replays.md)
for viewing saved games.

## Provider authentication

Copy `.env.example` to `.env`, fill only the keys you need, and keep `.env`
untracked. Alternatively export credentials in the shell that launches the run.
Never put secrets in player JSON files, command-line arguments or reports.

| Route/provider | Usual environment configuration |
| --- | --- |
| OpenAI | `OPENAI_API_KEY` |
| Anthropic | `ANTHROPIC_API_KEY` |
| Together AI | `TOGETHERAI_API_KEY` |
| OpenRouter | `OPENROUTER_API_KEY` |
| DeepInfra | `DEEPINFRA_API_KEY` |
| Gemini API | `GEMINI_API_KEY` |
| Groq | `GROQ_API_KEY` |
| Azure | `AZURE_API_KEY`, `AZURE_API_BASE`, `AZURE_API_VERSION`, plus the configured deployment route |
| Vertex AI | Google credentials plus project/location configured for the model route |

Model IDs, reasoning options and provider routing come from the selected player
configuration and LiteLLM. Games and teacher runs that call a model use the selected provider account.

## Optional non-Python tools

Use a browser to view HTML replays.
Codex-backed teacher sessions require **Codex CLI 0.146.1** and provider credentials.
See the [teacher setup instructions](skills-and-teachers.md#teacher-setup) to select and verify the executable.
