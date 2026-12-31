from __future__ import annotations

import json
import os
import re
import stat
import subprocess
from pathlib import Path

import pytest

from nn.design_to_main.merge.merge_gate import merge_gate_install as install
from nn.design_to_main.merge.merge_gate.merge_gate_install import MergeGateInstaller, MergeGateInstallError, run_merge_gate_install_cli

GATE, TESTER = "nn-merge-gate", "nn-merge-test"
KEY_FOLDER = Path(".config/nedsnodes/github-apps")
# Each link in the gate's home, and the shared folder that it leads to.
LOG_LINKS = {
    Path(".local/state/nn-agents/code-review"): "code-review",
    Path(".local/state/NN_logs/design_to_main/merge"): "merge",
    Path(".local/state/NN_logs/tools/unusual_events"): "unusual_events",
}
FAILURES = (MergeGateInstallError, OSError)
OLD_RULE = "# the old rule\n"


def apply_symbolic_mode(path: Path, change: str) -> int:
    """The mode that chmod gives path for a change such as u=rwX,go-w."""
    result = stat.S_IMODE(path.stat().st_mode)
    for part in change.split(","):
        who, sign, letters = re.fullmatch("([ugoa]*)([+=-])([rwxX]*)", part).groups()
        if "X" in letters and (path.is_dir() or result & 0o111):
            letters += "x"
        bits = sum({"r": 4, "w": 2, "x": 1}[letter] for letter in set(letters) - {"X"})
        classes = "ugo" if not who or "a" in who else who
        for shift in {{"u": 6, "g": 3, "o": 0}[one] for one in classes}:
            kept = result & ~(7 << shift) if sign == "=" else result & ~(bits << shift)
            result = kept if sign == "-" else kept | bits << shift
    return result


