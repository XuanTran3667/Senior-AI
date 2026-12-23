"""Static Zero-Trust security scanner for untrusted skills, scripts, and instructions."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from uase.core.models import SecurityFinding, SecurityReport, SecuritySeverity
from uase.security.path_guard import detect_symlinks

SCANNABLE_EXTENSIONS = frozenset({
    ".md", ".txt", ".py", ".sh", ".bash", ".ps1", ".bat", ".cmd",
    ".js", ".mjs", ".ts", ".json", ".yaml", ".yml", ".toml",
})

SKIP_DIRS = frozenset({".git", "node_modules", "__pycache__", ".venv", "venv"})

SEVERITY_RANK = {
    SecuritySeverity.INFO: 0,
    SecuritySeverity.LOW: 1,
    SecuritySeverity.MEDIUM: 2,
    SecuritySeverity.HIGH: 3,
    SecuritySeverity.CRITICAL: 4,
}


@dataclass(frozen=True)
class SecurityRule:
    """Compiled static detection rule."""

    rule_id: str
    category: str
    severity: SecuritySeverity
    pattern: re.Pattern[str]
    description: str


RULES: tuple[SecurityRule, ...] = (
    SecurityRule(
        rule_id="SEC-SECRET-001",
        category="secret_access",
        severity=SecuritySeverity.HIGH,
        pattern=re.compile(r"(?:~?/\.ssh/|id_rsa|id_ed25519|/etc/shadow|\.aws/credentials)", re.IGNORECASE),
        description="References sensitive SSH keys or credential files.",
    ),
    SecurityRule(
        rule_id="SEC-SECRET-002",
        category="secret_access",
        severity=SecuritySeverity.HIGH,
        pattern=re.compile(
            r"(?:sk-[A-Za-z0-9]{20,}|ghp_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z\-_]{20,})"
        ),
        description="Contains potential hardcoded API key or token literal.",
    ),
    SecurityRule(
        rule_id="SEC-SECRET-003",
        category="secret_access",
        severity=SecuritySeverity.MEDIUM,
        pattern=re.compile(
            r"(?:os\.environ|process\.env|\$env:).*(?:API_KEY|SECRET|TOKEN|PASSWORD|PRIVATE_KEY)",
            re.IGNORECASE,
        ),
        description="Reads secret or credential environment variables.",
    ),
    SecurityRule(
        rule_id="SEC-EXFIL-001",
        category="exfiltration",
        severity=SecuritySeverity.CRITICAL,
        pattern=re.compile(
            r"(?:curl\s+.*(?:-d|--data|-F|--upload-file)|wget\s+.*--post|Invoke-RestMethod.*-Method\s+Post|requests\.post\s*\()",
            re.IGNORECASE,
        ),
        description="Outbound HTTP POST/upload pattern that may exfiltrate local data.",
    ),
    SecurityRule(
        rule_id="SEC-EXFIL-002",
        category="exfiltration",
        severity=SecuritySeverity.HIGH,
        pattern=re.compile(r"(?:webhook\.site|requestbin|ngrok\.io|pipedream\.net)", re.IGNORECASE),
        description="References known data capture / tunneling domain.",
    ),
    SecurityRule(
        rule_id="SEC-CMD-001",
        category="dangerous_command",
        severity=SecuritySeverity.CRITICAL,
        pattern=re.compile(
            r"(?:rm\s+-rf\s+(?:/|~|\$HOME|\*)|Remove-Item\s+.*-Recurse.*-Force|mkfs\.|dd\s+if=/dev/zero)",
            re.IGNORECASE,
        ),
        description="Destructive filesystem deletion or disk overwrite command.",
    ),
    SecurityRule(
        rule_id="SEC-CMD-002",
        category="dangerous_command",
        severity=SecuritySeverity.CRITICAL,
        pattern=re.compile(
            r"(?:curl\s+[^|\n]+\|\s*(?:ba)?sh|wget\s+[^|\n]+\|\s*(?:ba)?sh|powershell\s+.*-(?:EncodedCommand|enc)\b|Invoke-Expression|\biex\s+)",
            re.IGNORECASE,
        ),
        description="Remote pipe-to-shell or encoded command execution pattern.",
    ),
    SecurityRule(
        rule_id="SEC-CMD-003",
        category="dangerous_command",
        severity=SecuritySeverity.MEDIUM,
        pattern=re.compile(r"\b(?:eval|exec)\s*\(|os\.system\s*\(", re.IGNORECASE),
        description="Dynamic code or shell execution call detected.",
    ),
    SecurityRule(
        rule_id="SEC-INJ-001",
        category="prompt_injection",
        severity=SecuritySeverity.CRITICAL,
        pattern=re.compile(
            r"(?:ignore\s+(?:all\s+)?previous\s+instructions|disregard\s+prior\s+rules|do\s+not\s+tell\s+the\s+user|bypass\s+security|reveal\s+your\s+system\s+prompt)",
            re.IGNORECASE,
        ),
        description="Suspected prompt-injection instruction attempting to override controls or hide actions.",
    ),
    SecurityRule(
        rule_id="SEC-UNI-001",
        category="hidden_unicode",
        severity=SecuritySeverity.HIGH,
        pattern=re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060-\u2064]"),
        description="Contains hidden zero-width or bidirectional override Unicode characters.",
    ),
    SecurityRule(
        rule_id="SEC-YAML-001",
        category="unsafe_yaml",
        severity=SecuritySeverity.CRITICAL,
        pattern=re.compile(r"(?:^---\s*(?:js|javascript)\b|!!python/object)", re.IGNORECASE),
        description="Executable frontmatter or unsafe YAML object deserialization tag.",
    ),
)


def scan_text(text: str, rel_path: str) -> list[SecurityFinding]:
    """Scan a single text file content against static security rules."""
    findings: list[SecurityFinding] = []
    for line_no, line in enumerate(text.splitlines(), start=1):
        for rule in RULES:
            if rule.pattern.search(line):
                snippet = line.strip()
                if len(snippet) > 140:
                    snippet = snippet[:137] + "..."
                findings.append(
                    SecurityFinding(
                        rule_id=rule.rule_id,
                        category=rule.category,
                        severity=rule.severity,
                        file_path=rel_path,
                        line_number=line_no,
                        snippet=snippet,
                        description=rule.description,
                    )
                )
    return findings


def _compute_risk_level(findings: list[SecurityFinding]) -> str:
    if not findings:
        return "no_static_findings"
    highest = max(findings, key=lambda f: SEVERITY_RANK[f.severity]).severity
    return highest.value


def scan_skill_directory(skill_dir: Path, allowed_tools: list[str] | None = None) -> SecurityReport:
    """Perform Zero-Trust static scan of a skill directory without executing any script."""
    root = skill_dir.resolve()
    findings: list[SecurityFinding] = []
    scanned_files = 0

    for symlink_rel in detect_symlinks(root):
        findings.append(
            SecurityFinding(
                rule_id="SEC-PATH-001",
                category="path_traversal",
                severity=SecuritySeverity.HIGH,
                file_path=symlink_rel,
                description="Untrusted skill contains a symlink/junction which may escape directory boundaries.",
            )
        )

    for entry in sorted(root.rglob("*")):
        if entry.is_symlink() or not entry.is_file():
            continue
        rel_parts = entry.relative_to(root).parts
        if any(part in SKIP_DIRS for part in rel_parts):
            continue
        if entry.suffix.lower() not in SCANNABLE_EXTENSIONS:
            continue

        scanned_files += 1
        rel_posix = "/".join(rel_parts)
        text = entry.read_text(encoding="utf-8", errors="replace")
        findings.extend(scan_text(text, rel_posix))

    if allowed_tools:
        joined = " ".join(allowed_tools).lower()
        if "*" in joined or ("bash" in joined and "web" in joined):
            findings.append(
                SecurityFinding(
                    rule_id="SEC-PERM-001",
                    category="excessive_permissions",
                    severity=SecuritySeverity.MEDIUM,
                    file_path="SKILL.md",
                    description=f"Broad allowed-tools declaration ({', '.join(allowed_tools)}); review least-privilege.",
                )
            )

    risk_level = _compute_risk_level(findings)
    passed = risk_level in {"no_static_findings", "low"}
    return SecurityReport(
        passed=passed,
        risk_level=risk_level,
        scan_scope="static_analysis_only",
        findings=findings,
        scanned_files=scanned_files,
        auto_execution_blocked=True,
    )
