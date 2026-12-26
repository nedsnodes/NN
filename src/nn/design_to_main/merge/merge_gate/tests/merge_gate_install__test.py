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
KEYS = ["nn-merge.pem", "nn-merge.json", "nn-review1.pem", "nn-review1.json"]
KEY_TEXT = "fake-key-text-93c1"
KEY_FOLDER = Path(".config/nedsnodes/github-apps")
LOGS_IN_HOME = Path(".local/state/nn-agents/code-review")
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

    owners maps each path to the user who would own it. before_call, if set, gets each command first, and may raise or
    return a result in its place."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.caller, self.gate, self.test = folder / "caller", folder / "gate", folder / "test"
        self.launcher, self.sudoers = folder / "bin" / "nn-merge-gate", folder / "sudoers.d" / "nn-merge-gate"
        self.root_keys, self.logs = folder / "root-keys", folder / "shared" / "code-review"
        self.users: set[str] = set()
        self.owners: dict[Path, str] = {}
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
        for name in KEYS:
            (self.caller / KEY_FOLDER / name).write_text(f"{KEY_TEXT} {name}")
        self.sudoers.parent.mkdir()
        self.launcher.parent.mkdir()

    def installer(self, dry_run: bool = False) -> MergeGateInstaller:
        return MergeGateInstaller(
            "agentuser",
            dry_run,
            self,
            caller_home=self.caller,
            gate_home=self.gate,
            launcher_path=self.launcher,
            sudoers_path=self.sudoers,
            root_key_backup_folder=self.root_keys,
            review_log_folder=self.logs,
            test_home=self.test,
            is_user_present=lambda user: user in self.users,
        )

    def key_copies(self) -> list[Path]:
        return [self.gate / KEY_FOLDER, self.gate / ".local/share/nn-merge-gate/key-backup", self.root_keys]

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
        target, link = args[-2:]
        Path(link).symlink_to(target)
        self.owners[Path(link)] = user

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
        if "-d" in args:
            target.mkdir(parents=True, exist_ok=True)
        else:
            if "-D" in args:
                target.parent.mkdir(parents=True, exist_ok=True)
            content = Path(args[-2]).read_bytes()
            target.unlink(missing_ok=True)
            target.write_bytes(content)
        target.chmod(int(values.get("-m", "755"), 8))
        self.owners[target] = values.get("-o", user)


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
    assert (machine.gate / "NN" / ".git").is_dir() and (machine.gate / "nn-gdocs" / ".git").is_dir()
    assert machine.launcher.read_bytes() == Path(install.__file__).with_name("merge_gate_launch.py").read_bytes()
    assert mode(machine.launcher) == 0o755 and machine.owners[machine.launcher] == "root"
    rules = [line for line in machine.sudoers.read_text().splitlines() if line.strip() and not line.startswith("#")]
    assert rules == [f"agentuser ALL=({GATE}) NOPASSWD: {machine.launcher}", f"{GATE} ALL=({TESTER}) NOPASSWD: ALL"]
    assert mode(machine.sudoers) == 0o440 and list(machine.sudoers.parent.iterdir()) == [machine.sudoers]
    assert (machine.gate / LOGS_IN_HOME).resolve() == machine.logs.resolve()
    assert machine.owners[machine.logs] == GATE and mode(machine.logs) == 0o755


def test_install_sets_everything_up_and_leaves_the_keys_alone(machine):
    keys_before = snapshot(machine.caller)
    installer = machine.installer()
    installer.install()
    assert installer.done
    assert_installed(machine)
    assert machine.checked_rules == [machine.sudoers.read_text()]
    assert snapshot(machine.caller) == keys_before and not any(folder.exists() for folder in machine.key_copies())


def test_a_second_install_has_no_steps_and_changes_nothing(machine):
    machine.installer().install()
    before = snapshot(machine.folder)
    again = machine.installer()
    again.install()
    assert again.done == [] and snapshot(machine.folder) == before


@pytest.mark.parametrize("changed", ["uv", "claude", "agy", "launcher"])
def test_a_second_install_replaces_only_what_differs_from_its_source(machine, changed):
    machine.installer().install()
    if changed == "launcher":
        machine.launcher.write_text("# an older launcher\n")
    else:
        (machine.caller / ".local" / "bin" / changed).write_text("#!/bin/sh\necho newer\n")
    again = machine.installer()
    again.install()
    assert len(again.done) == (2 if changed == "uv" else 1)  # both users have a copy of uv
    assert_installed(machine)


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


