"""The ssh command line, destination checks, and failures before the helper runs."""

from __future__ import annotations

import io
import os
import shutil
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

from vcharon import config, platform, proc, ssh, ssh_probe
from vcharon.proto import VCharonError

REMOTE = "python3 -I -c 'import sys,base64;exec(base64.b64decode(sys.stdin.buffer.readline()))'"


def settings(**overrides):
    base = {"ssh_path": "/usr/bin/ssh", "connect_timeout": 10, "handshake_timeout": 30,
            "idle_timeout": 300, "run_timeout": 0, "compress": False}
    base.update(overrides)
    return config.Settings(**base)


class CommandTest(unittest.TestCase):
    def argv(self, osn, probe=False, **overrides):
        with mock.patch.object(platform, "os_name", return_value=osn):
            return ssh.ssh_command(settings(**overrides), "devbox", probe=probe)

    def test_darwin(self):
        self.assertEqual(self.argv("darwin"), [
            "/usr/bin/ssh", "-T", "-e", "none", "-o", "BatchMode=yes",
            "-o", "ConnectTimeout=10", "-o", "ServerAliveInterval=15",
            "-o", "ServerAliveCountMax=3", "devbox", REMOTE])

    def test_control_master_off_on_windows_and_in_probes(self):
        off = ["-o", "ControlMaster=no", "-o", "ControlPath=none"]
        win = self.argv("windows", ssh_path="C:\\Windows\\System32\\OpenSSH\\ssh.exe")
        self.assertEqual(win[0], "C:\\Windows\\System32\\OpenSSH\\ssh.exe")
        self.assertEqual(win[12:16], off)
        self.assertEqual(win[-2:], ["devbox", REMOTE])
        probe = self.argv("linux", probe=True)
        self.assertEqual(probe[12:16], off)
        self.assertNotIn("ControlMaster=no", self.argv("linux"))

    def test_compress_and_timeouts(self):
        argv = self.argv("darwin", compress=True, connect_timeout=3, remote_python="python3.13")
        self.assertIn("ConnectTimeout=3", argv)
        self.assertEqual(argv[-3:], ["-C", "devbox", REMOTE.replace("python3", "python3.13", 1)])

    def test_check_dest(self):
        for dest in ("devbox", "me@host", "ssh://me@host:2222", "[fe80::1]", "a.b-c_d"):
            ssh.check_dest(dest)
        for dest in ("", "-oProxyCommand=x", "-", "a b", "a\tb", "a\nb", "a\x00b", "a\x7fb",
                     "a\u00a0b", "a\x85b"):
            with self.assertRaises(VCharonError) as cm:
                ssh.check_dest(dest)
            self.assertEqual(cm.exception.code, "config")
            self.assertEqual(cm.exception.exit_code, 3)


