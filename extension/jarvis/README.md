# The Jarvis browser extension

It connects Jarvis on this Mac to Chrome. Setup is in the [main README](../../README.md).

```
manifest.json          what the extension may touch
background.js          the one worker; loads each feature
features/<name>/       one folder per feature
```

| Feature | Runs on | Talks to Jarvis at |
| --- | --- | --- |
| `youtube-music` | `music.youtube.com` | `127.0.0.1:47615/music` (`jarvis/music.py`) |

## Adding a feature

1. Put its files in `features/<name>/`.
2. For a part that runs in the worker, add an `importScripts` line to `background.js`. All features share the
   worker's scope, so wrap the file in `(() => { … })();`.
3. For a part that runs in pages, add its own `content_scripts` entry to `manifest.json`. Connect with
   `chrome.runtime.connect({ name: "<name>" })`, and have the worker part ignore ports with any other name.
4. To talk to Jarvis, add the route on the Mac. The server in `jarvis/music.py` answers only `/music`.

A new site or permission widens what the extension can reach, and Chrome may ask you to approve it. Add only
what the feature needs, and update the check of the manifest in `tests/test_music.py`.

Keep `key` in the manifest: it fixes the extension's ID, which is the only one Jarvis answers.
