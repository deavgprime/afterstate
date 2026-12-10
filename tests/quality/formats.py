"""Validate schemas, public formats, examples and privacy rejection paths."""

import argparse
import hashlib
import importlib.util
import json
import subprocess
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

import jsonschema

ROOT = Path(__file__).resolve().parents[2]


def check_identifier_patterns(node):
    if isinstance(node, dict):
        pattern = node.get("pattern", "")
        if "[0-9a-f]" in pattern:
            length = 64 if "{64}" in pattern else 32
            validator = jsonschema.Draft202012Validator(node)
            if not validator.is_valid("a" * length):
                raise AssertionError("canonical identifier rejected")
            for invalid in ("a" * length + "\n", "a" * (length - 1), "\n"):
                if validator.is_valid(invalid):
                    raise AssertionError("noncanonical identifier accepted")
        for value in node.values():
            check_identifier_patterns(value)
    elif isinstance(node, list):
        for value in node:
            check_identifier_patterns(value)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", type=Path, required=True)
    args = parser.parse_args()
    binary = args.binary.resolve()
    schema = json.loads((ROOT / "schemas/afterstate-v1.schema.json").read_text())
    jsonschema.Draft202012Validator.check_schema(schema)
    check_identifier_patterns(schema)
    validator = jsonschema.Draft202012Validator(schema)
    application_schema = json.loads(
        (ROOT / "schemas/afterstate-application-v1.schema.json").read_text()
    )
    jsonschema.Draft202012Validator.check_schema(application_schema)
    check_identifier_patterns(application_schema)
    application_validator = jsonschema.Draft202012Validator(application_schema)
    source = json.loads((ROOT / "tests/quality/schema-source.json").read_text())
    with urllib.request.urlopen(source["url"], timeout=30) as response:
        data = response.read(1048576)
    if hashlib.sha256(data).hexdigest() != source["sha256"]:
        raise AssertionError("official SARIF schema identity changed")
    sarif = json.loads(data)
    for path in (ROOT / "profiles").glob("*.json"):
        validator.validate(json.loads(path.read_text()))
    for filename, command, document_validator in [
        ("reset-clean.json", "evaluate", validator),
        ("clone-distinct.json", "evaluate-clone", validator),
        ("application-removed.json", "evaluate-application", application_validator),
    ]:
        path = ROOT / "examples/evidence" / filename
        supplied = json.loads(path.read_text())
        document_validator.validate(supplied)
        for output in ("json", "junit", "sarif"):
            result = subprocess.run(
                [str(binary), command, "--input", str(path), "--format", output],
                capture_output=True,
                timeout=15,
                check=False,
            )
            if result.returncode:
                raise AssertionError("synthetic example failed")
            if output == "json":
                document_validator.validate(json.loads(result.stdout))
            elif output == "sarif":
                jsonschema.validate(json.loads(result.stdout), sarif)
            else:
                suite = ET.fromstring(result.stdout)
                if suite.tag != "testsuite" or int(suite.attrib["errors"]) != 0:
                    raise AssertionError("invalid JUnit example")
        supplied["version"] = "confidential-unstructured-value"
        invalid = subprocess.run(
            [str(binary), command],
            input=json.dumps(supplied).encode(),
            capture_output=True,
            timeout=15,
            check=False,
        )
        if (
            invalid.returncode != 2
            or b"confidential-unstructured-value" in invalid.stdout + invalid.stderr
        ):
            raise AssertionError("invalid input was accepted or disclosed")
    module = importlib.util.spec_from_file_location(
        "afterstate_example", ROOT / "examples/python/client.py"
    )
    client = importlib.util.module_from_spec(module)
    module.loader.exec_module(client)
    application = json.loads((ROOT / "examples/evidence/application-removed.json").read_text())
    for state, code in (("absent", 0), ("matching", 1), ("error", 2), ("denied", 3)):
        application["observed"]["observations"][0]["state"] = state
        report = client.evaluate(binary, application, application=True)
        application_validator.validate(report)
        if report["exit_code"] != code:
            raise AssertionError("application client lost the audit outcome")
    evidence = json.loads((ROOT / "examples/evidence/reset-clean.json").read_text())
    if client.evaluate(binary, evidence)["exit_code"] != 0:
        raise AssertionError("Python example failed")
    evidence["observed"]["observations"][0]["state"] = "matching"
    if client.evaluate(binary, evidence)["exit_code"] != 1:
        raise AssertionError("Python client lost contract failure")
    evidence["observed"]["observations"] = []
    if client.evaluate(binary, evidence)["exit_code"] != 3:
        raise AssertionError("Python client lost incomplete coverage")
    evidence["cleanup"]["status"] = "error"
    if client.evaluate(binary, evidence)["exit_code"] != 2:
        raise AssertionError("Python client lost execution error")
    result = subprocess.run(
        [
            "sh",
            str(ROOT / "examples/shell/evaluate.sh"),
            str(binary),
            str(ROOT / "examples/evidence/reset-clean.json"),
        ],
        capture_output=True,
        timeout=15,
        check=False,
    )
    if result.returncode:
        raise AssertionError("shell example failed")
    print("Schemas, JSON, JUnit, official SARIF schema, client examples and privacy checks passed.")


if __name__ == "__main__":
    main()