class ClassifyTest(unittest.TestCase):
    def classify(self, rc, tail=(), killed=None, **overrides):
        err = ssh.classify_exit(rc, list(tail), "devbox", settings(**overrides), killed=killed)
        self.assertEqual(err.code, "connect")
        self.assertEqual(err.exit_code, 4)
        self.assertEqual(err.tail, list(tail))
        return err

    def test_every_row(self):
        rows = [
            (255, ["Host key verification failed."], "host key", "run ssh devbox once"),
            (255, ["me@192.0.2.4: Permission denied (publickey)."], "Permission denied",
             "vcharon key devbox"),
            (255, ["ssh: connect to host 1.2.3.4 port 22: Connection refused"],
             "Connection refused", "check the host, port, VPN"),
            (255, ["ssh: connect to host x port 22: Operation timed out"], "timed out",
             "check the host, port, VPN"),
            # an alias in the wrong case goes to DNS: the fix says case counts
            (255, ["ssh: Could not resolve hostname nope: nodename nor servname provided"],
             "Could not resolve", "an alias must match a Host line in ~/.ssh/config exactly, "
             "case included"),
            (255, ["ssh: connect to host x port 22: No route to host"], "No route to host",
             "check the host"),
            (255, ["ssh: connect to host x port 22: Network is unreachable"],
             "Network is unreachable", "check the host"),
            (127, ["bash: python3: command not found"], "python3 wasn't found",
             "install python3 on devbox, or set remote_python"),
            (126, ["bash: /usr/bin/python3: Permission denied"], "isn't runnable",
             "check remote_python"),
            (90, ["vcharon: the server's Python is 3.9; vcharon needs 3.13 or later"],
             "the server's python3 is 3.9; vcharon needs 3.13 or later",
             "install python3 3.13 or later on devbox"),
            # 3.11 and 3.12 (Debian 12, Ubuntu 24.04) are below the floor too
            (90, ["vcharon: the server's Python is 3.11; vcharon needs 3.13 or later"],
             "the server's python3 is 3.11; vcharon needs 3.13 or later",
             "install python3 3.13 or later on devbox"),
            (90, ["vcharon: the server's Python is 3.12; vcharon needs 3.13 or later"],
             "the server's python3 is 3.12; vcharon needs 3.13 or later",
             "point remote_python in vcharon.ini at one"),
            (90, ["something else"], "the server's python3 is too old; vcharon needs 3.13",
             "point remote_python in vcharon.ini at one"),
            (91, ["vcharon: bad bundle: short body"], "couldn't load vcharon's code",
             "bug in vcharon"),
            (1, ["boom"], "ssh exited with code 1 before vcharon started",
             "a shell startup file"),
            # ssh's last line in the error itself: a watcher shows only the error and its fix
            (255, ["debug1: x", "kex_exchange_identification: read: Connection reset by peer",
                   ""],
             "ssh exited with code 255 before vcharon started on the server (ssh: "
             "kex_exchange_identification: read: Connection reset by peer)",
             "try again; if it keeps failing, run ssh devbox in a terminal to see why"),
            (255, [], "ssh exited with code 255 before vcharon started on the server",
             "run ssh devbox in a terminal"),
        ]
        for rc, tail, message, hint in rows:
            err = self.classify(rc, tail)
            self.assertIn(message, err.message, (rc, tail))
            self.assertIn(hint, err.hint, (rc, tail))

    def test_order(self):
        # a host key failure wins over Permission denied, and 126 over its stderr text
        err = self.classify(255, ["Host key verification failed.", "Permission denied"])
        self.assertIn("host key", err.message)
        self.assertIn("isn't runnable", self.classify(126, ["Permission denied"]).message)

    def test_remote_python_in_hints(self):
        err = self.classify(127, remote_python="/opt/py3/bin/python3")
        self.assertIn("/opt/py3/bin/python3", err.message)
        self.assertIn("/opt/py3/bin/python3", err.hint)

    def test_watchdog_kill(self):
        for killed, seconds in (("handshake", 30), ("run", 45)):
            err = self.classify(-9, ["Permission denied"], killed=killed, run_timeout=45)
            self.assertEqual(err.message, "no answer from vcharon on devbox within %d s" % seconds)
            self.assertIn("authentication or a jump host may be stuck", err.hint)
            self.assertIn("run ssh devbox in a terminal", err.hint)

    def test_killed_by_a_signal(self):
        self.assertIn("killed by signal 9", self.classify(-9).message)

    def test_startup_file_hint_only_off_255(self):
        # A startup file that eats stdin makes the bootstrap exit 1; 255 is ssh's own failure.
        self.assertIn("shell startup file", self.classify(1, ["SyntaxError"]).hint)
        self.assertNotIn("shell startup file", self.classify(255, ["mux_client: x"]).hint)


class KillTest(unittest.TestCase):
    def session(self, marker_seen):
        s = ssh.Session(settings(), "devbox", mock.Mock())
        s._proc = mock.Mock()
        s._proc.poll.return_value = None
        s._marker_seen = marker_seen
        return s

    def test_no_handshake_kill_once_the_marker_arrived(self):
        # the watchdog saw no marker, then the marker arrived before it could kill
        s = self.session(marker_seen=True)
        self.assertFalse(s.kill("handshake"))
        s._proc.kill.assert_not_called()
        self.assertIsNone(s._killed)
        self.assertTrue(s.kill("idle"))
        s._proc.kill.assert_called_once_with()
        self.assertEqual(s._killed, "idle")

    def test_handshake_kill(self):
        s = self.session(marker_seen=False)
        self.assertTrue(s.kill("handshake"))
        s._proc.kill.assert_called_once_with()
        self.assertEqual(s._killed, "handshake")


