# Security policy

## Reporting a vulnerability

Report vulnerabilities privately through [GitHub private vulnerability reporting](https://github.com/haawklabs/afterstate/security/advisories/new). Do not open a public issue for a suspected vulnerability.

Do not post credentials, raw checkpoint images, private journals or environment identifiers in public issues or reports. Synthetic reproductions are preferred.

## Response

A maintainer acknowledges a report within 2 working days. The maintainer then confirms or rejects the issue, agrees a disclosure date with the reporter, and publishes a GitHub security advisory with the fix. Reporters are credited unless they ask not to be.

## Supported versions

The project is in initial development and has no tagged release yet. Security fixes target the current `main` branch. When releases exist, only the latest release receives fixes until a longer support policy is published.

| Version | Supported |
| --- | --- |
| `main` | Yes |
| Earlier revisions | No |

## Scope

The [threat model and operating boundaries](docs/security.md) explain what this diagnostic tool does and does not protect. [RELEASING.md](https://github.com/haawklabs/afterstate/blob/main/RELEASING.md) explains how to verify release artifacts.
