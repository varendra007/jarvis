# Jarvis guide

Every feature, command and setting. For what Jarvis is and how to start, see the [README](../README.md).

The particle sphere responds to microphone and speaker levels, and turns amber when an agent asks for a decision.

## Run

Use a UTF-8 terminal, Python 3.9+, and a recent version of either engine on `PATH`. Voice requires macOS and Xcode Command Line Tools. Jarvis compiles its Swift helper on first launch and uses your existing CLI login and settings.

```sh
./run-jarvis
./run-jarvis /path/to/project
./run-jarvis --workspace /path/to/project --engine codex
./run-jarvis --demo --text-only
```

The launcher can live outside the project. Call it by its absolute path from any workspace and the selected CLI starts in your current directory. To use a short command, run this once from the Jarvis checkout with `~/.local/bin` on your `PATH`:

```sh
mkdir -p "$HOME/.local/bin"
ln -s "$PWD/run-jarvis" "$HOME/.local/bin/jarvis"
```

Only one Jarvis runs at a time; a second one tells you so and quits.

Then run `jarvis` from the project you want to work on. `--engine codex` and `--engine claude` skip the picker.

The demo runs locally with simulated engine events. For a live session, run `claude auth login` (and `codex login` for Codex agents) in a regular terminal if needed. A larger window (roughly 100 × 28 or more) gives the orbit and conversation separate panes.

## The brain

By default you talk to Jarvis itself: a Claude Code session that directs your agents. Say what you want, for example **start two agents in webshop, one to fix the tests and one to write docs**. It asks when it isn't sure which project or goal you mean, and it continues its last conversation when you restart.

The brain cannot change files or run code. It has Jarvis's own tools for starting, checking, forking and closing agents, plus `Read` and questions to you. To answer something like **what branch is webshop on** at once, without starting an agent, it can run a single command that only reads; commands that write, run code, use the network or may show keys are refused. It runs without your Claude Code settings, hooks or connectors. It reaches [connected services](#connected-services) by asking a session of their own. Each request to it uses your Claude usage, as does every agent; `--brain-model` picks a model for it; see [Tokens](#tokens) for the default.

To talk to a single engine as before, use `--engine codex`, `--engine claude` or `--picker`, or `/engine` while running. Without Claude Code installed, Jarvis opens the picker.

**Just talk.** You do not need to learn phrases or commands: say what you want in your own words and the brain works out what to do, including keeping the conversation open, going quiet, playing music, giving you a briefing or stopping a lookup. The phrases and slash commands in this file are shortcuts that answer at once and use no tokens. What stays fixed, on purpose, is waking it, approvals, and **Jarvis, stop**. While it has your mouse, any sentence with **stop**, **wait**, **hold on** or **cancel** gives it back.

## Several agents at once

Each agent is its own Codex or Claude Code process with its own folder, conversation and approvals. Start one with `/spawn <folder> <task>`; add `--codex` to use Codex. Up to four run at a time (`--max-agents`).

- Start a request with a name to reach that agent: **Atlas, run the tests**.
- **Status** lists what everyone is doing. **Focus Nova**, or **Tab**, changes which conversation is on screen. **Back to Jarvis** returns.
- **Stop Atlas** interrupts it, **dismiss Atlas** closes it, and **Jarvis stop all** interrupts everyone.
- Approvals from all agents share one queue, and Jarvis takes them one at a time: it asks, waits for your decision, says what it did with it, then says who is next. It names the agent and folder, notifies you of a request only when its turn comes, and ignores an approval for half a second after a new request replaces the one on screen. Nothing you say is dropped meanwhile: a note, a reminder or a new job goes to Jarvis, which says it has it and asks again, and a question you have not heard yet stays off the screen until you stop talking.

### Your work folder

Your projects live in one work folder, `~/Projects` unless `/projects ~/somewhere` changes it. Every folder directly inside it is a project: copy, clone or link one in and ask for work on it by name, with nothing to register. Each keeps its own git history, and a project Jarvis creates starts one. `/projects` lists them and marks those without git. Jarvis's own code is a separate place, used only when you ask for Jarvis itself to be fixed.

### Any folder

Jarvis works outside the folder you launch it from. Say **make a new project called invoice tool and build a CSV importer**, or **work on my billing folder**.

- A new project is an empty folder in `~/Projects`, registered by its name, with an agent started in it. `/projects ~/code` changes where they go, or say where: **make it in my code folder**. A folder with anything in it is never reused, and a name already registered elsewhere is not taken over.
- To find an existing folder, Jarvis compares folder names only: two levels under the projects folder and the folders your registered projects sit in, and the top of your home folder. It registers a single exact match and asks when there are several or only similar names. To search elsewhere, add `"search_folders": ["~/code"]` to `~/.jarvis/config.json`.
- Spoken requests are not given your whole home folder, all of Desktop, Documents or Downloads, `Library`, hidden folders or system folders. If you mean it, type `/workspace add <name> <path>`.

### Workspaces and copies

Give folders names with `/workspace add webshop ~/code/webshop`, then `/spawn webshop fix the failing tests`. The folder you launch from is registered by its own name.

Only one agent writes to a checkout. A second agent in the same git repository gets its own worktree on a `jarvis/…` branch under `~/.jarvis/worktrees`; uncommitted changes are not copied into it. A folder outside git, or a repository with no commits, takes one agent at a time.

- **Fork Atlas** (`/fork Atlas try another approach`) starts a second agent with Atlas's conversation and commits.
- **Merge Nova** shows what changed and asks before committing and merging it. It refuses if your checkout has uncommitted changes, and undoes a merge that conflicts.
- **Discard Nova** asks before permanently deleting the copy.
- **Resume Atlas** (`/resume Atlas`) reopens a saved conversation, also after restarting Jarvis. Stopping an agent keeps any copy that contains work.

### While it works

You deal with Jarvis, not with the steps behind it. It says what it is doing as each stage begins, and only after ten quiet minutes says, in one line for everything under way, that it is still on it (then every half hour). Time spent waiting for your answer is not counted. On a screen at least 90 × 30 each agent has its own row: what it is doing and for how long. Once three pieces of work of a kind have finished, it also says how long that kind has usually taken. Ask **how's it going** or **how long** at any time; the answer comes from Jarvis itself and uses no tokens. **Be quiet** keeps the updates on screen only, and so does music while it plays.

### What it is running

Jarvis sees every command its agents run, on Claude and on Codex, as it happens and without spending tokens. Ask **what's running?**, **what is Atlas running?** or **how's it going?** and it answers at once: which command, for how long, and whether it waits for you. Anything else, such as **is it stuck?** or **did the tests pass, and what did they print?**, goes to the brain, which can look up each command, its exit code and the end of its output. Commands left running in the background, such as a dev server, are listed until they end. `/commands [name]` shows the whole list. What looks like a key or password is hidden. Outputs are kept only while Jarvis runs; long-term memory gets a line with the commands of each piece of work. What the secretary, the services and the browser do is not listed.

### What it is doing to the project

- **Who works where** is at the top: your work folder, then each agent with its project and that project's branch, such as `Atlas → billing ⎇ main`. On an agent's own view it is the project's folder and branch, with commits to push or pull and how many files are uncommitted.
- **The Work card** appears under the conversation in a window at least 90 columns wide with enough height. It shows the branch, the task, the stage and time, and the commits and files as they change, the last one touched first. With several agents it shows the focused one, or the latest while you are with Jarvis; each agent’s row names its project and branch too.
- **The summary** closes the work in the conversation: how it came out, the files and commits on which branch, what was checked, what is still open, and whether anything is left to commit, push or merge. Work you stop part way says what it left behind. An answer that changed nothing gets no summary.