class QueueTest(unittest.TestCase):
    def test_bounded_by_bytes(self):
        q = ssh._FrameQueue(100)
        # one item bigger than the limit still passes into an empty queue
        q.put("big", 500)
        done = threading.Event()

        def put_more():
            q.put("next", 10)
            done.set()

        threading.Thread(target=put_more, daemon=True).start()
        time.sleep(0.2)
        self.assertFalse(done.is_set())
        self.assertEqual(q.get(1), "big")
        self.assertTrue(done.wait(2))
        self.assertEqual(q.get(1), "next")
        self.assertIs(q.get(0.05), ssh._EMPTY)

    def test_close_wakes_a_blocked_put(self):
        q = ssh._FrameQueue(10)
        q.put("a", 10)
        done = threading.Event()
        threading.Thread(target=lambda: (q.put("b", 10), done.set()), daemon=True).start()
        time.sleep(0.2)
        self.assertFalse(done.is_set())
        q.close()
        self.assertTrue(done.wait(2))
        self.assertIs(q.get(0.05), ssh._EMPTY)


# the line as measured against a real server
AGENT_LINE = ('debug1: Server accepts key: "me@laptop" RSA '
              'SHA256:abcDEF0123456789abcDEF0123456789abcDEF01234 agent')


class SshAddPrefixTest(unittest.TestCase):
    def prefix(self, osn, path):
        with mock.patch.object(platform, "os_name", return_value=osn):
            return ssh.ssh_add_prefix(settings(ssh_path=path))

    def test_next_to_ssh(self):
        self.assertEqual(self.prefix("linux", "/usr/bin/ssh"), ["/usr/bin/ssh-add"])
        self.assertEqual(self.prefix("darwin", "/opt/homebrew/bin/ssh"),
                         ["/opt/homebrew/bin/ssh-add"])
        self.assertEqual(self.prefix("windows", "C:\\Windows\\System32\\OpenSSH\\ssh.exe"),
                         ["C:\\Windows\\System32\\OpenSSH\\ssh-add.exe"])
        self.assertEqual(self.prefix("windows", "C:\\Tools\\SSH.EXE"),
                         ["C:\\Tools\\ssh-add.exe"])


class ProbeCommandTest(unittest.TestCase):
    def test_v_after_the_prefix(self):
        with mock.patch.object(platform, "os_name", return_value="linux"):
            argv = ssh_probe.probe_command(settings(), "devbox")
            self.assertEqual(argv[:2], ["/usr/bin/ssh", "-v"])
            self.assertEqual(argv[1:], ["-v"] + ssh.ssh_command(settings(), "devbox",
                                                                 probe=True)[1:])
            self.assertIn("ControlMaster=no", argv)
            self.assertIn("ControlPath=none", argv)
            self.assertIn("BatchMode=yes", argv)
            self.assertEqual(argv[-2:], ["devbox", REMOTE])
            with mock.patch.object(ssh, "ssh_prefix", lambda s: ["python3", "fake_ssh.py"]):
                argv = ssh_probe.probe_command(settings(), "devbox")
            self.assertEqual(argv[:3], ["python3", "fake_ssh.py", "-v"])
            self.assertEqual(argv[-1], REMOTE)


