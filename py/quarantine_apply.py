#!/usr/bin/env python3
"""Перенос дубликатов в карантин (с проверкой), по плану из CSV. Ничего не удаляет окончательно.

План (CSV с колонками delete,size,kept_copy):
  delete     - файл, который уходит в карантин (путь вида Y:\\...)
  kept_copy  - идентичная копия, которая остаётся

Режимы:
  (по умолчанию)  --dry-run: только проверка и отчёт, файлы не трогаются
  --apply         реально переносит в <root>\\_dups_quarantine\\<относительный путь>
  --restore       возвращает файлы из манифеста на места

Перед переносом проверяется: оба файла существуют, размеры равны размеру в плане,
SHA-256 совпадает (кэш find_dups_safe.sqlite3 используется, если путь/размер/mtime те же),
а файл по этому же относительному пути НЕ существует на --x-root (иначе ночной бэкап вернёт его).
Перенос внутри одного тома (os.replace), мгновенный, место освобождается после purge.
"""
import argparse
import csv
import hashlib
import logging
import os
import sqlite3
import sys
import time

log = logging.getLogger("quarantine")
QDIR = "_dups_quarantine"


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(4 * 1024 * 1024)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


class HashCache:
    def __init__(self, db):
        self.conn = sqlite3.connect(db) if db and os.path.exists(db) else None

    def get(self, path):
        st = os.stat(path)
        if self.conn:
            row = self.conn.execute(
                "SELECT hash FROM hashes WHERE path=? AND kind='full' AND size=? AND mtime=?",
                (path, st.st_size, st.st_mtime)).fetchone()
            if row:
                return row[0]
        return sha256(path)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--plan", help="CSV-план (delete,size,kept_copy)")
    ap.add_argument("--root", default="Y:\\", help="Корень тома, внутри которого создаётся карантин")
    ap.add_argument("--x-root", default=None, help="Корень X:\\ - файлы, существующие там по тому же пути, пропускаются")
    ap.add_argument("--manifest", default=None, help="Манифест переносов (по умолчанию <root>\\_dups_quarantine\\manifest.csv)")
    ap.add_argument("--cache", default=None, help="find_dups_safe.sqlite3 (по умолчанию <root>\\find_dups_safe.sqlite3)")
    ap.add_argument("--apply", action="store_true", help="Реально переносить (иначе dry-run)")
    ap.add_argument("--restore", action="store_true", help="Вернуть файлы из манифеста")
    ap.add_argument("--limit", type=int, default=0, help="Обработать только первые N строк плана")
    ap.add_argument("--log", default="quarantine_apply.log")
    args = ap.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s",
                        handlers=[logging.StreamHandler(), logging.FileHandler(args.log, encoding="utf-8")])
    qroot = os.path.join(args.root, QDIR)
    manifest = args.manifest or os.path.join(qroot, "manifest.csv")

    if args.restore:
        ok = bad = 0
        for r in csv.DictReader(open(manifest, encoding="utf-8-sig")):
            src, dst = r["quarantine"], r["original"]
            if not os.path.exists(src) or os.path.exists(dst):
                log.warning("пропуск restore: %s -> %s", src, dst)
                bad += 1
                continue
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            os.replace(src, dst)
            ok += 1
        log.info("restore: возвращено %d, пропущено %d", ok, bad)
        return

    if not args.plan:
        ap.error("нужен --plan")
    cache = HashCache(args.cache or os.path.join(args.root, "find_dups_safe.sqlite3"))
    rows = list(csv.DictReader(open(args.plan, encoding="utf-8-sig")))
    if args.limit:
        rows = rows[:args.limit]
    stats = {"moved": 0, "bytes": 0, "skip_onx": 0, "skip_missing": 0, "skip_mismatch": 0, "skip_nokept": 0, "error": 0}
    if args.apply:
        os.makedirs(qroot, exist_ok=True)
    mf = open(manifest, "a", newline="", encoding="utf-8-sig") if args.apply else None
    mw = csv.writer(mf) if mf else None
    if mf and mf.tell() == 0:
        mw.writerow(["original", "quarantine", "size", "sha256", "kept_copy", "time"])

    t0 = last = time.time()
    for i, r in enumerate(rows, 1):
        p, kept, size = r["delete"], r["kept_copy"], int(r["size"])
        rel = os.path.relpath(p, args.root)
        try:
            if args.x_root and os.path.exists(os.path.join(args.x_root, rel)):
                stats["skip_onx"] += 1
                continue
            if not os.path.isfile(p):
                stats["skip_missing"] += 1
                continue
            if not os.path.isfile(kept):
                stats["skip_nokept"] += 1
                continue
            if os.path.getsize(p) != size or os.path.getsize(kept) != size:
                stats["skip_mismatch"] += 1
                continue
            h1 = cache.get(p)
            if h1 != cache.get(kept):
                log.warning("ХЭШ НЕ СОВПАЛ, пропуск: %s | %s", p, kept)
                stats["skip_mismatch"] += 1
                continue
            q = os.path.join(qroot, rel)
            if args.apply:
                os.makedirs(os.path.dirname(q), exist_ok=True)
                os.replace(p, q)
                mw.writerow([p, q, size, h1, kept, time.strftime("%Y-%m-%d %H:%M:%S")])
                mf.flush()
            stats["moved"] += 1
            stats["bytes"] += size
        except OSError as e:
            log.warning("ошибка %s: %s", p, e)
            stats["error"] += 1
        if time.time() - last >= 60:
            last = time.time()
            log.info("%d/%d, %s: %d файлов, %.1f ГБ, пропущено на X: %d",
                     i, len(rows), "перенесено" if args.apply else "прошло бы", stats["moved"],
                     stats["bytes"] / 1e9, stats["skip_onx"])
    if mf:
        mf.close()
    log.info("%s ГОТОВО за %.0f мин: %s, %.1f ГБ",
             "APPLY" if args.apply else "DRY-RUN", (time.time() - t0) / 60, stats, stats["bytes"] / 1e9)


if __name__ == "__main__":
    sys.exit(main())