def test_review_logs_already_in_the_gates_home_move_to_the_shared_folder(machine):
    machine.installer().install()
    (machine.gate / LOGS_IN_HOME).unlink()
    machine.logs.rmdir()
    (machine.gate / LOGS_IN_HOME).mkdir()
    (machine.gate / LOGS_IN_HOME / "reviews.jsonl").write_text("old\n")
    (machine.gate / LOGS_IN_HOME / "reviews.jsonl").chmod(0o600)
    machine.installer().install()
    assert mode(machine.logs / "reviews.jsonl") & 0o066 == 0o044  # all can read it, and only its owner can write
    with (machine.gate / LOGS_IN_HOME / "reviews.jsonl").open("a") as log:
        log.write("new\n")
    assert (machine.logs / "reviews.jsonl").read_text() == "old\nnew\n"
    assert_installed(machine)


def test_review_logs_in_both_places_are_an_error_and_none_is_lost(machine):
    machine.installer().install()
    (machine.gate / LOGS_IN_HOME).unlink()
    (machine.gate / LOGS_IN_HOME).mkdir()
    for folder, text in ((machine.gate / LOGS_IN_HOME, "private"), (machine.logs, "shared")):
        (folder / "reviews.jsonl").write_text(text)
    with pytest.raises(FAILURES):
        machine.installer().install()
    assert (machine.gate / LOGS_IN_HOME / "reviews.jsonl").read_text() == "private"
    assert (machine.logs / "reviews.jsonl").read_text() == "shared"


@pytest.mark.parametrize("jobs", [["install"], ["install", "copy_keys"], ["install", "copy_keys", "remove_original_keys"]])
def test_a_dry_run_lists_the_steps_of_a_real_run_and_changes_nothing(machine, jobs):
    for job in jobs[:-1]:
        getattr(machine.installer(), job)()
    before = snapshot(machine.folder)
    dry, real = machine.installer(dry_run=True), machine.installer()
    getattr(dry, jobs[-1])()
    assert dry.done and snapshot(machine.folder) == before
    getattr(real, jobs[-1])()
    assert dry.done == real.done


def test_every_command_has_a_time_limit(machine):
    machine.installer().install()
    machine.installer().copy_keys()
    assert {(cmd[0] == "visudo", options["timeout"]) for cmd, options in machine.calls} == {(True, 60), (False, 600)}


def run_with_failures(tmp_path, job, failure):
    """Run job once for each command it runs, on a new machine each time, and let that command fail.
    Yields the machine, the steps then reported as done, and the steps that a run without failures had done by then."""

    def build(name):
        (tmp_path / name).mkdir()
        machine = FakeMachine(tmp_path / name)
        if job == "copy_keys":
            machine.installer().install()
            machine.calls.clear()
        if job == "install":  # with old review logs, so that moving them is one of the steps
            (machine.gate / LOGS_IN_HOME).mkdir(parents=True)
            machine.owners[machine.gate / LOGS_IN_HOME] = GATE
            (machine.gate / LOGS_IN_HOME / "reviews.jsonl").write_text("old\n")
            (machine.gate / LOGS_IN_HOME / "reviews.jsonl").chmod(0o600)
        return machine

    def relative(steps, machine):
        return [step.replace(str(machine.folder), "") for step in steps]

    whole = build("whole")
    installer = whole.installer()
    done_before = []
    whole.before_call = lambda _cmd: done_before.append(relative(installer.done, whole))
    getattr(installer, job)()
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
            getattr(stopped, job)()
        machine.before_call = None
        yield machine, relative(stopped.done, machine), steps_before


@pytest.mark.parametrize("job", ["install", "copy_keys"])
@pytest.mark.parametrize("failure", ["exit 1", "time-out", "cannot start"])
def test_whichever_command_fails_the_run_stops_there_and_lists_only_the_steps_before(tmp_path, job, failure):
    for _machine, done, steps_before in run_with_failures(tmp_path, job, failure):
        assert done == steps_before


def assert_keys_copied(machine):
    for folder in machine.key_copies():
        owner = "root" if folder == machine.root_keys else GATE
        assert mode(folder) == 0o700 and machine.owners[folder] == owner
        assert sorted(path.name for path in folder.iterdir()) == sorted(KEYS)
        for name in KEYS:
            assert (folder / name).read_text() == f"{KEY_TEXT} {name}"
            assert mode(folder / name) == 0o600 and machine.owners[folder / name] == owner
    assert all((machine.caller / KEY_FOLDER / name).read_text() == f"{KEY_TEXT} {name}" for name in KEYS)


@pytest.fixture
def installed(machine):
    machine.installer().install()
    return machine


@pytest.fixture
def copied(installed):
    installed.installer().copy_keys()
    return installed


def test_copy_keys_makes_three_private_copies_and_a_second_run_has_no_steps(installed):
    installer = installed.installer()
    installer.copy_keys()
    assert installer.done and KEY_TEXT not in " ".join(installer.done)
    assert_keys_copied(installed)
    again = installed.installer()
    again.copy_keys()
    assert again.done == []