class ParseAcceptedTest(unittest.TestCase):
    def test_lines(self):
        fp = "SHA256:abcDEF0123456789"
        cases = [
            ("debug1: Server accepts key: /home/me/.ssh/id_ed25519 ED25519 %s" % fp,
             ("/home/me/.ssh/id_ed25519", "ED25519", False)),
            ("debug1: Server accepts key: /home/me/.ssh/id_rsa RSA %s explicit agent" % fp,
             ("/home/me/.ssh/id_rsa", "RSA", True)),
            ("debug1: Server accepts key: /k ECDSA-SK %s token" % fp, ("/k", "ECDSA-SK", False)),
            ("debug1: Server accepts key: /k ED25519-SK %s explicit authenticator agent" % fp,
             ("/k", "ED25519-SK", True)),
            ("debug1: Server accepts key: /k RSA MD5:aa:bb", ("/k", "RSA", False)),
            (AGENT_LINE, ('"me@laptop"', "RSA", True)),
            # ssh's log doubles a backslash
            ("debug1: Server accepts key: C:\\\\Users\\\\A B/.ssh/id_ed25519 ED25519 %s" % fp,
             ("C:\\Users\\A B/.ssh/id_ed25519", "ED25519", False)),
            ("debug1: Server accepts key: just a comment", ("just a comment", "", False)),
            ("debug1: Server accepts key: my key agent", ("my key", "", True)),
        ]
        for line, want in cases:
            with self.subTest(line=line):
                self.assertEqual(tuple(ssh_probe.parse_accepted(line)), want)

    def test_other_lines(self):
        for line in ("debug1: Offering public key: /k RSA SHA256:x", "", "Server accepts key",
                     # the phrase in the middle of a line, as remote stderr could print it
                     "x debug1: Server accepts key: /k RSA SHA256:x",
                     "Server accepts key: /k RSA SHA256:x"):
            self.assertIsNone(ssh_probe.parse_accepted(line), line)

    def test_escapes_are_decoded(self):
        """ssh's log escapes the ident as strnvis(VIS_SAFE | VIS_OCTAL) does."""
        cases = [("k\\\\ey\\303\\251", "k\\eyé"),
                 ("C:\\\\Users\\\\A B/.ssh/id_ed25519", "C:\\Users\\A B/.ssh/id_ed25519"),
                 ("\\344\\270\\255/id", "中/id"),
                 # a lone backslash, or fewer than 3 octal digits, stays as it is
                 ("a\\b", "a\\b"), ("a\\", "a\\"), ("a\\12", "a\\12"), ("a\\12x", "a\\12x"),
                 ("a\\8123", "a\\8123"),
                 # bytes that aren't UTF-8 survive as surrogates
                 ("a\\377", "a\udcff")]
        for printed, ident in cases:
            with self.subTest(printed=printed):
                line = "debug1: Server accepts key: %s RSA SHA256:x" % printed
                self.assertEqual(ssh_probe.parse_accepted(line).ident, ident)


class ProbeKeyTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.mkdtemp(prefix="vcharon-test-")
        self.addCleanup(shutil.rmtree, tmp, True)
        self.a = os.path.join(tmp, "id_a")
        self.b = os.path.join(tmp, "id b")
        for path in (self.a, self.b):
            with open(path, "w") as f:
                f.write("key")

    def probe(self, rc, *keys):
        return ssh_probe.Probe(rc, [], [ssh_probe.AcceptedKey(*k) for k in keys], None)

    def test_probe_key(self):
        comment = ('"c@h"', "RSA", True)
        a, b = (self.a, "RSA", False), (self.b, "ED25519", True)
        self.assertIsNone(ssh_probe.probe_key(self.probe(0)))
        self.assertIsNone(ssh_probe.probe_key(self.probe(255)))
        # a login: the last accepted key is the one that logged in
        self.assertEqual(ssh_probe.probe_key(self.probe(0, a, comment)).ident, '"c@h"')
        # a failure: the first file that isn't the agent's, else the first key
        self.assertEqual(ssh_probe.probe_key(self.probe(255, comment, b, a)).ident, self.a)
        self.assertEqual(ssh_probe.probe_key(self.probe(255, comment, b)).ident, '"c@h"')
        missing = (self.a + "-gone", "RSA", False)
        got = ssh_probe.probe_key(self.probe(255, missing, comment))
        self.assertEqual(got.ident, self.a + "-gone")

    def test_escaped_file_is_a_file(self):
        # a key file with a non-ASCII name, as ssh prints it
        path = os.path.join(os.path.dirname(self.a), "id_é")
        with open(path, "w") as f:
            f.write("key")
        printed = "".join(chr(b) if 32 <= b < 127 and b != 92 else "\\%03o" % b
                          for b in path.encode("utf-8")).replace("\\134", "\\\\")
        self.assertNotEqual(printed, path)
        key = ssh_probe.parse_accepted("debug1: Server accepts key: %s ED25519 SHA256:x" % printed)
        self.assertEqual(key.ident, path)
        self.assertEqual(ssh_probe.key_kind(key), "file")

    def test_relative_ident_isnt_a_file(self):
        # a name the server made up can't point at a file in the current directory
        old = os.getcwd()
        os.chdir(os.path.dirname(self.a))
        self.addCleanup(os.chdir, old)
        for flag, kind in ((False, "other"), (True, "agent")):
            key = ssh_probe.AcceptedKey("id_a", "RSA", flag)
            self.assertEqual(ssh_probe.key_kind(key), kind)
        # after a failure, the relative name isn't taken for the file key
        accepted = [ssh_probe.AcceptedKey("id_a", "RSA", False),
                    ssh_probe.AcceptedKey(self.a, "RSA", False)]
        got = ssh_probe.probe_key(ssh_probe.Probe(255, [], accepted, None))
        self.assertEqual(got.ident, self.a)

    def test_key_kind(self):
        kinds = [((self.a, "RSA", False), "file"), ((self.b, "RSA", True), "file+agent"),
                 (('"c@h"', "RSA", True), "agent"), ((self.a + "-gone", "RSA", False), "other")]
        for key, kind in kinds:
            self.assertEqual(ssh_probe.key_kind(ssh_probe.AcceptedKey(*key)), kind, key)


