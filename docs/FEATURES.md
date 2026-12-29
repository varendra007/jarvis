# Jarvis: what to build next

Updated 29 December 2026, based on commit `eec0cfc` (clean checkout). I changed nothing in the Jarvis project and did not run the app. On a throwaway copy, with network access blocked, I ran the approval, pairing and reading tests (36, all passed), called the approval checker on sample command text, and reproduced the review bug below.

**Labels for code:** *Verified* means I read it in the code or ran it on a copy. *Inferred* means my reasoning about how it behaves; not reproduced.
**Labels for sources:** **measured** (a study with numbers), **vendor** (a company describing its own product or experience), **opinion** (mine). "Summary only" means I did not read the page itself.

The ranking and effort sizes are my judgement. **S** is a contained change in a file or two, **M** spans several files and needs tuning on real use, **L** is a new subsystem. Paths are relative to the Jarvis folder.

## Asked for on 29 December

The goal in the user's words: a friend who informs, discusses and does the work, not one who keeps asking.

1. **Never drop what the user says (bug).** While an approval or question is waiting, speech can be treated as a reply to it and discarded, with no acknowledgement (`Phone.say` in `jarvis/phone.py`). Acknowledge it, send it to Jarvis to assign or note, and only then return to the waiting question. Same behaviour on the Mac and the phone.
2. **Wait for the user to finish (bug).** No question spoken or popped up while the user is talking: finish listening, acknowledge, act on it, then ask.
3. **Ask far less.** Ordinary reading and writing should never ask. Agents edit files through Python scripts, which still need written approval: tell them to use their file-editing tools instead. Ask in writing only for what destroys work or cannot be undone.
4. **Fewer spoken progress notes.** Speak when a stage changes, something needs the user, or work finishes, not on a timer. Show what each agent is doing on the Mac screen, as the phone does.
5. **Reminders that cannot be missed.** Say the words in the notification, reach the phone, repeat until acknowledged, and keep a record of what was delivered. Today an item is removed from `schedule.json` before it is delivered once.
6. **Honest time estimates (bug).** `durations.json` counts hours spent waiting for approval as work, so "usually takes" is badly inflated. Leave waiting time out.
7. **Reviewer sees later instructions.** The second model is not told what the user asked after the task began, and can object to it.
8. **Chit-chat while working (not urgent).** Jarvis makes small talk as a person would while the work goes on.

Status, 29 December: items 1, 2, 4, 6 and 7 are built and pass the tests, and none has been tried by voice or on the iPhone. Item 3 is built. Item 5 says and notifies the words and notes each delivery in the journal, but does not repeat until acknowledged. Item 8 is open.

## Build these three first

1. **Make the pair's review trustworthy, then add a lighter version.** Today the review can be skipped without anyone knowing. A lighter "one worker, one fresh reviewer" mode should also cut the time and tokens you noticed.
2. **Undo what an agent just did.** A safety net for changes that never ask first, on both Claude and Codex.
3. **Notifications on your phone.** An approval can currently wait unseen once you walk away.

## Ranked shortlist

### 1. Review you can trust, plus a lighter mode (S, then M)
- **You say or see:** "Jarvis, have Codex check it." After a paired job the screen says "Reviewed by Codex: 3 files" or "Not reviewed: Codex did not answer".
- **Why:** you know whether a second model really looked, and pay for the full pair only when it is worth it.
- **Risks:** a weaker reviewer can make good work worse, so the lead must be free to reject a finding. Details in A1 to A3 below.

### 2. Undo an agent's turn (M)
- **You say or see:** "Jarvis, undo what Atlas just did." It shows which files will change and asks you to type yes.
- **Why:** it covers Codex deleting inside its folder, and edits or scripts that never ask.
- **How:** before each turn, save the folder as a hidden git snapshot that includes untracked files.
- **Risks:** ignored files and folders without git are not covered unless copied too. Snapshots may keep secrets on disk. Restoring can overwrite later work. It cannot undo a push, a send or anything outside the folder.
- **Today (verified):** no undo. `pair.py` uses `git stash create`, which leaves untracked files out.

