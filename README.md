# Jarvis

**Talk to your coding agents.** Jarvis is a voice-first assistant for macOS that runs Claude Code and Codex agents from one terminal, and lets you follow and steer them from your phone.

[![Tests](https://github.com/varendra007/jarvis/actions/workflows/tests.yml/badge.svg)](https://github.com/varendra007/jarvis/actions/workflows/tests.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-2ea44f)](LICENSE)
![macOS](https://img.shields.io/badge/platform-macOS-lightgrey)
![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-blue)

## In the terminal

<p align="center">
  <img src="docs/media/tui.webp" alt="The Jarvis terminal: a glowing particle sphere moves with the voice while two agents work, then turns amber to ask for a written approval" width="100%">
</p>

## On your phone

<p align="center">
  <img src="docs/media/phone.webp" alt="Jarvis on an iPhone: talking, agents orbiting the sphere, approving a request and watching one agent work" width="320">
</p>

<sub>Both are recordings of the real interfaces running with made-up data.</sub>

## What it can do

**Talk, don't type**
- Say **Hey Jarvis** or double clap, then ask in your own words. Speech is recognised on your Mac.
- It answers aloud as it thinks, briefs you when work finishes, and stops when you say **Jarvis, stop**.
- A menu bar app can start it hands-free.

**Run a team of agents**
- Up to four Claude Code or Codex agents at once, each with its own folder, conversation and approvals.
- A second agent in the same repository gets its own git worktree. Merge, fork, resume, check or undo its work by asking.
- Always knows what they run: ask **what's running?** and hear which command, for how long and how the last one ended.
- **Keep at it until the tests pass**: a goal goes on round after round by itself, until it is proven done or needs you.
- **Run the release workflow for 2.4**: steps you name once run in order, with their history kept.
- For substantial work, one model leads and the other challenges the plan and reviews the change.

**Stay in control**
- Destroying work is approved in writing or by a tap, never by voice.
- Keyboard and mouse control is asked for, shown on screen as **HANDS ON**, gated and logged.
- **Show me your website**: a live board of every job, with each step, approval, automation and token. Approve, stop, reorder and merge from there; talking stays with you and Jarvis.
- When a session crashes, the line drops or a plan runs out, it picks your request up again by itself.
- Token and plan usage per agent, and a record of what you approved.

**Beyond code**
- Works your own Chrome, where you are already signed in: tabs, forms, files, history and downloads, without taking your mouse.
- Acts in Mac apps with your keyboard and mouse, and answers questions about what is on your screen.
- Researches the web, with sources. Reads your calendar and mail.
- Connects to any MCP server: ask for one from a catalogue of 175, then sign in or paste its key. Keys stay in the Keychain.
- Reminders, routines, spoken briefings, meeting warnings and music.
- **When a PDF lands in Downloads, file it**: acts when a file arrives, a project's tests or CI break, or another program calls its address.
- Runs your own Shortcuts, so lights, scenes and Focus modes are a sentence away.
- Timers, the time, the volume and your list are answered on the spot, without a model.

**Remembers you**
- Keeps every conversation, fact and report for good in a folder on your Mac, and learns the notes you drop in it.
- Learns how you like things done from your conversations, by itself: correct it once, and the next time it knows. Each skill is a file you can read, edit or drop.
- Looks back once a day for what you left open, and tells you what you got done this week.
- Brings back only what bears on what you just asked, so memory does not eat your plan.
- Uses the latest Sonnet and fits the effort to each request: quick for small things, careful for hard ones.

**From your pocket**
- A web app your Mac serves privately over Tailscale, or a native iPhone app.
- See every agent, talk to Jarvis, answer approvals and get notified when something waits for you.

## Quickstart

**You need** macOS, Python 3.9+, and [Claude Code](https://code.claude.com/docs/en/setup) or [Codex](https://developers.openai.com/codex/cli/), signed in. Voice also needs the Xcode Command Line Tools (`xcode-select --install`). There are no Python packages to install.

```sh
git clone https://github.com/varendra007/jarvis.git
cd jarvis
./run-jarvis --demo --text-only    # look around first: simulated engine, nothing is saved
```

Then run it for real:

```sh
claude auth login                  # and/or: codex login
./run-jarvis ~/code/my-project
```

Say **Hey Jarvis, start an agent to fix the failing tests**, or type it. Allow the microphone and speech recognition when macOS asks. The glowing sphere shows in [iTerm2](https://iterm2.com); other terminals get a text version. A window of 100 × 28 or larger works best.

To type `jarvis` from any folder (with `~/.local/bin` on your `PATH`):

```sh
mkdir -p "$HOME/.local/bin"
ln -s "$PWD/run-jarvis" "$HOME/.local/bin/jarvis"
```

**Optional extras**

| For | Run | Guide |
|---|---|---|
| Better speech recognition (local Whisper) | `./setup-whisper` | [Microphone](docs/GUIDE.md#check-the-microphone) |
| Start by voice or double clap (macOS 26) | `./setup-wake` | [Hands-free](docs/GUIDE.md#start-hands-free) |
| Your iPhone | `./setup-wake`, then `/phone pair` | [iPhone](docs/GUIDE.md#your-iphone) |
| Your Chrome | `./setup-browser`, then load `extension/jarvis` | [Your browser](docs/GUIDE.md#your-browser) |
| YouTube Music | load `extension/jarvis` in Chrome | [Music](docs/GUIDE.md#music) |

## Before you use it

Jarvis runs agents that can execute commands, and it can use your keyboard and mouse. Claude Code runs in auto mode by default; start with `--permission-mode manual` to be asked about everything. Approvals are judged from the text of a command, so they are a guardrail, not a sandbox. The optional browser extension can reach any site you are signed in to, and acts only when you ask. Read [SECURITY.md](SECURITY.md).

**Privacy.** Speech is turned into text on your Mac, and Jarvis has no server of its own. What you ask, what the agents read, and any page or screen capture they need for it go to Anthropic or OpenAI through your own account. Memory, logs and the record of everything it did stay in `~/.jarvis` and `~/Projects/Jarvis-Memory`.

**Cost.** Every agent, and Jarvis itself, uses your Claude or Codex plan.

## Documentation

- [Guide](docs/GUIDE.md): every feature, command and setting
- [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [Code of conduct](CODE_OF_CONDUCT.md)

## License

[MIT](LICENSE). The service catalogue is a changed copy from agentZ, under [Apache 2.0](third_party/agentZ/LICENSE). Claude Code, Codex and the other products named here belong to their owners; this project is not affiliated with them.