Files are those that changed in the folder since the request began, so edits you make meanwhile are counted too. Jarvis only reads git for this, every few seconds and less often in a large repository.

### When something breaks

What you asked for is not lost when something underneath fails. Jarvis picks it up where it was and says so in a sentence.

- **A session that crashes** is started again with its conversation, and your request is sent again. Jarvis's own keeps trying; an agent gets two tries, and then you are told.
- **A lost connection or an overloaded service** is tried again after 5, 30, 60 and 120 seconds.
- **A plan limit**: an agent's work goes to the other engine when you have both, with what was done so far. Otherwise it waits for the limit to end and goes on then. `"fallback": false` in `config.json` keeps it from changing engine.
- **The microphone or voice** is started again by itself. Typing works meanwhile.
- **Silence**: if an answer takes more than about eight seconds you hear **One moment**, and a session with no sign of life for five minutes (twenty within a command) is restarted.

**Are you all right?**, or `/doctor`, checks everything Jarvis needs and says how to fix what is wrong.

### Two models on one job

Most work is done by one agent, which is quickest. On a design decision, a risky change or a hard bug, a second model joins: Codex when Claude leads, Claude when Codex does. Each forms its own view, the second challenges the plan (at most twice), the lead builds, and the second reviews the change once. You hear and see only one job. What you say meanwhile is passed to the lead at its next step, and stopping the work stops both.

An agent can also ask for an opinion in the middle of its work, up to three times: a colleague from the other engine, which only reads, or another running agent whose name it was given. It goes on when the answer comes, or after ten minutes without one. The exchange is in that agent’s conversation.

- Claude leads unless you say **let Codex lead**. Say **pair on this** or **work alone** to decide yourself, or use `/spawn … --pair` or `--solo`.
- In `~/.jarvis/config.json`, `"collaboration"` is `"auto"` (Jarvis decides, the default), `"always"` or `"off"`.
- It costs much more. In one small trial the pair caught two edge cases a single agent missed, and took about ten times as long and several times the tokens.
- The second model only reads. Claude gets `Read`, `Grep` and `Glob`. Codex runs in a read-only sandbox with its connected tools and plugins off; it can read files outside the project, and commands you have told Codex to always allow (`~/.codex/rules`) still run.
- It gets your task, the lead's plan and the git diff of the work, and Codex sends what it reads to OpenAI. If it is missing, fails or takes over ten minutes on a step, the work carries on without it.
- Its exchange is in the agents' conversations: `/focus Atlas`, or `/focus Atlas partner` while the work runs.

### Tokens