class FakeMachine:
    """A machine inside one folder. It is the installer's runner, and does what its commands would do, but as this user.

    owners maps each path to the user who would own it, and groups what install made to its group. before_call, if set, gets each command first, and may raise or
    return a result in its place."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.caller, self.gate, self.test = folder / "caller", folder / "gate", folder / "test"
        self.launcher, self.sudoers = folder / "bin" / "nn-merge-gate", folder / "sudoers.d" / "nn-merge-gate"
        self.limits = folder / "limits.d" / "nn-merge-test.conf"
        self.settings = folder / "etc_nn" / "installation_settings.json"
        self.shared = folder / "shared"
        self.users: set[str] = set()
        self.owners: dict[Path, str] = {}
        self.groups: dict[Path, str] = {}
        self.calls: list[tuple[list[str], dict]] = []
        self.locked: set[str] = set()
        self.visudo_exit = 0
        self.checked_rules: list[str] = []
        self.before_call = None
        for program in ("uv", "claude", "agy"):
            path = self.caller / ".local" / "bin" / program
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(f"#!/bin/sh\necho {program}\n")
            path.chmod(0o755)
        (self.caller / KEY_FOLDER).mkdir(parents=True)
        (self.caller / KEY_FOLDER / "nn-merge.pem").write_text("a fake key")
        self.sudoers.parent.mkdir()
        self.launcher.parent.mkdir()
        self.limits.parent.mkdir()

    def installer(self, dry_run: bool = False) -> MergeGateInstaller:
        return MergeGateInstaller(
            "agentuser",
            dry_run,
            self,
            caller_home=self.caller,
            gate_home=self.gate,
            launcher_path=self.launcher,
            sudoers_path=self.sudoers,
            limits_path=self.limits,
            installation_settings_path=self.settings,
            shared_folder=self.shared,
            test_home=self.test,
            is_user_present=lambda user: user in self.users,
        )

    def __call__(self, cmd, **options):
        cmd = [str(part) for part in cmd]
        self.calls.append((cmd, options))
        if self.before_call and (result := self.before_call(cmd)) is not None:
            return result
        user = "root"
        if cmd[:2] == ["runuser", "-u"]:
            user, cmd = cmd[2], cmd[cmd.index("--") + 1 :]
        error = getattr(self, f"do_{cmd[0]}")(cmd[1:], user)
        return subprocess.CompletedProcess(cmd, 1 if error else 0, "", error or "")

    def do_useradd(self, args, _user):
        name = next(user for user in (GATE, TESTER) if user in args)
        self.users.add(name)
        home = self.gate if name == GATE else self.test
        home.mkdir(exist_ok=True)
        home.chmod(0o755)
        self.owners[home] = name

    def do_passwd(self, args, _user):
        if {"-l", "--lock"} & set(args):
            self.locked.add(args[-1])

    def do_visudo(self, args, _user):
        self.checked_rules.append(Path(args[-1]).read_text())
        return "bad rule" if self.visudo_exit else None

    def do_git(self, args, user):
        assert args[0] == "clone", args
        (Path(args[-1]) / ".git").mkdir(parents=True)
        self.owners[Path(args[-1])] = user

    def do_mkdir(self, args, user):
        for path in (Path(arg) for arg in args if arg.startswith("/")):
            path.mkdir(parents=True, exist_ok=True)
            self.owners.setdefault(path, user)

    def do_chmod(self, args, _user):
        new_mode, top = [arg for arg in args if arg != "-R"]
        for path in [Path(top), *(Path(top).rglob("*") if "-R" in args else [])]:
            path.chmod(int(new_mode, 8) if new_mode.isdigit() else apply_symbolic_mode(path, new_mode))

    def do_ln(self, args, user):
        *options, target, link = args
        letters = set("".join(options)) - {"-"}
        assert "s" in letters <= {"s", "T"}, args
        path = Path(link)
        if "T" not in letters and path.is_dir():  # the real ln then puts the link inside that folder
            path /= Path(target).name
        if os.path.lexists(path):
            return f"ln: failed to create symbolic link '{path}': Already exists"
        path.symlink_to(target)
        self.owners[path] = user

    def do_mv(self, args, _user):
        source, target = Path(args[-2]), Path(args[-1])
        try:
            source.rename(target)
        except OSError as error:
            return f"mv: {error}"
        self.owners[target] = self.owners.pop(source, "root")

    def do_install(self, args, user):
        values = {args[i]: args[i + 1] for i in range(len(args) - 1) if args[i] in ("-m", "-o", "-g")}
        target = Path(args[-1])
        # The umask decides the mode of missing parent folders, as with ned-box's install. GNU's gives them 755.
        if "-d" in args:
            target.mkdir(parents=True, exist_ok=True)
        else:
            if "-D" in args:
                target.parent.mkdir(parents=True, exist_ok=True)
            content = Path(args[-2]).read_bytes()
            target.unlink(missing_ok=True)
            target.write_bytes(content)
        target.chmod(int(values.get("-m", "755"), 8))
        self.owners[target], self.groups[target] = values.get("-o", user), values.get("-g", user)


@pytest.fixture(autouse=True)
def usual_umask():
    """The umask that sudo gives the installer, unless the caller's own is stricter."""
    before = os.umask(0o022)
    yield
    os.umask(before)


@pytest.fixture
def machine(tmp_path):
    return FakeMachine(tmp_path)


def mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def snapshot(folder: Path) -> dict:
    """Every path below folder, with its mode and its content or link target."""
    found = {}
    for path in sorted(folder.rglob("*")):
        content = os.readlink(path) if path.is_symlink() else path.read_bytes() if path.is_file() else None
        found[path.relative_to(folder).as_posix()] = (path.lstat().st_mode, content)
    return found


