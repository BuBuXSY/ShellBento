"""Preview-first garbage collection for ShellBento-generated Nginx artifacts.

Build directories are report-only: age cannot prove that a build is inactive.
"""

import argparse
import os
import re
import stat
import sys
import time
from pathlib import Path

BUILD = re.compile(r"nginx-build\.[A-Za-z0-9]{6}\Z")
LOG = re.compile(r"nginx_install_[0-9]{8}_[0-9]{6}\.log\Z")
BACKUP = {
    kind: re.compile(r"nginx_[0-9]{8}_[0-9]{6}" + re.escape(suffix) + r"\Z")
    for kind, suffix in (("binary", ".bin"), ("config", ".conf"), ("archive", "_config.tar.gz"))
}

LOG_DIR = Path("/var/log")
BACKUP_DIR = Path("/var/backups/nginx")


def bounded_env(name, default, low=1, high=36500):
    value = os.environ.get(name, str(default))
    if not re.fullmatch(r"[0-9]{1,5}", value) or not low <= int(value) <= high:
        raise ValueError(f"{name}: expected an integer in {low}..{high}")
    return int(value)


def open_directory(path, trusted_uid=None):
    """Open each component without following symlinks; optionally trust owner only."""
    path = Path(path)
    if not path.is_absolute() or path == Path("/") or ".." in path.parts:
        raise ValueError(f"Unsafe directory: {str(path)!r}")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open("/", flags)
    try:
        for part in path.parts[1:]:
            child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
            info = os.fstat(fd)
            if trusted_uid is not None and (
                info.st_uid != trusted_uid or info.st_mode & 0o022
            ):
                raise ValueError(f"Untrusted directory owner or permissions: {str(path)!r}")
        return fd
    except BaseException:
        os.close(fd)
        raise


def safe_file(info, uid):
    return (
        stat.S_ISREG(info.st_mode) and info.st_uid == uid
        and info.st_nlink == 1 and not info.st_mode & 0o022
    )


def fingerprint(info):
    return (
        info.st_dev, info.st_ino, info.st_mode, info.st_uid,
        info.st_nlink, info.st_size, info.st_mtime_ns, info.st_ctime_ns,
    )


def inventory(fd, kind, days, keep, now, uid):
    """Return eligible direct children with the original stat for revalidation."""
    groups = {}
    for name in sorted(os.listdir(fd)):
        if kind == "build":
            category = "build" if BUILD.fullmatch(name) else None
        elif kind == "log":
            category = "log" if LOG.fullmatch(name) else None
        else:
            category = next((key for key, rx in BACKUP.items() if rx.fullmatch(name)), None)
        if category is None:
            continue
        try:
            info = os.stat(name, dir_fd=fd, follow_symlinks=False)
        except FileNotFoundError:
            continue
        if kind == "build":
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != uid:
                continue
        elif not safe_file(info, uid):
            continue
        groups.setdefault(category, []).append((name, info))
    result = []
    for category, entries in sorted(groups.items()):
        entries.sort(key=lambda pair: (pair[1].st_mtime_ns, pair[0]), reverse=True)
        for name, info in entries[keep if kind == "backup" else 0:]:
            if now - info.st_mtime >= days * 86400:
                result.append((name, info, category))
    return result


def unlink_candidate(fd, name, original, uid):
    """Only allow exact generated file names, not directories or arbitrary paths."""
    if not (LOG.fullmatch(name) or any(rx.fullmatch(name) for rx in BACKUP.values())):
        raise ValueError("Not an allowed artifact")
    latest = os.stat(name, dir_fd=fd, follow_symlinks=False)
    if not safe_file(latest, uid) or fingerprint(latest) != fingerprint(original):
        raise ValueError("Artifact changed since preview; refusing deletion")
    os.unlink(name, dir_fd=fd)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--plan", "--dry-run", action="store_true")
    modes.add_argument("--apply", action="store_true")
    parser.add_argument("--quiet", action="store_true", help="silent when no candidates or errors")
    args = parser.parse_args(argv)
    if sys.platform != "linux":
        parser.exit(2, "❌ Nginx artifact cleanup is Linux-only.\n")
    if args.apply and (os.geteuid() != 0 or not sys.stdin.isatty()):
        parser.exit(2, "❌ --apply requires root and an interactive terminal.\n")
    opened = []
    try:
        days = {
            "build": bounded_env("NGINX_GC_BUILD_DAYS", 1),
            "log": bounded_env("NGINX_GC_LOG_DAYS", 30),
            "backup": bounded_env("NGINX_GC_BACKUP_DAYS", 90),
        }
        keep = bounded_env("NGINX_GC_BACKUP_KEEP", 3, low=3, high=10000)
        root = os.environ.get("NGINX_GC_BUILD_ROOT")
        dirs = [(Path(root), "build")] if root else [(Path("/var/tmp"), "build"), (Path("/tmp"), "build")]
        dirs += [(LOG_DIR, "log"), (BACKUP_DIR, "backup")]
        records = []
        now = time.time()
        for path, kind in dirs:
            try:
                fd = open_directory(path, trusted_uid=0 if args.apply and kind != "build" else None)
            except FileNotFoundError:
                if kind == "build" and root:
                    raise
                continue
            opened.append(fd)
            for name, info, category in inventory(fd, kind, days[kind], keep, now, uid=0):
                records.append((fd, path, name, info, category))
        if not records:
            if not args.quiet:
                print("✅ Nginx: no eligible artifacts")
            return 0
        print("🧹 Nginx artifact plan (build directories are manual review only)")
        deletable = []
        for fd, path, name, info, category in records:
            path_text = str(path / name)
            if category == "build":
                print(f"⚠️ MANUAL REVIEW {path_text!r} (age alone does not prove inactivity)")
            else:
                print(f"👀 {'REMOVE?' if args.apply else 'CANDIDATE'} {path_text!r} ({info.st_size} bytes)")
                deletable.append((fd, path_text, name, info, category))
        print(f"📋 eligible files: {len(deletable)}; logical bytes: {sum(row[3].st_size for row in deletable)}")
        if not args.apply or not deletable:
            return 0
        if input("Confirm no Nginx install/upgrade is running; type DELETE to proceed: ") != "DELETE":
            print("ℹ️ Cancelled; no files removed")
            return 2
        failures = 0
        # Recompute retention after the operator reads the plan; do not
        # delete a backup that has since become one of the latest keep files.
        for fd, path_text, name, info, category in deletable:
            try:
                kind = "log" if category == "log" else "backup"
                current = {entry[0]: entry[1] for entry in inventory(
                    fd, kind, days[kind], keep, time.time(), uid=0
                )}
                if name not in current or fingerprint(current[name]) != fingerprint(info):
                    raise ValueError("Artifact changed or retention no longer permits deletion")
                unlink_candidate(fd, name, info, uid=0)
                print(f"✅ Removed {path_text!r}")
            except (OSError, ValueError) as exc:
                failures += 1
                print(f"❌ Skipped {path_text!r}: {exc}", file=sys.stderr)
        return 1 if failures else 0
    except (OSError, ValueError, EOFError) as exc:
        print(f"❌ Cleanup stopped: {exc}", file=sys.stderr)
        return 1
    finally:
        for fd in opened:
            os.close(fd)


if __name__ == "__main__":
    sys.exit(main())
