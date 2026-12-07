"""The proxies for a source or sink in the helper (DESIGN, "How a sync works"); client."""

from __future__ import annotations

import functools

from . import plan as planmod
from . import proto, stage
from .proto import VCharonError

# A plan reply's fields beside the plan: a channel's down gets the members' last-watched ages,
# or the text of why they couldn't be had (DESIGN, "The watcher in a channel").
PLAN_EXTRA = ("seen", "seen_error")


class RemoteSource:
    """A source that runs in the helper: two round trips, plan and send; a third,
    state_after, only after a commit that failed partway."""

    remote = True

    def __init__(self, session, name, options, log=None, plan_args=None):
        # options: the raw strings; the helper converts and checks them itself. log: the
        # running job's own; the session's belongs to the job that opened it (a sync's up, of
        # up and down). plan_args: more args of source.plan (a watcher's down: its pace).
        self.session = session
        self.log = log if log is not None else session.log
        self.name = name
        self.options = options
        self.plan_args = plan_args or {}
        # the plan reply's fields of PLAN_EXTRA, once plan() ran
        self.reply = {}

    def plan(self, state, full=False):
        """The source's plan. A state the helper holds from an earlier call of this session
        goes by its reference, and a state that came back unchanged comes back as one: an
        idle watcher's round then carries neither (DESIGN, "Calls")."""
        args = {"plugin": self.name, "options": self.options, "full": bool(full)}
        args.update(self.plan_args)
        refs = self.session.state_refs
        ref = proto.state_ref(state)[0] if isinstance(state, dict) else None
        result = None
        if ref is not None and ref in refs and not full:
            try:
                result = self.session.call("source.plan", dict(args, state_ref=ref))
            except VCharonError as e:
                if e.code != "state_unknown":
                    raise
                # the two ends counted the states differently: the state itself, this round
                self.log.info("the helper holds no state %s; sending it whole" % ref[:12])
                refs.drop(ref)
        if result is None:
            result = self.session.call("source.plan", dict(args, state=state))
        if ref is not None:
            # the helper took it, as this end now counts it
            refs.add(ref)
        # taken out first: plan.from_json refuses keys it doesn't know
        same = None
        if isinstance(result, dict):
            self.reply = {k: result.pop(k) for k in PLAN_EXTRA if k in result}
            same = result.pop("state_ref", None)
        try:
            p = planmod.from_json(result)
            if same is not None:
                if same != ref or "state" in result:
                    raise VCharonError("protocol", "source.plan gave back the state %s, not the "
                                       "one sent" % proto.quote(same))
                p.state = state
            elif ref is not None and isinstance(p.state, dict):
                refs.add(proto.state_ref(p.state)[0])
        except VCharonError as e:
            if e.code == "protocol":
                self.session.mark_unhealthy()
            raise
        return p

    def send(self, indexes, stage_file):
        """Downloads the file puts at indexes, in that order; stage_file(index, reader) takes
        each one."""
        indexes = list(indexes)
        self.session.call("source.send", {"indexes": indexes}, receive=(indexes, stage_file))

    def state_after(self, written, deleted):
        """The state the source wants saved after a commit that failed having written these
        paths and got through these deletes; None saves nothing."""
        if not self.session.usable:
            self.log.warn("source.state_after skipped: the connection isn't usable")
            return None
        result = self.session.call("source.state_after", {"written": list(written),
                                                          "deleted": list(deleted)})
        if (not isinstance(result, dict) or set(result) != {"state"}
                or not isinstance(result["state"], (dict, type(None)))):
            self.session.mark_unhealthy()
            raise VCharonError("protocol", "a malformed source.state_after result: %s"
                               % proto.quote(result))
        return result["state"]

    def close(self):
        # nothing: the helper closes its own source when it exits
        pass


class RemoteSink:
    """A sink that runs in the helper: three round trips, check, receive and commit."""

    remote = True

    def __init__(self, session, name, options, log=None):
        self.session = session
        self.log = log if log is not None else session.log
        self.name = name
        self.options = options
        # what the commit did so far; after a failed commit, from its err reply
        self.done = stage.Done([], 0, [])

    def check(self, plan):
        obj = planmod.to_json(plan)
        # The sink never reads the source's state, which holds every path sent so far; the
        # identity stays (the file sink reads it).
        obj["state"] = None
        result = self.session.call("sink.check", {"plugin": self.name, "options": self.options,
                                                  "plan": obj})
        try:
            return stage.checked_from_json(result)
        except VCharonError as e:
            if e.code == "protocol":
                self.session.mark_unhealthy()
            raise

    def receive(self, indexes, opener):
        """Uploads the file puts at indexes, in that order; opener(index) opens each one when
        its turn comes."""
        indexes = list(indexes)
        result = self.session.call("sink.receive", {"indexes": indexes},
                                   upload=[(i, functools.partial(opener, i)) for i in indexes])
        if (not isinstance(result, dict) or set(result) != {"staged"}
                or not proto.is_id(result["staged"]) or result["staged"] != len(indexes)):
            self.session.mark_unhealthy()
            raise VCharonError("protocol", "a malformed sink.receive result: %s"
                               % proto.quote(result))

    def commit(self):
        try:
            result = self.session.call("sink.commit")
        except VCharonError as e:
            self.done = self._done_of(e)
            raise
        try:
            self.done = stage.done_from_json(result)
        except VCharonError as e:
            if e.code == "protocol":
                self.session.mark_unhealthy()
            raise
        return self.done

    def _done_of(self, err):
        """What a failed commit did, from its err reply; it never replaces the commit's own
        error."""
        done = err.reply.get("done") if isinstance(err.reply, dict) else None
        if done is None:
            self.log.warn("sink.commit failed without saying what it did")
            return stage.Done([], 0, [])
        try:
            return stage.done_from_json(done)
        except VCharonError as e:
            self.log.warn("sink.commit failed, and %s" % e.message)
            return stage.Done([], 0, [])

    def abort(self):
        """Drops what the helper staged. Never raises: it must not replace the error that made
        the run abort."""
        if not self.session.usable:
            return
        try:
            self.session.call("sink.abort")
        except Exception as e:  # noqa: BLE001
            self.log.warn("sink.abort failed: %s" % e)

    def close(self):
        # nothing: the helper closes its own sink when it exits, which aborts unless it
        # committed
        pass


def reset(session):
    """job.reset: between two jobs on one connection, the helper drops the last job's source
    and sink (a sink that didn't commit drops its stage dir), so the next job starts clean."""
    result = session.call("job.reset")
    if result != {}:
        session.mark_unhealthy()
        raise VCharonError("protocol", "a malformed job.reset result: %s" % proto.quote(result))
