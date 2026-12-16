# -*- coding: utf-8 -*-
"""Create a UTF-8-safe zip of a directory (used by build_portable.ps1)."""
import os
import sys
import zipfile


def main():
    src, dst = sys.argv[1], sys.argv[2]
    src = os.path.abspath(src)
    dst = os.path.abspath(dst)
    base = os.path.dirname(src)
    count = 0
    top = os.path.basename(src)

    def excluded(rel):
        rel = rel.replace(os.sep, "/")
        if "/" in rel:
            inner = rel.split("/", 1)[1]
        else:
            inner = ""
        if inner in ("pc/config.json", "pc/settings.json") or inner.startswith(("qweather_keys/", "inbox/", "pc/logs/", "pc/runtime/", "pc/icons/", "out/")):
            return True
        if inner == ".cookie" or inner.endswith("/.cookie"):
            return True
        if "/__pycache__/" in ("/" + inner):
            return True
        return False

    with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for root, dirs, files in os.walk(src):
            dirs.sort()
            files.sort()
            rel_dir = os.path.relpath(root, base)
            if rel_dir != ".":
                zi = zipfile.ZipInfo(rel_dir.replace(os.sep, "/") + "/")
                zi.external_attr = 0o40775 << 16
                z.writestr(zi, b"")
            for name in files:
                full = os.path.join(root, name)
                rel = os.path.relpath(full, base)
                if excluded(rel):
                    continue
                z.write(full, rel)
                count += 1
    print("zipped %d files -> %s (%.1f MB)" % (count, dst, os.path.getsize(dst) / 1048576.0))


if __name__ == "__main__":
    main()