class VerboseProbeTest(unittest.TestCase):
    """verbose_probe with proc.run replaced: what it parses and classifies."""

    def probe(self, rc, err):
        calls = []

        def run(argv, timeout, new_session=False):
            calls.append((argv, timeout, new_session))
            return proc.Ran(rc, b"", err if isinstance(err, bytes) else err.encode("utf-8"))

        self.log = mock.Mock()
        with mock.patch.object(proc, "run", run), \
                mock.patch.object(platform, "os_name", return_value="linux"):
            probe = ssh_probe.verbose_probe(settings(handshake_timeout=17), "devbox", self.log)
        self.calls = calls
        return probe

    def test_runs_in_a_new_session_on_posix(self):
        self.probe(0, "")
        [(argv, timeout, new_session)] = self.calls
        self.assertEqual(argv[1], "-v")
        self.assertEqual(timeout, 17)
        self.assertEqual(new_session, os.name == "posix")

    def test_classifies_only_ssh_own_lines(self):
        probe = self.probe(255, "debug1: Host key verification failed. (a debug line)\n"
                                "ssh: connect to host x port 22: Connection refused\n")
        self.assertEqual(probe.error.message, "ssh couldn't reach devbox (Connection refused)")
        self.assertEqual(probe.error.tail, ["ssh: connect to host x port 22: Connection refused"])

    def test_denied_ignores_debug_lines(self):
        probe = self.probe(255, "debug1: Permission denied, says a debug line\nboom\n")
        self.assertFalse(ssh_probe.denied(probe))
        self.assertTrue(ssh_probe.denied(self.probe(255, "x@h: Permission denied (publickey).\n")))

    def test_denied_needs_ssh_own_exit(self):
        # bash's "Permission denied" for a remote_python it can't run exits 126
        probe = self.probe(126, "debug1: Server accepts key: /k RSA SHA256:x\n"
                                "bash: line 1: /usr/bin/python3: Permission denied\n")
        self.assertFalse(ssh_probe.denied(probe))
        self.assertIn("isn't runnable", probe.error.message)

    def test_stops_at_authenticated(self):
        # after the login, stderr is the server's, which could forge a line
        probe = self.probe(0, "debug1: Server accepts key: /real RSA SHA256:x\n"
                              "Authenticated to devbox ([192.0.2.1]:22) using \"publickey\".\n"
                              "debug1: Server accepts key: /forged RSA SHA256:y agent\n")
        self.assertEqual([k.ident for k in probe.accepted], ["/real"])
        probe = self.probe(0, "Authenticated to devbox ([192.0.2.1]:22) using \"publickey\".\n"
                              "debug1: Server accepts key: /forged RSA SHA256:y\n")
        self.assertEqual(probe.accepted, [])

    def test_windows_code_page_line_by_line(self):
        # a line in the ANSI code page doesn't garble a UTF-8 line next to it
        message = "ssh: Could not resolve hostname devbox: 不知道。"
        err = ("debug1: Reading \u00e9\n".encode("utf-8") + message.encode("gbk") + b"\r\n")
        with mock.patch.object(proc, "WINDOWS", True), \
                mock.patch.object(proc, "CHILD_ENCODINGS", ["gbk"]):
            probe = self.probe(255, err)
        self.assertEqual(probe.lines, ["debug1: Reading \u00e9", message])
        self.assertEqual(probe.error.tail, [message])

    def test_windows_code_page_escaped(self):
        # Win32-OpenSSH escapes the ANSI code page's bytes of the system's text in its log
        line = (b"ssh: Could not resolve hostname h: \\262\\273\\326\\252\\265\\300\\325\\342"
                b"\\321\\371\\265\\304\\326\\367\\273\\372\\241\\243\r\n")
        with mock.patch.object(proc, "WINDOWS", True), \
                mock.patch.object(proc, "CHILD_ENCODINGS", ["gbk"]):
            probe = self.probe(255, line)
        message = "ssh: Could not resolve hostname h: 不知道这样的主机。"
        self.assertEqual(probe.lines, [message])
        self.assertEqual(probe.error.tail, [message])

    def test_escapes_only_up_to_authenticated(self):
        # after the login, stderr is the server's own text, which ssh doesn't escape
        probe = self.probe(1, "debug1: Server accepts key: /k\\303\\251 RSA SHA256:x\n"
                              "debug1: a \\\\ b \\q\n"
                              "Authenticated to devbox ([192.0.2.1]:22) using \"publickey\".\n"
                              "a \\262 \\\\ b\n")
        self.assertEqual(probe.lines, ["debug1: Server accepts key: /k\u00e9 RSA SHA256:x",
                                       "debug1: a \\ b \\q",
                                       "Authenticated to devbox ([192.0.2.1]:22) using "
                                       "\"publickey\".",
                                       "a \\262 \\\\ b"])
        self.assertEqual([k.ident for k in probe.accepted], ["/k\u00e9"])

    def test_log_keeps_escapes(self):
        self.probe(255, "ssh: x \\262\n")
        self.log.debug.assert_called_once_with("probe stderr: ssh: x \\262")


