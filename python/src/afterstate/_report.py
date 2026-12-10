"""Validate the closed OS report contract without interpreting evidence."""

PROBES = (
    "tmp_visible",
    "tmp_hidden",
    "var_tmp_visible",
    "var_tmp_hidden",
    "cache_visible",
    "cache_hidden",
    "shm_file",
    "sysv_shm",
    "posix_mqueue",
    "unlinked_fd",
    "helper_socket",
    "persistent_file",
)
STATUSES = ("pass", "fail", "inconclusive", "unsupported", "error", "not_applicable")
REASONS = {
    "owned_object_absent": ("pass", "remove"),
    "owned_object_survives": ("fail", "remove"),
    "owned_marker_retained": ("pass", "retain"),
    "owned_marker_not_retained": ("fail", "retain"),
    "observation_only": ("not_applicable", "observe"),
    "probe_unsupported": ("unsupported", None),
    "operation_unsupported": ("unsupported", None),
    "preflight_failed": ("error", None),
    "execution_failed": ("error", None),
    "probe_failed": ("error", None),
    "preflight_missing": ("inconclusive", None),
    "preflight_unobservable": ("inconclusive", None),
    "execution_incomplete": ("inconclusive", None),
    "observation_missing": ("inconclusive", None),
    "identity_uncertain": ("inconclusive", None),
    "access_denied": ("inconclusive", None),
}


def validate(report: object, returncode: int) -> bool:
    """Match audit.Report.Validate and the exact serialized field sets."""
    fields = {
        "tool_version",
        "version",
        "evidence",
        "operation",
        "findings",
        "counts",
        "execution",
        "exit_code",
    }
    if type(report) is not dict or set(report) != fields:
        return False
    if (
        report["tool_version"] != "0.1.0-dev"
        or report["version"] != "afterstate/v1"
        or report["evidence"] != "supplied"
        or report["operation"] not in ("reset", "resume", "recreate")
        or type(report["exit_code"]) is not int
        or report["exit_code"] not in range(4)
        or report["exit_code"] != returncode
    ):
        return False
    findings, counts = report["findings"], report["counts"]
    if type(findings) is not list or not 1 <= len(findings) <= len(PROBES):
        return False
    if type(counts) is not dict or set(counts) != set(STATUSES):
        return False
    if any(type(value) is not int or value < 0 for value in counts.values()):
        return False
    actual = dict.fromkeys(STATUSES, 0)
    seen = set()
    for finding in findings:
        if type(finding) is not dict or set(finding) != {
            "probe",
            "expectation",
            "status",
            "reason",
        }:
            return False
        probe, expectation = finding["probe"], finding["expectation"]
        status, reason = finding["status"], finding["reason"]
        if any(type(value) is not str for value in finding.values()):
            return False
        if (
            probe not in PROBES
            or probe in seen
            or expectation not in ("remove", "retain", "observe")
        ):
            return False
        if status not in STATUSES or reason not in REASONS:
            return False
        required_status, required_expectation = REASONS[reason]
        if status != required_status or required_expectation not in (None, expectation):
            return False
        seen.add(probe)
        actual[status] += 1
    if actual != counts:
        return False
    execution, outcome = report["execution"], report["exit_code"]
    if execution == "error":
        # Cleanup can fail even when every finding passes.
        return outcome == 2
    if execution == "incomplete":
        return (
            outcome == 3
            and counts["inconclusive"] + counts["unsupported"] > 0
            and not counts["error"]
        )
    if execution == "complete":
        return (
            counts["error"] + counts["inconclusive"] + counts["unsupported"] == 0
            and counts["pass"] + counts["fail"] > 0
            and outcome == (1 if counts["fail"] else 0)
        )
    return False
