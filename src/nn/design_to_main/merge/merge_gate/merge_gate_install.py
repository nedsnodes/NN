"""Set up the merge gate on ned-box: the Unix user nn-merge-gate, its clones and tools, its launcher and the sudoers
rule that lets agents run only that launcher as it.

Usage (stdlib only, run as root from a checkout of main, so the launcher installed is main's):
    sudo python3 -I ~/NN/src/nn/design_to_main/merge/merge_gate/merge_gate_install.py [--dry-run]

It does each step that isn't done yet (a rerun with everything in place changes nothing):
  1. Creates nn-merge-gate (own group, home 700, locked password, no sudo).
  2. Copies the caller's uv, claude and agy binaries into its ~/.local/bin (the caller's home is 750, so it can't run
     them in place).
  3. Clones nedsnodes/NN (public) into its home.
  4. Installs merge_gate_launch.py, root-owned, as /usr/local/bin/nn-merge-gate.
  5. Writes /etc/sudoers.d/nn-merge-gate (0440, checked with visudo -cf first; a rejected rule installs nothing):
     the caller may run only that launcher as nn-merge-gate, with no password, and nn-merge-gate may run commands as
     nn-merge-test, which gives it nothing: that user holds no key, login or sudo rule.
  6. Makes a folder in MERGE_GATE_SHARED_FOLDER for each of MERGE_GATE_SHARED_LOGS, the gate's logs, which everyone can
     read and only the gate can write (NN GitHub Accounts and Tokens__hld), and links to it from the path in the gate's
     home where the tools write.
  7. Creates nn-merge-test (own group, home 700, locked password, no sudo), with its own copy of uv. The combined test
     runs a PR's code as this user, who can't read the gate's keys (merge__HLD §2.5).
  8. Writes /etc/security/limits.d/nn-merge-test.conf (0644), by which all that sudo starts as nn-merge-test has nice -10.
     The merge gate's tests have a time limit and hold up every merge, so they go before the agents' programs.
  9. Writes /etc/nn/installation_settings.json (root's, 0640, readable by nn-merge-gate) if it is missing, with only NN in it.
     It says which companies besides Anthropic may read which repo, so it stays outside every repo: it names private projects.
     A file that is there is never changed, because it holds decisions made on this computer.
It doesn't handle the gate Apps' keys (nn-merge and nn-review1, each a .pem and a .json, mode 600). The gate's copies are
in its ~/.config/nedsnodes/github-apps, with backups in its ~/.local/share/nn-merge-gate/key-backup and in
/root/nn-app-keys.

The gate's claude sign-in is its own, never a copied credentials file (that would share a refresh token with every
agent on the box). Without it no PR can be reviewed. Only the user makes it. An agent starts this in tmux on ned-box:
    sudo -n -H -u nn-merge-gate /home/nn-merge-gate/.local/bin/claude auth login
The user attaches, opens its URL in a browser signed in to the gate's Claude account and pastes the code back. claude
writes ~/.claude/.credentials.json (600, owned by nn-merge-gate) and refreshes it. The gate's account is not the agents'
(since 2026-12-22). Reviews are shallower on some accounts, so after signing the gate in to another one, replay past PRs
with known bugs through review_replay --effort high before trusting its approvals.

Stdout is one JSON object; changed says whether anything was (or, with --dry-run, would be) written. Exit 0 on
success (output_state done, or planned with --dry-run), 2 on error.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import pwd
import shlex
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path

MERGE_GATE_USER = "nn-merge-gate"
MERGE_TEST_USER = "nn-merge-test"
MERGE_GATE_LAUNCHER_PATH = Path("/usr/local/bin/nn-merge-gate")
MERGE_GATE_SUDOERS_PATH = Path("/etc/sudoers.d/nn-merge-gate")
MERGE_TEST_LIMITS_PATH = Path("/etc/security/limits.d/nn-merge-test.conf")
MERGE_TEST_LIMITS_TEXT = f"# Written by merge_gate_install (NN): the merge gate's tests go before the agents' programs.\n{MERGE_TEST_USER} - priority -10\n"
INSTALLATION_SETTINGS_PATH = Path("/etc/nn/installation_settings.json")
FIRST_INSTALLATION_SETTINGS = {"repos": {"nedsnodes/NN": {"companies": ["openai", "google"]}}}
MERGE_GATE_SHARED_FOLDER = Path("/var/lib/nn-merge-gate")
# Folder in MERGE_GATE_SHARED_FOLDER: the path in the gate's home where the tools, run as the gate, write these logs.
MERGE_GATE_SHARED_LOGS = {
    "code-review": Path(".local/state/nn-agents/code-review"),
    "merge": Path(".local/state/NN_logs/design_to_main/merge"),
    "unusual_events": Path(".local/state/NN_logs/tools/unusual_events"),
}
MERGE_GATE_REPO_URL = "https://github.com/nedsnodes/NN.git"
MERGE_GATE_BINARIES = ("uv", "claude", "agy")
MERGE_GATE_INSTALL_STEP_TIMEOUT_S = 600

Runner = Callable[..., subprocess.CompletedProcess]


class MergeGateInstallError(Exception):
    """A step failed; the message says what to do."""


def build_merge_gate_sudoers_text(caller: str, launcher: Path = MERGE_GATE_LAUNCHER_PATH) -> str:
    return (
        f"# Written by merge_gate_install (NN). {caller} may run only the merge gate's launcher as {MERGE_GATE_USER}.\n"
        f"{caller} ALL=({MERGE_GATE_USER}) NOPASSWD: {launcher}\n"
        f"# The combined test runs a pull request's code as {MERGE_TEST_USER}, which holds nothing.\n"
        f"{MERGE_GATE_USER} ALL=({MERGE_TEST_USER}) NOPASSWD: ALL\n"
    )


def hash_merge_gate_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def is_merge_gate_file_same(source: Path, target: Path) -> bool:
    return target.is_file() and hash_merge_gate_file(source) == hash_merge_gate_file(target)


def is_unix_user_present(user: str) -> bool:
    try:
        pwd.getpwnam(user)
    except KeyError:
        return False
    return True


class MergeGateInstaller:
    """Runs (or, with dry_run, only lists) each step not yet done; done holds what was done or planned."""

    def __init__(
        self,
        caller: str,
        dry_run: bool,
        runner: Runner = subprocess.run,
        *,
        caller_home: Path | None = None,
        gate_home: Path = Path("/home") / MERGE_GATE_USER,
        launcher_path: Path = MERGE_GATE_LAUNCHER_PATH,
        sudoers_path: Path = MERGE_GATE_SUDOERS_PATH,
        limits_path: Path = MERGE_TEST_LIMITS_PATH,
        installation_settings_path: Path = INSTALLATION_SETTINGS_PATH,
        shared_folder: Path = MERGE_GATE_SHARED_FOLDER,
        test_home: Path = Path("/home") / MERGE_TEST_USER,
        is_user_present: Callable[[str], bool] = is_unix_user_present,
    ) -> None:
        self.caller = caller
        self.caller_home = caller_home or Path(pwd.getpwnam(caller).pw_dir)
        self.gate_home = gate_home
        self.launcher_path = launcher_path
        self.sudoers_path = sudoers_path
        self.limits_path = limits_path
        self.installation_settings_path = installation_settings_path
        self.shared_folder = shared_folder
        self.test_home = test_home
        self.is_user_present = is_user_present
        self.dry_run = dry_run
        self.runner = runner
        self.launcher_source = Path(__file__).resolve().with_name("merge_gate_launch.py")
        self.done: list[str] = []

    def run(self, cmd: list[str], what: str, as_user: str | None = None) -> None:
        if as_user:
            cmd = ["runuser", "-u", as_user, "--", *cmd]
        if self.dry_run:
            self.done.append(what)  # with --dry-run, done lists the planned steps
            return
        try:
            completed = self.runner(cmd, capture_output=True, text=True, timeout=MERGE_GATE_INSTALL_STEP_TIMEOUT_S, check=False)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise MergeGateInstallError(f"couldn't {what}: {type(exc).__name__}: {exc}") from None
        if completed.returncode != 0:
            detail = (completed.stderr or completed.stdout or "").strip().splitlines()
            raise MergeGateInstallError(f"couldn't {what} (exit {completed.returncode}: {detail[-1] if detail else 'no message'})")
        self.done.append(what)  # only once it succeeded, so a failed run never reports its failing step as done

    def copy_file(self, source: Path, target: Path, owner: str, mode: str) -> None:
        if not is_merge_gate_file_same(source, target):
            self.run(["install", "-o", owner, "-g", owner, "-m", mode, str(source), str(target)], f"copy {source.name} to {target.parent}")

    def install(self) -> None:
        self.install_user(MERGE_GATE_USER, self.gate_home, MERGE_GATE_BINARIES)
        self.install_user(MERGE_TEST_USER, self.test_home, ("uv",))
        clone = self.gate_home / "NN"
        if not (clone / ".git").exists():
            self.run(["git", "clone", "--quiet", MERGE_GATE_REPO_URL, str(clone)], f"clone {MERGE_GATE_REPO_URL} into {clone}", as_user=MERGE_GATE_USER)
        self.copy_file(self.launcher_source, self.launcher_path, "root", "755")
        self.install_sudoers()
        self.install_limits()
        self.install_installation_settings()
        for name, path_in_home in MERGE_GATE_SHARED_LOGS.items():
            self.share_logs(self.shared_folder / name, self.gate_home / path_in_home)

    def install_user(self, user: str, home: Path, binaries: tuple[str, ...]) -> None:
        if not self.is_user_present(user):
            self.run(["useradd", "--create-home", "--user-group", "--shell", "/bin/bash", user], f"create the user {user}")
            self.run(["passwd", "--lock", user], f"lock {user}'s password")
        if not home.is_dir() or home.stat().st_mode & 0o777 != 0o700:
            self.run(["chmod", "700", str(home)], f"make {home} private (700)")
        if not (home / ".local" / "bin").is_dir():
            self.run(["mkdir", "-p", str(home / ".local" / "bin")], f"make {user}'s ~/.local/bin", as_user=user)
        for name in binaries:
            source = shutil.which(name, path=f"{self.caller_home}/.local/bin")
            if source is None:
                raise MergeGateInstallError(f"{self.caller} has no {name} in ~/.local/bin to copy; install it for {user} by hand")
            self.copy_file(Path(source).resolve(), home / ".local" / "bin" / name, user, "755")

    def share_logs(self, folder: Path, link: Path) -> None:
        if not folder.is_dir():
            self.run(["install", "-d", "-o", MERGE_GATE_USER, "-g", MERGE_GATE_USER, "-m", "755", str(folder)], f"make {folder} (755)")
        if link.is_symlink():
            return
        if link.exists():
            raise MergeGateInstallError(f"{link} is in the way of the link to {folder}: move what it holds into {folder}, delete it, and run this again")
        self.run(["mkdir", "-p", str(link.parent)], f"make {link.parent}", as_user=MERGE_GATE_USER)
        self.run(["ln", "-s", str(folder), str(link)], f"link {link} to {folder}", as_user=MERGE_GATE_USER)

    def install_sudoers(self) -> None:
        text = build_merge_gate_sudoers_text(self.caller, self.launcher_path)
        if self.sudoers_path.is_file() and self.sudoers_path.read_text(encoding="utf-8") == text:
            return
        what = f"write {self.sudoers_path} (0440) after visudo -cf passes"
        if self.dry_run:
            self.done.append(what)
            return
        with tempfile.NamedTemporaryFile("w", prefix=f"{MERGE_GATE_USER}.", dir=self.sudoers_path.parent, delete=False) as tmp:
            tmp.write(text)
        staged = Path(tmp.name)
        try:
            os.chmod(staged, 0o440)
            try:
                checked = self.runner(["visudo", "-cf", str(staged)], capture_output=True, text=True, timeout=60, check=False)
            except (OSError, subprocess.TimeoutExpired) as exc:
                raise MergeGateInstallError(f"couldn't run visudo -cf: {type(exc).__name__}; nothing was installed") from None
            if checked.returncode != 0:
                raise MergeGateInstallError(f"visudo rejected the sudoers rule ({checked.stdout.strip() or checked.stderr.strip()}); nothing was installed")
            os.replace(staged, self.sudoers_path)
        finally:
            staged.unlink(missing_ok=True)
        self.done.append(what)

    def install_limits(self) -> None:
        if self.limits_path.is_file() and self.limits_path.read_text(encoding="utf-8") == MERGE_TEST_LIMITS_TEXT:
            return
        if not self.dry_run:
            self.limits_path.write_text(MERGE_TEST_LIMITS_TEXT, encoding="utf-8")
            self.limits_path.chmod(0o644)
        self.done.append(f"write {self.limits_path}, which gives {MERGE_TEST_USER}'s programs nice -10")

    def install_installation_settings(self) -> None:
        path = self.installation_settings_path
        if path.exists():
            return
        if not path.parent.is_dir():
            self.run(["install", "-d", "-o", "root", "-g", "root", "-m", "755", str(path.parent)], f"make {path.parent} (755)")
        with tempfile.NamedTemporaryFile("w", encoding="utf-8") as first:
            json.dump(FIRST_INSTALLATION_SETTINGS, first, indent=2)
            first.write("\n")
            first.flush()
            command = ["install", "-o", "root", "-g", MERGE_GATE_USER, "-m", "640", first.name, str(path)]
            self.run(command, f"write {path} (640) with only NN in it")


def run_merge_gate_install_cli(argv: list[str] | None = None, runner: Runner = subprocess.run) -> int:
    parser = argparse.ArgumentParser(
        prog="merge_gate_install",
        allow_abbrev=False,
        description="Exit 0 if every step was done or already done (with --dry-run: planned), 2 on error. " + __doc__.split("\n\n")[0],
    )
    parser.add_argument("--dry-run", action="store_true", help="list the steps; change nothing")
    args = parser.parse_args(argv)
    result: dict[str, object] = {"output_state": "error", "dry_run": args.dry_run, "changed": False, "steps": [], "reasons": []}
    installer: MergeGateInstaller | None = None
    try:
        if os.geteuid() != 0:
            # A dry run too: it reads the gate's private home to see what is already done.
            arguments = shlex.join(sys.argv[1:] if argv is None else argv)
            raise MergeGateInstallError(
                f"run it as root, --dry-run included: sudo python3 -I ~/NN/src/nn/design_to_main/merge/merge_gate/merge_gate_install.py {arguments}".rstrip()
            )
        caller = os.environ.get("SUDO_USER", "")
        if not caller or caller == "root":
            raise MergeGateInstallError("run it through sudo from the agents' user, so SUDO_USER names who may call the launcher")
        installer = MergeGateInstaller(caller, args.dry_run, runner)
        installer.install()
        result["output_state"] = "planned" if args.dry_run else "done"
    except (MergeGateInstallError, OSError, KeyError) as exc:
        result["reasons"] = [str(exc)]
    except Exception as exc:  # noqa: BLE001 - the required top-level catch: JSON error and exit 2
        result["reasons"] = [f"unexpected {type(exc).__name__}: {exc}; check the steps listed before running it again"]
    if installer is not None:
        result["steps"] = installer.done
        result["changed"] = bool(installer.done)
    if result["output_state"] == "error":
        print(f"merge_gate_install: error: {result['reasons'][0]}", file=sys.stderr)
    json.dump(result, sys.stdout, indent=2)
    sys.stdout.write("\n")
    return 0 if result["output_state"] != "error" else 2


if __name__ == "__main__":
    sys.exit(run_merge_gate_install_cli())
