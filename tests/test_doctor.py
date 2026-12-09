"""vcharon doctor, through fake ssh and fake ssh-add.

Doctor reports each failure class of (DESIGN, "Failures before the helper runs"): RowTest, one
case per row.
"""

from __future__ import annotations

import builtins
import errno
import json
import os
import re
import struct
import sys
import time
import unittest
from unittest import mock

import vcharon
from vcharon import (
    bundle,
    channels,
    client_env,
    doctor,
    fsops,
    install,
    keys,
    platform,
    proc,
    skill,
    ssh,
    state,
)
from vcharon.proto import VCharonError

from tests import util
from tests.util import (
    PACKAGE_DIR,
    TEST_MACHINE_ID,
    FakeSshCase,
    helper_override,
    read_tree,
    start_failure_text,
    write_tree,
)

CONFIG = """
[push]
ssh       = fake-dest
from      = local:path
from.path = {src}
to        = remote:dir
to.path   = inbox

[pull]
ssh       = fake-dest
from      = remote:path
from.path = outbox
to        = local:dir
to.path   = {dst}
"""

NO_MACHINE = """
from vcharon import platform as _platform

_platform.machine_id = lambda *args, **kw: None
"""

DENIED = "fake@host: Permission denied (publickey)."
# the real scan and check: FakeSshCase replaces the check with one that adds no row
ON_PATH = doctor.vcharons_on_path
PATH_CHECK = doctor.path_check
# What doctor tells you to do when no agent answers, for this machine's OS (doctor._agent's
# rule): start the Windows service, open a new Terminal on macOS, or start an agent in a shell.
NO_AGENT_FIX = (keys.ADMIN_HINT if platform.os_name() == "windows"
                else keys.MAC_AGENT_HINT if platform.os_name() == "darwin"
                else "only a key without a passphrase works without an agent; start one: %s"
                     % keys.START_AGENT)
# the dir sink's row: on Windows it doesn't check write access (DESIGN, "The dir sink")
WRITABLE = ("a directory (write access isn't checked on Windows)" if os.name == "nt"
            else "a directory you can write")
LAST_OK = r"\AOK  nothing failed  \(\d+\.\d s\)\Z"
# the shared root's row: only a Linux machine can have one, and the fake server is this machine
SHARED = ["shared"] if fsops.LINUX else []
# a test job's state_mismatch hint (a channel section's names its sync commands)
RESET = "check the target; then reset the job's state, and sync it with --full"


def with_helper(code):
    """A patch under which doctor's session gets a helper_override(code) helper."""
    extra = helper_override(code)
    real = ssh.Session

    class Session(real):
        def __init__(s, *args, **kw):
            kw["extra_modules"] = extra
            real.__init__(s, *args, **kw)

    return mock.patch.object(ssh, "Session", Session)


class DoctorCase(FakeSshCase):
    def setUp(self):
        FakeSshCase.setUp(self)
        util.use_test_jobs(self)
        self.src = os.path.join(self.tmp, "local", "src")
        self.dst = os.path.join(self.tmp, "local", "dst")
        write_tree(self.src, {"a.txt": b"a", "d/b.txt": b"bb"})
        os.makedirs(self.dst)
        write_tree(self.home, {"inbox/": None, "outbox/x.log": b"x"})
        self.config = self.write_config(CONFIG.format(src=self.src, dst=self.dst))
        # the test's own shared folder, not made: the shared rows read it, and the fake
        # server's helper inherits it
        os.environ["VCHARON_SHARED_ROOT"] = os.path.realpath(os.path.join(self.tmp, "shared"))
        for name in ("SSH_AUTH_SOCK", "SSH_CONNECTION"):
            os.environ.pop(name, None)
        os.environ.update(FAKE_SSH_ADD_L_RC="0", FAKE_SSH_ADD_LIST="256 SHA256:x me (ED25519)",
                          FAKE_SSH_ADD_ARGV_LOG=os.path.join(self.tmp, "adds.log"))
        self.terminal = self.patch(keys, "terminal", return_value=False)
        self.input = self.patch(builtins, "input", side_effect=AssertionError("no prompt"))
        # This machine's own OS: with Ctx.resolve following the end's rules (DESIGN, "Source
        # and sink interface"), a client that pretended to be Linux while its jobs use C:\...
        # paths can't be resolved.
        self.os_name(platform.os_name())

    def patch(self, obj, name, **kw):
        patcher = mock.patch.object(obj, name, **kw)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def os_name(self, osn):
        self.patch(platform, "os_name", return_value=osn)

    def doctor(self, *argv, code=None):
        got, out, err = self.run_cli("doctor", *argv)
        if code is not None:
            self.assertEqual(got, code, out + err)
        self.err = err
        return out.splitlines()

    def checks(self, lines):
        """[(level, subject, text)] of the check lines."""
        found = []
        for line in lines:
            m = re.match(r"\A  (ok  |warn|FAIL)  (\S+) +(.*)\Z", line)
            if m and not line.startswith("  " + " " * 4):
                found.append((m.group(1).strip(), m.group(2), m.group(3)))
        return found

    def subjects(self, lines):
        seen = []
        for level, subject, text in self.checks(lines):
            if subject not in seen:
                seen.append(subject)
        return seen

    def of(self, lines, subject):
        return [(level, text) for level, s, text in self.checks(lines) if s == subject]

    def from_server(self, path):
        """path in a check line from the server: under its home as server:~. A real server
        is Linux; on Windows the fake server's home has backslashes, which the POSIX home
        never matches, so the line keeps it whole."""
        if os.name != "nt" and path.startswith(self.home + "/"):
            return "server:~" + path[len(self.home):]
        return path

    def adds(self):
        try:
            with open(os.environ["FAKE_SSH_ADD_ARGV_LOG"], encoding="utf-8") as f:
                return [json.loads(line) for line in f]
        except FileNotFoundError:
            return []


USED = "member folders are claimed with the client-id file %s (%s)"


