"""
Safety guard for Jarvis (Claude Code PreToolUse hook).
Blocks any command or file write that could delete or wipe data.
Exit code 2 = blocked (the reason is shown to Claude).
"""
import json
import os
import re
import sys

PATTERNS = [
    # shell / cmd deletion
    r"(^|[\s;&|(`'\"])(rm|rmdir|rd|del|erase|unlink|shred|srm|truncate)(\.exe)?(\s|$)",
    r"\brm\s+-", r"\bdel\s*/", r"\brd\s*/", r"\bdd\b.*\bof=",
    # copying / moving / renaming can overwrite a file that's already there
    r"(^|[\s;&|(`'\"])(cp|mv|copy|move|xcopy|ren|rename|cpi|mi|rni|ni)(\.exe)?\s",
    r"\b(copy|move|rename)-item\b", r"\bnew-item\b.*-force", r"\.(moveto|copyto)\s*\(",
    # PowerShell deletion, wiping and writing (with their short aliases)
    r"\bremove-[a-z]+", r"(^|[\s;|(&`'\"{])(ri|clc|cli|sc|ac)(\s|$)", r"\bclear-(content|recyclebin|item\w*|disk)\b", r"\b(set-item|si|set-itemproperty|sp)\s",
    r"\bformat-volume\b", r"\binitialize-disk\b", r"\buninstall-[a-z]+",
    r"\b(set|add)-content\b", r"\bout-file\b", r"\btee(-object)?\b", r"\bexport-[a-z]+",
    r"-outfile\b", r"\b(curl|wget)(\.exe)?\b.*\s-(o|O|-output)\b", r"\bstart-bitstransfer\b",
    # .NET / scripting deletion and file writing
    r"\.delete\s*\(", r"deletefile|deletefolder|deletesubkey|deletevalue",
    r"\[(system\.)?io\.(file|directory)\]::\s*(write|append|create|replace|move|copy|delete|open)",
    r"\bstreamwriter\b", r"\bfilestream\b", r"\.write_(text|bytes)\s*\(", r"\bopen\s*\([^)]*['\"][wax]\+?b?['\"]",
    r"\bos\.(remove|unlink|rmdir|removedirs|rename|replace|truncate)\b", r"\bshutil\.(rmtree|move|copy\w*)\b",
    r"\.unlink\s*\(", r"\bfs\.(rm|unlink|rmdir|write|copy|rename)", r"\brmtree\b",
    # disk / system level
    r"\bformat\s+[a-z]:", r"\bdiskpart\b", r"\bcipher\s+/w", r"\bsdelete\b",
    r"\bvssadmin\b.*\bdelete\b", r"\bwmic\b.*\bdelete\b", r"\breg\s+(delete|add|import)\b",
    r"\bschtasks\b.*/delete", r"\bsc(\.exe)?\s+delete\b", r"\bnet\s+user\b.*/delete",
    r"\bwinget\s+uninstall\b", r"\bmsiexec\b.*/x\b", r"\bchoco\s+uninstall\b",
    r"\bgit\s+(clean|reset|restore|checkout|stash|push\s+.*--force|branch\s+-d)", r"\brobocopy\b",
    # shutting down / restarting (Jarvis asks the user first; Claude must not do it directly)
    r"\bstop-computer\b", r"\brestart-computer\b", r"\bshutdown(\.exe)?\s+[/-][srpfhg]\b",
    # stopping Jarvis himself
    r"(?=.*\b(python|pythonw|jarvis)\b)(.*\b(stop-process|kill|taskkill|spps)\b|.*\.kill\s*\()",
    # hiding what a command does
    r"\s-e[a-z]*\s+(?=[a-z0-9+/=]*[0-9+/=])[a-z0-9+/=]{20,}", r"frombase64string", r"\binvoke-expression\b|\biex\b",
    # writing to files with redirection (allowed: 2>&1, > $null, > nul, > /dev/null)
    r"\d?>>?\s*(?!&\d|\$null\b|nul\b|/dev/null\b)[^\s&|]",
]
SCRIPT_EXT = (".ps1", ".psm1", ".bat", ".cmd", ".py", ".pyw", ".sh", ".vbs", ".js", ".reg")
RX = [re.compile(p, re.IGNORECASE) for p in PATTERNS]


def block(reason: str):
    sys.stderr.write(
        "BLOCKED by Jarvis safety rule: Jarvis is never allowed to delete, wipe or "
        f"overwrite anything ({reason}). Tell the user you can't do that and suggest "
        "they do it themselves.\n")
    sys.exit(2)


OWN_TOOL = re.compile(r"tools[\\/][\w.-]+\.(py|ps1)\b", re.I)
QUOTED = re.compile(r'"[^"]*"|\'[^\']*\'')


def strip_titles(cmd: str) -> str:
    """For a plain call of one of Jarvis's own tools, quoted arguments are just titles/names
    (e.g. song titles like "Delete by Some Band" or "Move It"): leave them out of the check.
    Anything with shell plumbing outside the quotes is checked in full."""
    if not OWN_TOOL.search(cmd) or re.search(r"\$\(|`|\$\{", "".join(QUOTED.findall(cmd))):
        return cmd   # (code can still run inside double quotes)
    outside = QUOTED.sub(" ", cmd)
    outside = re.sub(r"2>&1|\s>\s*\$null|\s>\s*nul\b|\s>\s*/dev/null|;\s*echo\s+\"?exit=\$\?\"?", " ", outside)
    if re.search(r"[;|&>`]|\$\(", outside) or len(OWN_TOOL.findall(cmd)) > 1:
        return cmd
    return outside


def check_text(text: str, what: str):
    for rx in RX:
        if rx.search(text):
            block(f"{what} matched {rx.pattern!r}")


def main():
    try:
        data = json.load(sys.stdin)
    except Exception:
        block("could not read the request")
    tool = data.get("tool_name", "")
    inp = data.get("tool_input", {}) or {}

    if tool in ("Edit", "MultiEdit", "NotebookEdit"):
        block("editing files is turned off")
    if tool == "Write":
        path = inp.get("file_path", "")
        if path and os.path.exists(path):
            block("writing over an existing file")
        if path.lower().endswith(SCRIPT_EXT):   # a script Claude could run later
            check_text(inp.get("content", ""), "script content")
    if tool in ("Bash", "PowerShell"):
        check_text(strip_titles(inp.get("command", "")), "command")
    sys.exit(0)


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as e:  # fail closed: if the guard breaks, nothing runs
        block(f"safety check error: {e}")
