# Security policy

Senior AI is a development preview (0.1.0). Security fixes should target the active `main` branch.

## Reporting a vulnerability

Use the repository's [Security tab](https://github.com/XuanTran3667/Senior-AI/security) to submit a private vulnerability report if private reporting is available. Do not post exploit details, credentials or affected personal files in public Issues. If private reporting is unavailable, open a non-sensitive issue requesting a private reporting channel, without disclosing reproduction details there.

Include the affected version or commit, environment, minimal non-destructive reproduction, potential impact, and any relevant redacted logs. Please allow maintainers time to investigate before public disclosure.

## Boundaries

UASE static scanning is limited to inspectable text and known patterns. The SubprocessRunner is not a sandbox. Neither a passing static scan nor an offline unit test guarantees untrusted content is safe to execute. Always verify provenance, compatibility and licensing and use least privilege.

See the detailed [Security model](docs/security-model.md) and [Known limitations](docs/limitations.md).