def assert_installed(machine):
    assert machine.users == machine.locked == {GATE, TESTER}
    assert mode(machine.gate) == mode(machine.test) == 0o700
    for home, programs in ((machine.gate, ["agy", "claude", "uv"]), (machine.test, ["uv"])):
        copies = sorted((home / ".local" / "bin").iterdir())
        assert [copy.name for copy in copies] == programs
        assert all(copy.read_bytes() == (machine.caller / ".local" / "bin" / copy.name).read_bytes() and os.access(copy, os.X_OK) for copy in copies)
    assert (machine.gate / "NN" / ".git").is_dir()
    assert machine.launcher.read_bytes() == Path(install.__file__).with_name("merge_gate_launch.py").read_bytes()
    assert mode(machine.launcher) == 0o755 and machine.owners[machine.launcher] == "root"
    rules = [line for line in machine.sudoers.read_text().splitlines() if line.strip() and not line.startswith("#")]
    assert rules == [f"agentuser ALL=({GATE}) NOPASSWD: {machine.launcher}", f"{GATE} ALL=({TESTER}) NOPASSWD: ALL"]
    assert mode(machine.sudoers) == 0o440 and list(machine.sudoers.parent.iterdir()) == [machine.sudoers]
    limits = [line for line in machine.limits.read_text().splitlines() if line.strip() and not line.startswith("#")]
    assert limits == [f"{TESTER} - priority -10"] and mode(machine.limits) == 0o644 and list(machine.limits.parent.iterdir()) == [machine.limits]
    # It names private projects, so only root and the gate may read it.
    assert json.loads(machine.settings.read_text()) == {"repos": {"nedsnodes/NN": {"companies": ["openai", "google"]}}}
    assert (machine.owners[machine.settings], machine.groups[machine.settings], mode(machine.settings)) == ("root", GATE, 0o640)
    assert machine.owners[machine.settings.parent] == "root" and mode(machine.settings.parent) == 0o755
    assert mode(machine.shared) & 0o055 == 0o055 and not mode(machine.shared) & 0o022
    for link, name in LOG_LINKS.items():
        logs = machine.shared / name
        assert (machine.gate / link).is_symlink() and (machine.gate / link).resolve() == logs.resolve()
        assert machine.owners[logs] == GATE and mode(logs) == 0o755


def test_install_sets_everything_up_and_leaves_the_keys_alone(machine):
    keys_before = snapshot(machine.caller)
    installer = machine.installer()
    installer.install()
    assert installer.done
    assert_installed(machine)
    assert machine.checked_rules == [machine.sudoers.read_text()]
    assert snapshot(machine.caller) == keys_before and not (machine.gate / KEY_FOLDER).exists()


def test_a_second_install_has_no_steps_and_changes_nothing(machine):
    machine.installer().install()
    before = snapshot(machine.folder)
    again = machine.installer()
    again.install()
    assert again.done == [] and snapshot(machine.folder) == before


@pytest.mark.parametrize("changed", ["uv", "claude", "agy", "launcher", "limits"])
def test_a_second_install_replaces_only_what_differs_from_its_source(machine, changed):
    machine.installer().install()
    if changed == "launcher":
        machine.launcher.write_text("# an older launcher\n")
    elif changed == "limits":
        machine.limits.write_text(f"{TESTER} - priority 0\n")
    else:
        (machine.caller / ".local" / "bin" / changed).write_text("#!/bin/sh\necho newer\n")
    again = machine.installer()
    again.install()
    assert len(again.done) == (2 if changed == "uv" else 1)  # both users have a copy of uv
    assert_installed(machine)


@pytest.mark.parametrize("text", ['{"repos": {}}', "{not json", ""])
def test_installation_settings_that_are_there_are_never_changed(machine, text):
    """They say which companies may read a project, so replacing them could give a private one away."""
    machine.settings.parent.mkdir()
    machine.settings.write_text(text)
    machine.settings.chmod(0o600)
    machine.installer().install()
    assert machine.settings.read_text() == text and mode(machine.settings) == 0o600


