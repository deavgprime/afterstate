"""Small standard-library client for a trusted local Afterstate executable."""

import json
import subprocess


class AuditError(RuntimeError):
    """The audit could not produce a valid report."""


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise AuditError("duplicate report field")
        result[key] = value
    return result


def evaluate(executable, evidence, *, clone=False, application=False, timeout=15):
    """Return the report, including failures and incomplete results.

    The caller must inspect exit_code. A contract violation is data, not an
    exception. No private stderr or input content is included in exceptions.
    """
    if clone and application:
        raise AuditError("select one evidence type")
    command = "evaluate-application" if application else "evaluate-clone" if clone else "evaluate"
    payload = json.dumps(evidence, allow_nan=False).encode()
    if len(payload) > 1048576:
        raise AuditError("evidence exceeds the input limit")
    try:
        completed = subprocess.run(
            [str(executable), command],
            input=payload,
            capture_output=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        raise AuditError("audit execution unavailable") from None
    if not completed.stdout or len(completed.stdout) > 1048576:
        raise AuditError("audit did not produce a bounded report")
    try:
        report = json.loads(completed.stdout.decode("utf-8"), object_pairs_hook=unique_object)
    except (ValueError, UnicodeError):
        raise AuditError("invalid report encoding") from None
    expected = (
        {
            "version",
            "evidence",
            "boundary",
            "consumer",
            "source",
            "expectation",
            "status",
            "reason",
            "aligned_pairs",
            "equal_pairs",
            "exit_code",
        }
        if clone
        else {"version", "evidence", "operation", "findings", "counts", "execution", "exit_code"}
    )
    if application:
        expected = {
            "version",
            "evidence",
            "operation",
            "probe",
            "expectation",
            "status",
            "reason",
            "counts",
            "execution",
            "exit_code",
        }
    expected.add("tool_version")
    if not isinstance(report, dict) or set(report) != expected:
        raise AuditError("invalid report shape")
    version = "afterstate/application/v1" if application else "afterstate/v1"
    if report["version"] != version or report["evidence"] != "supplied":
        raise AuditError("unsupported report version")
    if type(report["exit_code"]) is not int or report["exit_code"] not in range(4):
        raise AuditError("invalid audit outcome")
    if report["exit_code"] != completed.returncode:
        raise AuditError("process and report outcomes disagree")
    return report
