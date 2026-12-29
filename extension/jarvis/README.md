# The Jarvis browser extension

It connects Jarvis on this Mac to Chrome. Setup and what it can do are in the [main README](../../README.md#your-browser).

```
manifest.json          what the extension may touch
background.js          the one worker; loads each feature
features/<name>/       one folder per feature
```

| Feature | Runs on | Talks to Jarvis through |
| --- | --- | --- |
| `youtube-music` | `music.youtube.com` | `127.0.0.1:47615/music` (`jarvis/music.py`) |
| `control` | any site, only when Jarvis asks | native messaging (`jarvis/browser_host.py`, `jarvis/browser.py`) |

In `control/`: `background.js` takes the orders, `page.js` reads and acts inside a page (put there only when
needed), `deep.js` uses Chrome's debugger, `library.js` covers history, bookmarks and downloads.

A new order needs three things: a function in `OPS`, a tool in `jarvis/browser.py`, and, if it changes anything,
an `Action` put to the gate. To check it all in a throwaway browser:
`python3 tests/browser_control_check.py "/path/to/Google Chrome for Testing"`.

## Adding a feature

1. Put its files in `features/<name>/`.
2. For a part that runs in the worker, add an `importScripts` line to `background.js`. All features share the
   worker's scope, so wrap the file in `(() => { … })();`.
3. For a part that runs in pages, add its own `content_scripts` entry to `manifest.json`. Connect with
   `chrome.runtime.connect({ name: "<name>" })`, and have the worker part ignore ports with any other name.
4. To talk to Jarvis, add an order to `control/`. The server in `jarvis/music.py` answers only `/music`, and a
   local port must not be given any power over the browser: another program could take it while Jarvis is closed.

A new site or permission widens what the extension can reach, and Chrome may ask you to approve it. Add only
what the feature needs, and update the check of the manifest in `tests/test_music.py`.

Keep `key` in the manifest: it fixes the extension's ID, which is the only one Jarvis answers.
