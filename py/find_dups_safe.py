#!/usr/bin/env python3
"""Безопасный поиск дубликатов файлов (ТОЛЬКО отчёт, ничего не удаляет).

Алгоритм (от дешёвого к дорогому, чтобы не читать терабайты зря):
  1. обход всех файлов (любых расширений), группировка по РАЗМЕРУ;
     файл с уникальным размером дубликатом быть не может и не читается;
  2. в группах с одинаковым размером - частичный хэш (начало + середина + конец);
  3. в группах с одинаковым частичным хэшем - ПОЛНЫЙ SHA-256 всего файла.
Дубликатом считается только полное совпадение SHA-256 (+ одинаковый размер).

Кэш хэшей в SQLite (ключ: путь + размер + mtime), повторные запуски быстрые.
Результат - CSV: группа, sha256, число файлов, размер, лишнее место, пути.

Пример:
  python find_dups_safe.py Y:\\ --csv Y_dups.csv --skip-hidden
"""
import argparse
import csv
import hashlib
import logging
import os
import sqlite3
import sys
import time
from collections import defaultdict

from tqdm import tqdm

PART = 64 * 1024          # размер блока для частичного хэша
CHUNK = 4 * 1024 * 1024   # размер блока для полного хэша
SKIP_DIRS = {"$recycle.bin", "system volume information"}

log = logging.getLogger("find_dups_safe")


def open_db(path):
    conn = sqlite3.connect(path)
    conn.execute(
        """CREATE TABLE IF NOT EXISTS hashes (
               path TEXT NOT NULL, kind TEXT NOT NULL,
               size INTEGER NOT NULL, mtime REAL NOT NULL, hash TEXT NOT NULL,
               PRIMARY KEY (path, kind))"""
    )
    conn.commit()
    return conn


def cached(conn, path, kind, size, mtime):
    row = conn.execute(
        "SELECT hash FROM hashes WHERE path=? AND kind=? AND size=? AND mtime=?",
        (path, kind, size, mtime),
    ).fetchone()
    return row[0] if row else None


def store(conn, path, kind, size, mtime, h):
    conn.execute(
        "INSERT OR REPLACE INTO hashes (path, kind, size, mtime, hash) VALUES (?,?,?,?,?)",
        (path, kind, size, mtime, h),
    )


def partial_hash(path, size):
    h = hashlib.sha256()
    h.update(str(size).encode())
    with open(path, "rb") as f:
        h.update(f.read(PART))
        if size > 3 * PART:
            f.seek(size // 2 - PART // 2)
            h.update(f.read(PART))
        if size > PART:
            f.seek(max(size - PART, 0))
            h.update(f.read(PART))
    return h.hexdigest()


def full_hash(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(CHUNK)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def walk(roots, skip_hidden, min_size, exclude, skip_files=()):
    """Собрать {size: [(path, mtime)]}."""
    by_size = defaultdict(list)
    n = 0
    for root in roots:
        stack = [root]
        while stack:
            d = stack.pop()
            try:
                it = os.scandir(d)
            except OSError as e:
                log.warning("scandir %s: %s", d, e)
                continue
            with it:
                for e in it:
                    name = e.name
                    low = name.lower()
                    if skip_hidden and name.startswith("."):
                        continue
                    if os.path.normcase(os.path.abspath(e.path)) in skip_files:
                        continue
                    try:
                        if e.is_symlink():
                            continue
                        if e.is_dir():
                            if low in SKIP_DIRS or low in exclude:
                                continue
                            stack.append(e.path)
                        elif e.is_file():
                            st = e.stat()
                            if st.st_size >= min_size:
                                by_size[st.st_size].append((e.path, st.st_mtime))
                                n += 1
                                if n % 200000 == 0:
                                    log.info("обход: %d файлов...", n)
                    except OSError as ex:
                        log.warning("stat %s: %s", e.path, ex)
    return by_size, n


def refine(conn, groups, kind, hasher, desc):
    """groups: {key: [(path,size,mtime)]} -> новые группы по хэшу (только с >1 файлом)."""
    items = [(p, s, m) for g in groups.values() for (p, s, m) in g]
    out = defaultdict(list)
    done = 0
    for p, s, m in tqdm(items, desc=desc, unit="file", mininterval=5):
        try:
            h = cached(conn, p, kind, s, m)
            if h is None:
                h = hasher(p, s)
                store(conn, p, kind, s, m, h)
                done += 1
                if done % 500 == 0:
                    conn.commit()
            out[(s, h)].append((p, s, m))
        except OSError as e:
            log.warning("read %s: %s", p, e)
    conn.commit()
    return {k: v for k, v in out.items() if len(v) > 1}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("roots", nargs="+", help="Каталоги для скана")
    ap.add_argument("--csv", default="dups_report.csv", help="Файл отчёта")
    ap.add_argument("--db", default=None,
                    help="Файл кэша SQLite (по умолчанию: find_dups_safe.sqlite3 в корне первого сканируемого каталога, напр. Y:\)")
    ap.add_argument("--min-size", type=int, default=1, help="Минимальный размер в байтах (по умолчанию 1: пустые игнорируются)")
    ap.add_argument("--skip-hidden", action="store_true", help="Пропускать скрытые (с точкой) файлы и папки")
    ap.add_argument("--exclude", action="append", default=[], help="Имя папки, которую пропускать (повторяемый)")
    args = ap.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")
    t0 = time.time()
    exclude = {x.lower() for x in args.exclude}
    if args.db is None:
        args.db = os.path.join(os.path.abspath(args.roots[0]), "find_dups_safe.sqlite3")
    log.info("кэш SQLite: %s", args.db)
    conn = open_db(args.db)
    own = {os.path.normcase(os.path.abspath(args.db) + sfx) for sfx in ("", "-journal", "-wal", "-shm")}

    by_size, total = walk(args.roots, args.skip_hidden, args.min_size, exclude, own)
    cand = {s: [(p, s, m) for p, m in v] for s, v in by_size.items() if len(v) > 1}
    cand_files = sum(len(v) for v in cand.values())
    cand_bytes = sum(s * len(v) for s, v in cand.items())
    log.info("всего файлов: %d; кандидатов по размеру: %d (%.1f ГБ к чтению в худшем случае)",
             total, cand_files, cand_bytes / 1e9)

    part = refine(conn, cand, "part", partial_hash, "частичный хэш")
    log.info("после частичного хэша: %d групп, %d файлов", len(part), sum(len(v) for v in part.values()))

    full = refine(conn, part, "full", lambda p, s: full_hash(p), "полный SHA-256")

    rows = []
    for (size, h), files in full.items():
        files.sort(key=lambda x: x[0])
        rows.append((size * (len(files) - 1), size, h, [f[0] for f in files]))
    rows.sort(reverse=True)

    with open(args.csv, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["Group ID", "SHA256", "File Count", "Size (bytes)", "Wasted (bytes)", "File Paths"])
        for i, (wasted, size, h, paths) in enumerate(rows, 1):
            w.writerow([i, h, len(paths), size, wasted, "|".join(paths)])

    wasted_total = sum(r[0] for r in rows)
    log.info("ГОТОВО за %.0f с. Групп дубликатов: %d, файлов-лишних: %d, можно освободить: %.2f ГБ. Отчёт: %s",
             time.time() - t0, len(rows), sum(len(r[3]) - 1 for r in rows), wasted_total / 1e9, args.csv)
    conn.close()


if __name__ == "__main__":
    sys.exit(main())
