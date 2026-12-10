"""vcharon update: replace this binary with the latest GitHub release (DESIGN, "Self-update");
client. Only that command imports this module.

The only network call vcharon makes besides ssh, and only when update is run: there is no
version check at start-up. Standard library only (urllib, tarfile, zipfile, hashlib): a
dependency would go into the binary this replaces.

What an update means depends on how vcharon was installed (install.detect): a standalone
binary is replaced in place (apply_update); pipx, uv, pip and a checkout belong to another
tool, so the command that updates them is printed and nothing is changed.

The order of the swap is the point:

  1. download the archive into a temp folder inside the binary's own folder, so the last
     rename stays on one filesystem (the system temp folder is often another mount: EXDEV);
  2. check the release's .sha256 (a mismatch fails; a release without one warns and goes on,
     as the installers do);
  3. extract only the binary, to a path of our choosing, never extractall: an archive member
     with ../ or an absolute path has nowhere to go;
  4. run the new binary's --version and require the release's version: a Linux binary built
     against a newer glibc, a cut-short download, a wrong asset all fail here, while the old
     binary is still in place;
  5. replace. POSIX: os.replace over the running binary, which keeps running from its own
     inode. Windows: a running .exe can't be replaced or deleted, but it can be renamed, so
     it becomes <name>.old-<unix time> and the new one moves in; a failed move renames the old
     one back. Every later start deletes the .old-* copies it can (install.sweep_old).

After the swap the running process imports nothing more: a one-file binary reads its code from
its own file by path, which is the new one now (DESIGN, "Running watchers"). So the skill copies
vcharon wrote are rewritten by the new binary, run as a child (refresh_skills): this process is
the old version, and its skill text is the old one."""

from __future__ import annotations

import contextlib
import dataclasses
import functools
import hashlib
import http.client
import json
import os
import platform as pyplatform
import re
import shutil
import ssl
import stat
import sys
import tarfile
import tempfile
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import zipfile
import zlib

from . import VERSION, client_env, command, install, platform, proc, proto, skill
from .command import say
from .proto import VCharonError

REPO = install.REPO
API_ROOT = "https://api.github.com/"
# read in this order; the first one set is sent
TOKEN_VARS = ("GITHUB_TOKEN", "GH_TOKEN")
API_LATEST = "%srepos/%s/releases/latest" % (API_ROOT, REPO)
# the first 30 releases GitHub lists, pre-releases and drafts among them: what --rc reads
API_RELEASES = "%srepos/%s/releases?per_page=30" % (API_ROOT, REPO)
RELEASES_URL = install.RELEASES_URL

# Per socket operation, not per transfer: a stalled read is the guard, not a slow download.
META_TIMEOUT = 15
DOWNLOAD_TIMEOUT = 120
# The new binary's --version: a one-file binary unpacks itself first, seconds on a cold cache.
SMOKE_TIMEOUT = 90
# The most the binary in an archive may hold; a bigger one is refused, never written.
MAX_BINARY = 200 * 1000 * 1000
# Windows' rename of the running binary, and the move of the new one: antivirus often holds a
# new file for a moment, so a few tries over about two seconds.
RENAME_TRIES = 5
RENAME_WAIT = 0.5
# temp folders in the binary's folder, and how old one must be before a later run removes it
WORK_PREFIX = ".vcharon-update-"
STALE_AFTER = 3600.0

USER_AGENT = "vcharon/%s (+https://github.com/%s)" % (VERSION, REPO)

# the fix lines, by kind of failure
RETRY_FIX = "nothing was changed; try again later, or download it from %s" % RELEASES_URL
NETWORK_FIX = "check this machine's network, then try again"
RATE_FIX = "wait a few minutes, or set GITHUB_TOKEN, then try again"
# a rejected token fails every try the same way until it is changed
BAD_TOKEN_FIX = "unset or renew %s, then try again"
PIPX_FIX = "install with pipx instead: pipx install %s" % install.GIT_SPEC
# a release whose asset is wrong: trying again gets the same asset
BROKEN_FIX = ("nothing was changed; the release's download looks broken: see %s, or %s"
              % (RELEASES_URL, PIPX_FIX))
# the downloaded binary didn't run here: on Linux most often a glibc older than the
# release's build machine's
SMOKE_FIX = "nothing was changed; this machine can't run the release's binary: " + PIPX_FIX
SMOKE_FIX_LINUX = ("nothing was changed; this Linux may be older than the binary needs (its "
                   "glibc): " + PIPX_FIX)


class UpdateError(Exception):
    """What stopped an update. kind: the reason, --json's "error"; fix: the line that says
    what to do. Every kind exits 1 (DESIGN, "Self-update")."""

    def __init__(self, kind, message, fix=RETRY_FIX):
        Exception.__init__(self, message)
        self.kind = kind
        self.message = message
        self.fix = fix


# --- versions ---

# <numbers>[<pre-release label><n>], after a leading v; what follows (+build, a -suffix that
# isn't a label) is ignored
_VERSION = re.compile(r"\A[vV]?(\d+(?:\.\d+)*)(?:[-._]?([A-Za-z]+)[-._]?(\d*))?")
# pre-release labels, in order; an unknown label ranks lowest, below every final release
_PRE = {"dev": 0, "a": 1, "alpha": 1, "b": 2, "beta": 2, "c": 3, "pre": 3, "preview": 3,
        "rc": 3}
# post-release labels: they sort above the final release (0.1.0.post1 is after 0.1.0)
_POST = ("post", "rev", "r")