def test_copy_keys_replaces_copies_of_an_older_key(copied):
    for folder in copied.key_copies():
        (folder / "nn-merge.pem").write_text("the older key")
    copied.installer().copy_keys()
    assert_keys_copied(copied)


@pytest.mark.parametrize("missing", KEYS)
def test_copy_keys_copies_nothing_when_one_of_the_four_is_missing(installed, missing):
    (installed.caller / KEY_FOLDER / missing).unlink()
    before = snapshot(installed.folder)
    installer = installed.installer()
    with pytest.raises(FAILURES, match=re.escape(missing)):
        installer.copy_keys()
    assert installer.done == [] and snapshot(installed.folder) == before


@pytest.mark.parametrize("place", [0, 1, 2])
def test_a_copy_that_comes_out_different_is_an_error_and_shows_no_key(installed, place):
    target = str(installed.key_copies()[place] / "nn-review1.pem")

    def corrupt(cmd):
        if cmd[-1] == target:
            Path(target).write_text(f"{KEY_TEXT} nn-review1.pe")
            return subprocess.CompletedProcess(cmd, 0, "", "")
        return None

    installed.before_call = corrupt
    with pytest.raises(FAILURES) as error:
        installed.installer().copy_keys()
    assert KEY_TEXT not in str(error.value)
    assert all((installed.caller / KEY_FOLDER / name).exists() for name in KEYS)


def test_remove_original_keys_deletes_them_and_can_be_repeated(copied):
    installer = copied.installer()
    installer.remove_original_keys()
    assert installer.done and list((copied.caller / KEY_FOLDER).iterdir()) == []
    assert all((folder / name).read_text() == f"{KEY_TEXT} {name}" for folder in copied.key_copies() for name in KEYS)
    again = copied.installer()
    again.remove_original_keys()
    assert again.done == []


def test_remove_original_keys_goes_on_after_a_run_that_was_stopped_halfway(copied):
    (copied.caller / KEY_FOLDER / "nn-merge.pem").unlink()
    copied.installer().remove_original_keys()
    assert list((copied.caller / KEY_FOLDER).iterdir()) == []


def is_refused_with_all_originals_kept(machine, expected=""):
    installer = machine.installer()
    with pytest.raises(FAILURES) as error:
        installer.remove_original_keys()
    assert installer.done == [] and KEY_TEXT not in str(error.value) and expected in str(error.value)
    return all((machine.caller / KEY_FOLDER / name).read_text() == f"{KEY_TEXT} {name}" for name in KEYS)


@pytest.mark.parametrize("damage", ["missing", "one byte differs"])
@pytest.mark.parametrize("name", KEYS)
@pytest.mark.parametrize("place", [0, 1, 2])
def test_remove_original_keys_deletes_nothing_unless_every_copy_matches(copied, place, name, damage):
    copy = copied.key_copies()[place] / name
    if damage == "missing":
        copy.unlink()
    else:
        copy.write_text(f"{KEY_TEXT} {name[:-1]}X")  # as long as the original, and an error that shows it is noticed
    assert is_refused_with_all_originals_kept(copied, "--copy-keys" if damage == "missing" else "")


@pytest.mark.parametrize("other", ["nn-merge.pem.aside", "old-nn-review1.json"])
def test_remove_original_keys_deletes_nothing_beside_another_file_named_like_a_key(copied, other):
    (copied.caller / KEY_FOLDER / other).write_text("set aside")
    assert is_refused_with_all_originals_kept(copied, other)
    assert (copied.caller / KEY_FOLDER / other).read_text() == "set aside"


def test_remove_original_keys_deletes_nothing_while_an_original_is_renamed(copied):
    """Someone may set a key aside like this, to try whether the gate works without it."""
    keys = copied.caller / KEY_FOLDER
    (keys / "nn-merge.pem").rename(keys / "aside-nn-merge-key.pem")
    before = snapshot(keys)
    with pytest.raises(FAILURES, match=re.escape("aside-nn-merge-key.pem")):
        copied.installer().remove_original_keys()
    assert snapshot(keys) == before


def test_remove_original_keys_leaves_other_apps_keys(copied):
    (copied.caller / KEY_FOLDER / "nn-tools.pem").write_text("another App's key")
    copied.installer().remove_original_keys()
    assert [path.name for path in (copied.caller / KEY_FOLDER).iterdir()] == ["nn-tools.pem"]


def run_cli(capsys, argv):
    def runner(cmd, **_options):
        raise AssertionError(f"a test of the command tried to run {cmd}")

    code = run_merge_gate_install_cli(argv, runner=runner)
    captured = capsys.readouterr()
    return code, json.loads(captured.out), captured.err