class DoctorTest(DoctorCase):
    def test_the_folder_lines_keep_the_home(self):
        # config and dirs name the folders a user pastes into a sandbox allow-list, where ~
        # may not expand: whole; the other lines show the home as ~
        home = self.vcharon_home
        with mock.patch.object(platform, "home", return_value=home):
            lines = self.doctor(code=0)
            cfg = client_env.config_path()
        self.assertEqual(self.of(lines, "config")[0][1][:len(cfg)], cfg)
        dirs = self.of(lines, "dirs")[0][1]
        self.assertIn("state %s, " % os.path.join(home, "state"), dirs)
        # no path shown from ~ (a Windows temp path may hold a short name like RUNNER~1)
        self.assertNotRegex(dirs, r"(^| )~[\\/]")
        claimer = self.of(lines, "claimer")[0][1]
        self.assertIn(" ~%sstate%sclient-id " % (os.sep, os.sep), claimer)
        # no config file: its ok line names it whole too
        if os.path.exists(cfg):
            os.remove(cfg)
        with mock.patch.object(platform, "home", return_value=home):
            lines = self.doctor(code=0)
        self.assertEqual(self.of(lines, "config")[0][1],
                         "%s doesn't exist; using the defaults" % cfg)
        # a logs folder that can't be written: its FAIL line names it whole
        logs = os.path.join(home, "logs")
        real = doctor.tempfile.mkstemp

        def refused(*args, dir=None, **kw):
            if dir == logs:
                raise OSError(errno.EACCES, "Permission denied")
            return real(*args, dir=dir, **kw)

        with mock.patch.object(platform, "home", return_value=home), \
                mock.patch.object(doctor.tempfile, "mkstemp", side_effect=refused):
            lines = self.doctor(code=1)
        self.assertEqual(self.of(lines, "dirs"),
                         [("FAIL", "can't write in %s: Permission denied" % logs)])

    def test_everything_ok(self):
        # a checkout, whatever this suite runs from (an sdist has no .git)
        checkout = os.path.join(self.tmp, "VCharon")
        self.patch(install, "detect", return_value=install.Install("source", checkout))
        lines = self.doctor(code=0)
        home = self.home
        self.assertEqual(lines[0], "vcharon: doctor")
        self.assertEqual(self.subjects(lines), ["vcharon", "install", "bundle", "python", "config",
                                                "box", "ssh", "ssh-agent", "dirs", "machine",
                                                "claimer"] + SHARED + ["fake-dest", "push",
                                                                       "pull"])
        self.assertTrue(all(level == "ok" for level, s, t in self.checks(lines)), lines)
        # the version and how this box runs vcharon (the fix lines' spelling) come first
        self.assertEqual(lines.pop(1), "  ok    vcharon    %s, protocol 5, reads channel "
                         "formats up to 2; runs as %s"
                         % (vcharon.VERSION, client_env.self_command()))
        # how it was installed: what vcharon update touches
        self.assertEqual(lines.pop(1), "  ok    install    a checkout, %s: vcharon update "
                         "prints the git commands that update it" % checkout)
        # the bundle a session would send, built here: the helper is in it
        self.assertRegex(lines.pop(1), r"\A  ok    bundle     the helper's bundle: \d+ modules, "
                         r"\d+ kB, vcharon\.helper in it\Z")
        # the subjects are padded to the longest one, fake-dest
        self.assertEqual(lines[1], "  ok    python     %s (%s) on %s"
                         % (platform.python_version(), sys.executable, platform.os_name()))
        self.assertEqual(lines[2], "  ok    config     %s: 2 jobs" % self.config)
        self.assertEqual(lines.pop(3), "  ok    box        %s (default, from the OS)"
                         % client_env.os_word())
        self.assertEqual(lines[3], "  ok    ssh        OpenSSH_fake 1.0, for vcharon's tests "
                                   "(%s)" % client_env.default_ssh_path())
        self.assertEqual(lines[4], "  ok    ssh-agent  holds 1 key")
        self.assertEqual(lines[5], "  ok    dirs       state %s, logs %s, joined %s, "
                         "channels %s" % (os.path.join(self.vcharon_home, "state"),
                            os.path.join(self.vcharon_home, "logs"),
                            os.path.join(self.vcharon_home, "joined"), channels.root_path()))
        self.assertEqual(lines[6], "  ok    machine    id %s (hashed)"
                         % client_env.shown_machine(TEST_MACHINE_ID))
        self.assertEqual(lines.pop(7), "  ok    claimer    " + USED % (
            os.path.join(self.vcharon_home, "state", "client-id"),
            "made at the first join, from the machine id"))
        if fsops.LINUX:
            # the shared root, not made yet: doctor never makes it
            self.assertEqual(lines.pop(7), "  ok    shared     this machine's shared root (%s): "
                             % os.path.join(fsops.shared_top(), "channels")
                             + doctor.SHARED_NOT_MADE)
        self.assertEqual(lines[7], "  ok    fake-dest  logs in")
        self.assertRegex(lines[8], r"\A  ok    fake-dest  Python \d+\.\d+\.\d+ on .+, user .*; "
                         r"handshake \d+\.\d\d s, bundle sent\Z")
        # the fake server is this machine, so its clock and zone are ours
        self.assertRegex(lines[9], r"\A  ok    fake-dest  clock [+-]\d\.\d s from this "
                         r"machine\Z")
        self.assertRegex(lines[10], r"\A  ok    fake-dest  echo 4 MiB byte-identical in "
                         r"\d+\.\d\d s\Z")
        if fsops.LINUX:
            self.assertEqual(lines.pop(11), "  ok    shared     fake-dest's shared root: "
                             + doctor.SHARED_NOT_MADE)
        # from.path is shown made absolute, not resolved; the dir sink's to.path as its check
        # resolved it (on macOS the temp dir is under /private)
        self.assertEqual(lines[11:17], [
            "  ok    push       state: none yet; the first run sends everything",
            "  ok    push       from.path %s: a directory" % self.src,
            "  ok    push       to.path %s: %s"
            % (self.from_server(os.path.realpath(os.path.join(home, "inbox"))), WRITABLE),
            "  ok    pull       state: none yet; the first run sends everything",
            "  ok    pull       from.path %s: a directory"
            % self.from_server(os.path.join(home, "outbox")),
            "  ok    pull       to.path %s: %s" % (os.path.realpath(self.dst), WRITABLE)])
        self.assertRegex(lines[17], LAST_OK)
        self.assertEqual(len(lines), 18)

    def test_json(self):
        checkout = os.path.join(self.tmp, "VCharon")
        self.patch(install, "detect", return_value=install.Install("source", checkout))
        prose = self.doctor(code=0)
        got, out, err = self.run_cli("doctor", "--json")
        self.assertEqual((got, err), (0, ""))
        [line] = out.splitlines()
        doc = json.loads(line)
        self.assertEqual(sorted(doc), ["box", "box_source", "checks", "claimer_source",
                                       "command", "dirs", "executable", "failed", "format",
                                       "helper_bundle", "install", "ok", "os", "protocol",
                                       "python", "schema", "servers", "version", "warnings"])
        self.assertEqual(doc["schema"], 1)
        self.assertEqual(doc["install"], {"kind": "source", "path": checkout})
        # the bundle a session sends, built the same way: the release smoke test reads it
        modules, _packages = bundle._sources()
        self.assertEqual(sorted(doc["helper_bundle"]), ["bytes", "has_helper", "modules"])
        self.assertEqual((doc["helper_bundle"]["modules"], doc["helper_bundle"]["has_helper"]),
                         (len(modules), True))
        self.assertGreater(doc["helper_bundle"]["bytes"], 8)
        self.assertEqual(doc["format"], 2)
        # the folders vcharon writes, as the dirs line names them
        self.assertEqual(doc["dirs"], {
            "state": os.path.join(self.vcharon_home, "state"),
            "logs": os.path.join(self.vcharon_home, "logs"),
            "joined": os.path.join(self.vcharon_home, "joined"),
            "channels": channels.root_path()})
        self.assertEqual(doc["servers"], [{
            "server": "fake-dest", "python": platform.python_version(), "os": "linux",
            "distro": "Debian GNU/Linux 13 (trixie)", "distro_id": "debian",
            "distro_version": "13", "tested": True}])
        self.assertEqual((doc["box"], doc["box_source"], doc["claimer_source"]),
                         (client_env.os_word(), "os", "client-id file (from the machine id)"))
        self.assertEqual((doc["version"], doc["protocol"], doc["ok"], doc["failed"],
                          doc["warnings"]), (vcharon.VERSION, vcharon.PROTOCOL, True, 0, 0))
        self.assertEqual(doc["command"], client_env.self_command())
        self.assertEqual(doc["python"], platform.python_version())
        self.assertEqual(doc["executable"], sys.executable)
        self.assertEqual(doc["os"], platform.os_name())
        for check in doc["checks"]:
            self.assertEqual(sorted(check), ["fix", "level", "note", "subject", "text"])
        # the same checks as the lines, less what the time and the echo change
        self.assertEqual([(c["level"], c["subject"]) for c in doc["checks"]],
                         [(level, subject) for level, subject, text in self.checks(prose)])
        # a FAIL's fix, as this box runs vcharon; -v --json still keeps stderr empty
        self.write_config(CONFIG.format(src=self.src + "-gone", dst=self.dst))
        got, out, err = self.run_cli("doctor", "--json", "-v")
        self.assertEqual(err, "")
        doc = json.loads(out)
        self.assertEqual((got, doc["schema"], doc["ok"], doc["failed"], doc["error"],
                          doc["message"], doc["fix"]),
                         (1, 1, False, 1, "doctor_failed", "1 check(s) failed", "check the path"))
        # lone surrogates in a failing check's text/fix are sanitized for UTF-8 JSON
        rep = doctor.Report(lambda line: None, ["cfg"])
        rep.check("FAIL", "cfg", "bad \udce2 path", hint="fix \udce2 path")
        json.dumps(rep.checks, ensure_ascii=False).encode("utf-8")
        [fail] = [c for c in doc["checks"] if c["level"] == "FAIL"]
        self.assertEqual((fail["subject"], fail["text"], fail["fix"], fail["note"]),
                         ("push", "from.path %s-gone doesn't exist" % self.src, "check the path",
                          None))
        with open(os.path.join(self.vcharon_home, "logs", "vcharon.log"), encoding="utf-8") as f:
            text = f.read()
        # every line is logged too
        self.assertIn("  ok    fake-dest  logs in", text)
        self.assertIn("OK  nothing failed", text)

    def test_read_only(self):
        # a saved state, so its file is there to compare
        self.assertEqual(self.run_jobs("push")[0], 0)
        trees = {p: read_tree(p) for p in (self.home, self.src, self.dst)}
        with open(state.path("push"), "rb") as f:
            saved = f.read()
        self.doctor(code=0)
        for p, tree in trees.items():
            self.assertEqual(read_tree(p), tree, p)
        with open(state.path("push"), "rb") as f:
            self.assertEqual(f.read(), saved)
        self.assertFalse([p for p in read_tree(self.tmp) if ".vcharon-stage-" in p])
        self.assertFalse([p for p in read_tree(self.tmp) if ".vcharon-doctor-" in p])

    def test_install_kind(self):
        # what vcharon update would touch, for each install kind; no network call
        self.write_config("")
        target = os.path.join(self.tmp, "bin", "vcharon")
        for inst, text in (
                (install.Install("binary", target), "a standalone binary, %s: vcharon update "
                 "replaces this file" % target),
                (install.Install("pipx"), "with pipx: vcharon update prints the command that "
                 "updates it"),
                (install.Install("uv"), "with uv: vcharon update prints the command that "
                 "updates it"),
                (install.Install("pip"), "with pip: vcharon update prints the command that "
                 "updates it")):
            with self.subTest(kind=inst.kind), \
                    mock.patch.object(install, "detect", return_value=inst), \
                    mock.patch("urllib.request.urlopen", side_effect=AssertionError("network")):
                said = []
                got = doctor._install(doctor.Report(said.append, ["install"]))
                self.assertEqual(said, ["  ok    install  " + text])
                self.assertEqual(got, {"kind": inst.kind, "path": inst.path})
        # the line and the object reach doctor's output, as one run shows
        inst = install.Install("binary", target)
        with mock.patch.object(install, "detect", return_value=inst), \
                mock.patch("urllib.request.urlopen", side_effect=AssertionError("network")):
            self.assertEqual(self.of(self.doctor(code=0), "install"), [("ok", (
                "a standalone binary, %s: vcharon update replaces this file" % target))])
            _, out, _ = self.run_cli("doctor", "--json")
        self.assertEqual(json.loads(out)["install"], {"kind": "binary", "path": target})

    def test_a_bundle_without_the_helper_fails(self):
        # a defensive check: _sources() already refuses an install without helper.py
        self.write_config("")
        self.patch(bundle, "_sources", return_value=({"vcharon": ""}, ["vcharon"]))
        lines = self.doctor(code=1)
        self.assertEqual(self.of(lines, "bundle"), [
            ("FAIL", "the helper's bundle has 1 module and no vcharon.helper: no server can run "
                     "it")])
        at = lines.index("  FAIL  bundle     the helper's bundle has 1 module and no "
                         "vcharon.helper: no server can run it")
        self.assertEqual(lines[at + 1].strip(), "fix: " + doctor.BUNDLE_HINT)
        _, out, _ = self.run_cli("doctor", "--json")
        doc = json.loads(out)
        self.assertEqual((doc["helper_bundle"]["modules"], doc["helper_bundle"]["has_helper"],
                          doc["ok"]), (1, False, False))
        # one that can't be built at all is a check line too, not a crash
        self.patch(bundle, "_sources", side_effect=OSError(5, "Input/output error"))
        _, out, _ = self.run_cli("doctor", "--json")
        doc = json.loads(out)
        self.assertEqual(doc["helper_bundle"], {"modules": 0, "has_helper": False, "bytes": None})

    def test_a_module_missing_from_the_install_fails(self):
        # what a binary built without one of the helper's modules would show: on this machine,
        # not as an ImportError on the server
        self.write_config("")
        self.patch(bundle, "SERVER", new=bundle.SERVER + ("vcharon.gone",))
        lines = self.doctor(code=1)
        self.assertEqual(self.of(lines, "bundle"), [
            ("FAIL", "couldn't build the helper's bundle: this install has no source (.py) of "
                     "vcharon.gone, which the helper imports (in %s)" % PACKAGE_DIR)])
        at = next(i for i, line in enumerate(lines) if "FAIL  bundle" in line)
        self.assertEqual(lines[at + 1].strip(), "fix: " + doctor.BUNDLE_HINT)

    def test_fix_and_note_lines_start_under_the_text(self):
        self.write_config("")
        os.environ["FAKE_SSH_ADD_L_RC"] = "2"
        lines = self.doctor(code=0)
        at = lines.index("  warn  ssh-agent  none: %s" % keys.no_agent_why())
        self.assertEqual(lines[at + 1],
                         "                   fix: " + client_env.runnable(NO_AGENT_FIX))
        self.assertEqual(lines[5], "  ok    config     %s: 0 jobs" % self.config)
        self.assertEqual(lines[6], "                   note: " + client_env.runnable(
            "no channels joined over ssh; to check a server: vcharon doctor --server ALIAS"))
        self.assertRegex(lines[-1], r"\AOK  nothing failed, 1 warning  \(\d+\.\d s\)\Z")

    # the client

    def test_agent(self):
        self.write_config("")
        os.environ["FAKE_SSH_ADD_LIST"] = "256 SHA256:x a (ED25519)\n3072 SHA256:y b (RSA)\n"
        self.assertEqual(self.of(self.doctor(code=0), "ssh-agent"), [("ok", "holds 2 keys")])
        os.environ["FAKE_SSH_ADD_L_RC"] = "1"
        lines = self.doctor("--server", "fake-dest", code=0)
        self.assertEqual(self.of(lines, "ssh-agent"), [("warn", "holds no keys")])
        self.assertIn("fix: " + client_env.runnable("a key with a passphrase works only once "
                                                  "it's in the agent: run vcharon key fake-dest"),
                      lines[lines.index("  warn  ssh-agent  holds no keys") + 1])
        os.environ["FAKE_SSH_ADD_L_RC"] = "2"
        lines = self.doctor(code=0)
        self.assertEqual(self.of(lines, "ssh-agent"),
                         [("warn", "none: %s" % keys.no_agent_why())])
        sock = os.path.join(self.tmp, "gone.sock")
        os.environ["SSH_AUTH_SOCK"] = sock
        lines = self.doctor(code=0)
        # on Windows the socket isn't what answers: the agent is a service (keys.no_agent_why)
        self.assertEqual(self.of(lines, "ssh-agent"),
                         [("warn", "none: %s" % keys.no_agent_why())])
        if platform.os_name() == "linux":
            self.assertIn("fix: a forwarded agent ends with its ssh login; log in again",
                          lines[lines.index("  warn  ssh-agent  none: nothing answers at %s" % sock)
                                + 1])
        self.os_name("darwin")
        lines = self.doctor(code=0)
        self.assertEqual(self.of(lines, "ssh-agent"),
                         [("warn", "none: nothing answers at %s" % sock)])
        self.assertIn("fix: " + client_env.runnable(keys.MAC_AGENT_HINT),
                      lines[lines.index("  warn  ssh-agent  none: nothing answers at %s" % sock)
                            + 1])
        self.os_name("windows")
        lines = self.doctor(code=0)
        self.assertEqual(self.of(lines, "ssh-agent"),
                         [("warn", "none: the ssh-agent service isn't running")])
        self.assertIn("Start-Service ssh-agent", "\n".join(lines))

    def test_ssh_add_cant_start(self):
        # not "none", which would send you after an agent
        self.write_config("")
        missing = os.path.join(self.tmp, "no-such-ssh-add")
        self.patch(ssh, "ssh_add_prefix", side_effect=lambda settings: [missing])
        lines = self.doctor(code=0)
        why = "couldn't start %s: %s" % (missing, start_failure_text(missing))
        self.assertEqual(self.of(lines, "ssh-agent"), [("warn", why)])
        self.assertEqual(lines[lines.index("  warn  ssh-agent  " + why) + 1],
                         "                   fix: install the OpenSSH client, or set ssh_path in "
                         "vcharon.ini")

    def test_python_on_windows(self):
        self.write_config("")
        self.os_name("windows")
        self.patch(client_env, "is_wow64", return_value=True)
        lines = self.doctor(code=0)
        # the floor (3.13) covers every OS: no warning of its own on Windows
        self.assertEqual([level for level, text in self.of(lines, "python")], ["ok", "warn"])
        self.assertIn("  warn  python     32-bit Python on 64-bit Windows", lines)

    def test_python_of_a_binary(self):
        # the standalone binary's Python is its own: the line says so, not "(<python path>)"
        self.write_config("")
        self.patch(sys, "frozen", new=True, create=True)
        self.patch(sys, "_MEIPASS", new=self.tmp, create=True)
        lines = self.doctor()
        self.assertEqual(self.of(lines, "python")[0],
                         ("ok", "%s, bundled in %s, on %s" % (platform.python_version(),
                                                             sys.executable, platform.os_name())))

    def test_dirs_not_writable(self):
        self.write_config("")
        blocker = os.path.join(self.tmp, "blocker")
        with open(blocker, "w") as f:
            f.write("a file where a directory should be")
        os.environ["VCHARON_HOME"] = blocker
        got, out, _err = self.run_cli("doctor")
        self.assertEqual(got, 1)
        dirs = [line for line in out.splitlines() if line.startswith("  FAIL  dirs")]
        self.assertEqual(len(dirs), 2, out)
        self.assertTrue(dirs[0].startswith("  FAIL  dirs       can't write in %s: "
                                           % os.path.join(blocker, "state")), dirs)

    def test_dirs_refused_by_a_sandbox(self):
        # an agent CLI's sandbox: the folder is fine, the write is refused. The fix says so,
        # and the folders to allow are still listed, under the failures
        self.write_config("")
        real = doctor.tempfile.mkstemp

        def refused(*args, dir=None, **kw):
            if dir is not None and dir.startswith(self.vcharon_home):
                raise OSError(errno.EROFS, "Read-only file system")
            return real(*args, dir=dir, **kw)

        self.patch(doctor.tempfile, "mkstemp", side_effect=refused)
        self.patch(client_env, "self_command", return_value="vcharon")
        # the folders under the home: the dirs lines, their fix included, keep them whole
        self.patch(platform, "home", return_value=self.vcharon_home)
        lines = self.doctor(code=1)
        state_dir = os.path.join(self.vcharon_home, "state")
        logs_dir = os.path.join(self.vcharon_home, "logs")
        self.assertEqual(self.of(lines, "dirs"), [
            ("FAIL", "can't write in %s: Read-only file system" % state_dir),
            ("FAIL", "can't write in %s: Read-only file system" % logs_dir)])
        at = next(n for n, line in enumerate(lines) if line.startswith("  FAIL  dirs"))
        pad = " " * lines[at].index("can't")
        self.assertEqual(lines[at + 1], pad + "fix: " + fsops.SANDBOX_HINT % state_dir)
        self.assertEqual(lines[at + 4], pad + "note: vcharon's folders: state %s, logs %s, "
                         "joined %s, channels %s"
                         % (state_dir, logs_dir, os.path.join(self.vcharon_home, "joined"),
                            channels.root_path()))

    def test_machine(self):
        # this machine's id; doctor checks it before any destination and never asks one, so a
        # run with --server would show the same lines
        lines = self.doctor(code=0)
        # two subjects: the id, then the client-id file claims come from
        # hashed, never the raw id: agents paste these lines into channel entries
        self.assertEqual(self.of(lines, "machine"),
                         [("ok", "id %s (hashed)" % client_env.shown_machine(TEST_MACHINE_ID))])
        self.assertFalse([line for line in lines if TEST_MACHINE_ID in line], lines)
        self.assertEqual(self.of(lines, "claimer"), [
            ("ok", USED % (client_env.client_id_path(),
                           "made at the first join, from the machine id"))])
        os.environ["VCHARON_TEST_MACHINE_ID"] = "f" * 32
        self.assertEqual(self.of(self.doctor(code=0), "machine")[0],
                         ("ok", "id %s (hashed)" % client_env.shown_machine("f" * 32)))

    def test_no_machine_id(self):
        # only a warn on Linux: a client of remote jobs needs no id of its own, and claims with
        # a random client id; a Mac or Windows box always has one, so there no client id can
        # be made either (a FAIL)
        self.write_config("")
        self.patch(platform, "machine_id", return_value=None)
        text = ("no machine id: this machine can't hold a channel (--local), nor keep jobs' "
                "state as a server")
        for osn, fix in (("linux", "as root, run systemd-machine-id-setup: it writes "
                                   "/etc/machine-id"),
                         ("darwin", "check that /usr/sbin/ioreg -rd1 -c IOPlatformExpertDevice "
                                    "prints an IOPlatformUUID line, then try again; if it "
                                    "prints none, ask your user"),
                         ("windows", "check that reg query HKLM\\SOFTWARE\\Microsoft\\"
                                     "Cryptography /v MachineGuid /reg:64 prints a MachineGuid, "
                                     "then try again; if it prints none, ask your user")):
            # no --server run: doctor checks the id before any destination and never asks one
            with self.subTest(osn=osn):
                self.os_name(osn)
                linux = osn == "linux"
                lines = self.doctor(code=0 if linux else 1)
                path = client_env.client_id_path()
                if linux:
                    claim = ("ok", USED % (path, "made at the first join, random"))
                else:
                    claim = ("FAIL", "couldn't read this machine's id (%s), so no client id "
                             "is made" % ("ioreg's IOPlatformUUID" if osn == "darwin"
                                          else "the registry's MachineGuid"))
                self.assertEqual(self.of(lines, "machine"), [("warn", text)])
                self.assertEqual(self.of(lines, "claimer"), [claim])
                at = [i for i, line in enumerate(lines) if line.startswith("  warn  machine")]
                self.assertEqual(len(at), 1, lines)
                self.assertEqual(lines[at[0] + 1].strip(), "fix: " + fix)
                if linux:
                    self.assertRegex(lines[-1], r"\AOK  nothing failed, \d warnings?  ")
                else:
                    doc = json.loads(self.run_cli("doctor", "--json")[1])
                    self.assertIsNone(doc["claimer_source"])

    def test_box_and_the_client_id_file(self):
        # the box's source, and a client-id file: made by the first join, never by doctor
        self.write_config("[vcharon]\nbox = laptop\n")
        # a Linux box without a machine id: a random client id
        self.os_name("linux")
        self.patch(platform, "machine_id", return_value=None)
        doc = json.loads(self.run_cli("doctor", "--json")[1])
        self.assertEqual((doc["box"], doc["box_source"], doc["claimer_source"]),
                         ("laptop", "config", "client-id file (random)"))
        lines = self.doctor(code=0)
        # the path as the declared OS joins it: on a Windows host, Linux's / before the name
        self.assertEqual(self.of(lines, "box"),
                         [("ok", "laptop (set in %s)" % client_env.config_path())])
        path = client_env.client_id_path()
        self.assertFalse(os.path.exists(path))
        _cid, origin = client_env.client_id()
        self.assertEqual(origin, "random")
        self.assertEqual(self.of(self.doctor(code=0), "claimer")[0],
                         ("ok", USED % (path, "random")))
        with open(path, "w") as f:
            f.write("not an id\n")
        self.assertEqual(self.of(self.doctor(code=1), "claimer")[0],
                         ("FAIL", "%s isn't a client id (32 hex digits)" % path))
        doc = json.loads(self.run_cli("doctor", "--json")[1])
        self.assertIsNone(doc["claimer_source"])

    # a destination

    def test_agent_only_key(self):
        os.environ["FAKE_SSH_STDERR"] = ('debug1: Server accepts key: "c@h" RSA SHA256:x agent')
        lines = self.doctor("--server", "fake-dest", code=0)
        at = lines.index('  ok    fake-dest  logs in with "c@h" (RSA), from the agent')
        self.assertEqual(lines[at + 1], "                   note: only the agent holds this "
                                        "key: runs work while it does")
        os.environ["SSH_CONNECTION"] = "192.0.2.1 5000 192.0.2.2 22"
        lines = self.doctor("--server", "fake-dest", code=0)
        note = "                   note: only the agent holds this key: runs work while it does"
        if platform.os_name() == "linux":
            # doctor says this for a Linux client only: elsewhere there is no forwarded agent
            note += "; a forwarded agent, only while this ssh login is open"
        self.assertEqual(lines[at + 1], note)
        self.os_name("darwin")
        lines = self.doctor("--server", "fake-dest", code=0)
        self.assertNotIn("forwarded", lines[at + 1])

    def test_junk_and_no_machine_id(self):
        os.environ["FAKE_SSH_JUNK_B64"] = "aGVsbG8K"
        with with_helper(NO_MACHINE):
            lines = self.doctor(code=1)
        self.assertIn(("warn", "the server's shell printed 6 bytes before vcharon started"),
                      self.of(lines, "fake-dest"))
        self.assertIn(("warn", "no machine id: jobs can't keep state there"),
                      self.of(lines, "fake-dest"))
        for job in ("push", "pull"):
            self.assertIn(("FAIL", "the server has no machine id, so %s can't keep state there"
                           % job), self.of(lines, job))
        self.assertRegex(lines[-1], r"\AFAIL  2 failed, 2 warnings  \(\d+\.\d s\)\Z")

    def test_a_server_that_isnt_linux(self):
        # a FAIL for the destination and for each job on it, not the no-machine warning
        os.environ["VCHARON_TEST_OS"] = "darwin"
        lines = self.doctor(code=1)
        refused = "fake-dest runs darwin: only a Linux server is supported as a remote end"
        self.assertIn(("FAIL", refused), self.of(lines, "fake-dest"))
        self.assertNotIn("no machine id", "\n".join(lines))
        for job in ("push", "pull"):
            self.assertIn(("FAIL", refused), self.of(lines, job))
        self.assertIn("fix: point fake-dest at a Linux server", [l.strip() for l in lines])

    # a job

    @unittest.skipIf(os.name == "nt", "the fake server's home is a Windows path there")
    def test_server_checks_show_its_home_as_server(self):
        # a bare ~ would read as the client's home; --json's text stays whole
        outbox = os.path.join(self.home, "outbox")
        line = ("ok", "from.path server:~/outbox: a directory")
        self.assertIn(line, self.of(self.doctor(code=0), "pull"))
        doc = json.loads(self.run_cli("doctor", "--json")[1])
        self.assertIn("from.path %s: a directory" % outbox,
                      [c["text"] for c in doc["checks"] if c["subject"] == "pull"])
        # a client whose home has the server's text (one user name on both): still the
        # server's, not ~/outbox
        with mock.patch.object(platform, "home", return_value=self.home):
            self.assertIn(line, self.of(self.doctor(code=0), "pull"))

    @unittest.skipIf(os.name == "nt", "the fake server's home is a Windows path there")
    def test_a_failed_call_is_not_rewritten_again(self):
        # the call's error came through the helper's rewrite already, or the client made it
        # (lost): its path is the client's, even when the homes have the same text
        real = ssh.Session.call
        log = os.path.join(self.home, "client.log")

        def call(session, fn, *args, **kw):
            if fn in ("source.doctor", "sink.doctor"):
                raise VCharonError("lost", "the connection closed; see %s" % log)
            return real(session, fn, *args, **kw)

        self.patch(ssh.Session, "call", new=call)
        with mock.patch.object(platform, "home", return_value=self.home):
            lines = self.doctor(code=1)
        self.assertIn(("FAIL", "the connection closed; see ~/client.log"), self.of(lines, "pull"))

    def test_malformed_doctor_marks_session_unhealthy(self):
        real = ssh.Session.call
        seen = []
        calls = []

        def call(session, fn, *args, **kw):
            calls.append(fn)
            if fn in ("source.doctor", "sink.doctor"):
                seen.append(session)
                return "not-a-dict"
            return real(session, fn, *args, **kw)

        self.patch(ssh.Session, "call", new=call)
        lines = self.doctor(code=1)
        self.assertEqual(len(seen), 1)
        self.assertFalse(seen[0].usable)
        self.assertEqual(calls.count("sink.doctor"), 1)
        self.assertEqual(calls.count("source.doctor"), 0)
        self.assertNotIn("bye", calls)
        self.assertIn(('FAIL', 'a malformed sink.doctor result: "not-a-dict"'),
                      self.of(lines, "push"))

    def test_remote_sink_root(self):
        text = CONFIG.format(src=self.src, dst=self.dst).replace("to.path   = inbox",
                                                                  "to.path   = new/inbox")
        self.write_config(text)
        lines = self.doctor(code=1)
        missing = self.from_server(os.path.join(self.home, "new", "inbox"))
        self.assertIn(("FAIL", "the root %s doesn't exist" % missing), self.of(lines, "push"))
        self.write_config(text.replace("to.path   = new/inbox",
                                       "to.path   = new/inbox\nto.create = yes"))
        lines = self.doctor(code=0)
        # the FAIL above is the check's error, which names the root as given; this line shows
        # the root the check resolved (on macOS the temp dir is under /private)
        missing = self.from_server(os.path.join(os.path.realpath(self.home), "new", "inbox"))
        self.assertIn(("ok", "to.path %s doesn't exist yet; the first run creates it" % missing),
                      self.of(lines, "push"))
        self.assertFalse(os.path.exists(os.path.join(self.home, "new")))

    def test_echo_differs(self):
        # the only check that the connection is binary-safe; the destination's checks end there
        real = ssh.Session.echo

        def echo(session, data):
            back = real(session, data)
            return back[:9] + bytes([back[9] ^ 1]) + back[10:]

        self.patch(ssh.Session, "echo", new=echo)
        lines = self.doctor(code=1)
        self.assertEqual(self.of(lines, "fake-dest")[-1], ("FAIL", "the echo came back different"))
        at = lines.index("  FAIL  fake-dest  the echo came back different")
        self.assertEqual(lines[at + 1], "                   fix: see the log; the connection "
                         "isn't binary-safe")
        self.assertNotIn(("ok", "from.path %s: a directory" % os.path.join(self.home, "outbox")),
                         self.of(lines, "pull"))

    def test_ssh_version_fails(self):
        # ssh starts but its -V fails: a FAIL of its own, with the install fix
        os.environ["FAKE_SSH_V_EXIT"] = "2"
        lines = self.doctor(code=1)
        why = "%s -V didn't work (exit 2)" % client_env.default_ssh_path()
        self.assertEqual(self.of(lines, "ssh"), [("FAIL", why)])
        at = lines.index("  FAIL  ssh        " + why)
        self.assertEqual(lines[at + 1], "                   fix: " + ssh.START_HINT)

    def test_ssh_version_times_out(self):
        with mock.patch.object(proc, "run", return_value=proc.Ran(None, b"", b"")):
            lines = self.doctor(code=1)
        why = "%s -V timed out" % client_env.default_ssh_path()
        self.assertEqual(self.of(lines, "ssh"), [("FAIL", why)])

    def test_no_jobs_note_uses_runnable(self):
        self.write_config("")
        with mock.patch.object(client_env, "self_command",
                               return_value="/opt/py -m vcharon"):
            lines = self.doctor(code=0)
        self.assertTrue(any("/opt/py -m vcharon doctor --server ALIAS" in line for line in lines),
                        lines)

    def test_bad_option(self):
        text = CONFIG.format(src=self.src, dst=self.dst).replace(
            "to.path   = inbox", "to.path   = inbox\nto.max_deletes = -1")
        self.write_config(text)
        lines = self.doctor(code=1)
        push = self.of(lines, "push")
        self.assertIn(("FAIL", "to.max_deletes: must be a whole number, 0 or more"), push)
        # that side's doctor is skipped; the other side's runs
        self.assertFalse(any(t.startswith("to.path") for level, t in push), push)
        self.assertTrue(any(t.startswith("from.path") for level, t in push), push)

    def test_state(self):
        os.makedirs(os.path.dirname(state.path("push")))
        with open(state.path("push"), "w") as f:
            f.write("{nope")
        lines = self.doctor(code=1)
        [(level, text)] = [c for c in self.of(lines, "push") if "state" in c[1]]
        self.assertEqual(level, "FAIL")
        self.assertTrue(text.startswith("the state file %s can't be read: " % state.path("push")))
        self.assertIn("fix: " + RESET, "\n".join(lines))
        os.remove(state.path("push"))
        self.assertEqual(self.run_jobs("push")[0], 0)
        lines = self.doctor(code=0)
        saved = state.load("push").saved
        self.assertIn(("ok", "state saved %s, 2 files, 1 dir sent" % saved),
                      self.of(lines, "push"))
        self.write_config(CONFIG.format(src=self.src, dst=self.dst).replace(
            "to.path   = inbox", "to.path   = inbox2"))
        os.mkdir(os.path.join(self.home, "inbox2"))
        lines = self.doctor(code=1)
        self.assertIn(("FAIL", "the state of push was saved for another config: its ssh, "
                       "direction, from.path or to.path changed"), self.of(lines, "push"))

    # scope

    def test_one_destination(self):
        lines = self.doctor("--server", "fake-dest", code=0)
        self.assertEqual(self.subjects(lines), ["vcharon", "install", "bundle", "python", "config",
                                                "box", "ssh", "ssh-agent", "dirs", "machine",
                                                "claimer"] + SHARED + ["fake-dest"])

    def test_bad_destination(self):
        got, out, err = self.run_cli("doctor", "--server=-x")
        self.assertEqual(got, 3)
        self.assertEqual(out, "")
        self.assertTrue(err.startswith("ERROR config: the destination '-x' starts with '-'"))

    def test_no_jobs(self):
        self.write_config("[vcharon]\n")
        lines = self.doctor(code=0)
        self.assertEqual(self.subjects(lines), ["vcharon", "install", "bundle", "python", "config",
                                                "box", "ssh", "ssh-agent", "dirs", "machine",
                                                "claimer"] + SHARED)

    def test_broken_config(self):
        self.write_config("[vcharon]\ncompress = maybe\n")
        lines = self.doctor(code=1)
        self.assertEqual(self.of(lines, "config"),
                         [("FAIL", "vcharon.ini [vcharon] compress: must be yes or no")])
        self.assertEqual(self.subjects(lines), ["vcharon", "install", "bundle", "python", "config",
                                                "ssh", "ssh-agent", "dirs", "machine",
                                                "claimer"] + SHARED)
        lines = self.doctor("--server", "fake-dest", code=1)
        self.assertEqual([level for level, text in self.of(lines, "fake-dest")],
                         ["ok", "ok", "ok", "ok"])

    def test_a_fix_names_the_config_with_the_home_as_tilde(self):
        # "fix <file>" is prose: printed with the home as ~; --json's fix stays whole
        path = self.write_config("[vcharon]\ncompress = maybe\n")
        home = self.vcharon_home
        short = "~" + path[len(home):]
        with mock.patch.object(platform, "home", return_value=home):
            lines = self.doctor(code=1)
            doc = json.loads(self.run_cli("doctor", "--json")[1])
        at = next(n for n, line in enumerate(lines) if line.startswith("  FAIL  config"))
        self.assertEqual(lines[at + 1].strip(), "fix: fix %s" % short)
        fix = next(c["fix"] for c in doc["checks"] if c["subject"] == "config")
        self.assertEqual(fix, "fix %s" % path)


