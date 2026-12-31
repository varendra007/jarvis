"""Workflows: named work of several steps, done one after another by one agent, with inputs you give each time.

A skill says how something is done; a workflow does it. ``{version}`` in a step is replaced by what you gave for it.
A step that fails or that the agent could not do ends the run. The last runs are kept with each workflow."""

import re
import time

from .conductor import Refusal
from .pair import Step
from .toolkit import clip

FILE = "workflows.json"
MOST_STEPS, KEPT_RUNS = 20, 20
FAILED = re.compile(r"^\W*STEP FAILED:\s*(.*)$", re.I | re.M)
INPUT = re.compile(r"\{([a-z][a-z0-9_ ]{0,30})\}")
STEP = """\
This is step {number} of {count} of the user's workflow “{name}”. Do only this step:

{step}

If it cannot be done or its result is not right, end your answer with one line: STEP FAILED: and why."""


class Workflows:
    def __init__(self, session):
        self.session = session
        self.runs = {}  # agent id → {"mode", "name", "steps", "at", "run"}
        self.due = []

    def all(self, mode=""):
        return self.session.memory_for(mode or self.session.mode).read(FILE, [])

    def find(self, name, mode=""):
        wanted = " ".join(str(name).lower().removesuffix("workflow").split())
        everything = self.all(mode)
        found = [flow for flow in everything if flow["name"].lower() == wanted] or [
            flow for flow in everything if wanted and wanted in flow["name"].lower()]
        if len(found) != 1:
            known = ", ".join(flow["name"] for flow in everything) or "none yet"
            raise Refusal(f"There is no one workflow called {name}. Known: {known}.")
        return found[0]

    def save(self, name, steps, workspace=""):
        name = " ".join(str(name).split())[:60]
        steps = [str(step).strip() for step in steps or [] if str(step).strip()]
        if not name or not steps or len(steps) > MOST_STEPS:
            raise Refusal(f"A workflow needs a name and between 1 and {MOST_STEPS} steps.")
        everything = self.all()
        before = next((flow for flow in everything if flow["name"].lower() == name.lower()), {})
        flow = {"name": name, "steps": steps, "workspace": workspace or before.get("workspace", ""), "runs": before.get("runs", [])}
        self.session.memory.write(FILE, [*(item for item in everything if item.get("name") != before.get("name")), flow])
        return flow

    def drop(self, name):
        flow = self.find(name)
        if any(run["name"] == flow["name"] for run in self.runs.values()):
            raise Refusal(f"“{flow['name']}” is running. Stop it first.")
        self.session.memory.write(FILE, [item for item in self.all() if item["name"] != flow["name"]])
        return flow["name"]

    @staticmethod
    def inputs(flow):
        return list(dict.fromkeys(name for step in flow["steps"] for name in INPUT.findall(step)))

    def describe(self, flow):
        needs = self.inputs(flow)
        last = flow["runs"][-1] if flow["runs"] else None
        return (f"{flow['name']}{' in ' + flow['workspace'] if flow['workspace'] else ''}: "
                + " → ".join(clip(step, 90) for step in flow["steps"]) + (f" (needs {', '.join(needs)})" if needs else "")
                + (f". Last run {last['state']} {time.strftime('%d %b %H:%M', time.localtime(last['began']))}" if last else ""))

    def listing(self):
        return "\n".join(map(self.describe, self.all())) or "No workflows yet."

    def shown(self):
        going = {run["name"]: run["at"] + 1 for run in self.runs.values() if run["mode"] == self.session.mode}
        return [{"name": flow["name"], "workspace": flow["workspace"], "steps": flow["steps"], "inputs": self.inputs(flow),
                 "runs": flow["runs"][::-1], "at": going.get(flow["name"], 0)} for flow in self.all()]

    # Running ---------------------------------------------------------------------------

    def start(self, name, values=None, workspace=""):
        flow = self.find(name)
        if any(run["name"] == flow["name"] and run["mode"] == self.session.mode for run in self.runs.values()):
            raise Refusal(f"“{flow['name']}” is running already.")
        values = {str(key).strip().lower(): str(value).strip() for key, value in (values or {}).items()}
        missing = [item for item in self.inputs(flow) if not values.get(item)]
        if missing:
            raise Refusal(f"“{flow['name']}” needs {', '.join(missing)}.")
        steps = [INPUT.sub(lambda found: values[found[1]], step) for step in flow["steps"]]
        directory, place = self.session.conductor.folder(workspace or flow["workspace"])
        run = {"began": time.time(), "ended": 0, "state": "running", "values": values, "note": "", "step": 1}
        going = {"mode": self.session.mode, "name": flow["name"], "steps": steps, "at": 0, "run": run}
        agent = self.session.conductor.spawn(directory, self.prompt(going), workspace=place, pair=False)
        agent.task = self.line(going)
        self.runs[agent.id] = going
        self.keep(going)
        self.session.trail.add("workflow", f"{flow['name']} started", ", ".join(f"{key}: {value}" for key, value in values.items()),
                               "running", agent)
        return agent, flow

    @staticmethod
    def line(going):
        return f"Workflow {going['name']}, step {going['at'] + 1} of {len(going['steps'])}: {clip(going['steps'][going['at']], 160)}"

    def prompt(self, going):
        return Step(STEP.replace("{number}", str(going["at"] + 1)).replace("{count}", str(len(going["steps"]))).replace(
            "{name}", going["name"]).replace("{step}", going["steps"][going["at"]]), shown=self.line(going))

    def keep(self, going):
        memory = self.session.memory_for(going["mode"])
        everything = memory.read(FILE, [])
        for flow in everything:
            if flow["name"] == going["name"]:
                flow["runs"] = [*(run for run in flow["runs"] if run["began"] != going["run"]["began"]), going["run"]][-KEPT_RUNS:]
        memory.write(FILE, everything)

    def follow(self, agent, fresh):
        if agent.id in self.runs:
            self.runs[fresh.id] = self.runs.pop(agent.id)

    def agent_finished(self, agent, failed):
        going = self.runs.get(agent.id)
        if not going:
            return
        report = agent.report or ""
        broke = FAILED.search(report)
        run = going["run"]
        if failed or broke:
            why = clip(broke[1], 200) if broke else f"{agent.label} stopped or failed"
            self.over(agent, going, "failed", f"step {going['at'] + 1}: {why}")
            self.session.schedule.tell(f"The {going['name']} workflow stopped at step {going['at'] + 1} of {len(going['steps'])}: "
                                       f"{why.rstrip('.')}.")
        elif going["at"] + 1 < len(going["steps"]):
            going["at"] += 1
            run["step"] = going["at"] + 1
            self.keep(going)
            self.due.append(agent)
        else:
            self.over(agent, going, "done", clip(report, 300))
            self.session.schedule.tell(f"The {going['name']} workflow is done, all {len(going['steps'])} steps.")

    def over(self, agent, going, state, note):
        self.runs.pop(agent.id, None)
        going["run"].update(ended=time.time(), state=state, note=note)
        self.keep(going)
        self.session.trail.add("workflow", f"{going['name']} {state}", note, state, agent)

    def update(self):
        for agent in [agent for agent in self.due if not agent.busy]:
            self.due.remove(agent)
            going = self.runs.get(agent.id)
            if going and self.session.fleet.get(agent.id) is agent and agent.ready:
                agent.task = self.line(going)
                self.session.dispatch(agent, self.prompt(going))
        for key, going in list(self.runs.items()):
            agent = self.session.fleet.get(key)
            if not agent:  # It was closed.
                self.runs.pop(key)
                going["run"].update(ended=time.time(), state="stopped", note="its agent was closed")
                self.keep(going)

    def restore(self):
        """What was running when Jarvis last ended did not go on."""
        for flow in (everything := self.all()):
            for run in flow["runs"]:
                if run["state"] == "running":
                    run.update(state="stopped", ended=run["began"], note="Jarvis was closed")
        if everything:
            self.session.memory.write(FILE, everything)
