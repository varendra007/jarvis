"""New project folders, finding existing ones by the name you say, and where Jarvis won't go.

The limits here apply to spoken requests, where a folder is picked by name. Typed commands such as
/workspace add are explicit, and are not limited.
"""

import difflib
import os
import re
from pathlib import Path

from .conductor import Refusal
from .workspaces import GitError, git, key, repository

DEFAULT = "~/Projects"
SOURCE = Path(__file__).resolve().parent.parent  # Jarvis's own code: a project only when Jarvis itself is worked on.
# Whole folders that hold too much that is personal. Folders inside them are fine.
PERSONAL = {"desktop", "documents", "downloads", "movies", "music", "pictures", "public"}
SYSTEM = ("/applications", "/library", "/system", "/bin", "/etc", "/private/etc", "/sbin", "/usr", "/opt")
NOT_PROJECTS = {"node_modules", "venv", "env", "build", "dist", "target", "vendor", "__pycache__", "library",
                "applications"}
SEARCH_LIMIT = 5000  # Folders looked at, so that one huge tree cannot stall Jarvis.


def parts(path):
    """Compared without case, as the Mac's file system does."""
    return tuple(part.casefold() for part in Path(path).parts)


def inside(path, folder):
    return parts(path)[:len(parts(folder))] == parts(folder)


def private(path):
    """Why nothing may be searched or created here on a spoken request, or ""."""
    path = Path(path).resolve()
    home = Path.home().resolve()
    if parts(path) == parts(home):
        return ""
    if inside(home, path):
        return "it contains your whole home folder"
    if inside(path, home):
        below = parts(path)[len(parts(home)):]
        if below[0] == "library" or any(part.startswith(".") for part in below):
            return "it holds app data, keys or settings"
    elif any(inside(path, folder) for folder in SYSTEM) or parts(path) == ("/", "volumes"):
        return "it is a system folder"
    return ""


def too_much(path):
    """Why an agent may not be given this whole folder on a spoken request, or ""."""
    path = Path(path).resolve()
    home = Path.home().resolve()
    if parts(path) == parts(home):
        return "it is your whole home folder"
    if parts(path.parent) == parts(home) and path.name.casefold() in PERSONAL:
        return f"all of {path.name} is too much to hand over; name a folder inside it"
    return private(path)


def allow(session, path):
    """Refuse a folder that was not registered or launched by you and is too much to hand over."""
    path = Path(path).resolve()
    chosen = [session.args.cwd, *(Path(entry["path"]) for entry in session.workspaces.all().values())]
    if any(parts(path) == parts(folder) for folder in chosen):
        return
    if any(inside(path, folder) and not too_much(folder) for folder in chosen):
        return
    if inside(path, session.home / "worktrees"):
        return
    reason = too_much(path)
    if reason:
        raise Refusal(f"I won't open {path} from a spoken request: {reason}. If you really want it, "
                      f"type /workspace add <name> {path}")


# Settings ----------------------------------------------------------------------

def setting(session, name):
    found = session.mode_settings().get(name)
    return found if found else session.config.read("config.json", {}).get(name)


def configured(value):
    path = Path(value).expanduser()
    return path if path.is_absolute() else Path.home() / path


def default_folder(session):
    """Where a new project goes when you don't say."""
    return configured(setting(session, "projects_folder") or DEFAULT)


def in_work_folder(session):
    """The projects in the work folder: each folder directly inside it, put there by you or by Jarvis."""
    root = default_folder(session)
    if private(root):
        return []
    own = session.vault_folder().resolve()  # Jarvis's memory lives here too, and is nobody's project.
    return [path for path in (child.resolve() for child in children(root)) if path != own and not too_much(path)]


def from_source(session):
    """Whether Jarvis was started from its own code, as Jarvis Wake does."""
    return session.args.cwd == SOURCE


def base(session):
    """The folder a relative path starts from."""
    return default_folder(session) if from_source(session) else session.args.cwd


def set_default_folder(session, value):
    path = configured(value).resolve()
    reason = private(path)
    if reason or (path.exists() and not path.is_dir()):
        raise Refusal(f"New projects can't go in {path}: {reason or 'it is a file'}.")
    config = session.config.read("config.json", {})
    own = config.get("modes", {}).get(session.mode, {})
    target = own if "projects_folder" in own else config
    target["projects_folder"] = str(path)
    session.config.write("config.json", config)
    return path


def search_roots(session):
    """Folders whose contents are searched: the projects folder, any you list, and the folders your
    registered projects sit in."""
    listed = setting(session, "search_folders")
    roots = [default_folder(session)]
    roots += [configured(value) for value in (listed if isinstance(listed, list) else [])]
    for entry in session.workspaces.all().values():
        parent = Path(entry["path"]).parent
        if not too_much(parent):
            roots.append(parent)
    return [root for root in roots if root.is_dir() and not private(root)]


# Finding ------------------------------------------------------------------------

def children(folder):
    try:
        with os.scandir(folder) as entries:
            return sorted(Path(entry.path) for entry in entries
                          if not entry.name.startswith(".") and entry.name.casefold() not in NOT_PROJECTS
                          and entry.is_dir())
    except OSError:
        return []


def candidates(session):
    """Folder names only: two levels under each search folder, and the top of your home folder."""
    seen, found = set(), []

    def add(path):
        try:
            status = path.stat()
        except OSError:
            return
        if (status.st_dev, status.st_ino) not in seen and not private(path):
            seen.add((status.st_dev, status.st_ino))
            found.append(path)

    home = Path.home()
    for root in search_roots(session):
        add(root)
        for child in children(root):
            add(child)
            # A repository's subfolders are not projects, and personal folders are not opened.
            if (len(found) < SEARCH_LIMIT and not child.is_symlink() and not (child / ".git").exists()
                    and child.name.casefold() not in PERSONAL):
                for grandchild in children(child):
                    add(grandchild)
    for child in children(home):  # Their names only.
        add(child)
    return found