class PathTest(DoctorCase):
    """Another vcharon on PATH: a warning after this one, a failure before it."""

    def setUp(self):
        DoctorCase.setUp(self)
        self.write_config("[vcharon]\n")

    def folder(self, name, files=(), mode=0o755):
        """A folder of fake commands, each a small file with mode."""
        path = os.path.join(self.tmp, "path", name)
        os.makedirs(path, exist_ok=True)
        for one in files:
            with open(os.path.join(path, one), "wb") as f:
                f.write(b"#!/bin/sh\n")
            os.chmod(os.path.join(path, one), mode)
        return path

    def scan(self, *folders, osn=None):
        return ON_PATH(os.pathsep.join(folders), osn or "linux")

    def test_scan(self):
        a = self.folder("a", ["vcharon"])
        b = self.folder("b", ["vcharon"])
        files = self.folder("c", ["vcharon.exe", "vcharon-old", "other"])
        os.makedirs(os.path.join(self.folder("d"), "vcharon"))
        # in PATH's order, each file once, an empty entry skipped; a folder named vcharon and
        # other names aren't commands
        self.assertEqual(self.scan(b, "", files, a, b, os.path.join(self.tmp, "path", "d")),
                         [os.path.join(b, "vcharon"), os.path.join(a, "vcharon")])
        self.assertEqual(self.scan(), [])
        if util.CAN_SYMLINK:
            # a link to a file already found is that file
            link = self.folder("link")
            os.symlink(os.path.join(a, "vcharon"), os.path.join(link, "vcharon"))
            self.assertEqual(self.scan(a, link), [os.path.join(a, "vcharon")])
            self.assertEqual(self.scan(link, a), [os.path.join(link, "vcharon")])

    @unittest.skipIf(os.name == "nt", "Windows has no execute bit")
    def test_scan_skips_a_file_that_cant_run(self):
        plain = self.folder("plain", ["vcharon"], mode=0o644)
        self.assertEqual(self.scan(plain), [])

    def test_scan_on_windows(self):
        # by extension, PATHEXT's order, the mode never asked; a name without one isn't run
        a = self.folder("a", ["vcharon.exe"], mode=0o644)
        b = self.folder("b", ["vcharon.cmd", "vcharon.bat", "vcharon", "vcharon.txt"])
        os.environ.pop("PATHEXT", None)
        self.assertEqual(self.scan(a, b, osn="windows"), [
            os.path.join(a, "vcharon.exe"), os.path.join(b, "vcharon.bat"),
            os.path.join(b, "vcharon.cmd")])
        os.environ["PATHEXT"] = ".CMD;;.cmd;.EXE"
        self.assertEqual(self.scan(a, b, osn="windows"), [
            os.path.join(a, "vcharon.exe"), os.path.join(b, "vcharon.cmd")])
        # off Windows, only the plain name
        self.assertEqual(self.scan(a, b), [os.path.join(b, "vcharon")])

    def run_with(self, found, mine, code, kind="binary", first=...):
        """doctor --json with vcharons_on_path finding found, mine this install's, a typed
        vcharon running first (default: found's first) and an install of kind: its path checks,
        and the human lines' path rows."""
        if first is ...:
            first = found[0] if found else None
        self.patch(doctor, "vcharons_on_path", return_value=found)
        self.patch(client_env, "runs_this", side_effect=lambda one: one == mine)
        self.patch(install, "detect", return_value=install.Install(kind, self.tmp))
        self.patch(doctor, "path_check", side_effect=lambda rep, k: PATH_CHECK(
            rep, k, which=lambda name: first))
        got, out, err = self.run_cli("doctor", "--json")
        self.assertEqual(got, code, out + err)
        doc = json.loads(out)
        lines = self.doctor(code=code)
        return [c for c in doc["checks"] if c["subject"] == "path"], self.of(lines, "path"), doc

    def paths(self):
        return (os.path.join(self.tmp, n, "vcharon") for n in ("a", "b", "c"))

    def test_another_after_this_one_warns(self):
        mine, old, older = self.paths()
        checks, rows, doc = self.run_with([mine, old, older], mine, 0)
        text = "another vcharon on PATH, after this one: %s, %s" % (old, older)
        self.assertEqual(checks, [{"level": "warn", "subject": "path", "text": text,
                                   "fix": doctor.LATER_HINT, "note": None}])
        self.assertEqual(rows, [("warn", text)])
        self.assertEqual((doc["ok"], doc["warnings"]), (True, 1))
        # right after the install line
        lines = self.doctor(code=0)
        self.assertEqual(self.subjects(lines)[:3], ["vcharon", "install", "path"])
        row = lines.index("  warn  path       " + text)
        self.assertEqual(lines[row + 1], " " * 19 + "fix: " + doctor.LATER_HINT)
        # a fix an agent would follow asks its user first
        for hint in (doctor.LATER_HINT, doctor.FIRST_HINT, doctor.CHECKOUT_HINT):
            self.assertTrue(hint.startswith("ask your user "), hint)

    def test_another_before_this_one_fails(self):
        mine, old, older = self.paths()
        for kind in ("binary", "pipx", "uv", "pip"):
            with self.subTest(kind=kind):
                checks, rows, doc = self.run_with([old, mine, older], mine, 1, kind)
                text = ("the vcharon first on PATH is another install, %s (and on PATH: %s); "
                        "this one runs as %s" % (old, older, client_env.self_command()))
                self.assertEqual(checks, [{"level": "FAIL", "subject": "path", "text": text,
                                           "fix": doctor.FIRST_HINT, "note": None}])
                self.assertEqual(rows, [("FAIL", text)])
                self.assertEqual((doc["ok"], doc["failed"]), (False, 1))
        # this one not on PATH at all: the same
        checks, _rows, _doc = self.run_with([old], mine, 1)
        self.assertEqual(checks[0]["text"], "the vcharon first on PATH is another install, %s; "
                         "this one runs as %s" % (old, client_env.self_command()))

    def test_a_checkout_only_warns(self):
        # run by hand as <venv python> -m vcharon: normal for a checkout
        mine, old, _older = self.paths()
        for found in ([old, mine], [old]):
            with self.subTest(found=found):
                checks, _rows, doc = self.run_with(found, mine, 0, "source")
                self.assertEqual(checks, [{
                    "level": "warn", "subject": "path",
                    "text": "the vcharon first on PATH is another install, %s; this checkout "
                            "runs as %s" % (old, client_env.self_command()),
                    "fix": doctor.CHECKOUT_HINT, "note": None}])
                self.assertTrue(doc["ok"])

    def test_what_a_typed_vcharon_runs_decides(self):
        # which's answer, as self_command's: on Windows a vcharon in the current folder comes
        # before PATH, though the scan never looks there
        mine, old, _older = self.paths()
        here = os.path.join(self.tmp, "here", "vcharon.exe")
        checks, _rows, _doc = self.run_with([mine], mine, 1, first=here)
        self.assertEqual(checks[0]["text"], "the vcharon first on PATH is another install, %s; "
                         "this one runs as %s" % (here, client_env.self_command()))
        # which finds none, the scan one: that one is named
        checks, _rows, _doc = self.run_with([old], mine, 1, first=None)
        self.assertTrue(checks[0]["text"].startswith(
            "the vcharon first on PATH is another install, %s; " % old), checks[0]["text"])

    def test_the_current_folder_doesnt_count_on_windows(self):
        # a binary started from its download folder: which finds it there first, but a typed
        # vcharon in Git Bash or PowerShell runs the old one on PATH
        here = self.folder("Downloads", ["vcharon.exe"])
        old_dir = self.folder("old", ["vcharon.exe"])
        mine, old = os.path.join(here, "vcharon.exe"), os.path.join(old_dir, "vcharon.exe")
        cwd = os.getcwd()
        os.chdir(here)
        self.addCleanup(os.chdir, cwd)
        os.environ.update(PATH=old_dir, PATHEXT=".EXE")
        self.patch(client_env, "runs_this", side_effect=lambda one: one == mine)
        self.patch(client_env, "self_command", return_value="'%s'" % mine)
        self.os_name("windows")
        rep = doctor.Report([].append, doctor.CLIENT_SUBJECTS)
        PATH_CHECK(rep, "binary", which=lambda name: mine)
        self.assertEqual([(c["level"], c["text"]) for c in rep.checks], [
            ("FAIL", "the vcharon first on PATH is another install, %s; this one runs as '%s'"
             % (old, mine))])

    def test_only_this_one_or_none(self):
        mine = os.path.join(self.tmp, "a", "vcharon")
        for found in ([mine], []):
            with self.subTest(found=found):
                checks, rows, _doc = self.run_with(found, mine, 0)
                self.assertEqual((checks, rows), ([], []))

    def test_a_binary_on_path_twice(self):
        # the real question of which file is this install: a binary is sys.executable
        binary = os.path.join(self.folder("bin", ["vcharon"]), "vcharon")
        other = os.path.join(self.folder("old", ["vcharon"]), "vcharon")
        for patcher in (mock.patch.object(sys, "frozen", True, create=True),
                        mock.patch.object(sys, "_MEIPASS", self.tmp, create=True),
                        mock.patch.object(sys, "executable", binary)):
            patcher.start()
            self.addCleanup(patcher.stop)
        lines = []
        self.patch(doctor, "vcharons_on_path",
                   side_effect=lambda: self.scan(os.path.dirname(other),
                                                 os.path.dirname(binary)))
        rep = doctor.Report(lines.append, doctor.CLIENT_SUBJECTS)
        PATH_CHECK(rep, "binary", which=lambda name: other)
        self.assertEqual(rep.checks[0]["level"], "FAIL")
        self.assertTrue(rep.checks[0]["text"].startswith(
            "the vcharon first on PATH is another install, %s; this one runs as " % other),
            rep.checks[0]["text"])
        # first on PATH itself: the other one comes after it
        rep = doctor.Report(lines.append, doctor.CLIENT_SUBJECTS)
        PATH_CHECK(rep, "binary", which=lambda name: binary)
        self.assertEqual((rep.checks[0]["level"], rep.checks[0]["text"]),
                         ("warn", "another vcharon on PATH, after this one: %s" % other))


