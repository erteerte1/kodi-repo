#!/usr/bin/env python3
"""Kodi-tároló összerakása.

Az addons/ mappa minden bővítményéből zip-et készít a zips/<id>/ mappába,
majd újraírja a zips/addons.xml és zips/addons.xml.md5 fájlokat.
A régi verziók zip-jeit meghagyja (visszaálláshoz), de a jegyzékbe
mindig a jelenlegi forrás verziója kerül.

Használat:  python build.py
"""
import hashlib
import os
import re
import shutil
import time
import zipfile

ROOT = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(ROOT, "addons")
OUT = os.path.join(ROOT, "zips")
SKIP_DIRS = {"__pycache__", ".git", ".idea", ".vscode"}
SKIP_EXT = (".pyc", ".pyo")
ASSETS = ("icon.png", "fanart.jpg", "resources/icon.png", "resources/fanart.jpg")


def addon_info(path):
    with open(os.path.join(path, "addon.xml"), encoding="utf-8") as f:
        xml = f.read()
    tag = re.search(r"<addon\b[^>]*>", xml, re.S).group(0)
    aid = re.search(r'\bid="([^"]+)"', tag).group(1)
    ver = re.search(r'\bversion="([^"]+)"', tag).group(1)
    body = re.sub(r"^\s*<\?xml[^>]*\?>\s*", "", xml).strip()
    return aid, ver, body


def make_zip(path, aid, ver):
    dest_dir = os.path.join(OUT, aid)
    os.makedirs(dest_dir, exist_ok=True)
    dest = os.path.join(dest_dir, "%s-%s.zip" % (aid, ver))
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as z:
        for base, dirs, files in os.walk(path):
            dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
            for name in sorted(files):
                if name.endswith(SKIP_EXT):
                    continue
                full = os.path.join(base, name)
                rel = os.path.relpath(full, path).replace(os.sep, "/")
                info = zipfile.ZipInfo("%s/%s" % (aid, rel), date_time=time.localtime(os.path.getmtime(full))[:6])
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = 0o644 << 16
                with open(full, "rb") as f:
                    z.writestr(info, f.read())
    # ikonok a zip mellé is (a Kodi innen mutatja a tárolóban)
    for a in ASSETS:
        src = os.path.join(path, a)
        if os.path.isfile(src):
            target = os.path.join(dest_dir, a)
            os.makedirs(os.path.dirname(target), exist_ok=True)
            shutil.copy2(src, target)
    return dest


def main():
    os.makedirs(OUT, exist_ok=True)
    parts = []
    for name in sorted(os.listdir(SRC)):
        path = os.path.join(SRC, name)
        if not os.path.isfile(os.path.join(path, "addon.xml")):
            continue
        aid, ver, body = addon_info(path)
        z = make_zip(path, aid, ver)
        parts.append(body)
        print("  %-36s %s" % (aid, ver))
        if aid == "repository.erteerte1":
            shutil.copy2(z, os.path.join(ROOT, os.path.basename(z)))
    xml = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<addons>\n' + "\n\n".join(parts) + "\n</addons>\n"
    with open(os.path.join(OUT, "addons.xml"), "w", encoding="utf-8", newline="\n") as f:
        f.write(xml)
    with open(os.path.join(OUT, "addons.xml.md5"), "w") as f:
        f.write(hashlib.md5(xml.encode("utf-8")).hexdigest())
    print("Kész: zips/addons.xml frissítve (%d bővítmény)." % len(parts))


if __name__ == "__main__":
    main()