def bare(name):
    """"My billing project" is the folder called billing."""
    return re.sub(r"^(?:my|the)\s+|\s+(?:folder|project|repo|repository)$", "", name.strip(), flags=re.I)


def matching(name, folders):
    """(folders with exactly this name, otherwise the closest few)."""
    wanted = key(name)
    exact = [folder for folder in folders if key(folder.name) == wanted]
    if not exact:
        wanted = key(bare(name)) or wanted
        exact = [folder for folder in folders if key(folder.name) == wanted]
    if exact:
        return exact, []
    names = {key(folder.name) for folder in folders if key(folder.name)}
    close = set(difflib.get_close_matches(wanted, names, n=6, cutoff=0.75))
    close |= {other for other in names if len(wanted) > 2 and len(other) > 2 and (wanted in other or other in wanted)}
    return [], [folder for folder in folders if key(folder.name) in close][:6]


def listing(folders):
    return "\n".join(str(folder) for folder in folders)


def find(session, name):
    """Register the folder with this spoken name, or say what has to be asked."""
    if not key(name):
        raise Refusal("Say the folder's name.")
    known = session.workspaces.find(name) or session.workspaces.find(bare(name))
    if known and known[1].is_dir():
        return f"{known[0]} is already registered: {known[1]}"
    exact, close = matching(name, candidates(session))
    if len(exact) == 1:
        reason = too_much(exact[0])
        if reason:
            raise Refusal(f"I found {exact[0]}, but won't register it: {reason}.")
        label = exact[0].name
        session.workspaces.add(label, exact[0])
        session.log("System", f"Workspace {label} added: {exact[0]}")
        return f"Found and registered {label}: {exact[0]}"
    if exact:
        return (f"Several folders are called {name}:\n{listing(exact)}\n"
                "Ask the user which one they mean, then call add_workspace with its path.")
    if close:
        return (f"No folder is called {name}. The closest are:\n{listing(close)}\n"
                "Ask the user whether they meant one of these, then call add_workspace with its path.")
    where = ", ".join(str(root) for root in search_roots(session)) or "no search folders yet"
    return (f"No folder called {name} in {where}, or at the top of the home folder. Ask the user where it is, "
            "then call add_workspace with its path. Only create it if they want something new.")


# Creating ------------------------------------------------------------------------

def folder_name(name):
    name = " ".join(str(name).split())
    if "/" in name or "\\" in name or name.startswith("."):
        raise Refusal("Give just the project's name; say where it goes separately.")
    slug = re.sub(r"[^a-z0-9._-]+", "-", name.lower().replace("'", "").replace("’", "")).strip("-._")
    if not key(slug) or len(slug) > 80:
        raise Refusal("That project name won't work as a folder name. Choose a short one in English letters.")
    return slug


def parent_folder(session, location):
    """The existing folder a new project goes into."""
    if not location.strip():
        parent = default_folder(session)
    else:
        known = session.workspaces.find(location)
        parent = known[1] if known else configured(location.strip())
        if not parent.is_dir():
            raise Refusal(f"There is no folder at {parent}. Give an existing folder for the new project to go in.")
    reason = private(parent)
    if reason:
        raise Refusal(f"I won't create a project in {parent}: {reason}.")
    nearest = next(folder for folder in (parent, *parent.parents) if folder.exists())
    checkout = repository(nearest) if nearest.is_dir() else None
    # A home folder kept in git (dotfiles) does not make everything under it one project.
    if checkout and not inside(Path.home().resolve(), checkout):
        raise Refusal(f"{parent} is inside the git repository {checkout}. Choose a folder outside it, "
                      "or ask an agent working there to add the new part.")
    return parent


def vacant(folder):
    """True when nothing would be overwritten or reused."""
    if folder.is_symlink():
        return False
    if not folder.exists():
        return True
    return folder.is_dir() and not any(folder.iterdir())


def create(session, name, *, location="", starting_agent=False):
    """Make an empty project folder and register it. Returns (workspace name, folder)."""
    slug = folder_name(name)
    try:
        folder = parent_folder(session, location).resolve() / slug
        known = session.workspaces.find(slug)
        if known and known[1].is_dir() and parts(known[1].resolve()) != parts(folder):
            raise Refusal(f"There is already a workspace called {known[0]} at {known[1]}. "
                          "Work on that one, or choose another name.")
        if not vacant(folder):
            raise Refusal(f"{folder} already exists and isn't empty, so I left it alone. "
                          "Say to work on it, or choose another name.")
        if starting_agent:  # Find out before making a folder that would be left without an agent.
            session.conductor.check_capacity()
            writer = session.conductor.writer_in(folder)
            if writer:
                raise Refusal(f"{writer.label} is already working in {writer.cwd}, which would contain the "
                              "new project. Stop it first, or put the project somewhere else.")
        folder.mkdir(parents=True, exist_ok=True)
        session.workspaces.add(slug, folder)
        try:  # Its own history from the start, apart from every other project's.
            git(folder, "init", "--quiet", "--initial-branch=main")
        except GitError as error:
            session.log("System", f"{slug} has no git history: {error}")
    except (OSError, ValueError) as error:
        raise Refusal(f"I couldn't create the project: {error}") from error
    session.log("System", f"New project {slug}: {folder}")
    return slug, folder
