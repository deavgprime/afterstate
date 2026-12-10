"""Owned Docker allocation ledger without guest audit or reward claims."""

import copy
import re
import uuid

from ._journal import Journal, encode
from ._runtime import (
    ENDPOINT,
    Runtime,
    RuntimeFailure,
    _configuration,
    _daemon,
    _hash,
    _snapshot,
    _token,
)

KIND = "afterstate/ownership/v1"


class Ownership:
    """Share authenticated discovery and removal with the audit runtime.

    This distinct journal kind cannot produce an audit eligibility result.
    Unknown allocation completion remains unknown after emergency removal.
    """

    recheck = Runtime.recheck
    _inspect = Runtime._inspect
    _verify = Runtime._verify
    _ids = Runtime._ids
    _survivors = Runtime._survivors
    _plan = Runtime._plan
    finalize = Runtime.finalize
    close = Runtime.close

    def __init__(self, journal):
        self._journal = journal
        self._identity = journal.identity

    @property
    def state(self):
        return self._journal.state

    @classmethod
    async def create(cls, path, *, image, trials):
        if (
            not isinstance(image, str)
            or re.fullmatch(r"[a-z0-9./:_-]+@sha256:[a-f0-9]{64}", image) is None
            or not isinstance(trials, (list, tuple))
            or not 1 <= len(trials) <= 1000
            or any(not _token(item) for item in trials)
            or len(set(trials)) != len(trials)
        ):
            raise RuntimeFailure("runtime_input_invalid")
        docker = _snapshot()
        daemon = await _daemon(docker)
        if docker != _snapshot():
            raise RuntimeFailure("docker_environment_changed")
        owner = uuid.uuid4().hex
        plans, configs = [], []
        for ordinal, trial in enumerate(trials, 1):
            token = uuid.uuid4().hex
            name = f"sample-{ordinal}-compose.yaml"
            data = _configuration(image, owner, token)
            plans.append(
                dict(
                    ordinal=ordinal,
                    sample_id=trial,
                    token=token,
                    config=name,
                    config_digest=_hash(data),
                )
            )
            configs.append((name, data))
        journal = Journal.create(
            path,
            {
                "kind": KIND,
                "owner": owner,
                "endpoint": ENDPOINT,
                "daemon": daemon,
                "docker": docker,
                "image": image,
                "samples": plans,
            },
            {
                "attempts": [],
                "intents": ["planned"] * len(plans),
                "cleanup_status": "pending",
                "recovery_status": "not_run",
                "original_status": "pending",
                "result": None,
            },
        )
        try:
            for name, data in configs:
                journal.write_private(name, data)
            return cls(journal)
        except BaseException:
            journal.close()
            raise

    def intent(self, ordinal, outcome):
        self._plan(ordinal)
        state = self.state
        previous = state["intents"][ordinal - 1]
        if (
            state["original_status"] != "pending"
            or state["cleanup_status"] != "pending"
            or (previous, outcome)
            not in {
                ("planned", "creating"),
                ("creating", "unknown"),
            }
        ):
            raise RuntimeFailure("binding_invalid")
        state["intents"][ordinal - 1] = outcome
        self._journal.update(state)

    async def bind(self, ordinal, identifier):
        plan = self._plan(ordinal)
        await self.recheck()
        value = await self._inspect(identifier)
        self._verify(value, plan)
        state = self.state
        if (
            not _token(identifier, 64)
            or value["Id"] != identifier
            or state["intents"][ordinal - 1] != "creating"
            or state["original_status"] != "pending"
            or state["cleanup_status"] != "pending"
            or any(record["binding"]["container"] == identifier for record in state["attempts"])
        ):
            raise RuntimeFailure("binding_invalid")
        state["attempts"].append(
            {
                "binding": {
                    "ordinal": ordinal,
                    "trial_id": plan["sample_id"],
                    "container": identifier,
                },
                "callback": "unknown",
            }
        )
        state["intents"][ordinal - 1] = "bound"
        self._journal.update(state)

    def completed(self, ordinal, *, succeeded):
        state = self.state
        records = [r for r in state["attempts"] if r["binding"]["ordinal"] == ordinal]
        if (
            len(records) != 1
            or records[0]["callback"] != "unknown"
            or type(succeeded) is not bool
            or state["original_status"] != "pending"
            or state["cleanup_status"] != "pending"
        ):
            raise RuntimeFailure("binding_invalid")
        records[0]["callback"] = "complete" if succeeded else "error"
        self._journal.update(state)

    @property
    def uncertain(self):
        return any(item in {"creating", "unknown"} for item in self.state["intents"])

    async def _cleanup(self, recovery):
        result = await Runtime._cleanup(self, recovery)
        if self.uncertain:
            from ._runtime import CleanupResult

            state = self.state
            state["cleanup_status"] = "error"
            state["recovery_status"] = "error"
            self._journal.update(state)
            return CleanupResult("error", "error")
        return result

    def finish(self):
        state = self.state
        if state["original_status"] != "pending" or state["cleanup_status"] == "pending":
            raise RuntimeFailure("runtime_result_invalid")
        entries = []
        for ordinal, intent in enumerate(state["intents"], 1):
            records = [r for r in state["attempts"] if r["binding"]["ordinal"] == ordinal]
            lifecycle = (
                ("complete" if records[0]["callback"] == "complete" else "error")
                if records
                else "blocked"
            )
            entries.append({"ordinal": ordinal, "lifecycle": lifecycle, "allocation": intent})
        status = (
            "complete"
            if state["cleanup_status"] == "complete"
            and all(item["lifecycle"] == "complete" for item in entries)
            else "error"
        )
        result = {
            "version": KIND,
            "status": status,
            "cleanup": state["cleanup_status"],
            "entries": entries,
        }
        state["original_status"] = status
        state["result"] = result
        self._journal.update(state)
        return copy.deepcopy(result)