def parse_version(text):
    """"v0.3.1" -> ((0, 3, 1), (1,)); "0.1.0rc2" -> ((0, 1, 0), (0, 3, 2)): the numbers, then
    a pre-release's (0, rank, n), which sorts below a final release's (1,), and a post-release's
    (2, n), above it ("0.1.0.post1" -> ((0, 1, 0), (2, 1))). None when nothing numeric is
    there. Lenient, since a tag is typed by a person: a leading v, a +build tail and a short 0.4
    are taken. A release candidate is tagged before the final, so 0.1.0rc1 < 0.1.0rc2 < 0.1.0
    must each sort as newer than the one before (update --rc goes rc1, rc2, final)."""
    if not isinstance(text, str):
        return None
    m = _VERSION.match(text.strip().split("+")[0])
    if m is None:
        return None
    numbers = tuple(int(n) for n in m.group(1).split("."))
    label = (m.group(2) or "").lower()
    if not label:
        return numbers, (1,)
    if label in _POST:
        return numbers, (2, int(m.group(3) or 0))
    return numbers, (0, _PRE.get(label, -1), int(m.group(3) or 0))


def compare(a, b):
    """-1, 0 or 1 as version a is older than, the same as or newer than b; None when either
    doesn't parse. 0.4 is 0.4.0."""
    pa, pb = parse_version(a), parse_version(b)
    if pa is None or pb is None:
        return None
    width = max(len(pa[0]), len(pb[0]))
    ka = (pa[0] + (0,) * (width - len(pa[0])), pa[1])
    kb = (pb[0] + (0,) * (width - len(pb[0])), pb[1])
    return (ka > kb) - (ka < kb)


def is_prerelease(text):
    """Whether the version text has a pre-release label (an unknown label counts: it sorts
    below the final release too). False when it doesn't parse."""
    parsed = parse_version(text)
    return parsed is not None and parsed[1][0] == 0


def is_newer(candidate, current):
    """Whether the tag candidate is a later version than current. A tag that doesn't parse is
    never newer: claiming an update that isn't there would swap the binary for nothing."""
    return compare(candidate, current) == 1


# --- the platform's release asset ---

def platform_asset():
    """This machine's asset name, or None when no binary is published for it: linux-x64,
    darwin-arm64 and win-x64, as release.yml builds them and install.sh and install.ps1 pick
    them. An Intel Mac and Linux arm64 install with pipx."""
    system = pyplatform.system()
    machine = pyplatform.machine().lower()
    if system == "Linux" and machine in ("x86_64", "amd64"):
        return "vcharon-linux-x64"
    if system == "Darwin" and machine in ("arm64", "aarch64"):
        return "vcharon-darwin-arm64"
    if system == "Windows" and machine in ("amd64", "x86_64"):
        return "vcharon-win-x64"
    return None


def archive_name(base):
    """The archive the update downloads: Windows' is a .zip holding vcharon.exe, the others'
    a .tar.gz holding vcharon."""
    return base + (".zip" if base.endswith("-win-x64") else ".tar.gz")


# --- GitHub releases ---

@dataclasses.dataclass(frozen=True)
class Release:
    """One GitHub release, as much as an update needs."""

    tag: str
    # the tag without its leading v: what the binary's --version prints
    version: str
    # html_url, for the notes
    url: str
    published_at: str
    # asset name -> browser_download_url
    assets: dict = dataclasses.field(default_factory=dict)
    # GitHub's "prerelease": published as a pre-release
    prerelease: bool = False


def latest_release(timeout=META_TIMEOUT, pre=False):
    """The repo's latest published release, or UpdateError. Without pre, releases/latest,
    not the first of releases: GitHub leaves out drafts and pre-releases there. With pre, the
    highest version among the newest releases, pre-releases included (newest_release)."""
    if pre:
        return newest_release(timeout)
    return _release(_get_json(API_LATEST, timeout))


def newest_release(timeout=META_TIMEOUT):
    """The highest version among the first 30 releases GitHub lists, pre-releases
    included, or UpdateError. Drafts and tags that don't parse are skipped. By version, not
    list order: GitHub doesn't document the order, and a 0.4.2 fix tagged after 0.5.0rc1 can
    come first."""
    data = _get_json(API_RELEASES, timeout, want=list)
    tags = [one for one in data if isinstance(one, dict) and not one.get("draft")
            and parse_version(_tag(one)) is not None]
    if not tags:
        raise UpdateError("no_release", "the GitHub API listed no published release with a "
                          "version tag", "see %s" % RELEASES_URL)
    return _release(max(tags, key=functools.cmp_to_key(
        lambda a, b: compare(_tag(a), _tag(b)))))


def _tag(data):
    """A release's tag_name, stripped; "" when there is none."""
    tag = data.get("tag_name")
    return tag.strip() if isinstance(tag, str) else ""


def _release(data):
    """The Release of one release's JSON object, or UpdateError when it has no tag."""
    tag = data.get("tag_name")
    if not isinstance(tag, str) or not tag.strip():
        raise UpdateError("no_release", "the GitHub API returned a release with no tag",
                          "see %s" % RELEASES_URL)
    tag = tag.strip()
    # one leading v, as the release job strips it: a vv1.0 tag would otherwise disagree with
    # the version the binary prints
    version = tag[1:] if tag[:1] in ("v", "V") else tag
    assets = {}
    for asset in data.get("assets") or []:
        if isinstance(asset, dict) and asset.get("name") and asset.get("browser_download_url"):
            assets[asset["name"]] = asset["browser_download_url"]
    return Release(tag=tag, version=version,
                   url=data.get("html_url") or "%s/tag/%s" % (RELEASES_URL, tag),
                   published_at=data.get("published_at") or "", assets=assets,
                   prerelease=data.get("prerelease") is True)


