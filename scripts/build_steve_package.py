#!/usr/bin/env python3
"""Build the three-document `steve` hand-off package.

Outputs:
    steve/01_User_Manual.md
    steve/02_Full_Documentation.md
    steve/03_Project_Current_Status.md

The full-documentation file is a single-file compilation of the current canonical
product and technical documents. Historical audits, project status, verification,
and launch-planning documents are intentionally excluded; those are separate
deliverables.
"""

from __future__ import annotations

import re
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "steve"

DOCS: list[str] = [
    "README.md",
    "docs/ARCHITECTURE.md",
    "docs/ORCHESTRATION_RUNTIME.md",
    "docs/EXECUTION_ENGINE.md",
    "docs/API_GUIDE.md",
    "docs/API_REFERENCE.md",
    "docs/DATABASE_GUIDE.md",
    "docs/SECURITY_MODEL.md",
    "docs/SECURITY_GUIDE.md",
    "docs/DEPLOYMENT.md",
    "docs/DEPLOYMENT_REQUIREMENTS.md",
    "docs/DEPLOYMENT_PIPELINE.md",
    "docs/OBSERVABILITY.md",
    "docs/LOGS_MONITORING_ARCHITECTURE.md",
    "docs/LOGS_MONITORING_OPERATIONS.md",
    "docs/LOGS_MONITORING_SECURITY.md",
    "docs/LOGS_MONITORING_API.md",
    "docs/LOGS_MONITORING_TESTING.md",
    "docs/CONNECTOR_PLATFORM.md",
    "docs/CONNECTOR_STATUS.md",
    "docs/CONNECTOR_PACKS.md",
    "docs/TRIGGERS.md",
    "docs/TEMPLATES.md",
    "docs/AGENTS.md",
    "docs/AI_GOVERNANCE.md",
    "docs/SAML.md",
    "docs/LDAP.md",
    "docs/SCIM.md",
    "docs/MFA.md",
    "docs/WEBAUTHN.md",
    "docs/ADMINISTRATOR_GUIDE.md",
]

TITLE_OVERRIDES = {
    "README.md": "Platform Overview",
}

HEADING_RE = re.compile(r"^#{1,6}\s+")
LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")
FENCE_RE = re.compile(r"^\s*```")


def clean_title(value: str) -> str:
    """Normalize mojibake/broken punctuation in source H1 titles."""
    value = re.sub(r"[^\x20-\x7E]", " ", value)
    return re.sub(r"\s+", " ", value).strip()


def slug(value: str) -> str:
    value = value.strip().lower().replace("`", "")
    value = re.sub(r"[^\w\s-]", "", value)
    return value.replace(" ", "-")


def demote_headings(text: str) -> str:
    """Demote headings by one level, without touching fenced code blocks."""
    in_fence = False
    lines: list[str] = []
    for line in text.splitlines():
        if FENCE_RE.match(line):
            in_fence = not in_fence
            lines.append(line)
            continue
        if not in_fence:
            match = HEADING_RE.match(line)
            if match:
                hashes = len(match.group(0)) - 1
                if hashes < 6:
                    line = "#" + line
        lines.append(line)
    return "\n".join(lines)