def validate(journal):
    identity, state = journal.identity, journal.state
    try:
        if set(identity) != {"kind", "owner", "endpoint", "daemon", "docker", "image", "samples"}:
            raise ValueError
        if (
            identity["kind"] != KIND
            or not _token(identity["owner"])
            or identity["endpoint"] != ENDPOINT
            or not isinstance(identity["daemon"], str)
            or not 0 < len(identity["daemon"]) <= 256
            or not isinstance(identity["image"], str)
            or re.fullmatch(r"[a-z0-9./:_-]+@sha256:[a-f0-9]{64}", identity["image"]) is None
            or not isinstance(identity["samples"], list)
            or not 1 <= len(identity["samples"]) <= 1000
        ):
            raise ValueError
        trials, tokens = set(), set()
        for ordinal, plan in enumerate(identity["samples"], 1):
            if (
                set(plan) != {"ordinal", "sample_id", "token", "config", "config_digest"}
                or type(plan["ordinal"]) is not int
                or plan["ordinal"] != ordinal
                or not _token(plan["sample_id"])
                or plan["sample_id"] in trials
                or not _token(plan["token"])
                or plan["token"] in tokens
                or plan["config"] != f"sample-{ordinal}-compose.yaml"
                or plan["config_digest"]
                != _hash(_configuration(identity["image"], identity["owner"], plan["token"]))
            ):
                raise ValueError
            trials.add(plan["sample_id"])
            tokens.add(plan["token"])
        if set(state) != {
            "attempts",
            "intents",
            "cleanup_status",
            "recovery_status",
            "original_status",
            "result",
        }:
            raise ValueError
        if (
            not isinstance(state["intents"], list)
            or len(state["intents"]) != len(trials)
            or any(
                item not in {"planned", "creating", "unknown", "bound"} for item in state["intents"]
            )
            or state["cleanup_status"] not in {"pending", "complete", "error"}
            or state["recovery_status"] not in {"not_run", "pending", "complete", "error"}
            or state["original_status"] not in {"pending", "complete", "error"}
            or not isinstance(state["attempts"], list)
        ):
            raise ValueError
        ordinals, containers = set(), set()
        for record in state["attempts"]:
            binding = record["binding"]
            ordinal = binding["ordinal"]
            if (
                set(record) != {"binding", "callback"}
                or set(binding) != {"ordinal", "trial_id", "container"}
                or type(ordinal) is not int
                or not 1 <= ordinal <= len(trials)
                or ordinal in ordinals
                or not _token(binding["container"], 64)
                or binding["container"] in containers
                or binding["trial_id"] != identity["samples"][ordinal - 1]["sample_id"]
                or record["callback"] not in {"unknown", "complete", "error"}
            ):
                raise ValueError
            ordinals.add(ordinal)
            containers.add(binding["container"])
        if ordinals != {i for i, item in enumerate(state["intents"], 1) if item == "bound"}:
            raise ValueError
        if state["original_status"] == "pending":
            if state["result"] is not None:
                raise ValueError
        else:
            # Recompute without writing the durable journal.
            class Memory:
                def __init__(self):
                    self.identity = identity
                    self.state = copy.deepcopy(state)
                    self.state["original_status"] = "pending"

                def update(self, value):
                    self.state = value

            expected = Ownership(Memory()).finish()
            if (
                encode(expected) != encode(state["result"])
                or expected["status"] != state["original_status"]
            ):
                raise ValueError
    except (KeyError, TypeError, ValueError, IndexError, RuntimeFailure):
        raise RuntimeFailure("recovery_state_invalid") from None
