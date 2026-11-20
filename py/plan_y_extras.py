#!/usr/bin/env python3
"""План очистки Y:\\ (бэкапа) от лишних копий, ТОЛЬКО анализ (файлы не трогаются).

Идея: Y: должен быть зеркалом X:, без лишних копий. По отчёту find_dups_safe (CSV)
для каждой группы идентичных файлов:
  * копии, которые есть на X: по тому же пути - "зеркальные", их на Y: не трогаем
    (удалить их на Y: бессмысленно: ночной xcopy вернёт; дубли на самом X: - отдельная задача);
  * копии ТОЛЬКО на Y: - лишние. Если в группе есть хоть одна зеркальная копия - все
    Y-only копии лишние. Если зеркальных нет - оставляем одну по приоритету папок, остальные лишние.
Выход: CSV delete,size,kept_copy (формат quarantine_apply.py) + сводка по типам групп.
"""
import argparse
import collections
import csv
import os
import sys

csv.field_size_limit(10 ** 9)
PRIORITY = ["O-Photos", "YD-Photos\\Sorted", "YD-Photos", "O-HomeVideo", "DCIM-", "Pictures-", "YandexDisk",
            "vkshare", "Data", "nextcloud", "takeout.google.com", "TEMP", "immich"]


def prio(rel):
    for i, k in enumerate(PRIORITY):
        if rel.startswith(k):
            return i
    return len(PRIORITY)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--report", required=True, help="CSV от find_dups_safe.py")
    ap.add_argument("--root", default="Y:\\")
    ap.add_argument("--x-root", default="X:\\")
    ap.add_argument("--out", default="plan_y_extras.csv")
    ap.add_argument("--min-size", type=int, default=0)
    args = ap.parse_args()

    kinds = collections.defaultdict(lambda: [0, 0, 0.0])   # тип -> [групп, лишних файлов, ГБ]
    by_top = collections.defaultdict(lambda: [0, 0.0])
    onx_dups = []   # группы, где >1 копии на X: (дубли на источнике)
    out = []
    n = 0
    with open(args.report, encoding="utf-8-sig") as rf:
        report_rows = list(csv.reader(rf))[1:]
    for gid, h, cnt, size, wasted, paths in report_rows:
        size = int(size)
        if size < args.min_size:
            continue
        ps = [p for p in paths.split("|") if os.path.isfile(p)]      # уже перенесённые в карантин отпадают
        if len(ps) < 2:
            continue
        rels = {p: os.path.relpath(p, args.root) for p in ps}
        onx = [p for p in ps if os.path.exists(os.path.join(args.x_root, rels[p]))]
        yonly = [p for p in ps if p not in onx]
        if len(onx) > 1:
            onx_dups.append((size, onx))
        if not yonly:
            kind = "A: все копии есть на X: (дубли на самом X:)"
            kinds[kind][0] += 1
            continue
        if onx:
            kind = "B: есть копия на X:, остальные только на Y:"
            kept = onx[0]
            extras = yonly
        else:
            kind = "C: ни одной копии на X: (данные только на Y:)"
            ordered = sorted(ps, key=lambda p: (prio(rels[p]), p))
            kept = ordered[0]
            extras = ordered[1:]
        kinds[kind][0] += 1
        kinds[kind][1] += len(extras)
        kinds[kind][2] += size * len(extras) / 1e9
        for p in extras:
            out.append((p, size, kept))
            t = rels[p].split("\\")[0]
            by_top[t][0] += 1
            by_top[t][1] += size / 1e9
        n += 1
        if n % 5000 == 0:
            print("...", n, flush=True)

    with open(args.out, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["delete", "size", "kept_copy"])
        w.writerows(out)
    print("=== типы групп")
    for k, v in sorted(kinds.items()):
        print(f"{k}: групп {v[0]}, лишних файлов {v[1]}, {v[2]:.1f} ГБ")
    print("=== план в карантин: файлов", len(out), "ГБ", round(sum(o[1] for o in out) / 1e9, 1))
    for k, v in sorted(by_top.items(), key=lambda x: -x[1][1])[:12]:
        print(f"   {v[1]:8.1f} ГБ {v[0]:6d}  Y:\\{k}")
    dup_gb = sum(s * (len(f) - 1) for s, f in onx_dups) / 1e9
    print(f"=== дубли на самом X: групп {len(onx_dups)}, лишнего места на X: {dup_gb:.1f} ГБ (на Y: зеркалятся)")


if __name__ == "__main__":
    sys.exit(main())