@pytest.mark.parametrize(("link", "name"), LOG_LINKS.items())
def test_a_folder_where_a_log_link_belongs_is_an_error_and_stays(machine, link, name):
    machine.installer().install()
    path, logs = machine.gate / link, machine.shared / name
    path.unlink()
    path.mkdir()
    (path / "old.jsonl").write_text("an old line\n")
    logs.rmdir()
    before = snapshot(machine.folder)
    for dry_run in (True, False):
        with pytest.raises(FAILURES) as error:
            machine.installer(dry_run).install()
        # The reader must move what the first path holds into the second.
        assert str(path) in str(error.value) and str(logs) in str(error.value)
        if dry_run:
            assert snapshot(machine.folder) == before
    assert logs.is_dir() and snapshot(path) == {"old.jsonl": before[(path / "old.jsonl").relative_to(machine.folder).as_posix()]}


@pytest.mark.parametrize("program", ["uv", "claude", "agy"])
def test_a_program_the_caller_lacks_is_an_error(machine, program):
    (machine.caller / ".local" / "bin" / program).unlink()
    with pytest.raises(FAILURES, match=rf"\b{program}\b"):
        machine.installer().install()


@pytest.mark.parametrize("has_old_rule", [True, False])
@pytest.mark.parametrize("cannot_run", [True, False])
def test_a_sudoers_text_that_visudo_does_not_pass_is_not_installed(machine, has_old_rule, cannot_run):
    if has_old_rule:
        machine.sudoers.write_text(OLD_RULE)
    machine.visudo_exit = 1

    def time_out(cmd):
        if cannot_run and cmd[0] == "visudo":
            raise subprocess.TimeoutExpired(cmd, 60)

    machine.before_call = time_out
    with pytest.raises(FAILURES):
        machine.installer().install()
    assert [path.read_text() for path in machine.sudoers.parent.iterdir()] == ([OLD_RULE] if has_old_rule else [])


def test_a_dry_run_lists_the_steps_of_a_real_run_and_changes_nothing(machine):
    before = snapshot(machine.folder)
    dry, real = machine.installer(dry_run=True), machine.installer()
    dry.install()
    assert dry.done and snapshot(machine.folder) == before
    real.install()
    assert dry.done == real.done


def test_every_command_has_a_time_limit(machine):
    machine.installer().install()
    assert {(cmd[0] == "visudo", options["timeout"]) for cmd, options in machine.calls} == {(True, 60), (False, 600)}


def run_with_failures(tmp_path, failure):
    """Install once for each command it runs, on a new machine each time, and let that command fail.
    Yields the machine, the steps then reported as done, and the steps that a run without failures had done by then."""

    def build(name):
        (tmp_path / name).mkdir()
        return FakeMachine(tmp_path / name)

    def relative(steps, machine):
        return [step.replace(str(machine.folder), "") for step in steps]

    whole = build("whole")
    installer = whole.installer()
    done_before = []
    whole.before_call = lambda _cmd: done_before.append(relative(installer.done, whole))
    installer.install()
    # A step isn't listed before its command has succeeded.
    assert len(done_before) > 3 and done_before[0] == [] and done_before[-1] == relative(installer.done, whole)[:-1]
    for failing, steps_before in enumerate(done_before):
        machine = build(f"fails-{failing}")

        def fail(cmd, machine=machine, failing=failing):
            if len(machine.calls) <= failing:
                return None
            assert len(machine.calls) == failing + 1, f"{cmd} ran after a command failed"
            if failure == "time-out":
                raise subprocess.TimeoutExpired(cmd, 600)
            if failure == "cannot start":
                raise FileNotFoundError(cmd[0])
            return subprocess.CompletedProcess(cmd, 1, "", "it failed")

        machine.before_call = fail
        stopped = machine.installer()
        with pytest.raises(FAILURES):
            stopped.install()
        machine.before_call = None
        yield machine, relative(stopped.done, machine), steps_before


@pytest.mark.parametrize("failure", ["exit 1", "time-out", "cannot start"])
def test_whichever_command_fails_the_run_stops_there_and_lists_only_the_steps_before(tmp_path, failure):
    for _machine, done, steps_before in run_with_failures(tmp_path, failure):
        assert done == steps_before