A long conversation is read again at every step, so Jarvis keeps them short. Agents compact at about 150,000 tokens and the brain at 100,000 (`"compact_at": {"worker": 150000, "brain": 100000}`; `0` leaves the CLI's own limit; Claude takes nothing under 100,000). The brain starts a new conversation after a day idle (`"brain_fresh_hours": 24`) or when the saved one is over 50,000 tokens, since [long-term memory](#long-term-memory) holds what was said, carrying its notes and the last six exchanges, and each request tells it only what changed.

A pause costs too: Claude keeps a conversation at hand for an hour at most, and after that the next request reads all of it again at full price. So while nobody is waiting, the brain begins a new one after 15 minutes of quiet when it has passed 50,000 tokens, and after an hour when it has passed 30,000. You notice nothing: it knows the last six exchanges and can recall the rest. Calendar and mail and your connected services do the same between requests. An agent you go back to after an hour, with more than 100,000 tokens behind it, carries on under the same name in the same folder, in a new conversation that knows its task and what it reported.

Every session is told only what it needs. The brain and the helpers have their own instructions instead of Claude Code's for writing software, and what you ask for now and then is described to the brain in a line each. Agents go without the Claude Code tools that go around Jarvis, such as scheduling jobs of their own or writing to other sessions: reminders, schedules and messages between agents are Jarvis's to keep track of. Unrelated work sent to a running agent starts that agent's conversation afresh. `/usage` shows each agent's context and tokens for this run; the short one-shot calls are not counted. It also shows how much of your Claude and Codex plan windows is used, when they report it: ask **how much of my plan is left**. From 80% Jarvis warns you before starting more work.

**Model.** Jarvis and every Claude agent use the latest Sonnet, whatever your account's default is. Set `"model"` in `~/.jarvis/config.json` to another name, or to `""` for your account's default. Codex keeps its own.

**Effort.** Each request to an agent gets low, medium or high effort from its own words: low for a question or a small mechanical step, high for debugging, design, security and other hard work, and medium between. Jarvis itself stays at low for handing work out, so that it starts at once, and at medium for hard questions. Choosing uses no tokens, and the level changes on the running conversation without losing what is cached. Say **think hard about this** for high, or set `"effort"` to `"low"`, `"medium"` or `"high"` to fix it, or `""` to leave it to the CLI. Set `"reviewer_effort"` to `"low"`, `"medium"` or `"high"` in `~/.jarvis/config.json` for the second model. `/measures` lists what recent jobs took: time and tokens for each step, how the review came out and whether you seemed to correct it.

### Goals

**Keep at it until checkout takes under 200 ms** makes a goal: what you want, and what proves it is done. When an agent finishes a round, Jarvis reads its report and the commands it really ran, and starts the next step by itself, until the goal is met or needs you. It pauses and tells you after 8 rounds (ask for up to 30), when an agent fails or is stopped, and when 90% of a plan window is used. It cannot give itself more rounds: only **go on** does. Approvals are the same as for any other work. `/goals` lists them, with `/goals pause 1` and `/goals drop 1`. After a restart a goal waits for your word.

### Workflows

Work of the same few steps, again and again, can have a name. **Make a workflow called release for the shop: run every test, tag {version}, then write the notes for {version}**, and later **run the release workflow for 2.4**. One agent does the steps in order, each as a request of its own, and you hear how it ends. A step that fails ends the run. `{version}` is what you give each time; Jarvis asks if you leave it out. Up to 20 steps, one run of each at a time, and the last 20 runs are kept with how they ended. A workflow can also be what a reminder or a [trigger](#when-something-happens) starts: **every Friday at four run the release workflow for the next version**.

`/workflows` lists them, `/workflows run "release" version=2.4` runs one and `/workflows drop release` deletes it.

## The board

Every job an agent does is a card, and cards move by themselves: **Inbox → Up next → Running → Needs you → Review → Done**, or **Dropped**. You don't have to make or move any.

- **Running** and **Needs you** follow what the agent is doing. **Review** means the work sits in a copy of its own that has not been merged.
- **Keep or queue something.** “Add a health check to the shop” goes in the inbox; “queue it after the login fix” starts it by itself when an agent is free and card one is done. “Make that urgent”, “drop the second one” and “what's stuck?” work the same way, by voice or from the phone.
- **Queued cards** go one at a time into a project: a second one there waits instead of working on a copy. One that Jarvis started and whose session is lost is tried once more, then put to you. **Pause the queue** stops anything starting by itself, and so does a nearly used up plan.
- **Your tasks** are cards in the inbox. Ticking off either ticks off both.

The terminal shows the counts under the agents, and the phone lists what needs you, what runs and what is next. Cards are kept in `cards.json` in the folder of each mode.

## Everything it does, on one page

**Show me your website**, or `/board`, opens a page with the look of the phone app that shows what Jarvis does and has done, with buttons for what you would rather click:

- **Board**: the cards in their columns, with search, a filter by project and a lane per project or agent. Open a card for its conversation and every command and edit behind it. Drag it to another column, set its priority or what it starts after, start, stop, drop, merge or delete its copy.
- **Now**: what runs, the command it is on, what waits for you, today's totals.
- **Work**: every request and job, with its state, time and tokens. Open one for its steps in order, what each printed, what you approved and the answer.
- **Trail**: every command, edit, approval, page read and automation, with search and filters.
- **Plans**: goals, workflows with their runs, what is scheduled and watched for, and your tasks.
- **Mind**: search its memory, see its skills, and whether everything it needs works.
- **Usage**: tokens and work by day, by engine and by project.

**Make it yours, by asking.** “Chart the hours by project this month” puts a chart on the board. “Make the board blue” or green, “keep a view of the shop as a list” and “take that chart away” work the same way, and the page has buttons for each. The board also shows the cards as a list or on a timeline of when each was worked on.

**How it goes.** Usage shows how many cards were finished, how often work succeeds, what failed and was retried, how long each card was worked on and how long it waited for you, its tokens, and how each plan window filled up. Under Work, **Conversation** reads as a thread. You can also ask: **how did this week go?**

**Buttons, and no talking.** The page answers approvals and questions, stops agents, runs or deletes workflows, cancels what is scheduled or watched for, pauses goals, manages learned skills and flips switches. It has no box to write to Jarvis and no microphone: for that, use the Mac or your phone. What destroys work asks to be pressed twice, and every press is on the trail.

- **Who can press.** The link carries the key to read, and a code that works once and unlocks the buttons in the browser that opens it, for 30 days. Agents can read the key, so it alone presses nothing, and Jarvis is kept from clicking them. `/board lock` locks every browser again.
- **Where it is.** Jarvis serves it at `127.0.0.1:47623`, on this Mac only, while Jarvis runs. The link carries a key (kept in `~/.jarvis/board.key`, readable only by you); without it the page stays empty. `/board share` offers it to your own devices over Tailscale, never the open internet, and prints the link to use there; `/board private` takes that back. `"board": false` in `config.json` switches it off.
- **The record** behind it is `~/.jarvis/trail.db`, from the day you update. It is never trimmed, uses no tokens, and stays on your Mac. What looks like a key or password is hidden, which will not catch every one, and long outputs are cut. What your mail, calendar, services and browser sessions answered is not kept, only that they were asked.

## Hearing what was done

You don’t have to read the reports. When a job or research finishes, Jarvis briefs you aloud the way a colleague would: what it did and how it came out, each finding or change in order, what is still open and what you should do next. A briefing you did not hear is kept for three days.

- **Brief me** or **what did I miss** tells you the latest unheard work and where things stand.
- **Read me the report**, **what did Atlas do** or **report from the research** tells one again.
- **Say that again** repeats the last one.

## Checking and undoing work

- **Have Codex check it** (or **have Claude check what Atlas did**, or `/check [name]`) puts the other model, reading only, on work already done. After a paired job the screen says whether it was reviewed, and how many files.
- **Undo what Atlas did** (or `/undo [name]`) shows which files would change and puts the folder back as it was before that agent’s last request, once you approve **in writing**. It works in git repositories, for requests made since Jarvis started. Ignored files are not covered, later changes to the same files are overwritten, and nothing that left the folder (a push, a message) can be taken back. It leaves alone, and names, a file behind a folder that has since become a link, and one it could only put back by clearing away whatever is there now.

## Your Mac and your screen

When you are not looking at Jarvis, a macOS notification tells you that an approval or a question is waiting, or that an agent finished or failed. It names the agent only, never the command or the reply, because notifications can show on a locked screen; you still approve in Jarvis. macOS lists these under **Script Editor** in **System Settings → Notifications**. Set `"notifications": false` in `~/.jarvis/config.json` to switch them off.

Ask the brain to open an app, web address, file or folder, send a notification, or report battery, disk space and memory. Ask **what’s slowing my Mac** and it names the applications using most processor and memory. Folders and ordinary documents open at once; anything that could run code asks first.

Say **what is this error** and the brain looks at your screen: the front app, window title, selected text and a screenshot of the display holding the front window (the main display if that cannot be told). With more than one display you can say **look at my second screen**, **the other monitor**, **the left screen** or **all my screens**; the main display is number 1 and the rest count from left to right. It sees only what is visible on each display at that moment: hidden desktops (Spaces), minimized and hidden windows are not visible, and it does not switch desktops. It does this only when your request calls for it, says so in the conversation, and deletes the screenshot file at once. What it sees is sent to the model provider. Grant your terminal **Screen Recording**, and **Accessibility** for window titles and selections, in **System Settings → Privacy & Security**. The small helper compiles on first use.

Calling Jarvis with a bare **Hey Jarvis** or a double clap brings it forward, which can cover what you want to ask about. So just before it does, Jarvis takes a picture of the display you were working on (with the app, window title and selected text), and uses it if you then ask about the screen while Jarvis is in front, naming the window it is describing. It is held in memory for two minutes and goes nowhere unless you ask about the screen. Set `"remember_screen": false` in `~/.jarvis/config.json` to switch it off. This works in iTerm2 and Terminal. It cannot help when Jarvis Wake is starting Jarvis from closed: ask in one breath then, or show the window again.

**Your shortcuts.** Anything the Shortcuts app can do, Jarvis can start: **turn off the lights**, **start my writing focus**. Make the shortcut once, with the lights or scene of the Home app, for example, and ask for it. The first run of each is approved by you, since Jarvis cannot see what one does; after that it runs without asking. Remove a name from `"shortcuts_allowed"` in `config.json` to be asked again.

**What you copied.** **Explain what I just copied** reads the clipboard, and **put that on my clipboard** fills it. It is read only when you mention it, and something that looks like a password is left alone.

## Your keyboard and mouse

Say what you want done in an app, such as **write ship it in a new note**. Jarvis says something was done only when the window shows the expected result; otherwise it says it couldn’t confirm it. Jarvis opens the app, asks once for the keyboard and mouse (a spoken **yes** is enough), takes them for that whole task, reads the window as named buttons and fields, clicks and types, checks the result and gives them back. It asks only if it may have misheard who or what you meant. Set `"control": "on"` in `config.json` not to be asked, or `"off"` to switch this off. While it has them the top of the screen says **HANDS ON**.

Using your own keyboard or mouse does not end it: Jarvis waits until they have been still for two seconds. **Take them back** by saying **Jarvis, stop** or **give it back**, pressing **Esc** in Jarvis, or locking the screen. They also go back after fifteen idle minutes. After you take them back, Jarvis does not ask again until you say something new. It needs **Accessibility** for your terminal.

**Conversations.** Say **chat with Sam and sort out the time** and, with that chat open, Jarvis keeps it going: it reads the chat where it is, replies when they write, and brings it forward only to send, going back to what you were doing. It stops when you say **Jarvis, stop the conversation**, when what you wanted is done, when the screen locks, or after 40 messages. Before each message it checks that the name at the top is still theirs, and it leaves the box alone while you have something typed there. Their messages are read by a separate Claude (Sonnet) call with no tools, which can only word the next message; each new message costs one call. It writes as you, is told not to agree to plans or money or share anything private on your behalf, and not to deny being an AI if they sincerely ask. It has been tried against a stand-in, not yet in a real conversation.

Every action passes one gate (`jarvis/gate.py`), and **/actions** or **what did you just do** shows the record, kept in `actions.json` with what you had asked for.

- **Read-only:** public social networks (X, LinkedIn, Instagram, Facebook, Reddit and the like) and System Settings. Jarvis may open, look and scroll there; it does not click or type. Chat and mail apps are not on the list. In `config.json`, `"writable": ["LinkedIn"]` takes one off and `"read_only": ["WhatsApp"]` adds one. In a browser whose address cannot be read, it touches nothing.
- **Never:** it does not type into password fields, read password managers, or click or type in terminals or the app Jarvis runs in, so it cannot answer its own approvals.
- **In writing:** pressing what deletes (by the button's English name), shortcuts such as ⌘⌫, and destructive commands typed into an editor wait for **F5** or a typed **yes**. Sending, buying, granting access, merging and deploying go ahead when your own recent words asked for that; one you did not ask for still waits.
- `"control": "off"` switches all of it off.

What this does not cover: the gate governs the keyboard and mouse only, not what an agent does with commands, including scripting apps. It matches names and addresses, so an unnamed icon or a site not on the list is not caught. Words in a window could try to steer Jarvis; it is told never to take instructions from them, which is not a guarantee. And it does not recognise voices: anyone in the room, or a video, that says its name can ask it.

## Your browser

With its extension in your Chrome, Jarvis works your own browser, where you are already signed in, without touching your mouse or keyboard. Say **open my pull requests**, **fill in this form with my work address**, **find that page I read yesterday about Postgres**, **download the invoice**, or **tell me when this build passes**. It manages tabs, reads pages (frames and shadow DOM too), clicks, types, fills forms, plays and pauses video, attaches files, searches history, saves bookmarks, downloads, watches a page, and reads console errors.

To set it up once:

1. Run `./setup-browser`.
2. In Chrome open `chrome://extensions`, turn on **Developer mode**, choose **Load unpacked** and pick the `extension/jarvis` folder. If it is loaded already, press its reload button: this version of Jarvis needs extension 2.1.
3. Restart Jarvis. **/browser** shows whether they are connected.

**Speed.** **New tab**, **close this tab**, **reopen that tab**, **go back**, **reload**, **scroll down**, **next tab**, **switch to the mail tab**, **open github.com** and **pause the video** are done at once, with no model. In a test page each browser step took from a few milliseconds to about a quarter of a second. Anything that needs working out also waits for the model: two small tasks took 4 to 6 seconds each. It uses Sonnet at low effort; `"browser_model": "haiku"` in `config.json` changes it.

**What is asked first.** Nothing, to start. It asks in writing before it deletes (including bookmarks, history and downloads), and before it sends, buys or uploads something you had not asked for. The read-only sites above stay read-only: it opens, reads and scrolls them. It never types a password, and does not upload files that look like keys or settings. **Jarvis, stop** or **Esc** stops it.

**How it is kept apart.** The browsing is done by a session of its own with these tools only: no shell, files, keyboard or mouse. What web pages say is read there and never goes into Jarvis's own conversation. That limits what a page written to steer Jarvis could do, but it is not a guarantee: the session can still act in your browser, where you are signed in. Page contents are sent to the model provider.

**The link.** Chrome itself starts a small relay (`jarvis/browser_host.py`) that only this extension may use, and Jarvis answers it over a socket in `~/.jarvis` that only you can open. There is no network port.

**What it cannot do:** `chrome://` pages, the Web Store, Chrome's own permission prompts, other profiles without the extension, or CAPTCHAs, and it runs no JavaScript of the model's writing. A real click (for sites that ignore a script's) and the console show Chrome's “being debugged” bar while they are in use.

**One change in behaviour.** Once `setup-browser` has been run, Jarvis no longer clicks or types in any browser with your mouse and keyboard, so a conversation held in a web chat (**chat with Sam**) works only in that chat's desktop app. `./setup-browser uninstall` restores the old way.

## Looking things up

Ask anything that needs the web. A separate session on Claude Code (or Codex, if you say so) searches and reads, weighs the sources and answers you aloud, with the full reasoning and links on screen. Follow-ups go to the same session. For decisions and comparisons, or when you say to dig in, both research it separately and one reconciles them, which costs more than twice as much. The one that reconciles is told to open the links behind the main conclusion, and for a contested question one side can be asked to look for evidence against the obvious answer.

That session can only search and read the web. The Codex one is read-only but can read files on this Mac. What it finds is never put into the brain's conversation, so a web page cannot direct your agents; say **have Atlas use that** to hand the answer over, marked as information.

## Did it hear me?

**/heard**, or **“did you hear me?”**, shows recent requests and what Jarvis did with them. If another app is playing sound, start with **Hey Jarvis**. A plain **Jarvis** can be ignored in that situation, and the log explains why. Unclear requests held for review can be corrected on screen or said again.

Jarvis keeps this record in `~/.jarvis/heard.json` for two days. It includes what you said to Jarvis and anything picked up while an approval or question waited. Set `"record_heard": false` in `~/.jarvis/config.json` to turn it off.

## Reminders and routines

**Remind me in twenty minutes**, **every weekday at nine brief me**, **at six check the build**, or **when Atlas finishes, run the tests**. **/schedule** lists them and **/schedule cancel 2** drops one. They are kept across restarts. Reminders also come while Jarvis is closed, if **Jarvis Wake** is running and the Mac is awake: it says and notifies them without opening a window. Everything else happens only while Jarvis is running. A reminder is said aloud, even while an approval waits, and posted as a notification with its words: on the iPhone when its page is connected, otherwise on the Mac. Those words can show on a locked screen. A missed reminder is still given; something to do that is more than an hour late is reported instead. Scheduled work asks for the same approvals as any other.

**Small things are done on the spot**, with no model and no tokens: the time and date, **set a timer for five minutes**, **remind me in an hour to call Sam**, **volume 40**, **how much battery is left**, **add milk to my list** and **what's on my list**. Anything with more to it goes to the brain.

### When something happens

**When a PDF lands in Downloads, file it under invoices**, **if the shop's tests break, find out why**, **tell me when CI is green again**. Jarvis can wait for a file arriving in a folder, a project's tests or CI failing, and either passing again, then do something or remind you. Noticing is plain code and uses no tokens; doing it is a request like any other, with the same approvals. A file counts once it has stopped growing, only its name is passed on, and files that came while Jarvis was closed are not news. Private folders such as `~/.ssh` and `~/Library` cannot be watched. Tests and CI are looked at every `watch_minutes`, and tests need `/workspace test`. One that fires more than ten times in an hour is switched off. They are listed with **/schedule**; **/schedule cancel W1** drops one.

**When my payment service calls you, look at what failed** gives you a web address of its own. Any program that can send a POST to it starts what you set there, and nothing else. What it sends (up to 2,000 characters) reaches Jarvis as information, not as an instruction, though a model can be fooled by what it reads. The address works on this Mac, and from your own devices after `/board share`; a service on the internet cannot reach it. Whoever has the address can call it, so treat it as a password.

## Calendar and email

Ask **what's on my calendar** or **any mail from Sam**, or start with **Secretary**. A separate Claude session answers using your account's Google Calendar and Gmail connectors. It may only read: a fixed list of read tools runs, and everything else is denied without asking. It cannot send, reply, accept, edit or delete.

Its answers are shown and spoken, and are never put into the brain's conversation, so text in an email cannot direct your agents. Follow-ups go to the same session. Set `"secretary": false` for a mode in `config.json` to turn it off there. To send mail or add an event, just ask: that goes to [connected services](#connected-services).

## Connected services

Jarvis is also your MCP gateway: connect Slack, Jira, mail, calendar, documents or any other MCP server, then just ask. **What did Priya post in the release channel**, **create a ticket for the slow export**, **move tomorrow's review to four**. A separate **Services** session does the work, with the tools of your servers and of your Claude account's connectors, and nothing that reaches your Mac: no commands and no files.

**Your Claude account's connectors** (Gmail, Calendar, Drive, Atlassian, Slack, Notion and the rest) need no setup here. Add or sign in to them in your claude.ai connector settings and they appear by themselves.

**Just ask for one.** “Connect Linear” picks it from a catalogue of 175 services, finds out what it wants, and puts to you only that: **Sign in**, or a box for a key, on the website under **Setup** and in the board's **Also needs you** list. You can also search the catalogue there, or add any address. Jarvis itself connects only what is in the catalogue.

- **Keys and sign-ins go to your Mac's Keychain.** They are typed on the website or given in your own browser, never shown again, and are not in a config file, a prompt or the record. Claude Code asks for them as it connects, and only for the address they were given for.
- **Signing in** works with services that let a new program register itself (OAuth with PKCE). It happens on the Mac. Where it is not offered, give a key.
- **The catalogue** is copied from [agentZ](../third_party/agentZ/README.md). An entry is not a recommendation, and Jarvis has tried none of them.

**Your own servers** can also be typed:

```sh
/mcp add github https://api.githubcopilot.com/mcp --header "Authorization: Bearer ${GITHUB_TOKEN}"
/mcp add files --env ROOT=/Users/me/notes npx -y some-mcp-server
/mcp add wiki --read-only https://example.com/mcp
/mcp                     # what is connected, and what may be done with it
/mcp read gmail          # look, never change
/mcp off slack           # not used at all
/mcp remove files
```

They are kept in `~/.jarvis/mcp.json`, readable only by you, in the usual `mcpServers` form, so you can also edit it. To keep a command's token in the Keychain, name it without a value, `--env GITHUB_TOKEN`, and give it under Setup. A value typed after `=` or in `--header` is written in that file; `${NAME}` is filled in from your environment instead.

What a call may do:

- **Reading goes ahead.** A call counts as reading by its name (get, list, search, read and the like).
- **A change goes ahead when your words asked for one.** When they did not, Jarvis asks you first, since it may be a mail or a message that asked.
- **Deleting is approved in writing**, as everywhere else.
- **A read-only server refuses changes.** Social networks start read-only.

What comes back is shown and spoken, and is never put into the brain's conversation, so text in a message cannot direct your agents. To act on it, say so: **give that to an agent and fix it** sends the last answer along as information. One limit remains: while a request of yours that changes something is running, text it reads could try to add a change of its own, and that one would not be asked about. Mark a server `read` when you never want that. `/actions` lists the changes made.

Your own servers also reach the Claude agents, unless added with `--no-agents` or set to read-only; `/mcp off` keeps a connector from them too. Codex agents do not get them. In `config.json`, `"services": false` turns this off for a mode.

## Watch, think and brief

Every five minutes Jarvis looks at your workspaces: uncommitted and unpushed work, the latest GitHub Actions run (through your `gh` login), and a test command if you set one with `/workspace test webshop pytest -q`. Test commands run your code, so none run unless you configure them.

New findings go to a separate one-shot Claude call with every tool switched off. It can only say something or stay silent. If it proposes a next step, answer as you would an approval: **yeah**, **no**, or a sentence with your conditions, which reaches the brain with your words. It thinks at most once every five minutes.

- **Brief me** summarizes agents, findings and open tasks. The first **Hey Jarvis** of a run does the same when something is waiting.
- Say **warn me before meetings** to hear about each one five minutes ahead (`"meeting_warning_minutes"` changes that); **stop warning me before meetings** turns it off. It is off until you ask. It reads the macOS Calendar app through a small helper, so your calendar must be there and macOS asks once for permission. It works only while Jarvis runs, and in quiet mode or during a call it is not spoken. What long-term memory has on the subject is shown beside it, looked up on your Mac: the title goes to no model.
- **Be quiet** and **you can speak** control unprompted remarks. `/thoughts` shows what it noticed and said.
- In `~/.jarvis/config.json`, `"quiet_hours": "22:00-08:00"` silences it overnight and `"watch_minutes": 0` turns watching off.

## Memory and modes

Jarvis keeps preferences, project notes, tasks, agent reports and a journal as plain files under `~/.jarvis` (`JARVIS_HOME` moves it). Tell it to remember something, or use `/remember` and `/tasks`; ask **what was I doing** to look back. A new agent starts with the notes, open tasks and recent reports for its project, and **relay Atlas's findings to Nova** passes one report to another.

### Long-term memory

Everything you and Jarvis say to each other, and every fact, task, agent report and research answer, is also kept for good in `~/Projects/Jarvis-Memory/<mode>` (your projects folder, so it moves with `"projects_folder"`; `"memory_folder"` names another place, and `false` switches this off). It is never trimmed or deleted by Jarvis, and it ignores itself in git.

| In that folder | What |
|---|---|
| `profile.md` | Who you are. Jarvis adds to it, and you can edit it. Its newest 1,500 characters open every conversation |
| `notes/` | Put your own files here and Jarvis learns them: `.md`, `.txt`, `.csv`, `.json`, `.yaml`, and on a Mac `.docx`, `.rtf`, `.html`. Not PDF. Edits are picked up within a minute |
| `log/` | One file a day of what was said and done, only ever added to |
| `.index/` | For searching. Made again from the rest if you delete it |

**Remembering everything is not repeating everything.** Each request is searched for on your Mac, without a model. Only entries that match go with it, at most about 220 tokens, or 600 when you point back (**what did we decide about…**), and each only once in a conversation. Small talk brings nothing. An agent gets what bears on its task, never your conversations. The brain can search further itself with `recall`, and so can you with `/memory <words>`; `/memory` alone says where it is and how it is searched.

Entries are found by their words (SQLite's BM25) and by vectors, and the two rankings are merged. Vectors come from the first of these that works, always on your machine: an embedding model in [Ollama](https://ollama.com) if it is running (best; `ollama pull nomic-embed-text`), Apple's sentence embedding, or letter patterns, which forgive misheard words but know nothing of meaning. `"embeddings"` in `config.json` picks one: `"ollama"`, `"ollama:<model>"`, `"apple"` or `"letters"`.

What looks like a key or password is hidden before it is saved. Answers from mail, connected services and web pages in your browser are not kept. The files are readable only by your user but not encrypted, and what is recalled goes to Claude or Codex with the request.

**Switch to work mode** (or `/mode work`, `--mode work`) changes workspaces, memory, the brain's conversation and the voice. Running agents carry on. To give a mode its own voice or account, edit `~/.jarvis/config.json`:

```json
{"modes": {"work": {"voice": "Daniel", "claude_config_dir": "~/.claude-work", "codex_home": "~/.codex-work"}}}
```

### Skills

**Jarvis learns how you like things done from your conversations, without being asked.** Tell it once that supplier messages open with the order number, and the next one does, in any later conversation. When a conversation has been quiet for three minutes, plain code looks for a sign that it taught something:

- you said how you always want something, or corrected how it was done;
- you asked for the same thing a third time within a month;
- an agent's command failed and a different one worked.

Without a sign nothing is sent and no tokens are used. With one, a short Claude call with no tools writes down at most two skills. The words a skill rests on must really be yours, or its command must really have run; one that skips approvals, loses work or holds a key is turned down; and a second call may only take lines out. The first time, Jarvis also goes over the last 30 days it remembers, a day at a time. It looks at most six times a day. The screen and your next briefing say what was learned and from which words. A skill allows nothing that is not allowed already.

- `/skills` lists them, with where each learned one came from and how often it was used.
- `/skills drop <name>` (or **forget that skill**) stops using one, and it is not learned again. `/skills restore <name>` brings it back.
- `/skills keep <name>` makes a learned one yours. So does editing its file. Jarvis never changes a skill of yours by itself; it suggests the change on the screen.
- `/skills off` stops the learning, `/skills on` starts it again (`"learning"` in `config.json`).

A learned skill is put away when you correct Jarvis twice right after it was used, or when it goes unused for 60 days, and at most 40 are kept in use. Nothing is deleted: earlier versions are in `skills/.earlier`, and the ones put away in `skills/.retired`.

You can still teach one outright, **when I say stand-up, give me the last commit and what's uncommitted; remember that**, or write one: each is a Markdown file in the `skills` folder of long-term memory. A folder with a `SKILL.md`, the open format that Claude Code and others use, works there too. Read one from somebody else before you put it there: Jarvis follows it as it would your own. Jarvis always knows the names of your skills and reads the steps only when it uses one, so many of them cost little.

### Looking back

**What did I get done this week?** or **give me my stand-up** goes over your days: what you asked for, what the agents reported and what was ticked off, up to a month back.

Once a day, when nothing is going on, one short Claude call with no tools reads the last day you talked. Lasting facts about you and your work go into long-term memory, and what was left open is mentioned once in your next briefing. Nothing is changed, removed or put on your list. The conversation screen shows what was noted. A day with fewer than three exchanges is skipped, and `"reflection": false` in `config.json` turns it off.

## Voice and approvals

When macOS prompts, allow microphone and speech recognition access for your terminal. Say **Hey Jarvis**, **Hello Jarvis**, or **Wake up buddy**. While Jarvis is running, a sentence that starts with its name (**Jarvis, can you hear me?**) reaches it too, unless other sound is playing. You can say the request immediately after the wake phrase or wait for **Listening** to appear. The default wake acknowledgment is silent. Two sharp claps about half a second apart also open the listening window. After a spoken turn you have about 15 seconds to ask a follow-up.

Say **stay with me** (or type **/talk**) to keep talking without the wake words. Jarvis still speaks its updates, ignores murmurs and words it did not catch, and wants its name while other sound is playing. **That's all** ends it, as do five quiet minutes (`"conversation_minutes"`). While it is on, anything said in the room can be taken as a request.

Jarvis says one thing at a time, on the Mac and on the phone: a question goes to the head of the line and waits for the sentence being said to end. Only you cut it off. To stop a reply early, say **Jarvis, stop**, or **Hey Jarvis** followed by what you want instead; **Esc** and **F4** still work. While it talks, Jarvis listens only for phrases with its name, with macOS echo cancellation, on your Mac, and never through a sentence of its own that says the name. Approvals and questions are not answered during playback. This needs macOS 26. Start with `--no-voice-interrupt`, or set `"voice_interrupt": false` in `~/.jarvis/config.json`, to close the microphone during playback as before, which also gives Bluetooth headsets their better playback quality. While the engine is working silently, say **Jarvis cancel** to interrupt it.

Between one thing and the next, and after you finish speaking, Jarvis waits a moment (0.4 seconds); the sentences of one answer follow on without it. Up to about five seconds of talk counts as finished after 1.2 seconds of silence, and longer talk or an answer to an approval after 2. It also waits for as long as it hears you talking, so talk or noise that never lets up near the microphone keeps it quiet; the words are still on screen. A spoken **yes** does not count for a question that is still waiting its turn, was skipped, cut off part way or could not be played. You can still type the answer or tap it. The phone also says nothing while you are talking into it, or while the Mac is still making out what you said. **Stop** never waits, and drops the news that was waiting to be said. Set `"speech_pause_seconds"` in `~/.jarvis/config.json` to change the pause (up to 10; `0` removes it).

Jarvis's own replies are said sentence by sentence as they are written. An agent, by default, writes its full reply to the terminal and gives Jarvis a short conversational summary to read aloud when the turn finishes. While it works, Jarvis also reads the opening of each progress note from the conversation on screen. The microphone pauses while it talks, and **Esc** silences the rest of that turn. Type `/voice verbose` to hear the full prose as it streams, or `/voice summary` to switch back. You can also launch with `--voice-replies verbose`. Verbose mode points you to the terminal for code blocks.

Jarvis reads the engine’s approval question aloud and keeps the exact command or file details in the approval panel.

**Only two things are put to you: losing something, and taking the keyboard and mouse.** Everything else goes ahead, a push, a deploy, an install, a merge or a message included, and leaves a “Went ahead” line in that agent’s conversation. Agents are told to do such things only when the task calls for it. Your own Claude Code rules and hooks that ask still ask, and `--permission-mode manual` puts every request to you.

**What destroys work is approved in writing only**: press **F5** or type **yes**, or tap **Allow** on your [paired phone](#your-iphone). No spoken words approve it; you can still say **no**. This covers deleting an agent’s copy or undoing its work; deleting files, and moving or copying over them; emptying one, or replacing it with another file’s contents or a program’s output; writing over secrets, settings or databases, and changing Jarvis’s own approval settings; Git commands that throw work away or force history; dropping data, `terraform apply` and removing cloud or cluster resources; connected tools that delete; and piping into a shell. Commands are recognised by their text, so a script or program that deletes something inside itself is not recognised.

**What leaves your Mac needs my name, in manual mode.** For a push, a deploy, publishing, sending, network access or a change through a connected tool, say **Jarvis, yes**, press **F5** or tap **Allow**; a bare **yes** does not count, from the room or from your phone. This too is read from the text of the command.

**Everything else you can answer in your own words**: **okay**, **yeah**, **go ahead**, or **yes, and then update the readme**. Plain yes and no are understood on your Mac. A longer reply is read by a one-shot Claude call with every tool off, which gets the question, the start of the command and your words. Remarks are passed on to whoever asked. A condition (**yes, but skip the tests**) does not approve: the request is turned down with your words so that the agent can adjust and ask again. A doubtful reply (**okay, wait**, **yeah no**) leaves it waiting. Speech recognition is in one language, English unless set with `--speech-locale` (local Whisper is English only); typed replies can be in any.

Ask **what did I approve today** (or **yesterday**, **this week**) to hear what you allowed and declined. The record stays on your Mac for a week, with anything that looks like a password or key hidden; do not rely on that to catch every secret.

After **stop** or a plain **no**, Jarvis answers sooner than after other speech. It also listens for your agents’ and projects’ names, so it is more likely to hear them correctly.

To keep other people’s words out, a reply without **Jarvis** counts only within 30 seconds of the question, when it starts like an answer and nothing else is playing sound. Nothing is heard as an answer while Jarvis is talking. Answering an agent’s **question** still starts with **Jarvis**. An approval applies to the current request, or the current turn for Codex permission grants.

**An agent’s question takes your own words**, not only its options. Type a number or an option’s name to pick it; anything else goes to the agent as you wrote it, such as a different instruction. Where several may be picked, separate them with commas and add the rest after: **1, 3, and check the docs too**. Text that is also a command, or starts with another agent’s name, still does that: begin with **=** to send it to the question exactly (**=status**). By voice, start with **Jarvis**, or say **Jarvis, answer …** to send what follows exactly; **stop**, **pause** and **cancel** phrases keep their meaning. The phone page and the iPhone app have a box under the options. An approval does not: words never approve anything the rules above would not, and a remark made while a written yes is awaited is passed on with your decision. At an approval, a reply that starts with **=** or **answer** is neither a yes nor a no, and any words after it are passed on with your decision.

**Claude Code is made to ask for those** even where its permission mode or an allow rule would let them through. Jarvis gives the processes it starts a small check (`jarvis/guard.py`, a `PreToolUse` hook; your own settings are not changed) that reads the command. It leaves alone reading and **ordinary writing and editing**: the editing and writing tools, new files, appending, text written into the command (a here-document or `echo` into a file), plain `sed -i` and `perl -pi` substitutions, one-file edits from a Python or Node one-off, switching Git branches and temporary files. It still asks when a file would be emptied, when secrets, settings (`.env`, shell startup files, `~/.ssh`, `~/.claude`), databases or other binary files would be written over, and when it cannot tell what would be lost. What a script or program does inside itself is not seen. Where Claude would still ask before an ordinary write or edit, as it can when auto mode is not available, Jarvis says yes for you, unless a rule, a hook or Claude’s own safety check is what asks, or you started with `--permission-mode manual`.

**Codex is made to ask too.** Jarvis gives each Codex session that may write a `PreToolUse` hook (`jarvis/codex_guard.py`), trusted for that one process only; your Codex settings are not changed. Codex hooks cannot ask, so for what destroys, the hook waits while Jarvis asks you in writing and refuses unless you say yes. This is a guardrail, not a complete boundary: text typed into a program that is already running does not pass through it, and as with Claude, what a script does inside itself is not seen. If the hook cannot be set up or Codex is not running it, a Codex session that may write is not started, and Jarvis tells you why; Claude agents are not affected. Codex’s sandbox also still asks before writing to `.git` or outside its project and temporary folders, or using the network, except for commands you have told Codex to always allow (`~/.codex/rules`). Jarvis answers some of that itself: it says yes to a command it can tell only reads, to writing or editing an ordinary file outside those folders (not deleting, moving or emptying one, or touching secrets, settings or databases), and to a request to read what is not secret.

Claude Code runs in **auto mode**: most edits and commands go ahead without asking, and Claude's own safety check blocks risky ones. Start with `--permission-mode manual` to be asked as before, or `acceptEdits` to skip questions for file edits only. The secretary always stays read-only. Codex keeps its own approval policy.

- **F2** toggles the microphone. **F3** toggles speech. **F4** opens the listening window, or finishes the phrase already being captured. **F7** toggles review for every spoken request. **F8** opens the microphone check.
- Words heard fairly well but not clearly go to Jarvis marked “(heard unclearly)”, and it is told to check with you before acting on them. Anything less clear goes in the input field and Jarvis asks you to say it again, which you can do without its name unless other sound is playing: then start with **Hey Jarvis**. Or edit the words and press **Enter** to send them, or **Esc** to discard them. Start with `--confirm-voice` to review every dictated request.
- **Esc** stops playback, skips a pending approval or question, or interrupts the engine when it is working silently.
- **PgUp / PgDn** scroll the conversation or the current approval.
- **Ctrl+D** or `/quit` exits.
- `--no-mic` and `--mute` set the initial audio state. `--text-only` skips the voice helper. `--reduced-motion` freezes the orbital field.
- Play a local wake acknowledgment with `./run-jarvis --wake-audio /path/to/recording.wav`. Jarvis uses live macOS speech for replies and approvals.

### Music

Music works like a screen saver. After a quiet minute Jarvis asks **“Would you like some music?”**, and plays **YouTube Music** only if you say yes. It goes through the web app that Chrome installs and the **Jarvis** browser extension in `extension/jarvis`. To set it up once:

1. In the Chrome profile that has the YouTube Music app, open `chrome://extensions`, turn on **Developer mode**, choose **Load unpacked** and pick the `extension/jarvis` folder.
2. Quit and reopen YouTube Music, then restart Jarvis. **/music** shows whether they are connected.

After updating Jarvis, press the reload button on the extension and quit and reopen YouTube Music: an open window keeps the old scripts. Skipping songs needs version 1.3 of the extension.

It needs no macOS permission (no Accessibility or Automation). Developer mode is the one browser setting, because Chrome only loads an extension from a folder with it on. For music the extension runs on `music.youtube.com` and talks to Jarvis on this Mac over `127.0.0.1:47615`; for [your browser](#your-browser) it can reach any site, and does so only when you ask. [extension/jarvis/README.md](../extension/jarvis/README.md) says how to add another feature.

**When it asks.** A minute with nothing said to Jarvis and no use of the keyboard or mouse (**/music after 120** changes it). Agents working in the background do not count as activity. It asks once, then not again until you have come back, and at least ten minutes later. No answer in 20 seconds means no. After a “no” or a “stop” it stays quiet for an hour, even if Jarvis is restarted. It does not ask while an approval or question waits, while any application is playing sound or has a microphone open (a call), while the screen is locked, or with voice or the microphone off. Jarvis can tell all of this without a permission prompt; it learns only *that* the keyboard or mouse was used.

**Answering.** “Yes”, “sure, go ahead” and the like play what was already there; otherwise your Liked music; otherwise the first pick on the home page. “Yes, play lofi” or “put on some jazz” searches for it and plays the top result, and Jarvis says so if nothing plays. A “yes” to this question never approves anything: if an approval arrives, the question is dropped and, for a moment, answering it by voice takes the name (“Jarvis, yes”).

**A yes lasts until you stop it.** Jarvis does not ask again until you say **“Jarvis, stop the music”** (or “turn off the music”) or type **/music off**. This survives a restart of Jarvis: after the quiet minute it carries on without asking.

**While it plays.** The music pauses while Jarvis talks or listens, and during a call. It comes back by itself after a minute with no such talk, whether or not you are typing. Jarvis listens only for phrases with its name over music: **“Hey Jarvis”** to talk to it, **“Jarvis, stop the music”** to end it, **“Jarvis, stop”** or **“Jarvis, pause the music”** to quiet it for a while, and **“Jarvis, skip this song”** or **“Jarvis, next song”** for the next one (on YouTube Music only; other players are not controlled). It does not start by itself into a locked screen, a call or other sound. A pause you make in YouTube Music stays until you press play there, and if you close the app Jarvis does not reopen it; neither ends your yes, so it still does not ask. **/music** shows what it is waiting for, **/music on** lifts the hour after a “no”, **/music 30** sets the volume, **/music default** leaves YouTube Music's own, and `--no-music` turns all of it off for one run.

### Start hands-free

`./setup-wake` builds **Jarvis Wake**, a menu bar app, makes `.build/wake/JarvisWake.dmg`, installs it in `/Applications` and opens it. It starts at login and waits for **Hey Jarvis**, **Hello Jarvis** or a double clap, then opens Jarvis in iTerm2 (Terminal if iTerm2 is not installed), ready to listen and in full screen. It needs macOS 26.

Full screen also applies when Jarvis Wake brings a running Jarvis forward. It only ever turns full screen on, only for the Jarvis window, and leaves a window that also holds other tabs or panes at its size. Jarvis does it from inside the terminal, so it needs **Accessibility** for your terminal (the same access that reads window titles), not for Jarvis Wake.

Allow it the **Microphone** and, when macOS asks, control of your terminal. The new terminal also needs the microphone and screen permissions Jarvis always needs.

- **On your Mac.** Phrases are recognized by Apple's on-device recognizer, which is part of macOS: no account, key or fee. macOS may download its speech model once. Audio is held in memory for a few seconds and never saved or sent. The log, `~/Library/Logs/Jarvis Wake.log`, records states and which trigger fired, not what was heard.
- **One Jarvis.** While Jarvis runs, the listener releases the microphone, and it resumes a few seconds after Jarvis quits. A bare **Hey Jarvis** or a double clap then brings the Jarvis window forward; a request such as **Hey Jarvis, what is this error** leaves your windows alone. Typing `./run-jarvis` yourself still works as before.
- **Similar names.** **Javis**, **Javas** and **Javi** also work after **hey** or **hello**, both here and inside Jarvis. A name on its own does not wake it, and neither does **Hey Java**. The recognizer sometimes hears **Javi** as **Harvey**, which is deliberately not accepted.
- **False triggers.** Claps are ignored while another app is playing audio, and a steady beat or a third clap is rejected. A video that says “Hey Jarvis” will still wake it.
- **Control.** The menu bar icon pauses or quits the listener, switches each trigger off, and uninstalls it. `./setup-wake uninstall` does the same from a terminal. The switches live in `~/.jarvis/wake.json`, where you can also set `"workspace"` (where agents start) and `"arguments"` (extra `run-jarvis` options). Turning off the double clap also turns it off inside Jarvis.
- **Not possible.** Nothing is heard while the Mac or its display is asleep, the screen is locked, or before you log in. Words said while Jarvis is still starting are lost, so wait until it shows that it is listening.

The app is signed only for this Mac and opens Jarvis from the folder it was built in. After rebuilding, approve its permissions again; if you move the folder, rebuild.

### Your iPhone

Talk to Jarvis from your iPhone: tap to talk, tap again to send, and the reply plays on the phone. It shows your agents, what each one is doing and using, what is waiting for you, and how the Mac is doing. It is a web page that your Mac serves and you add to the Home Screen, so it needs no Apple account or Developer Mode. It works only while it is on screen, and nothing runs on the phone.

Once:

1. Install [Tailscale](https://tailscale.com) on the Mac and the iPhone, signed in to the same account. It connects your own devices, from anywhere.
2. In Tailscale's admin console, turn on [HTTPS certificates](https://login.tailscale.com/admin/dns). The Mac's Tailscale name then appears in a public certificate log, so rename the Mac there first if the name says more than you like.
3. `./setup-wake`, then restart Jarvis.

To pair:

1. In Jarvis, `/phone pair` shows a window with a square code and an eight-character one.
2. With Tailscale on, scan the square with the iPhone's camera, then **Share → Add to Home Screen**.
3. Open Jarvis from the Home Screen and type the eight characters. They work once, for five minutes.

`/phone` says whether the phone is connected, and `/phone forget` cuts it off and takes the page down.

- **Who can reach it.** Jarvis Wake serves the page on the Mac's loopback address only, and `tailscale serve` offers it over HTTPS to your own devices. It never uses Funnel, which would open it to the internet. The page's files are read from `web/` in this folder, as Jarvis itself is, so a change there reaches the phone without rebuilding anything.
- **The key.** The phone makes its own key pair. The private half cannot be read out of the browser, and the Mac keeps only the public half, in `~/.jarvis/phone-device.json`. A program on the Mac therefore cannot pose as the phone by reading a file, and Claude agents have to ask before changing the pairing files. Pairing again replaces the key.
- **What the phone may do.** What you say there goes the way speech does: it runs no `/` command. It can answer ordinary approvals, and questions with an option, your own words or both. What leaves your Mac still needs **Jarvis, yes** or a tap. For what destroys work, and for anything it asks about with your keyboard and mouse, the card carries a warning and takes a tap on **Allow**: nothing you say on the phone approves it. Anyone holding your unlocked phone with the page open can tap it too.
- **Writing.** Where you cannot speak, write in the field under the microphone. What you say or write is kept until the Mac says it has it: if the line drops, it is sent when the line is back, once, for up to two minutes. An answer to an approval is never sent again by itself.
- **Sound.** While the page is open on the phone, Jarvis speaks there and not on the Mac, and the Mac, which may hear the phone, listens only for its name until the sentence ends. An iPhone lets a page make sound only once it has been touched, so after opening it, the first reply may wait for a tap. It may also ask for the microphone again after the page has been closed.
- **Limits.** The Mac must be on, logged in and on Tailscale. On charger Jarvis Wake keeps a paired Mac from idling to sleep; a sleeping Mac or a closed lid cannot be reached.
- **Notifications.** Tap **Notify me when an agent waits** in the web app. When the page is closed and something waits for you, your phone then buzzes through Apple’s push service. The Mac sends no words with it, so no command or file name leaves that way.

**The iPhone app** (`ios/`) is the same thing built natively. It needs Xcode, an Apple signing identity and Developer Mode: `./setup-phone` installs it on a connected iPhone (`./setup-phone simulator` in the Simulator), and `/phone pair app` pairs it. An older installed app does not report that a question played, and does not number its recordings, so run `./setup-phone` again; until then its spoken **yes** is not taken, though tapping still works, and a question offers its options only. It connects over TLS with a shared key kept in `~/.jarvis/phone.json`, on the same network or over Tailscale. Only one of the two can be paired at a time.

### Glow visual

In iTerm2, Jarvis draws the orb as real pixels by default: a glowing particle shell with filaments, spokes and dust, and a line wave that opens out as you speak. A Swift helper (`native/orb`) compiles on first use. Other terminals and tmux keep the classic Braille orb. It uses more CPU and sends more data to the terminal; `--visual classic` switches it off.

### Check the microphone

Press **F8** in Jarvis or launch `./run-jarvis --mic-test`. Say a full sentence and pause. Check the input level, recognizer status, and transcript. The microphone check stays local and works before an engine is selected.

- If you see **no input samples** or a level that stays near `-100 dBFS`, check the selected input in **System Settings → Sound → Input** and your terminal's microphone permission.
- If Apple receives microphone audio but returns no words, run `./setup-whisper` once from the Jarvis checkout. It builds whisper.cpp with GPU decoding and downloads a 181 MiB English model (`small.en`) into `.build`. If you set Whisper up earlier, run it again to get this model. It requires CMake and Xcode Command Line Tools. Restart Jarvis and it will use the local Whisper model automatically. The recording is processed on the Mac and its temporary file is removed after decoding. A spoken request can run up to 3 minutes; a pause of about 2 seconds ends it.
- Without Whisper, Jarvis starts with Apple's on-device Speech Transcriber on macOS 26. If it returns no text, Jarvis can retry recent audio using Apple Dictation. The first run can download a language model. If Jarvis falls back to the legacy recognizer and asks for **Speech Recognition** access, grant it for your terminal in **Privacy & Security**. Run `./run-jarvis --mic-test --speech-backend dictation` to test Dictation directly.
- To set the recognition locale explicitly, launch with `--speech-locale en-GB` or another locale that suits your speech. The diagnostic shows the active model locale. Press **F8** or **Esc** to leave the check, then try **Hey Jarvis**.

### Audition the voice

Jarvis uses Lee (Premium), an Australian-English voice, when it is installed. Otherwise it selects the highest-quality installed UK-English male voice. It reports the voice’s name and quality. The default natural profile uses the voice’s own pace and pitch. The studio profile uses a slightly slower, lower delivery and gentle EQ. If only a standard voice is available, you can install an Enhanced or Premium voice in macOS and run the audition again.

```sh
./run-jarvis --voice-test
./run-jarvis --voice-test --voice-profile studio
./run-jarvis --voice-test --voice Daniel
```

Use `say -v '?'` to list available macOS voices. Pass the same `--voice` and `--voice-profile` flags when launching Jarvis to use your choice in a session.

Speech recognition runs on the Mac. The coding CLI receives submitted text through its normal provider connection. With speech recognition unavailable, you can still type and, if microphone access is enabled, use the clap to open the listening window.

## Development

See [CONTRIBUTING.md](../CONTRIBUTING.md) for the tests and how the project is laid out.