class ReadStderrTest(unittest.TestCase):
    """The session's stderr reader keeps each line as bytes, decoded for errors and the log."""

    def session(self, data):
        session = types.SimpleNamespace(
            _proc=types.SimpleNamespace(stderr=io.BytesIO(data)),
            _lock=threading.Lock(), _tail=[], log=mock.Mock())
        ssh.Session._read_stderr(session)
        return session

    def test_windows_code_page(self):
        message = "ssh: Could not resolve hostname devbox: 不知道。"
        with mock.patch.object(proc, "WINDOWS", True), \
                mock.patch.object(proc, "CHILD_ENCODINGS", ["gbk"]):
            session = self.session(message.encode("gbk") + b"\r\n")
            self.assertEqual(ssh.Session._tail_lines(session), [message])
        session.log.info.assert_called_once_with("stderr: " + message)

    def test_own_lines_undo_escapes(self):
        # ssh's own failure: its escapes undone; else the text stays as it came
        session = self.session(b"ssh: x \\344\\270\\215\r\na \\\\ b\n")
        self.assertEqual(ssh.Session._tail_lines(session, own=True),
                         ["ssh: x \u4e0d", "a \\ b"])
        self.assertEqual(ssh.Session._tail_lines(session),
                         ["ssh: x \\344\\270\\215", "a \\\\ b"])


class UnvisTest(unittest.TestCase):
    """ssh's log escapes, undone as bytes (unvis_bytes) and as text (unvis, own_text)."""

    def test_unvis_bytes(self):
        for data, want in [(b"a\\\\b", b"a\\b"), (b"a\\b", b"a\\b"), (b"C:\\Users", b"C:\\Users"),
                           (b"\\262\\273", b"\xb2\xbb"), (b"\\0412", b"!2"), (b"\\777", b"\\777"),
                           (b"\\26", b"\\26"), (b"x\\", b"x\\"), (b"\\\\262", b"\\262")]:
            with self.subTest(data=data):
                self.assertEqual(ssh.unvis_bytes(data), want)

    def test_unvis_keeps_text_and_surrogates(self):
        self.assertEqual(ssh.unvis("\u00e9 \\303\\251 \\377"), "\u00e9 \u00e9 \udcff")

    def test_own_text_utf8(self):
        # ssh escapes UTF-8's bytes too (measured: OpenSSH 10.0 on Linux, LC_ALL=C.UTF-8)
        with mock.patch.object(proc, "WINDOWS", False):
            self.assertEqual(ssh.own_text(b"h \\344\\270\\215\\345\\217\\257"),
                             "h \u4e0d\u53ef")
            # not UTF-8 and not Windows: replacement characters
            self.assertEqual(ssh.own_text(b"h \\262\\273"), "h \ufffd\ufffd")

    def test_own_text_windows_code_page(self):
        with mock.patch.object(proc, "WINDOWS", True), \
                mock.patch.object(proc, "CHILD_ENCODINGS", ["cp936"]):
            self.assertEqual(ssh.own_text(b"\\262\\273\\326\\252\\241\\243"),
                             "\u4e0d\u77e5\u3002")


if __name__ == "__main__":
    unittest.main()