class _StripAuthOnRedirect(urllib.request.HTTPRedirectHandler):
    """Drops Authorization on a redirect to another host, and follows no redirect off https.
    urllib sends the first request's headers on a redirect, and GitHub sends asset downloads
    to another host: a GITHUB_TOKEN must reach api.github.com only."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is None:
            return new
        if urllib.parse.urlsplit(newurl).scheme.lower() != "https":
            # _open checks only the first URL; None makes urllib raise the HTTPError
            return None
        if _host(newurl) != _host(req.full_url):
            for name in [k for k in new.headers if k.lower() == "authorization"]:
                del new.headers[name]
        return new


def _host(url):
    return urllib.parse.urlsplit(url).netloc.lower()


# What a read can raise besides OSError: http.client.IncompleteRead (a body cut short) is an
# HTTPException, which an `except OSError` lets through as a traceback.
_READ_ERRORS = (OSError, http.client.HTTPException)

# The OS's CA bundle, first found wins. A binary's OpenSSL looks for CAs at a path from the
# build machine, which a user's machine may not have; there is no certifi in the standard
# library, so the system's own bundle stands in.
_CA_BUNDLES = (
    "/etc/ssl/cert.pem",                    # macOS, Alpine, the BSDs
    "/etc/ssl/certs/ca-certificates.crt",   # Debian, Ubuntu, Arch
    "/etc/pki/tls/certs/ca-bundle.crt",     # Fedora, RHEL
    "/etc/ssl/ca-bundle.pem",               # openSUSE
)


def _ssl_context():
    """A verifying context that finds CAs: a system bundle only when OpenSSL's own default CA
    file is missing and SSL_CERT_FILE and SSL_CERT_DIR are unset. Windows reads its own
    certificate store."""
    ctx = ssl.create_default_context()
    if os.environ.get("SSL_CERT_FILE") or os.environ.get("SSL_CERT_DIR"):
        return ctx
    default = ssl.get_default_verify_paths().cafile
    if default and os.path.isfile(default):
        return ctx
    for bundle in _CA_BUNDLES:
        if os.path.isfile(bundle):
            with contextlib.suppress(OSError, ssl.SSLError):
                ctx.load_verify_locations(cafile=bundle)
                break
    return ctx


_opener = None


def _open(url, timeout):
    """url opened for reading, or UpdateError: the module's one network call (the tests
    replace it; three replace _opener under it)."""
    global _opener
    # https only: build_opener keeps urllib's file: and ftp: handlers, and asset URLs come
    # from the release's JSON
    if urllib.parse.urlsplit(url).scheme.lower() != "https":
        raise UpdateError("bad_url", "refusing to fetch a URL that isn't https: %s" % url)
    if _opener is None:
        _opener = urllib.request.build_opener(
            urllib.request.HTTPSHandler(context=_ssl_context()), _StripAuthOnRedirect())
    # A token only for the API, to get past its 60 calls an hour per address on a shared NAT;
    # never sent with an asset download (public, and on another host).
    token_var = None
    if url.startswith(API_ROOT):
        token_var = next((name for name in TOKEN_VARS if os.environ.get(name)), None)
    try:
        try:
            return _opener.open(_request(url, token_var), timeout=timeout)
        except urllib.error.HTTPError as e:
            if e.code != 401 or not token_var:
                raise
            _close(e)
        # A stale or revoked token: the release is public, so the call works without it, and
        # every later try would fail on the same token
        try:
            return _opener.open(_request(url, None), timeout=timeout)
        except urllib.error.HTTPError as e:
            # 403/429: the limit a valid token gets past; a 401 here carried no token, so the
            # token isn't what was refused, and it stays http_error
            if e.code in (403, 429):
                raise UpdateError("bad_token", "GitHub rejected %s (HTTP 401), and refused the "
                                  "request without it (HTTP %d)" % (token_var, e.code),
                                  BAD_TOKEN_FIX % token_var) from e
            raise
    except urllib.error.HTTPError as e:
        if e.code in (403, 429):
            raise UpdateError("rate_limited", "GitHub refused the request for now (HTTP %d)"
                              % e.code, RATE_FIX) from e
        if e.code == 404:
            raise UpdateError("not_found", "%s returned HTTP 404: no published release yet?"
                              % url, "see %s" % RELEASES_URL) from e
        raise UpdateError("http_error", "%s returned HTTP %d" % (url, e.code)) from e
    except _READ_ERRORS as e:
        # URLError: DNS, TLS, a refused connection; a socket timeout is an OSError
        raise UpdateError("network", "couldn't reach %s: %s" % (_host(url) or url, e),
                          NETWORK_FIX) from e


def _request(url, token_var):
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    if url.startswith(API_ROOT):
        request.add_header("Accept", "application/vnd.github+json")
        if token_var:
            request.add_header("Authorization",
                               "Bearer %s" % os.environ[token_var].strip())
    return request


def _get_json(url, timeout, want=dict):
    """url's JSON, which must be a want (an object; a list for a listing), or UpdateError."""
    response = _open(url, timeout)
    try:
        raw = response.read()
    except _READ_ERRORS as e:
        raise UpdateError("network", "couldn't read %s: %s" % (_host(url) or url, e),
                          NETWORK_FIX) from e
    finally:
        _close(response)
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as e:
        raise UpdateError("bad_response", "%s didn't return JSON: %s" % (url, e)) from e
    if not isinstance(data, want):
        raise UpdateError("bad_response", "%s didn't return a JSON %s"
                          % (url, "list" if want is list else "object"))
    return data