def run_cli(capsys, argv):
    def runner(cmd, **_options):
        raise AssertionError(f"a test of the command tried to run {cmd}")

    code = run_merge_gate_install_cli(argv, runner=runner)
    captured = capsys.readouterr()
    return code, json.loads(captured.out), captured.err


@pytest.mark.parametrize("argv", [[], ["--dry-run"]])
@pytest.mark.parametrize(("uid", "sudo_user"), [(1000, "agentuser"), (0, None), (0, "root")])
def test_cli_refuses_a_caller_who_is_not_root_through_sudo(capsys, monkeypatch, argv, uid, sudo_user):
    monkeypatch.setattr(os, "geteuid", lambda: uid)
    monkeypatch.delenv("SUDO_USER", raising=False)
    if sudo_user:
        monkeypatch.setenv("SUDO_USER", sudo_user)
    recorder = RecordingInstaller()
    monkeypatch.setattr(install, "MergeGateInstaller", recorder)
    code, output, _ = run_cli(capsys, argv)
    assert recorder.caller is None and recorder.runs == 0
    assert code == 2 and output["output_state"] == "error" and "sudo" in output["reasons"][0].lower()
    if uid:
        assert " ".join(["merge_gate_install.py", *argv]) in output["reasons"][0]
    assert output["changed"] is False and output["steps"] == [] and output["dry_run"] is ("--dry-run" in argv)


@pytest.mark.parametrize("argv", [["--force"], ["agentuser"]])
def test_cli_bad_argument_prints_no_json(capsys, argv):
    with pytest.raises(SystemExit) as exit_info:
        run_merge_gate_install_cli(argv)
    assert exit_info.value.code == 2 and capsys.readouterr().out == ""


class RecordingInstaller:
    """Stands in for MergeGateInstaller, whose real paths the command would use. Counts its runs, or raises error in them."""

    def __init__(self, error: Exception | None = None, steps=("a step",)) -> None:
        self.error, self.steps, self.runs, self.caller = error, steps, 0, None

    def __call__(self, caller, dry_run, *_args, **_kwargs):
        self.caller, self.dry_run, self.done = caller, dry_run, []
        return self

    def install(self):
        self.runs += 1
        self.done.extend(self.steps)
        if self.error:
            raise self.error


@pytest.fixture
def as_root(monkeypatch):
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    monkeypatch.setenv("SUDO_USER", "agentuser")

    def use(recorder):
        monkeypatch.setattr(install, "MergeGateInstaller", recorder)
        return recorder

    return use


@pytest.mark.parametrize("dry_run", [False, True])
@pytest.mark.parametrize("steps", [["a step"], []])
def test_cli_installs_once_and_lists_the_steps(capsys, as_root, steps, dry_run):
    recorder = as_root(RecordingInstaller(steps=steps))
    code, output, _ = run_cli(capsys, ["--dry-run"] if dry_run else [])
    assert recorder.runs == 1 and (recorder.caller, recorder.dry_run) == ("agentuser", dry_run)
    assert code == 0
    assert output == {"output_state": "planned" if dry_run else "done", "dry_run": dry_run, "changed": bool(steps), "steps": steps, "reasons": []}


@pytest.mark.parametrize("error", [MergeGateInstallError("it broke"), OSError("it broke"), ValueError("it broke")])
def test_cli_keeps_the_steps_done_before_a_failure(capsys, as_root, error):
    as_root(RecordingInstaller(error))
    code, output, _ = run_cli(capsys, [])
    assert code == 2 and output["output_state"] == "error" and "it broke" in output["reasons"][0]
    assert output["steps"] == ["a step"] and output["changed"] is True


def test_a_second_run_finishes_the_job_whichever_command_failed_in_the_first(tmp_path):
    for machine, *_ in run_with_failures(tmp_path, "exit 1"):
        failed = machine.calls[-1][0]
        machine.installer().install()
        if failed[0] == "passwd":  # the one thing a second run doesn't notice; a new user has no password anyway
            machine.locked.add(failed[-1])
        assert_installed(machine)