@pytest.mark.parametrize("argv", [[], ["--dry-run"], ["--copy-keys"], ["--remove-original-keys", "--dry-run"]])
@pytest.mark.parametrize(("uid", "sudo_user"), [(1000, "agentuser"), (0, None), (0, "root")])
def test_cli_refuses_a_caller_who_is_not_root_through_sudo(capsys, monkeypatch, argv, uid, sudo_user):
    monkeypatch.setattr(os, "geteuid", lambda: uid)
    monkeypatch.delenv("SUDO_USER", raising=False)
    if sudo_user:
        monkeypatch.setenv("SUDO_USER", sudo_user)
    recorder = RecordingInstaller()
    monkeypatch.setattr(install, "MergeGateInstaller", recorder)
    code, output, _ = run_cli(capsys, argv)
    assert recorder.caller is None and recorder.ran == []
    assert code == 2 and output["output_state"] == "error" and "sudo" in output["reasons"][0].lower()
    if uid:
        assert " ".join(["merge_gate_install.py", *argv]) in output["reasons"][0]
    assert output["changed"] is False and output["steps"] == [] and output["dry_run"] is ("--dry-run" in argv)


@pytest.mark.parametrize("argv", [["--copy-keys", "--remove-original-keys"], ["--force"], ["agentuser"]])
def test_cli_bad_argument_prints_no_json(capsys, argv):
    with pytest.raises(SystemExit) as exit_info:
        run_merge_gate_install_cli(argv)
    assert exit_info.value.code == 2 and capsys.readouterr().out == ""


class RecordingInstaller:
    """Stands in for MergeGateInstaller, whose real paths the command would use. Records its job, or raises error in it."""

    def __init__(self, error: Exception | None = None, steps=("a step",)) -> None:
        self.error, self.steps, self.ran, self.caller = error, steps, [], None

    def __call__(self, caller, dry_run, *_args, **_kwargs):
        self.caller, self.dry_run, self.done = caller, dry_run, []
        return self

    def __getattr__(self, name):
        if name not in ("install", "copy_keys", "remove_original_keys"):
            raise AttributeError(name)

        def do_job():
            self.ran.append(name)
            self.done.extend(self.steps)
            if self.error:
                raise self.error

        return do_job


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
@pytest.mark.parametrize(("option", "job"), [([], "install"), (["--copy-keys"], "copy_keys"), (["--remove-original-keys"], "remove_original_keys")])
def test_cli_does_only_the_job_asked_for_and_lists_its_steps(capsys, as_root, option, job, steps, dry_run):
    recorder = as_root(RecordingInstaller(steps=steps))
    code, output, _ = run_cli(capsys, [*option, *(["--dry-run"] if dry_run else [])])
    assert recorder.ran == [job] and (recorder.caller, recorder.dry_run) == ("agentuser", dry_run)
    assert code == 0
    assert output == {"output_state": "planned" if dry_run else "done", "dry_run": dry_run, "changed": bool(steps), "steps": steps, "reasons": []}


@pytest.mark.parametrize("error", [MergeGateInstallError("it broke"), OSError("it broke"), ValueError("it broke")])
def test_cli_keeps_the_steps_done_before_a_failure(capsys, as_root, error):
    as_root(RecordingInstaller(error))
    code, output, _ = run_cli(capsys, [])
    assert code == 2 and output["output_state"] == "error" and "it broke" in output["reasons"][0]
    assert output["steps"] == ["a step"] and output["changed"] is True


@pytest.mark.parametrize("job", ["install", "copy_keys"])
def test_a_second_run_finishes_the_job_whichever_command_failed_in_the_first(tmp_path, job):
    for machine, *_ in run_with_failures(tmp_path, job, "exit 1"):
        failed = machine.calls[-1][0]
        getattr(machine.installer(), job)()
        # The contract's three exceptions, which a second run doesn't notice: an unlocked password, a key folder's mode,
        # and the mode of review logs that were moved, for which the contract gives the repair.
        if failed[0] == "passwd":
            machine.locked.add(failed[-1])
        if failed[:2] == ["install", "-d"] and Path(failed[-1]) in machine.key_copies():
            Path(failed[-1]).chmod(0o700)
        if failed[0] == "chmod" and str(machine.logs) in failed:
            machine.do_chmod(["-R", "u=rwX,go=rX", str(machine.logs)], "root")
        (assert_installed if job == "install" else assert_keys_copied)(machine)
        if job == "install":
            log = machine.logs / "reviews.jsonl"
            assert log.read_text() == "old\n" and mode(log) & 0o066 == 0o044