def _get_text(url, timeout):
    response = _open(url, timeout)
    try:
        return response.read().decode("utf-8", "replace")
    except _READ_ERRORS as e:
        raise UpdateError("network", "couldn't read %s: %s" % (_host(url) or url, e),
                          NETWORK_FIX) from e
    finally:
        _close(response)


_DOWNLOAD_CHUNK = 64 * 1024


def _write_error(dest, e):
    return UpdateError("write_failed", "couldn't write %s: %s" % (dest, e),
                       platform.prose_hint("nothing was changed; check the free space in "
                                           "%s, then try again", os.path.dirname(dest)))


def _download(url, dest, timeout):
    """url streamed to dest. A transfer that dies in the body is a network error, a failed
    write a write error: they point at different things to check."""
    response = _open(url, timeout)
    try:
        try:
            with open(dest, "wb") as f:
                while True:
                    try:
                        chunk = response.read(_DOWNLOAD_CHUNK)
                    except _READ_ERRORS as e:
                        raise UpdateError("network", "the download from %s ended early: %s"
                                          % (_host(url) or url, e), NETWORK_FIX) from e
                    if not chunk:
                        break
                    f.write(chunk)
        except OSError as e:
            raise _write_error(dest, e) from e
    finally:
        _close(response)


def _close(response):
    # the bytes are read, or the read failed: a socket that won't close isn't the error
    with contextlib.suppress(Exception):
        response.close()


# --- the swap ---

@dataclasses.dataclass(frozen=True)
class UpdateResult:
    """What apply_update did. verified is False only when the release has no .sha256 (the new
    binary still had to pass its --version check)."""

    path: str
    version: str
    verified: bool


def not_writable_fix():
    """not_writable's fix: this OS's installer, which puts the binary where the user can
    write."""
    if platform.os_name() == "windows":
        return "run the installer again, in PowerShell: %s" % install.INSTALL_PS1
    return "run the installer again: %s" % install.INSTALL_SH


def preflight(inst, release=None):
    """Everything that makes an update impossible, checked before anyone is asked to confirm
    it; returns the archive's asset name, or raises UpdateError. Being asked "Update now?",
    answering yes, and only then hearing that this platform has no binary is a question that
    should never have been asked. apply_update runs it too."""
    if not inst.self_updatable or not inst.path:
        fix = (inst.command_for(release.tag) if release is not None
               else "see %s for the latest release, then update with %s"
               % (RELEASES_URL, inst.kind))
        raise UpdateError("not_self_updatable", "this vcharon was installed with %s, so "
                          "vcharon update can't replace it (only the standalone binary)"
                          % inst.kind, fix)
    base = platform_asset()
    if base is None:
        raise UpdateError("unsupported_platform", "no binary is published for %s/%s"
                          % (pyplatform.system(), pyplatform.machine()), PIPX_FIX)
    folder = os.path.dirname(inst.path) or "."
    # For real, not os.access: on Windows that ignores ACLs, so the check could pass and the
    # update fail after the yes. The swap needs the folder, not the file, to be writable.
    try:
        probe = tempfile.mkdtemp(prefix=WORK_PREFIX, dir=folder)
    except OSError as e:
        raise UpdateError("not_writable", "can't write in %s: %s" % (folder, e.strerror or e),
                          not_writable_fix()) from e
    with contextlib.suppress(OSError):
        os.rmdir(probe)
    archive = archive_name(base)
    if release is not None and not release.assets.get(archive):
        raise UpdateError("missing_asset", "release %s has no %s (it has: %s)"
                          % (release.tag, archive, ", ".join(sorted(release.assets))
                             or "nothing"), "see %s; try again later" % release.url)
    return archive


def apply_update(release, inst, timeout=DOWNLOAD_TIMEOUT, on_step=None, windows=None,
                 archive_asset=None):
    """Downloads release and replaces inst.path with it; raises UpdateError, and on any
    failure the binary is left as it was. on_step(line): the progress lines (prose only).
    windows: the swap's kind (None: this OS's). archive_asset: preflight()'s answer when the
    caller already ran it."""
    def step(line):
        if on_step is not None:
            on_step(line)

    if archive_asset is None:
        archive_asset = preflight(inst, release)
    url = release.assets[archive_asset]
    target = inst.path
    folder = os.path.dirname(target) or "."
    if windows is None:
        windows = platform.os_name() == "windows"
    sweep_stale(folder)
    try:
        work = tempfile.mkdtemp(prefix=WORK_PREFIX, dir=folder)
    except OSError as e:
        raise UpdateError("not_writable", "couldn't make a temp folder in %s: %s"
                          % (folder, e.strerror or e), not_writable_fix()) from e
    try:
        archive = os.path.join(work, archive_asset)
        current = archive
        try:
            step("downloading %s (%s) ..." % (archive_asset, release.tag))
            _download(url, archive, timeout)
            verified = _verify_checksum(release, archive_asset, archive, timeout, step)
            step("extracting ...")
            if archive_asset.endswith(".zip"):
                staged = os.path.join(work, "vcharon.new.exe")
                _extract_zip(archive, staged)
            else:
                staged = os.path.join(work, "vcharon.new")
                _extract_tar(archive, staged)
                current = staged
                _apply_mode(target, staged)
            step("checking the new binary ...")
            _smoke_test(staged, release.version)
        except OSError as e:
            raise _write_error(current, e) from e
        try:
            if windows:
                swap_windows(staged, target)
            else:
                os.replace(staged, target)
            _sync_dir(folder)
        except OSError as e:
            raise UpdateError("install_failed", "couldn't install %s: %s" % (target, e),
                              platform.prose_hint("nothing was changed; check that no other "
                                                  "program holds %s, then try again",
                                                  target)) from e
    finally:
        # never while no binary is at target (a swap stopped half way): the work folder may
        # hold the only copy left
        if os.path.lexists(target):
            shutil.rmtree(work, ignore_errors=True)
    return UpdateResult(path=target, version=release.version, verified=verified)


