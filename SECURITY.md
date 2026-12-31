# Security

Jarvis runs coding agents, executes commands, can read your screen, can use your keyboard and mouse, can work your own Chrome where you are signed in, and can be reached from your phone. Treat it with the care you would give any tool with those powers.

## Report a vulnerability

Please do not open a public issue. Use **Security → Report a vulnerability** on the GitHub repository, and include what you did, what happened and what you expected. You should hear back within a week.

Especially useful are ways to:

- get something destructive done without a written approval;
- make text from a web page, mail, message or window act as your instruction;
- reach the phone service without pairing, read the website (`/board`) without its key, or press its buttons without the code in the link;
- get a secret into a log, a notification or a saved file.

## Known limits

- Approvals are based on the text of a command. What a script or program does inside itself is not seen.
- Jarvis does not recognise voices. Anyone near the microphone, or a video, can speak to it.
- The keyboard and mouse gate matches app names and web addresses, so it can miss what it does not know.
- Words in a web page or window could try to steer a model. Jarvis is told not to follow them, which is not a guarantee.

- `~/.jarvis/trail.db` keeps what agents ran and answered, for good. Known patterns of keys are hidden, which will not catch every secret. Any program running as you can read it, as it can the website's key.
- Keys and sign-ins of connected services are kept in the login Keychain through `security`, so any program running as you can ask for them, as it can the website's key. Agents' commands that ask are put to you; that is a guardrail, not a sandbox. A key typed over a shared website link travels over Tailscale.
- A connected service gets what your requests and agents send it. Connect only ones you trust.
- The website's buttons approve, stop and delete. They work only in a browser that opened a link with a code that works once, so the key alone does nothing. Agents are stopped from calling them or clicking them, which is a guardrail and not a sandbox: a program running as you that catches the link before your browser does could use it. Anyone you give a shared link to can press them until `/board lock`.

The [guide](docs/GUIDE.md) describes each safeguard. Only the latest `main` is supported.
