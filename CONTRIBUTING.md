# Contributing

Bug reports, ideas and pull requests are welcome.

## Set up

You need macOS, Python 3.9 or later and the Xcode Command Line Tools. The Python code uses only the standard library, so there is nothing to install.

```sh
git clone https://github.com/varendra007/jarvis.git
cd jarvis
./run-jarvis --demo --text-only   # simulated engine, nothing is saved
python3 -m unittest discover -s tests
```

The tests need no Claude or Codex account.

## Where things are

| Path | What |
|---|---|
| `jarvis/` | The app: terminal screen, voice, agents, approvals |
| `native/` | Swift helpers: speech, screen, keyboard and mouse, menu bar app, orb |
| `web/` | The phone web app, and the website that shows what Jarvis does (`board.*`) |
| `ios/` | The native iPhone app |
| `extension/` | The Chrome extension |
| `tests/` | Python tests and Swift checks |

## Swift checks

Run these when you change `native/`:

```sh
mkdir -p .build
swiftc tests/native_speech_check.swift native/Transcription.swift -o .build/native-speech-check && .build/native-speech-check
swiftc -parse-as-library tests/native_wake_check.swift native/Transcription.swift native/Clap.swift native/wake/Detect.swift native/wake/Listener.swift -o .build/native-wake-check && .build/native-wake-check
swiftc -parse-as-library tests/native_link_check.swift tests/native_check_support.swift native/link/Link.swift native/wake/PhoneServer.swift native/wake/WebServer.swift -o .build/native-link-check && .build/native-link-check
swiftc -parse-as-library tests/native_web_check.swift tests/native_check_support.swift native/link/Link.swift native/wake/PhoneServer.swift native/wake/WebServer.swift -o .build/native-web-check && .build/native-web-check
```

## Browser check

Run this when you change browser control. It uses a separate headless browser, never your own profile:

```sh
python3 tests/browser_control_check.py "/path/to/Google Chrome for Testing"
```

## Pull requests

- Keep each one to a single change, and say what you tried by hand. Voice, screen control and the phone cannot be fully tested automatically.
- Add or update a test when behaviour changes.
- Jarvis runs commands and can use your keyboard and mouse. A change that loosens an approval needs a clear reason in the description.
- Keep real names, paths, recordings, logs and keys out of code, tests and screenshots.

Jarvis uses [Codex App Server](https://learn.chatgpt.com/docs/app-server) and [Claude Code streaming approvals](https://code.claude.com/docs/en/agent-sdk/user-input).

Be kind: see the [code of conduct](CODE_OF_CONDUCT.md). By contributing you agree that your work is released under the [MIT license](LICENSE).
