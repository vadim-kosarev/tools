"""Сводный файл analyses.md: все показатели всех выгруженных анализов, удобный для поиска."""
import os
import re
import time

LABELS = {'Тест': 'test', 'Результат': 'result', 'Норма': 'norm', 'Отклонение': 'deviation',
          'Критичность отклонения': 'criticality', 'Ед. изм.': 'unit'}
RANGE = re.compile(r'^\s*(-?\d+(?:[.,]\d+)?)\s*-\s*(-?\d+(?:[.,]\d+)?)\s*$')


def rows_from_text(lines: list[str]) -> list[dict]:
    """Показатели из PDF без рамок таблицы: «подпись, затем значение» построчно."""
    rows, row, field = [], None, None
    for line in (s.strip() for s in lines):
        if line.startswith(('Исполнитель', 'Комментарий')):
            row, field = None, None
        elif line == 'Тест':
            row, field = dict.fromkeys(LABELS.values(), ''), 'test'
            rows.append(row)
        elif row is not None and line in LABELS:
            field = LABELS[line]
        elif row is not None and field:
            row[field] = f'{row[field]} {line}'.strip()
    return [r for r in rows if r['test'] and r['result']]


def number(text: str) -> float | None:
    try:
        return float(text.replace(',', '.').strip())
    except ValueError:
        return None


def flag(row: dict) -> str:
    """↑/↓ по числу и диапазону нормы, иначе отметка лаборатории."""
    value, limits = number(row['result']), RANGE.match(row['norm'])
    if value is not None and limits:
        low, high = number(limits[1]), number(limits[2])
        return '↓' if value < low else '↑' if value > high else ''
    return '⚠' if 'отклонение' in row['deviation'] else ''


def cell(text: str) -> str:
    return text.replace('|', '/').strip()


def ru_date(iso: str) -> str:
    return f'{iso[8:10]}.{iso[5:7]}.{iso[:4]}'


def write(entries: dict, path: str) -> None:
    indicators: dict[str, dict] = {}
    missing, conclusions = [], []
    for entry in entries.values():
        if entry.get('conclusion'):  # гистология и подобное: не показатели, а текст заключения
            conclusions.append(entry)
            continue
        if not entry.get('tests'):
            missing.append(entry)
            continue
        for row in entry['tests']:
            name = ' '.join(row['test'].split())
            group = indicators.setdefault(name.casefold(), {'name': name, 'rows': set()})
            group['rows'].add((entry['date'], entry.get('time', ''), row['result'], row['unit'], row['norm'],
                               flag(row), entry['title']))
    ordered = sorted(indicators.values(), key=lambda g: g['name'].casefold())
    dates = [e['date'] for e in entries.values()]

    out = [
        '# Результаты всех анализов (ЕМИАС.ИНФО)',
        '',
        '> **Обновляемый файл.** Пересобирается из `results.json` командой `python export.py parse`',
        '> (в `tools/emias`). Руками не править: правки пропадут. Медицинские данные, никуда не отправлять.',
        '',
        f'Собран {time.strftime("%d.%m.%Y %H:%M")}. Документов: {len(entries)}, период '
        f'{ru_date(min(dates))} - {ru_date(max(dates))}, показателей: {len(ordered)}.',
        '',
        'Поиск: каждому показателю соответствует раздел `## Название`, внутри - значения от новых к старым.',
        '↑/↓ - выше или ниже нормы (посчитано по числам), ⚠ - отклонение по отметке лаборатории.',
        'У нечисловых результатов (например, ПЦР) отметка лаборатории бывает неверной: смотреть на сам результат.',
        '',
        '## Оглавление',
        '',
        '| Показатель | Значений | Последнее | Результат |',
        '|---|---|---|---|',
    ]
    for group in ordered:
        date, _, result, unit, _, mark, _ = max(group['rows'])
        out.append(f'| {cell(group["name"])} | {len(group["rows"])} | {ru_date(date)} | '
                   f'{cell(f"{result} {unit} {mark}")} |')
    for group in ordered:
        out += ['', f'## {group["name"]}', '',
                '| Дата | Время | Результат | Ед. | Норма | Отметка | Анализ |', '|---|---|---|---|---|---|---|']
        for date, at, result, unit, norm, mark, title in sorted(group['rows'], reverse=True):
            out.append(f'| {ru_date(date)} | {at} | {cell(result)} | {cell(unit)} | {cell(norm)} | {mark} | '
                       f'{cell(title)} |')
    out += ['', '## Заключения (гистология, иммуногистохимия)']
    for entry in sorted(conclusions, key=lambda e: e['date'], reverse=True):
        out += ['', f'### {ru_date(entry["date"])} {entry["title"]}', '', entry['conclusion'], '',
                f'Файл: `Анализы/{entry.get("file", "")}`']
    out += ['', '## Документы без значений в этом файле', '',
            'Не загрузились в приложении или пришли картинкой: смотреть в ЕМИАС или в папке `Анализы`.', '',
            '| Дата | Время | Документ | Причина | Файл |', '|---|---|---|---|---|']
    for entry in sorted(missing, key=lambda e: e['date'], reverse=True):
        out.append(f'| {ru_date(entry["date"])} | {entry.get("time", "")} | {cell(entry["title"])} | '
                   f'{entry.get("error", "не текстовый документ")} | {entry.get("file", "")} |')

    temporary = path + '.tmp'
    with open(temporary, 'w', encoding='utf-8') as f:
        f.write('\n'.join(out) + '\n')
    os.replace(temporary, path)
    print(f'{os.path.basename(path)}: показателей {len(ordered)}, значений {sum(len(g["rows"]) for g in ordered)}, '
          f'документов без значений {len(missing)}')