def main() -> None:
    OUT.mkdir(exist_ok=True)

    shutil.copy2(ROOT / "USER_MANUAL.md", OUT / "01_User_Manual.md")
    shutil.copy2(
        ROOT / "docs" / "PROJECT_STATUS_DIRECTOR_2026-11-18.md",
        OUT / "03_Project_Current_Status.md",
    )

    included: dict[Path, str] = {}
    sections: list[tuple[str, str, str, str]] = []  # number, title, anchor, body
    for index, relative in enumerate(DOCS, start=1):
        path = (ROOT / relative).resolve()
        if not path.exists():
            raise FileNotFoundError(relative)
        text = path.read_text(encoding="utf-8", errors="replace")
        if relative == "README.md":
            # Keep Part 1 focused on the platform, not the documentation map or
            # a status banner. Those are separate deliverables.
            text = re.sub(
                r"\n> \*\*Release status:\*\*.*?\n\n", "\n", text, flags=re.DOTALL
            )
            text = re.sub(
                r"\n## Documentation\n.*?(?=\n## License\n)", "\n", text, flags=re.DOTALL
            )
        title_match = re.search(r"^#\s+(.+)$", text, flags=re.MULTILINE)
        title = TITLE_OVERRIDES.get(relative) or (
            clean_title(title_match.group(1)) if title_match else path.stem
        )
        heading = f"Part {index}. {title}"
        anchor = slug(heading)
        included[path] = anchor
        sections.append((str(index), title, anchor, text))

    # Build the table of contents before rewriting links.
    toc = [
        "## Table of contents",
        "",
        "| Part | Document |",
        "|---:|---|",
    ]
    for number, title, anchor, _ in sections:
        toc.append(f"| {number} | [{title}](#{anchor}) |")

    body: list[str] = [
        "# Flowsmith Platform Documentation",
        "",
        "**Document version:** 1.0  ",
        "**Product version:** Flowsmith 1.6.0  ",
        "**Published:** 18 November 2026  ",
        "**Document owner:** Flowsmith Engineering  ",
        "**Audience:** Platform administrators, integration engineers, security reviewers, and technical operations teams  ",
        "**Scope:** Architecture, API, data, security, deployment, observability, connectors, AI, identity, and platform administration  ",
        "**Classification:** Client documentation — no credentials or customer data included",
        "",
        "## Document Purpose and Scope",
        "",
        "This document is the consolidated technical reference for the Flowsmith",
        "platform. It explains how the product is structured, how its major",
        "subsystems work, how it is deployed and operated, and what controls are in",
        "place for security, data, and access.",
        "",
        "It is a reference document, not a project plan or a status report. The",
        "current project status is provided separately. Historical audit reports and",
        "superseded phase documents are intentionally excluded from this volume.",
        "",
        "## Document Structure",
        "",
        "| Part | Subject |",
        "| :--- | :--- |",
        "| 1 | Platform overview |",
        "| 2–7 | Architecture, orchestration, execution, API, and data |",
        "| 8–10 | Security, compliance, and deployment |",
        "| 11–18 | Observability, monitoring, and operations |",
        "| 19–25 | Connectors, templates, AI, and governance |",
        "| 26–30 | Identity and access |",
        "| 31 | Platform administration |",
        "",
        "Links between included documents point to the relevant part of this file.",
        "Links to external or historical material are kept as plain text so this",
        "volume has no dangling links.",
        "",
        "## Table of Contents",
        "",
        "| Part | Document |",
        "|---:|---|",
    ]
    body.extend(toc[4:])
    body.extend(["", "---", ""])

    for number, title, anchor, text in sections:
        path = next(p for p, a in included.items() if a == anchor)

        def replace_link(match: re.Match[str]) -> str:
            label, target = match.group(1), match.group(2).strip()
            if target.startswith(("http://", "https://", "mailto:", "#", "file:")):
                return match.group(0)
            file_part = target.split("#", 1)[0].strip()
            if not file_part:
                return match.group(0)
            resolved = (path.parent / file_part).resolve()
            if resolved in included:
                return f"[{label}](#{included[resolved]})"
            if resolved.name == "USER_MANUAL.md":
                return f"[{label}](01_User_Manual.md)"
            if resolved.name in {
                "PROJECT_STATUS_2026-11-17.md",
                "PROJECT_STATUS_DIRECTOR_2026-11-18.md",
            }:
                return f"[{label}](03_Project_Current_Status.md)"
            if file_part.lower().endswith(".md"):
                # The target is not part of this compilation (for example a
                # historical audit). Keep the label but avoid a dangling link.
                return label
            return match.group(0)

        text = LINK_RE.sub(replace_link, text)
        title_match = re.search(r"^#\s+(.+)$", text, flags=re.MULTILINE)
        if title_match:
            text = text.replace(title_match.group(0), "", 1).lstrip("\n")
        body.extend(
            [
                f"## Part {number}. {title}",
                "",
                demote_headings(text).rstrip(),
                "",
                "---",
                "",
            ]
        )

    (OUT / "02_Full_Documentation.md").write_text(
        "\n".join(body).rstrip() + "\n", encoding="utf-8"
    )

    print(f"Wrote {OUT / '01_User_Manual.md'}")
    print(f"Wrote {OUT / '02_Full_Documentation.md'}")
    print(f"Wrote {OUT / '03_Project_Current_Status.md'}")
    print(f"Parts in full documentation: {len(sections)}")


if __name__ == "__main__":
    main()