### 3. Phone notifications (M)
- **You say or see:** your phone buzzes "An agent is waiting for you", even with the web app closed.
- **Why:** long jobs stop stalling while you are away.
- **How:** Web Push, which iOS supports for [Home Screen web apps](https://webkit.org/blog/13878/web-push-for-web-apps-on-ios-and-ipados/) from 16.4 (vendor).
- **Risks:** messages pass through Apple, so keep them free of commands and file names. The Mac must be awake. Typed-only and keyboard or mouse approvals stay on the Mac.
- **Today (verified):** the Mac posts notifications and the phone can answer safe approvals while open. I found no push code.

### 4. "How much have I got left?" (M)
- **You say or see:** "Claude: 62% of this window used, resets at 4." A warning before a long job when little is left.
- **Why:** no more hitting a limit halfway through a pair.
- **How:** Codex can report used percentage and reset time (verified in the protocol of the installed version, 0.180.0; [docs](https://learn.chatgpt.com/docs/app-server), summary only for this part). Claude Code 2.1.358 contains a `rate_limit_event`, but I have not confirmed that it arrives the way Jarvis runs it, so check that first. Jarvis reads neither today (`engines.py`).
- **Risks:** the figures may be late or missing on some plans. Say "unknown", never guess.

### 5. Codex asks before deleting (M, prototype first)
- **You say or see:** the same typed approval you get for Claude.
- **Why:** your rule about destructive actions would hold for both engines.
- **How:** reuse `guard.py` as a Codex [PreToolUse hook](https://learn.chatgpt.com/docs/hooks).
- **Risks (vendor, partly summary):** a hook can deny but cannot ask, so it would have to wait while Jarvis asks you (inferred, test it). Hooks must be trusted first, and the page calls them a guardrail, "not a complete enforcement boundary". The old `untrusted` approval setting [is retired](https://learn.chatgpt.com/docs/agent-approvals-security).

### 6. Say "Jarvis" to approve anything that leaves the Mac (S)
- **You say or see:** "Jarvis, yes" before a push or deploy.
- **Why:** someone nearby saying "okay" could not approve it.
- **Verified:** `git push`, `gh pr merge`, `kubectl apply`, `vercel deploy --prod` and a `curl` upload are not counted as destructive, so a spoken yes is enough if Jarvis asks. Force push, `npm publish` and `terraform apply` are typed only. (These are sample strings given to the checker; none was run.)
- **Risks:** a slightly longer phrase. Recognising commands by their text will always miss some.

### 7. Answer sooner after you stop talking (S, then M)
- **You say or see:** short commands such as "stop" or "yes" act almost at once.
- **Why (verified):** Jarvis waits 2 seconds of silence (`SpeechActivity.endPause`).
- **How:** act early on complete short phrases; later try an end-of-turn model such as [Smart Turn](https://github.com/pipecat-ai/smart-turn) (summary only, not tested).
- **Risks:** cutting you off. "Yes, but..." must never become yes.

### 8. "Say that again" and a record of what you approved (S to M)
- **You say or see:** "Say that again." "What did I approve today?"
- **Why:** easier to come back after stepping away.
- **Today (verified):** "What did I miss?" gives a briefing, and Jarvis records approvals of its own actions such as merges. I found no repeat command and no record of the agents' command approvals.
- **Risks:** a record holds commands, so keep it local and short-lived.

### 9. Heads-up before meetings (S to M)
- **You say or see:** "Your design review starts in five minutes. Atlas is still waiting on you."
- **Why:** the most useful interruption while you are deep in work.
- **Today (verified):** you can ask about your calendar; I found no automatic warning.
- **Risks:** needs calendar access on a timer, which uses plan tokens unless read locally. It only works while Jarvis runs, and must stay quiet in meetings and quiet mode.

### 10. Hear names correctly (S)
- **You say or see:** fewer wrong agents and folders.
- **How:** give every recogniser, including local Whisper, your agent and project names.
- **Risks:** a prompted model can hear a listed name that was not said. Whisper is also forced to English, so *inferred:* non-English answers may fail with it.

### 11. Small fixes (S each)
- **You see:** fewer odd failures and needless prompts.
- Set `GIT_OPTIONAL_LOCKS=0` when watching git (`workspaces.py` `git()`), so the watcher does not collide with commits (collision inferred).
- Reread settings you edit by hand, and refuse a second copy of Jarvis.
- Stop asking typed approval for `perl -Ilib`, `perl -Mstrict` and a new file under `$PWD` (verified: all three are treated as destructive). A fix sits unmerged on the `nova` branch.
- Use the better double-clap detector from the menu bar app (`native/wake/Detect.swift`) in the running app.
- **Risks:** low. The clap change needs testing on your microphone.

### 12. Later, larger
| Idea | You say or see | Why | Effort | Main risk |
|---|---|---|---|---|
| Agents keep working after you quit | A restart does not stop long jobs | Fewer lost runs | L | Unseen agents; approvals must pause, never default to yes |
| Recognise your voice ([FluidAudio](https://github.com/FluidInference/FluidAudio), summary only, untested) | Other people and videos are ignored | Safer hands-free use | L | Rejects you with a cold; a recording can fool it |
| Next track, other players, memory and busy apps | "Skip this", "What's slowing my Mac?" | Small daily conveniences | S to M | macOS permissions |

## Making the agents work better together

### How it works today (verified)
- A conductor hands work to up to four Claude or Codex agents. A second writer gets its own git copy.
- In a pair, both plan, the lead's plan is challenged up to twice, the lead builds, the partner reviews, the lead fixes (`pair.py`). That is about 5 model turns when they agree at once, up to 8 when they do not.
- The reviewer is the same partner conversation that helped plan, so it is not looking with fresh eyes.
- The partner cannot write. If it takes over 10 minutes the lead carries on without it.
- The conductor is told to pair on "substantial work", with no definition (`brain.py`, line 31).

### What the evidence says

| Finding | Kind |
|---|---|
| A multi-agent setup beat one agent by 90% on a research test, using about 15 times the tokens of a chat; coding splits up less well ([Anthropic](https://www.anthropic.com/engineering/multi-agent-research-system)) | vendor, own test |
| Keep one writer. Review works best when the reviewer starts without the coder's context, and the coder filters the findings ([Cognition](https://cognition.com/blog/multi-agents-working)) | vendor |
| For step-by-step or same-file work a single session is more effective ([Claude Code docs](https://code.claude.com/docs/en/agent-teams)); teams in plan mode use about 7 times the tokens ([costs](https://code.claude.com/docs/en/costs)) | vendor |
| Coding puzzles: Codex's work reviewed by Claude rose from 72% to 90% solved. Claude's work reviewed by Codex **fell** from 91% to 83%. Review raised cost about 2.3 times in the first case and 1.7 times in the second ([study](https://arxiv.org/html/2607.21656v1)) | measured, preprint, one model pair, not repository work |
| On planted errors in documents, a top other-model reviewer was not clearly better than a fresh session of the same model, but they caught partly different things ([study](https://arxiv.org/abs/2610.01471)) | measured, abstract only |
| A small review pilot found material issues in 8 of 20 turns, and also saw incomplete or failed reviews counted as success ([study](https://arxiv.org/abs/2610.10961)) | measured, small, abstract only |
| Coordination helped a divisible task (+81%) and hurt a sequential one (-70%); errors spread more without a central check ([study](https://arxiv.org/abs/2512.08296)) | measured, abstract only |
| Multi-agent failures fall into system design, agents misaligned with each other, and weak verification ([study](https://arxiv.org/abs/2503.13657)) | measured, abstract only |
| Repository instruction files did not generally improve success and raised cost over 20% ([study](https://arxiv.org/abs/2602.11988)) | measured, abstract only |

Your own case (a paired review caught an approval bug one agent missed, much slower and dearer) is one anecdote. It fits "review can pay off"; it does not show the full pair is needed to get it.

### When to use what (opinion, to be tested)

| Work | Use |
|---|---|
| Questions, lookups, small edits, step-by-step debugging | One agent |
| Ordinary features and fixes | One agent, then a fresh reviewer from the other engine |
| Approvals, security, data loss, sign-in, concurrency, a design that is hard to reverse, or you ask | Full pair |
| Truly separate pieces | Separate agents, each with its own copy |

### Development: changes to make

**A1. Do not miss changes (S).** *Verified, reproduced:* if the lead edits or deletes a file git was not yet tracking, `Snapshot.change()` returns "nothing changed" and the review is skipped (`pair.py`, lines 120-146 and 312-316). If tracked files changed too, the untracked edit is left out of what the reviewer sees. Fix: record a hash of each untracked file at the start, report edits and deletions, and list every changed file when the diff is cut short. *Check:* tests for those cases; ignored files stay a stated gap.

**A2. Say what was reviewed (S).** `conclude` (`pair.py`, line 337) does not say whether a review happened. Show on screen: reviewed, skipped, partner timed out, or diff cut short. The spoken report can stay in one voice. *Check:* every paired job ends with that line.

**A3. Add review-only mode (M).** Lead works; then a **new** partner conversation gets the task and the diff once; the lead fixes what is real. Change `Pairs.begin`, the `pair` option of `spawn_agent`, and the persona in `brain.py` so it lists the table above. *Check:* the trial below.

**A4. Show proof, not claims (S).** The build step already asks for tests. Also require the report to list each command and its result, so the reviewer and you can see them; the reviewer generally cannot run tests itself. *Check:* how often "done" is followed by a failure you find.

**A5. Look at the fix once (S).** After fixes, `advance` goes straight to the report. When the review found something serious, send only the fix back for one bounded check. *Check:* problems found in that pass; drop it if almost none.

**A6. Match effort to the job (M).** `Options` in `engines.py` has a model but no effort setting, and `spawn_agent` can set neither. Both installed tools accept effort (Claude `--effort`; Codex `effort` when starting a turn). Let the conductor choose low for lookups and high for hard work, and set the reviewer separately. A `--brain-model` option already exists, so a cheaper conductor can be tried the same way. *Check:* log what was actually used; quality on the same tasks. *Risk:* too little effort on work that looked easy.

**A7. Better briefs, shorter memory (S).** The persona asks for "a complete, self-contained task" without saying what that means. Ask for the goal, what counts as done, what is out of bounds and how to check it (Anthropic's advice is similar). Have agents end with changed files, checks run and open items, and save that to the shared board instead of clipped prose. Keep the memory small. *Check:* fewer follow-up corrections from you.

### Control: keyboard, mouse and apps

One agent already controls the screen, one action at a time (verified, `hands.py`). Keep that.
**B1. Separate "sent" from "done" (M).** `perform` records "done" as soon as the helper reports no error, then tells the model to look again (`hands.py`, lines 277-288). Record "sent", and mark it confirmed only after the screen shows the expected result; say "I couldn't confirm that" otherwise. *Check:* count of unconfirmed actions. *Risk:* slower, and some results are hard to see.
*Inferred:* an agent can still drive apps through script commands that do not pass this gate.

### Research

**C1. Divide the checking, not only the question (S).** Deep research gives both engines the same request (`research.py`, lines 27 and 122). Keep that for independent answers, but make each mark which claims it read at the source, and have the merge step open the links behind the main conclusion. For contested questions, try giving one the job of finding counter-evidence. *Check:* wrong or unsupported claims found on a fixed set of questions. *Risk:* more time.

### Measure before changing defaults
- Jarvis already records how long each solo or paired job takes (`progress.py`). Token totals last only for the current run (`usage.py`). Add, per job: tokens for each step, time for each step, review outcome, and whether you had to correct it (M).
- Then run about 20 of your real tasks from the same starting points three ways (one agent, review-only, full pair), more than once each. Compare problems found, false alarms, time and tokens. This uses your plan limits, so I did not run it.

## Status of earlier items

| Item | Status now |
|---|---|
| Interrupt by voice; see what you were working on; several agents on the Jarvis folder | Done (voice interrupt not tried) |
| Speakers waiting for each other and pausing while you talk | Landed since the last list (not tried) |
| Background speech answering questions; calling Jarvis hiding what you meant | Fixed |
| A stray "okay" approving something | Mostly fixed; see item 6 |
| Tell you when you're needed | Mac done; phone open (item 3) |
| Music | Partly: play, pause, stop, volume. No next track or other players |
| Thinking music | Replaced by an offer of music |
| Timers, reminders, meeting heads-up | Partly: only while Jarvis runs; no meeting warning |
| Usage and cost by voice | Partly: tokens this run (item 4) |
| Memory and busiest apps | Open |
| Codex deleting inside its folder | Open (items 2 and 5) |
| Crude double clap; names misheard; watcher and git; hand-edited settings | Open (items 10 and 11) |
| Quitting stops agents | Open (item 12) |
| Newest work uncommitted | Fixed (clean checkout) |
| Test gaps | Partly: I ran 36 tests, not the whole set, and did not re-check which parts have none |

**The unmerged `nova` branch** (`jarvis/nova-1a2b6673065`, three commits):
- *Fewer prompts for read-only commands:* the cloud part is already covered on `main` by different code. The `perl` and `$PWD` cases are not.
- *Agents carry on without asking about small things:* not on `main`.
- *Progress from agents out of view, with an off switch:* not on `main`, though `main` now has its own stage updates, and both add a file called `progress.py`, so expect conflicts.

I would copy over the small fixes by hand rather than merge the branch.

## How others do it

Running agents in separate git copies with a review screen and status alerts is now common (vendor roundups, summary only, for example [this comparison](https://traycer.ai/compare/best-parallel-coding-agent-tools)). [Claude Code has a voice mode](https://techcrunch.com/2026/03/03/claude-code-rolls-out-a-voice-mode-capability/) for speaking commands, and a [Cursor user has asked](https://forum.cursor.com/t/voice-first-agent-supervision/163243) for voice supervision of several agents, much of which Jarvis already does. From searches only, I found no single product combining Claude and Codex, voice control and phone alerts; that is not proof none exists.
