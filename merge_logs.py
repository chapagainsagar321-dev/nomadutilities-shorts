"""Re-apply this run's new log entries on top of the latest branch.

Used when a push is rejected because another run logged first: rebasing two
appends to the same JSON list always conflicts, so take the remote lists and
add the entries this run created.

Usage: python merge_logs.py <remote-ref> <file.json> [...]
"""
import json
import subprocess
import sys


def remote(ref, path):
    out = subprocess.run(["git", "show", f"{ref}:{path}"], capture_output=True, text=True)
    return json.loads(out.stdout) if out.returncode == 0 else []


def main():
    ref, files = sys.argv[1], sys.argv[2:]
    merged = {}
    for path in files:
        with open(path, encoding="utf-8") as f:
            ours = json.load(f)
        base = remote("HEAD~1", path)          # what this run started from
        theirs = remote(ref, path)
        new = [x for x in ours if x not in base]
        merged[path] = theirs + [x for x in new if x not in theirs]
    subprocess.run(["git", "reset", "-q", "--hard", ref], check=True)
    for path, data in merged.items():
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
            f.write("\n")


if __name__ == "__main__":
    main()
