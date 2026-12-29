import json
import re
import sys

GIT_DENYLIST = (
    (
        r"\bgit\s+(?:(?:-[Cc]|--git-dir|--work-tree)(?:\s+|=)[^\s]+\s+)*push(?:\s|$)",
        "all git push operations",
    ),
    (r"\bcommit\b[^;&|\n]*--no-verify", "git commit --no-verify"),
    (r"\breset\b[^;&|\n]*--hard", "git reset --hard"),
    (r"\bclean\b[^;&|\n]*(?:--force|(?<!\w)-[a-z]*f[a-z]*)", "forced git clean"),
    (r"\bcheckout\b[^;&|\n]*(?:--force|(?<!\w)-f(?:\s|$))", "forced git checkout"),
    (r"\bcheckout\b[^;&|\n]*\s--\s", "git checkout -- <path>"),
    (r"\brestore\b[^;&|\n]*--source(?:=|\s)", "git restore --source"),
    (r"\brestore\b[^;&|\n]*--worktree", "git restore --worktree"),
    (r"\bbranch\b[^;&|\n]*(?<!\w)-D(?:\s|$)", "git branch -D"),
    (r"\bbranch\b[^;&|\n]*(?<!\w)-d(?:\s|$)", "git branch -d"),
    (r"\bbranch\b[^;&|\n]*--delete", "git branch --delete"),
    (r"\btag\b[^;&|\n]*(?<!\w)-d(?:\s|$)", "git tag -d"),
    (r"\btag\b[^;&|\n]*--delete", "git tag --delete"),
    (r"\bstash\b[^;&|\n]*\bdrop\b", "git stash drop"),
    (r"\bstash\b[^;&|\n]*\bclear\b", "git stash clear"),
    (r"\breflog\b[^;&|\n]*\bdelete\b", "git reflog delete"),
    (r"\breflog\b[^;&|\n]*\bexpire\b", "git reflog expire"),
    (r"\bfilter-branch\b", "git filter-branch"),
    (r"\bfilter-repo\b", "git filter-repo"),
    (r"\brebase\b[^;&|\n]*--root", "git rebase --root"),
    (r"\brebase\b[^;&|\n]*--onto", "git rebase --onto"),
    (r"\brebase\b[^;&|\n]*(?<!\w)-i(?:\s|$)", "git rebase -i"),
    (r"\brebase\b[^;&|\n]*--interactive", "git rebase --interactive"),
    (r"\bcommit\b[^;&|\n]*--amend", "git commit --amend"),
    (r"\bmerge\b[^;&|\n]*--abort", "git merge --abort"),
    (r"\bworktree\b[^;&|\n]*\bremove\b", "git worktree remove"),
    (r"\bworktree\b[^;&|\n]*\bprune\b", "git worktree prune"),
    (r"\bremote\b[^;&|\n]*\bremove\b", "git remote remove"),
    (r"\bremote\b[^;&|\n]*\brm\b", "git remote rm"),
    (r"\bupdate-ref\b[^;&|\n]*(?<!\w)-d(?:\s|$)", "git update-ref -d"),
    (r"\bgc\b[^;&|\n]*--prune=now", "git gc --prune=now"),
    (r"\bconfig\b[^;&|\n]*--unset(?:-all)?", "git config --unset"),
    (r"\bconfig\b[^;&|\n]*--remove-section", "git config --remove-section"),
    (r"\bnotes\b[^;&|\n]*\bremove\b", "git notes remove"),
    (r"\breplace\b[^;&|\n]*(?<!\w)-d(?:\s|$)", "git replace -d"),
)


def command_reason(command: str) -> str | None:
    if re.search(r"(?i)(?:^|[\s;&|()])(?:npm|pnpm|bun|npx)(?=\s|$)", command):
        return "Workspace policy denies npm, pnpm, bun, and npx."

    git_commands = re.findall(r"(?i)\bgit\b[^;&|\n]*", command)
    for git_command in git_commands:
        for pattern, label in GIT_DENYLIST:
            if re.search(pattern, git_command, re.IGNORECASE):
                return f"Workspace deny list blocks {label}."

    if re.search(r"(?i)(?:^|[\s;&|])(?:git\s+)?[^;&|\n]*--no-verify(?:\s|$)", command):
        return "Workspace policy denies --no-verify."

    if re.search(r"(?i)(?:^|[\s\"'=:/\\])supabase(?:[/\\]|$)", command):
        mutating = re.search(
            r"(?i)(?:\b(?:tee|rm|mv|cp|install|truncate|touch|mkdir|chmod|chown|dd|rsync)\b|"
            r"\b(?:tar|unzip)\b[^;&|\n]*(?:-x|--extract|--overwrite)|\b(?:sed|perl)\s+-i\b|"
            r"\bpython(?:3(?:\.\d+)?)?\b|\b(?:cat|printf|echo)\b[^;&|\n]*[>]|"
            r"\bgit\s+(?:checkout|restore|apply)\b)",
            command,
        )
        if mutating:
            return "Supabase-managed paths are read-only for automatic edits."
    return None


def file_edit_reason(payload: dict) -> str | None:
    text = json.dumps(payload, ensure_ascii=False)
    if re.search(r"(?:^|[\s\"'=:/\\])supabase(?:[/\\]|$)", text, re.IGNORECASE):
        return (
            "Codex edits to Supabase-managed paths are denied; inspect and report proposed changes."
        )
    return None


def main() -> int:
    event = json.load(sys.stdin)
    name = event.get("tool_name", "")
    payload = event.get("tool_input", {})
    reason = None
    if name == "Bash":
        reason = command_reason(str(payload.get("command", "")))
    elif name in {"apply_patch", "Edit", "Write"}:
        reason = file_edit_reason(payload)

    if reason:
        print(
            json.dumps(
                {
                    "hookSpecificOutput": {
                        "hookEventName": "PreToolUse",
                        "permissionDecision": "deny",
                        "permissionDecisionReason": reason,
                    }
                }
            )
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