class SkillTest(DoctorCase):
    """The skill copies vcharon skill install wrote: an update never rewrites them."""

    def setUp(self):
        DoctorCase.setUp(self)
        self.write_config("[vcharon]\n")
        self.user = os.path.join(self.tmp, "user")
        os.mkdir(self.user)
        patcher = mock.patch.dict(os.environ, HOME=self.user, USERPROFILE=self.user)
        patcher.start()
        self.addCleanup(patcher.stop)

    def write(self, agent, text):
        target = skill.path(agent)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with open(target, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        return target

    def rows(self):
        rep = doctor.Report([].append, doctor.CLIENT_SUBJECTS)
        doctor.skill_check(rep)
        return [(c["level"], c["text"], c["fix"]) for c in rep.checks]

    def test_none_installed_is_quiet(self):
        self.assertEqual(self.rows(), [])
        self.assertEqual(self.of(self.doctor(code=0), "skill"), [])
        # the user's own skill of that name (no marker): theirs, not judged
        self.write("claude", "---\nname: vcharon\n---\nmy own notes\n")
        self.assertEqual(self.rows(), [])

    def test_this_versions_copies(self):
        self.assertEqual(self.run_cli("skill", "install", "--claude", "--codex", "--agy")[0], 0)
        self.assertEqual(self.rows(), [("ok", "%s, %s, %s: this version's" % (
            skill.path("claude"), skill.path("codex"), skill.path("agy")), None)])

    def test_an_older_copy_warns(self):
        self.assertEqual(self.run_cli("skill", "install", "--claude", "--codex", "--agy")[0], 0)
        # what an older vcharon wrote: the marker, another text
        older = self.write("codex", "---\nname: vcharon\n---\n%s\nold text\n" % skill.MARKER)
        fix = client_env.runnable("vcharon skill install --codex")
        self.assertEqual(self.rows(), [
            ("warn", "%s: written by another version of vcharon" % older, fix)])
        # a warning: doctor still exits 0, the row after path
        lines = self.doctor(code=0)
        # the line shows the home as ~; --json's text (rows) keeps the path whole
        self.assertEqual(self.of(lines, "skill"),
                         [("warn", "%s: written by another version of vcharon"
                           % platform.tilde(older))])
        self.assertIn(" " * 4 + "fix: " + fix, "\n".join(lines))
        subjects = self.subjects(lines)
        self.assertEqual(subjects[subjects.index("skill") - 1:][:2], ["install", "skill"])
        # the fix, run: this version's again
        self.assertEqual(self.run_cli("skill", "install", "--codex")[0], 0)
        self.assertEqual([r[0] for r in self.rows()], ["ok"])
        # an older agy copy warns with --agy too
        older_agy = self.write("agy", "---\nname: vcharon\n---\n%s\nold text\n" % skill.MARKER)
        self.assertEqual(self.rows(), [
            ("warn", "%s: written by another version of vcharon" % older_agy,
             client_env.runnable("vcharon skill install --agy"))])
        self.assertEqual(self.run_cli("skill", "install", "--agy")[0], 0)
        self.assertEqual([r[0] for r in self.rows()], ["ok"])


NOT_LINUX = """
from vcharon import fsops as _fsops

_fsops.LINUX = False
"""


@unittest.skipUnless(fsops.LINUX, "only Linux has a shared root")
class SharedTest(DoctorCase):
    """The shared row of this machine and of the server (DESIGN, "The shared root"): the fake
    server is this machine, so both read the suite's shared folder."""

    def setUp(self):
        DoctorCase.setUp(self)
        self.write_config("[vcharon]\n")
        self.top = fsops.shared_top()
        self.local = "this machine's shared root (%s)" % os.path.join(self.top, "channels")

    def rows(self, code=0):
        got, out, err = self.run_cli("doctor", "--server", "fake-dest", "--json")
        self.assertEqual((got, err), (code, ""))
        return [(c["level"], c["text"], c["fix"]) for c in json.loads(out)["checks"]
                if c["subject"] == "shared"]

    def make(self, mode=0o777):
        for path in (self.top, os.path.join(self.top, "channels")):
            os.mkdir(path)
            os.chmod(path, mode)

    def test_missing_is_ok_and_stays_missing(self):
        self.assertFalse(os.path.lexists(self.top))
        self.assertEqual(self.rows(), [
            ("ok", "%s: %s" % (self.local, doctor.SHARED_NOT_MADE), None),
            ("ok", "fake-dest's shared root: " + doctor.SHARED_NOT_MADE, None)])
        lines = self.doctor("--server", "fake-dest", code=0)
        self.assertEqual(self.of(lines, "shared")[0],
                         ("ok", "%s: %s" % (self.local, doctor.SHARED_NOT_MADE)))
        # read-only: nothing made, neither here nor by the server's helper
        self.assertFalse(os.path.lexists(self.top))

    def test_a_good_folder_counts_its_channels(self):
        self.make()
        for name in ("one", "two"):
            os.mkdir(os.path.join(self.top, "channels", name))
        modes = {p: os.lstat(p).st_mode for p in (self.top, os.path.join(self.top, "channels"))}
        self.assertEqual(self.rows(), [("ok", self.local + ": 2 channels", None),
                                       ("ok", "fake-dest's shared root: 2 channels", None)])
        # nothing chmodded, nothing added
        self.assertEqual({p: os.lstat(p).st_mode for p in modes}, modes)
        self.assertEqual(sorted(os.listdir(self.top)), ["channels"])

    def test_an_empty_folder_has_no_channels(self):
        self.make()
        self.assertEqual([t for _, t, _ in self.rows()],
                         [self.local + ": 0 channels", "fake-dest's shared root: 0 channels"])

    def test_a_bad_mode_warns_with_the_fix(self):
        self.make(0o755)
        why = "%s, in the shared root, has mode 0755, not 0777" % self.top
        fix = client_env.runnable(channels.SHARED_MODE_FIX % self.top)
        self.assertEqual(self.rows(), [
            ("warn", "this machine's shared root: " + why, fix),
            ("warn", "fake-dest's shared root: " + why, fix)])
        # a warning: doctor exits 0, and the mode stays the owner's to change
        self.assertRegex(self.doctor("--server", "fake-dest", code=0)[-1],
                         r"\AOK  nothing failed, 2 warnings  ")
        self.assertEqual(os.stat(self.top).st_mode & 0o777, 0o755)

    def test_a_host_that_cant_have_one_has_no_row(self):
        # the server's helper says it can't (its hello's shared_root)
        with with_helper(NOT_LINUX):
            self.assertEqual(self.rows(), [
                ("ok", "%s: %s" % (self.local, doctor.SHARED_NOT_MADE), None)])
        # nor this machine, off Linux
        with mock.patch.object(fsops, "LINUX", False), with_helper(NOT_LINUX):
            self.assertEqual(self.rows(), [])


class ClockTest(DoctorCase):
    """The server's clock and time zone against this machine's, after the handshake
    line; the fake server's hello moved by VCHARON_TEST_CLOCK_SHIFT and VCHARON_TEST_UTC_OFFSET."""

    def clock(self, shift, code):
        os.environ["VCHARON_TEST_CLOCK_SHIFT"] = str(shift)
        lines = self.doctor("--server", "fake-dest", code=code)
        dest = self.of(lines, "fake-dest")
        self.assertTrue(dest[1][0] in ("ok", "warn") and "handshake" in dest[1][1], lines)
        level, text = dest[2]
        m = re.match(r"\Aclock ([+-]\d+\.\d) s from this machine\Z", text)
        self.assertIsNotNone(m, lines)
        # the hello's one-way delay comes off the gap; a busy machine may make it large
        self.assertLess(abs(float(m.group(1)) - shift), 5, lines)
        return lines, level

    def test_warn_over_30_s(self):
        # one shift through the session; both signs and the 30 s edge are test_formatter's
        lines, level = self.clock(45, 0)
        self.assertEqual(level, "warn")
        at = next(i for i, line in enumerate(lines) if "  clock " in line)
        self.assertEqual(lines[at + 1].strip(), "fix: " + doctor.CLOCK_HINT)
        self.assertIn("clock +", lines[at])
        self.assertRegex(lines[-1], r"\AOK  nothing failed, 1 warning  ")
        # the gap is in the session's log line too
        with open(os.path.join(self.vcharon_home, "logs", "vcharon.log"),
                  encoding="utf-8") as f:
            self.assertRegex(f.read(), r"hello from fake-dest, clock \+\d+\.\d s:")

    def test_other_time_zone(self):
        local = time.localtime().tm_gmtoff
        os.environ["VCHARON_TEST_UTC_OFFSET"] = str(local + 3600)
        lines = self.doctor("--server", "fake-dest", code=0)
        text = "time zone %s, this machine %s" % (doctor.utc_text(local + 3600),
                                                  doctor.utc_text(local))
        self.assertIn(("warn", text), self.of(lines, "fake-dest"))
        at = lines.index("  warn  fake-dest  " + text)
        self.assertEqual(lines[at + 1].strip(), "fix: " + doctor.ZONE_HINT)

    def test_no_clock_line_without_a_destination(self):
        self.write_config("")
        lines = self.doctor(code=0)
        self.assertNotIn("clock", "\n".join(lines))

    def test_formatter(self):
        hello = {"time": 1000.0, "utc_offset": 28800}
        self.assertEqual(doctor.clock_checks(hello, 995.0, 28800),
                         [("ok", "clock +5.0 s from this machine", None)])
        self.assertEqual(doctor.clock_checks(hello, 1029.94, 28800),
                         [("ok", "clock -29.9 s from this machine", None)])
        self.assertEqual(doctor.clock_checks(hello, 1029.96, 28800),
                         [("warn", "clock -30.0 s from this machine", doctor.CLOCK_HINT)])
        self.assertEqual(doctor.clock_checks(hello, 1030.0, 28800),
                         [("warn", "clock -30.0 s from this machine", doctor.CLOCK_HINT)])
        self.assertEqual(doctor.clock_checks(hello, 955.0, 0),
                         [("warn", "clock +45.0 s from this machine", doctor.CLOCK_HINT),
                          ("warn", "time zone UTC+08:00, this machine UTC+00:00",
                           doctor.ZONE_HINT)])
        self.assertEqual(doctor.clock_checks({"utc_offset": -12600}, 0.0, 19800),
                         [("warn", "time zone UTC-03:30, this machine UTC+05:30",
                           doctor.ZONE_HINT)])
        # an older hello, or a field of the wrong type: no line
        self.assertEqual(doctor.clock_checks({}, 0.0, 0), [])
        self.assertEqual(doctor.clock_checks({"time": True, "utc_offset": "8"}, 0.0, 0), [])


class DistroTest(DoctorCase):
    """The server's distro from its hello: Debian 13 or later is ok, anything else a warning,
    never a failure; the fake server's /etc/os-release is VCHARON_TEST_OS_RELEASE's file."""

    def release(self, data):
        if data is None:
            os.environ["VCHARON_TEST_OS_RELEASE"] = os.path.join(self.tmp, "missing")
            return
        with open(self.os_release, "wb") as f:
            f.write(data)

    def test_each_case(self):
        # an old Debian and no os-release at all, through hello, doctor, --json and ping; every
        # other kind of file is test_platform's (FilesTest.test_os_release_to_the_warning), and
        # Debian 13's fields test_json's
        cases = [
            (b'ID=debian\nVERSION_ID="12"\nPRETTY_NAME="Debian GNU/Linux 12 (bookworm)"\n',
             "VCharon is tested on Debian 13 or later; it is ID=debian VERSION_ID=12 (Debian "
             "GNU/Linux 12 (bookworm))", ("debian", "12")),
            (None, "VCharon is tested on Debian 13 or later; its os-release names no distro "
                   "(no ID=)", (None, None))]
        for data, warning, fields in cases:
            with self.subTest(data=data):
                self.release(data)
                lines = self.doctor("--server", "fake-dest", code=0)
                dest = self.of(lines, "fake-dest")
                warns = [text for level, text in dest if level == "warn"]
                self.assertEqual(warns, [warning] if warning else [], lines)
                self.assertRegex(lines[-1], r"\AOK  nothing failed" + (", 1 warning  "
                                                                       if warning else "  "))
                doc = json.loads(self.run_cli("doctor", "--server", "fake-dest", "--json")[1])
                [server] = doc["servers"]
                self.assertEqual((server["distro_id"], server["distro_version"],
                                  server["tested"]), fields + (warning is None,))
                # ping says it too, as a warning line
                code, out, err = self.run_cli("ping", "fake-dest")
                self.assertEqual(code, 0, err)
                self.assertEqual([l for l in out.splitlines() if l.startswith("  warn ")],
                                 ["  warn     " + warning] if warning else [])
                if data is None:
                    os.environ["VCHARON_TEST_OS_RELEASE"] = self.os_release


class RowTest(DoctorCase):
    """One case per row of (DESIGN, "Failures before the helper runs"), each a FAIL on the
    fake-dest line with its message and fix, exit 1, and the destination's later checks skipped."""

    def failed(self, message, fix, *argv):
        lines = self.doctor(*argv, code=1)
        dest = self.of(lines, "fake-dest")
        self.assertEqual(dest[-1], ("FAIL", message), lines)
        at = lines.index("  FAIL  fake-dest  " + message)
        # a command in it as this box runs vcharon
        self.assertEqual(lines[at + 1], "                   fix: " + client_env.runnable(fix))
        # no session, no echo, no remote side of the jobs
        self.assertFalse(any("echo" in text for level, text in dest), lines)
        self.assertNotIn(("ok", "to.path %s: %s" % (os.path.join(self.home, "inbox"), WRITABLE)),
                         self.of(lines, "push"))
        self.assertNotIn(("ok", "from.path %s: a directory" % os.path.join(self.home, "outbox")),
                         self.of(lines, "pull"))
        # the local sides are still checked
        self.assertIn(("ok", "from.path %s: a directory" % self.src), self.of(lines, "push"))
        return lines

    def exit(self, rc, stderr=None):
        os.environ["FAKE_SSH_EXIT"] = str(rc)
        if stderr is not None:
            os.environ["FAKE_SSH_STDERR"] = stderr

    def test_exit_rows(self):
        # each a row of its own, told apart by ssh's exit code and stderr alone
        for rc, stderr, message, fix in (
                (255, "Host key verification failed.",
                 "ssh couldn't verify the host key of fake-dest",
                 "run ssh fake-dest once in a terminal"),
                (255, "ssh: connect to host h port 22: Connection refused",
                 "ssh couldn't reach fake-dest (Connection refused)", "check the host, port, VPN"),
                (127, "", "python3 wasn't found on fake-dest",
                 "install python3 on fake-dest, or set remote_python in vcharon.ini"),
                (126, "", "python3 isn't runnable on fake-dest",
                 "check remote_python in vcharon.ini"),
                (1, "", "ssh exited with code 1 before vcharon started on the server",
                 "a shell startup file on the server may have read stdin; see the log")):
            with self.subTest(message=message):
                self.exit(rc, stderr)
                self.failed(message, fix)

    def test_no_usable_key(self):
        self.exit(255, DENIED)
        self.failed("the server fake-dest accepts none of your keys (Permission denied)",
                    "add your public key to ~/.ssh/authorized_keys on fake-dest")

    def test_locked_key(self):
        # the fix line says to unlock it; the doctor never prompts, nor runs ssh-add, even in a
        # terminal with an agent to add to
        key = os.path.join(self.tmp, "id_ed25519")
        with open(key, "w") as f:
            f.write("k")
        self.exit(255, "debug1: Server accepts key: %s ED25519 SHA256:x\n%s" % (key, DENIED))
        os.environ.update(FAKE_SSH_UNLOCK_FILE=os.path.join(self.tmp, "unlocked"),
                          SSH_AUTH_SOCK=os.path.join(self.tmp, "agent.sock"))
        for terminal in (False, True):
            with self.subTest(terminal=terminal):
                self.terminal.return_value = terminal
                self.failed("ssh can't use your key %s: the server accepts it, but it's locked "
                            "by a passphrase" % key, "vcharon key fake-dest")
                self.input.assert_not_called()
                self.assertEqual(self.adds(), [])

    def test_not_runnable_with_an_accepted_key(self):
        # bash exits 126 with its own "Permission denied"; that's no locked key
        key = os.path.join(self.tmp, "id_ed25519")
        with open(key, "w") as f:
            f.write("k")
        self.terminal.return_value = True
        self.exit(126, "debug1: Server accepts key: %s ED25519 SHA256:x\n"
                       "bash: line 1: /usr/bin/python3: Permission denied" % key)
        self.failed("python3 isn't runnable on fake-dest", "check remote_python in vcharon.ini")
        self.input.assert_not_called()

    def test_python_too_old(self):
        real = bundle.loader_line
        self.patch(bundle, "loader_line", side_effect=lambda floor=vcharon.FLOOR: real((99, 0)))
        major, minor = sys.version_info[:2]
        self.failed("the server's python3 is %d.%d; vcharon needs 3.13 or later" % (major, minor),
                    "install python3 3.13 or later on fake-dest (Debian 13's is 3.13), or point "
                    "remote_python in vcharon.ini at one")

    def test_code_didnt_load(self):
        self.patch(bundle, "frame", return_value=struct.pack(">Q", 3) + b"abc")
        self.failed("the server couldn't load vcharon's code",
                    "this is a bug in vcharon; see the log")

    def test_stdin_eaten(self):
        os.environ["FAKE_SSH_EAT_STDIN"] = "100"
        lines = self.failed("ssh exited with code 1 before vcharon started on the server",
                            "a shell startup file on the server may have read stdin; see "
                            "the log")
        # the probe sends nothing on stdin, so it logged in; the session failed
        self.assertEqual(self.of(lines, "fake-dest")[0], ("ok", "logs in"))

    def test_no_marker_in_time(self):
        os.environ["FAKE_SSH_STALL"] = "5"
        with open(self.config, "a") as f:
            f.write("\n[vcharon]\nhandshake_timeout = 1\n")
        started = time.monotonic()
        self.failed("no answer from vcharon on fake-dest within 1 s", "authentication or a jump "
                    "host may be stuck; run ssh fake-dest in a terminal to see")
        self.assertLess(time.monotonic() - started, 4)

    def test_ssh_cant_start(self):
        missing = os.path.join(self.tmp, "no-such-ssh")
        self.patch(ssh, "ssh_prefix", side_effect=lambda settings: [missing])
        why = "couldn't start %s: %s" % (missing, start_failure_text(missing))
        lines = self.failed(why, "install the OpenSSH client, or set ssh_path in vcharon.ini")
        self.assertEqual(self.of(lines, "ssh"), [("FAIL", why)])


if __name__ == "__main__":
    unittest.main()