def _rename(src, dst, rename, sleep):
    """rename(src, dst), tried RENAME_TRIES times RENAME_WAIT apart: antivirus or the indexer
    often holds a new file on Windows for a moment. The last failure is raised."""
    for n in range(RENAME_TRIES):
        try:
            rename(src, dst)
            return
        except OSError:
            if n == RENAME_TRIES - 1:
                raise
            sleep(RENAME_WAIT)


def old_name(target, now=None, exists=None):
    """A name not taken for the running binary's copy: <target>.old-<unix time>, the time
    counted up while taken. Unique, since a process of the last update may still run the last
    copy, which then can't be deleted. now, exists: time.time and os.path.lexists (tests)."""
    exists = exists or os.path.lexists
    t = int((now or time.time)())
    while exists("%s%s%d" % (target, install.OLD_MARK, t)):
        t += 1
    return "%s%s%d" % (target, install.OLD_MARK, t)


def swap_windows(staged, target, rename=None, sleep=None, now=None, exists=None):
    """The Windows swap: the running target renamed to a unique .old-<time> name, then staged
    moved to target; if that move fails, the old one is renamed back. rename, sleep, now,
    exists: os.rename, time.sleep, time.time and os.path.lexists, the tests' to replace (they
    run it on every OS). Raises what stopped the swap (an OSError, a Ctrl-C) after the old one
    is back; when even the way back fails, UpdateError install_failed, whose fix names both
    paths."""
    rename = rename or os.rename
    sleep = sleep or time.sleep
    exists = exists or os.path.lexists
    old = old_name(target, now, exists)
    # set by the first rename itself, not after _rename returns: a Ctrl-C between the two would
    # leave a moved binary that nothing puts back. The old name was free before, so finding it
    # taken covers the few instructions between the rename and the flag.
    old_moved = False

    def move_old(src, dst):
        nonlocal old_moved
        rename(src, dst)
        old_moved = True

    try:
        _rename(target, old, move_old, sleep)
        _rename(staged, target, rename, sleep)
    except BaseException as stop:
        # any way out, a Ctrl-C too: no binary at target is the one outcome to avoid. Only
        # when target is empty: the new one may be in place already (stopped after its move)
        if (old_moved or exists(old)) and not exists(target):
            try:
                _rename(old, target, rename, sleep)
            except (OSError, KeyboardInterrupt) as back:
                raise UpdateError(
                    "install_failed", "the new binary couldn't be moved to %s (%s), and the old "
                    "one couldn't be put back (%s): it is %s now"
                    % (target, _why(stop), _why(back), old),
                    "rename %s back to %s" % (old, target)) from back
        raise
    # the old copy: deleted here if it can be (it can't while it runs), else at a later start
    with contextlib.suppress(OSError):
        os.remove(old)


def _why(error):
    """An error's own words, for a message: the OS's text, or what stopped it."""
    if isinstance(error, KeyboardInterrupt):
        return "interrupted"
    if isinstance(error, OSError) and error.strerror:
        return error.strerror
    return str(error) or type(error).__name__


def sweep_stale(folder):
    """Removes the temp folders a killed run left in folder, once they are STALE_AFTER old;
    never a newer one, which may be another update's download under way."""
    try:
        names = os.listdir(folder)
    except OSError:
        return
    now = time.time()
    for name in names:
        if not name.startswith(WORK_PREFIX):
            continue
        path = os.path.join(folder, name)
        if now - touched_at(path) >= STALE_AFTER:
            shutil.rmtree(path, ignore_errors=True)


def touched_at(path):
    """When anything in path last changed: the newest mtime of the folder and its files. A
    folder's own mtime moves when an entry is made or removed, not when a file in it is
    written, so it alone would make a slow download look abandoned. time.time() ("new, leave
    it") when the folder can't be read."""
    newest = 0.0
    try:
        newest = os.stat(path).st_mtime
        for name in os.listdir(path):
            with contextlib.suppress(OSError):
                newest = max(newest, os.stat(os.path.join(path, name)).st_mtime)
    except OSError:
        return time.time()
    return newest


