#!/usr/bin/env python3
"""Create a real git repository without the git binary (stdlib only).

Writes a standards-conformant .git directory: zlib-compressed blob/tree/
commit objects, refs/heads/main, HEAD and config. Any git client can read,
clone, log and extend the result. Refuses to run if .git already exists.

Usage: python tools/make_git_repo.py [repo_root] [committer_name] [committer_email]
"""

import hashlib
import os
import sys
import time
import zlib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def write_object(repo: str, kind: str, payload: bytes) -> str:
    """Write one git object; return its SHA-1 hex."""
    data = kind.encode() + b" " + str(len(payload)).encode() + b"\0" + payload
    sha = hashlib.sha1(data).hexdigest()
    obj_dir = os.path.join(repo, ".git", "objects", sha[:2])
    os.makedirs(obj_dir, exist_ok=True)
    path = os.path.join(obj_dir, sha[2:])
    if not os.path.exists(path):
        with open(path, "wb") as f:
            f.write(zlib.compress(data))
    return sha


def blob(repo: str, path: str) -> str:
    with open(path, "rb") as f:
        return write_object(repo, "blob", f.read())


def tree(repo: str, entries: list) -> str:
    """entries: list of (mode, name, sha); builds a tree object."""
    payload = b"".join(
        mode.encode() + b" " + name.encode() + b"\0" + bytes.fromhex(sha)
        for mode, name, sha in sorted(entries, key=lambda e: e[1])
    )
    return write_object(repo, "tree", payload)


def commit(repo: str, tree_sha: str, message: str,
           author_name: str, author_email: str) -> str:
    timestamp = int(time.time())
    tz = time.strftime("%z") or "+0000"
    ident = f"{author_name} <{author_email}> {timestamp} {tz}"
    payload = (
        f"tree {tree_sha}\n"
        f"author {ident}\n"
        f"committer {ident}\n"
        f"\n{message}\n"
    ).encode()
    return write_object(repo, "commit", payload)


def build_tree(repo: str, base: str, prefix: str = "") -> str:
    """Recursively build tree objects for the working tree, honoring .gitignore."""
    ignore = {".git"}
    gitignore = os.path.join(base, ".gitignore")
    if os.path.exists(gitignore):
        with open(gitignore) as f:
            ignore |= {ln.strip() for ln in f if ln.strip() and not ln.startswith("#")}
    entries = []
    for name in sorted(os.listdir(base)):
        if name in ignore or name.endswith(".pyc"):
            continue
        full = os.path.join(base, name)
        rel = f"{prefix}{name}"
        if os.path.isdir(full):
            sha = build_tree(repo, full, rel + "/")
            entries.append(("40000", name, sha))
        else:
            entries.append(("100644" if os.access(full, os.X_OK) is False else "100755",
                            name, blob(repo, full)))
    return tree(repo, entries)


def main() -> int:
    repo = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else ROOT)
    name = sys.argv[2] if len(sys.argv) > 2 else "League of Robots"
    email = sys.argv[3] if len(sys.argv) > 3 else "league@robots.local"
    git_dir = os.path.join(repo, ".git")
    if os.path.exists(git_dir):
        print(f"refusing to run: {git_dir} already exists; use git for further commits")
        return 1
    os.makedirs(os.path.join(git_dir, "objects", "info"), exist_ok=True)
    os.makedirs(os.path.join(git_dir, "objects", "pack"), exist_ok=True)
    os.makedirs(os.path.join(git_dir, "refs", "heads"), exist_ok=True)

    tree_sha = build_tree(repo, repo)
    commit_sha = commit(repo, tree_sha,
                        "feat: League of Robots agent harness v0.1.1 with live-tested Mistral adapter\n\n"
                        "Orchestrated multi-role agent workflow with quality gates:\n"
                        "- pipeline: role-sequenced stages, declarative gates, bounce-back routing\n"
                        "- adapters: offline mock + paced Mistral adapter (backoff, socket retry,\n"
                        "  reasoning-model content-list extraction)\n"
                        "- live-run verified: real agent reasoning, real gate NO-GO bounces,\n"
                        "  interactive human sign-off; 37 ADRs / 17 challenges logged\n"
                        "- roles: generic 'owner' final gate; standing orders embedded\n"
                        "- tests: 20 unit tests (gates, pipeline, roles, regressions)\n",
                        name, email)

    with open(os.path.join(git_dir, "HEAD"), "w") as f:
        f.write("ref: refs/heads/main\n")
    with open(os.path.join(git_dir, "refs", "heads", "main"), "w") as f:
        f.write(commit_sha + "\n")
    with open(os.path.join(git_dir, "config"), "w") as f:
        f.write("[core]\n\trepositoryformatversion = 0\n\tfilemode = true\n"
                "\tbare = false\n\tlogallrefupdates = true\n")
    print(f"created git repo at {repo}")
    print(f"main: {commit_sha} (tree {tree_sha})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
