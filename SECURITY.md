# Security policy

## Reporting a vulnerability

Report vulnerabilities privately through [GitHub private vulnerability reporting](https://github.com/haawklabs/afterstate/security/advisories/new). Do not open a public issue for a suspected vulnerability.

Do not post credentials, raw checkpoint images, private journals or environment identifiers in public issues or reports. Synthetic reproductions are preferred.

## Response

The maintainer aims to acknowledge reports within two working days, but response times are not guaranteed. Validated reports are coordinated privately with the reporter, including a disclosure date and an advisory when appropriate. Reporter attribution is included only with consent.

## Supported versions

The project is in initial development. Security fixes target the current `main` branch and, once published, the latest development prerelease. Earlier revisions have no backport commitment. This is not a long-term support policy.

| Version | Supported |
| --- | --- |
| `main` | Yes |
| Latest development prerelease, once published | Yes |
| Earlier revisions | No |

## Scope

The [threat model and operating boundaries](docs/security.md) explain what this diagnostic tool does and does not protect. [RELEASING.md](https://github.com/haawklabs/afterstate/blob/main/RELEASING.md) explains how to verify release artifacts.