def _sync_dir(path):
    """fsync of the folder, so the rename itself survives a crash; best effort (not every
    filesystem or OS opens a folder for it)."""
    with contextlib.suppress(OSError, AttributeError):
        fd = os.open(path, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def _verify_checksum(release, asset, archive, timeout, step):
    """The archive checked against the release's <asset>.sha256, one line `<hex>  <file>`,
    whose first word counts. A mismatch fails, and so does a file without a sha256 in it; a
    release without one warns and goes on (verified False)."""
    sums_url = release.assets.get(asset + ".sha256")
    if not sums_url:
        step("warning: this release publishes no checksum; not verified")
        return False
    step("verifying the checksum ...")
    expected = _get_text(sums_url, timeout).split()
    if not expected or not re.fullmatch(r"[0-9a-fA-F]{64}", expected[0]):
        # published but unusable: not the same as a release that has none
        raise UpdateError("bad_asset", "%s.sha256 holds no sha256 (%r); nothing was installed"
                          % (asset, " ".join(expected)[:80]), BROKEN_FIX)
    digest = hashlib.sha256()
    with open(archive, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    actual = digest.hexdigest()
    if actual.lower() != expected[0].strip().lower():
        raise UpdateError("checksum_mismatch", "%s doesn't match its published sha256 "
                          "(expected %s, got %s); nothing was installed"
                          % (asset, expected[0].strip(), actual))
    return True


def _copy_out(source, dest, archive_name, member_name):
    """source's bytes into dest (at most MAX_BINARY, guarding against forged archive headers),
    fsynced before the caller renames dest over the binary: a rename can reach the disk before
    the data does, and a crash would leave an empty binary. Best effort: some mounts refuse
    fsync."""
    total = 0
    try:
        with open(dest, "wb") as f:
            while True:
                try:
                    chunk = source.read(_DOWNLOAD_CHUNK)
                except (tarfile.TarError, zipfile.BadZipFile, zipfile.LargeZipFile,
                        EOFError, zlib.error, NotImplementedError, RuntimeError,
                        OSError) as e:
                    raise UpdateError("bad_asset", "%s isn't a readable archive: %s"
                                      % (archive_name, e), BROKEN_FIX) from e
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_BINARY:
                    raise UpdateError("bad_asset", "%s's %s is more than %d bytes"
                                      % (archive_name, member_name, MAX_BINARY), BROKEN_FIX)
                f.write(chunk)
            f.flush()
            with contextlib.suppress(OSError):
                os.fsync(f.fileno())
    except OSError as e:
        raise _write_error(dest, e) from e


def _extract_tar(archive, dest):
    """The archive's one `vcharon` member (a file, at most MAX_BINARY) into dest. Never
    extractall: the destination is ours, so a crafted archive has nowhere to write, and
    LICENSE, which the archive also holds, isn't written."""
    name = os.path.basename(archive)
    try:
        with tarfile.open(archive, "r:gz") as tar:
            # at the top, as the zip's: a vcharon in a folder isn't it
            member = next((m for m in tar.getmembers()
                           if m.isfile() and m.name in ("vcharon", "./vcharon")), None)
            if member is None:
                raise UpdateError("bad_asset", "%s holds no vcharon binary at its top" % name,
                                  BROKEN_FIX)
            if member.size > MAX_BINARY:
                raise UpdateError("bad_asset", "%s's vcharon is %d bytes, more than %d"
                                  % (name, member.size, MAX_BINARY), BROKEN_FIX)
            source = tar.extractfile(member)
            if source is None:
                raise UpdateError("bad_asset", "couldn't read vcharon out of %s" % name, BROKEN_FIX)
            with source:
                _copy_out(source, dest, name, "vcharon")
    except (tarfile.TarError, EOFError, zlib.error) as e:
        raise UpdateError("bad_asset", "%s isn't a readable archive: %s" % (name, e),
                          BROKEN_FIX) from e


def _extract_zip(archive, dest):
    """The archive's entry named exactly vcharon.exe (no folder part) into dest, streamed with
    ZipFile.open. Refused: none, a folder or a link of that name, one over MAX_BINARY. Never
    extract or extractall, for the reason of _extract_tar."""
    name = os.path.basename(archive)
    try:
        with zipfile.ZipFile(archive) as zf:
            info = next((i for i in zf.infolist() if i.filename == "vcharon.exe"), None)
            if info is None:
                raise UpdateError("bad_asset", "%s holds no vcharon.exe at its top" % name,
                                  BROKEN_FIX)
            # a folder: its name ends in /, or the MS-DOS folder bit (a zip made on Windows
            # often has no Unix mode); a link or anything else: the file type in its Unix mode,
            # when it has one (Python's own writestr gives none)
            kind = stat.S_IFMT(info.external_attr >> 16)
            if info.is_dir() or info.external_attr & 0x10 or kind not in (0, stat.S_IFREG):
                raise UpdateError("bad_asset", "%s's vcharon.exe isn't a file" % name, BROKEN_FIX)
            if info.file_size > MAX_BINARY:
                raise UpdateError("bad_asset", "%s's vcharon.exe is %d bytes, more than %d"
                                  % (name, info.file_size, MAX_BINARY), BROKEN_FIX)
            with zf.open(info) as source:
                _copy_out(source, dest, name, "vcharon.exe")
    except (zipfile.BadZipFile, zipfile.LargeZipFile, EOFError, zlib.error,
            # a compression this Python can't read; an encrypted entry
            NotImplementedError, RuntimeError) as e:
        raise UpdateError("bad_asset", "%s isn't a readable archive: %s" % (name, e),
                          BROKEN_FIX) from e


def _apply_mode(target, staged):
    """The new file gets the old one's permissions, plus read and execute for its owner: an
    install kept private (0700) stays so."""
    mode = 0o755
    with contextlib.suppress(OSError):
        mode = stat.S_IMODE(os.stat(target).st_mode)
    os.chmod(staged, mode | stat.S_IXUSR | stat.S_IRUSR)


def child_env():
    """The environment for running the downloaded binary, PyInstaller's own variables
    removed. Here a one-file binary starts another one-file binary: LD_LIBRARY_PATH (macOS:
    DYLD_LIBRARY_PATH) points at this binary's unpacked libraries, with the user's own value
    saved in <name>_ORIG, and _MEIPASS2 / _PYI_* tell a bootloader where an archive is. Either
    would fail the check of a good release. The user's values come back; what the bootloader
    made up goes; and PYINSTALLER_RESET_ENVIRONMENT makes the new binary unpack its own copy
    (client_env.child_env)."""
    env = dict(os.environ)
    for name in ("LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH", "LIBPATH"):
        original = env.pop(name + "_ORIG", None)
        if original is not None:
            env[name] = original
        elif getattr(sys, "frozen", False):
            # no _ORIG in a frozen run: the bootloader set it from nothing
            env.pop(name, None)
    for name in [k for k in env if k.startswith(("_MEIPASS", "_PYI_"))]:
        del env[name]
    return client_env.child_env(env)


def smoke_argv(binary):
    """How the downloaded binary is run for its --version (the tests run a Python script)."""
    return [binary, "--version"]


def skill_argv(binary, agents):
    """How the installed binary is run to rewrite agents' skill copies (the tests run a Python
    script)."""
    return [binary, "skill", "install"] + ["--" + agent for agent in agents]


def run_new(argv):
    """Runs the new binary (argv from smoke_argv or skill_argv) through proc.run: SMOKE_TIMEOUT,
    child_env, and on POSIX a session of its own with proc.TERM_WAIT's grace, so a timeout or
    a Ctrl-C ends the bootloader's whole group and it removes its unpack folder (DESIGN,
    "Self-update")."""
    return proc.run(argv, SMOKE_TIMEOUT, new_session=True, env=child_env(),
                    term_wait=proc.TERM_WAIT)


def refresh_skills(binary, agents):
    """Runs the installed binary's vcharon skill install for agents, the ones whose copy carries
    vcharon's marker (found before the swap), as the --version check runs it: this process is
    the old version and would write the old text. None when it worked, else why not. Never
    raises: the update is done either way, and the fix is to run that command by hand."""
    try:
        ran = run_new(skill_argv(binary, agents))
    except OSError as e:
        return "it wouldn't run: %s" % e
    if ran.rc is None:
        return "it didn't finish within %d s" % SMOKE_TIMEOUT
    if ran.rc != 0:
        detail = (proc.child_text(ran.err) or proc.child_text(ran.out)).strip().splitlines()
        return "it exited %d: %s" % (ran.rc, detail[0] if detail else "no output")
    return None


def _smoke_test(binary, expected):
    """Runs the downloaded binary's --version (through run_new) and requires the release's
    version back."""
    fix = SMOKE_FIX_LINUX if platform.os_name() == "linux" else SMOKE_FIX
    try:
        ran = run_new(smoke_argv(binary))
    except OSError as e:
        raise UpdateError("smoke_failed", "the downloaded binary wouldn't run (%s); nothing "
                          "was installed" % e, fix) from e
    out = proc.child_text(ran.out)
    if ran.rc is None:
        raise UpdateError("smoke_failed", "the downloaded binary didn't answer --version "
                          "within %d s; nothing was installed" % SMOKE_TIMEOUT, fix)
    if ran.rc != 0:
        detail = (proc.child_text(ran.err) or out).strip().splitlines()
        raise UpdateError("smoke_failed", "the downloaded binary exited %d on --version (%s); "
                          "nothing was installed"
                          % (ran.rc, detail[0] if detail else "no output"), fix)
    reported = out.strip()
    if reported != expected:
        raise UpdateError("version_mismatch", "the downloaded binary says %r, but the release "
                          "is %r; nothing was installed" % (reported, expected), BROKEN_FIX)


# --- the command ---

def main(args, run):
    """vcharon update [--yes] [--force] [--json] [--rc] [--check] (DESIGN, "Self-update"):
    the latest release from GitHub, and this binary replaced with it once the user says yes.
    With --rc, or when this build is a pre-release, the newest pre-release counts too. A pipx,
    uv, pip or source install gets the command that updates it, and nothing changes. Exit 0
    when it's done, there is nothing newer, or the answer is no; 1 on every failure. --check
    stops once the release is read: it reports, never asks, never installs, exit 0.

    --json prints one schema-1 object on stdout with empty stderr, a failure's too: {"schema",
    "current", "install", "path", "rc", "update_available"}, "rc" being whether pre-releases are
    counted and why ("flag", "current" or false), "update_available" null until the release is
    read; then {"latest",
    "tag", "prerelease", "url", "changed", "confirmed"}, "prerelease" being whether that
    release is one, and "update_available" true or false; "ok"; a failure's
    {"error", "message", "fix"}; a refusal for another install kind's "command"; an install's
    {"previous", "installed", "verified", "skills"}, "skills" being {"paths", "ok", "fix"}: the
    skill copies the new binary was run for, whether that worked, and the command to run when it
    didn't."""
    as_json = args.json
    inst = install.detect()
    # pre-releases count with --rc, and on a pre-release build: rc1 goes to rc2, then to the
    # final, with a plain update; a final build reads full releases only
    rc = "flag" if args.rc else "current" if is_prerelease(VERSION) else False
    # rc is known before the read, so a failed read's object has it too
    doc = {"current": VERSION, "install": inst.kind, "path": inst.path, "rc": rc,
           "update_available": None}

    def fail(kind, message, fix):
        # --json's fix whole, the printed one as shown (proto.Hint)
        fix = proto.Hint(client_env.runnable(fix), client_env.runnable(proto.shown_hint(fix)))
        if as_json:
            err_doc = dict(doc, ok=False, error=kind, message=proto._printable(message),
                           fix=proto._printable(str(fix)))
            if run.log is not None:
                err_doc["log"] = proto._printable(run.log.path)
            run.emit_json(err_doc)
        raise VCharonError("update", message, hint=fix)

    def guarded(fn):
        try:
            return fn()
        except UpdateError as e:
            if e.kind == "not_self_updatable":
                doc["command"] = str(e.fix)
            return fail(e.kind, e.message, e.fix)
        except VCharonError:
            raise
        except Exception as e:  # noqa: BLE001
            # --json's one object, even for a bug; the traceback goes to the log
            run.log_line("error", traceback.format_exc(), create=True)
            return fail("failed", "%s: %s" % (type(e).__name__, e),
                        "this is a bug in vcharon; see the log")

    release = guarded(lambda: latest_release(pre=bool(rc)))
    available = is_newer(release.tag, VERSION)
    doc.update(latest=release.version, tag=release.tag, prerelease=release.prerelease,
               update_available=available, url=release.url, changed=False, confirmed=False)
    if not as_json:
        say("vcharon: update")
        say("  current  %s (%s%s)" % (VERSION, inst.kind,
                                      ", %s" % platform.tilde(inst.path) if inst.path else ""))
        if rc == "current":
            say("  note: this build is a pre-release, so pre-releases count too")
        say("  latest   %s (%s%s)" % (release.version,
                                      "pre-release, " if release.prerelease else "",
                                      release.url))
    if args.check:
        # the read is all: an agent may run this without its user's word
        return _update_check(doc, release, inst, available, rc, as_json,
                             compare(VERSION, release.version) == 0, run)
    if not available and not args.force:
        same = compare(VERSION, release.version) == 0
        if as_json:
            return run.emit_json(dict(doc, ok=True))
        # "ahead" when they differ: a build newer than the release isn't "the latest"
        what = "release or pre-release" if rc else "release"
        say("  %s is the latest %s" % (VERSION, what) if same
            else "  %s is ahead of the latest %s" % (VERSION, what))
        say("OK")
        return 0
    # everything that makes it impossible (other install kinds included), before the question
    archive = guarded(lambda: preflight(inst, release))
    older = compare(release.version, VERSION) == -1
    if not _confirm_update(release, args.yes, as_json, args.force, available,
                           older, args.rc):
        if as_json:
            return run.emit_json(dict(doc, ok=True))
        return 0
    doc["confirmed"] = True
    # before the swap: what skill.installed reads (this build's skill text among it) is this
    # build's, and after the swap nothing is read or imported from it
    skills = [(agent, target) for agent, target, _ in skill.installed()]
    result = guarded(lambda: apply_update(
        release, inst, on_step=None if as_json else lambda line: say("  " + line),
        archive_asset=archive))
    doc.update(changed=True, previous=VERSION, installed=result.version, path=result.path,
               verified=result.verified)
    # the skill copies vcharon wrote, rewritten by the new binary: an agent reads the skill
    # first, and an old one may name what the new version changed
    why = refresh_skills(result.path, [a for a, _ in skills]) if skills else None
    skill_fix = None
    if why:
        skill_fix = client_env.runnable(skill.FIX % " ".join("--" + a for a, _ in skills))
    doc["skills"] = {"paths": [t for _, t in skills], "ok": why is None, "fix": skill_fix}
    if as_json:
        return run.emit_json(dict(doc, ok=True))
    say("  updated %s -> %s: %s" % (VERSION, result.version, platform.tilde(result.path)))
    if not result.verified:
        say("  note: the release has no checksum; the new binary passed its --version check")
    if why:
        say("  note: the skill wasn't rewritten for %s (%s); run: %s"
            % (result.version, platform.tilde_text(why), skill_fix))
    elif skills:
        say("  skill rewritten by %s: %s"
            % (result.version, ", ".join(platform.tilde(t) for _, t in skills)))
    say("  note: running watchers end with EXIT updated (exit %d); start them again"
        % install.EXIT_UPDATED)
    say("OK")
    return 0


def _update_check(doc, release, inst, available, rc, as_json, same, run):
    """update --check's end, once the release is read: whether it is newer, and the command
    that would install it (another install kind's own, as "command" in --json too). same:
    whether the release is this version. Exit 0."""
    if as_json:
        if available and not inst.self_updatable:
            doc["command"] = inst.command_for(release.tag)
        return run.emit_json(dict(doc, ok=True))
    what = "release or pre-release" if rc else "release"
    if available:
        # a binary's spelling for a binary, as the question's line has it
        cmd = ("%s update%s" % (client_env.self_command(), " --rc" if rc == "flag" else "")
               if inst.self_updatable else inst.command_for(release.tag))
        # the install is the user's to decide (the guide's rule), so the line says whose
        say("  %s is newer; your user can install it: %s" % (release.version, cmd))
    elif same:
        say("  %s is the latest %s" % (VERSION, what))
    else:
        say("  %s is ahead of the latest %s" % (VERSION, what))
    say("OK")
    return 0


def _confirm_update(release, yes, as_json, force=False, available=True, older=False,
                    rc=False):
    """Whether to install: --yes is the one yes. --json and no terminal count as no (the
    release is reported, nothing installed), so an agent can't install by accident; so do
    Ctrl-C and Ctrl-D at the question. The only question vcharon asks besides vcharon key.
    force, available, older, rc: the line that says how keeps a --force and an --rc given, and
    a release that isn't newer (only --force gets here with one) is one to reinstall, or, older
    than this build, one that can be installed."""
    if yes:
        return True
    if as_json or not command.stdin_is_terminal():
        if not as_json:
            # a binary's spelling: only a binary gets here
            cmd = "%s update%s%s --yes" % (client_env.self_command(),
                                           " --rc" if rc else "",
                                           " --force" if force else "")
            if available:
                say("  %s is available; to install it: %s" % (release.version, cmd))
            elif older:
                say("  %s can be installed: %s" % (release.version, cmd))
            else:
                say("  %s can be reinstalled: %s" % (release.version, cmd))
        return False
    try:
        answer = input("Update now? [y/N] ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        print()
        answer = ""
    if answer in ("y", "yes"):
        return True
    say("  cancelled; nothing was changed")
    return False
