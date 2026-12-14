"""Положить рядом с каждым PDF в папке одноимённый .md: весь текст, таблицы - таблицами markdown."""
import argparse
import logging
import pathlib

import pdfplumber

log = logging.getLogger(__name__)


def cell(value: str | None) -> str:
    return ' '.join((value or '').split()).replace('|', '/')


def markdown_table(rows: list[list[str | None]]) -> str:
    width = max(len(row) for row in rows)
    lines = ['| ' + ' | '.join(cell(c) for c in row + [None] * (width - len(row))) + ' |' for row in rows]
    lines.insert(1, '|' + '---|' * width)
    return '\n'.join(lines)


def page_to_markdown(page) -> str:
    """Текст между таблицами и сами таблицы в порядке сверху вниз."""
    parts, top = [], 0
    for table in sorted(page.find_tables(), key=lambda t: t.bbox[1]):
        _, table_top, _, table_bottom = table.bbox
        if table_top < top:  # вложенная рамка: её содержимое уже есть во внешней таблице
            continue
        if table_top > top:
            parts.append(page.crop((0, top, page.width, table_top)).extract_text() or '')
        parts.append('\n' + markdown_table(table.extract()) + '\n')
        top = table_bottom
    if top < page.height:
        parts.append(page.crop((0, top, page.width, page.height)).extract_text() or '')
    return '\n'.join(p for p in parts if p.strip())


def convert(pdf_path: pathlib.Path) -> pathlib.Path:
    with pdfplumber.open(pdf_path) as pdf:
        pages = [f'<!-- стр. {n} -->\n\n{page_to_markdown(page)}' for n, page in enumerate(pdf.pages, 1)]
    target = pdf_path.with_suffix('.md')
    header = f'# {pdf_path.stem}\n\nТекст из `{pdf_path.name}`, извлечён автоматически.\n\n'
    target.write_text(header + '\n\n'.join(pages) + '\n', encoding='utf-8')
    return target


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=pathlib.Path, help='папка с PDF, включая вложенные')
    parser.add_argument('--force', action='store_true', help='переписать уже существующие .md')
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format='%(message)s')
    for pdf_path in sorted(args.folder.rglob('*.pdf')):
        if args.force or not pdf_path.with_suffix('.md').exists():
            target = convert(pdf_path)
            log.info('%s: %d знаков', target.name, len(target.read_text(encoding='utf-8')))


if __name__ == '__main__':
    main()
