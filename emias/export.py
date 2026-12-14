"""Выгрузка из приложения ЕМИАС.ИНФО в PDF: протоколы приёмов, результаты анализов и исследований (adb + экран телефона).

Запуск и настройки - в README.md.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from datetime import date, timedelta

sys.stdout.reconfigure(encoding='utf-8')
ADB = shutil.which('adb') or os.path.expandvars(r'%LOCALAPPDATA%\Android\Sdk\platform-tools\adb.exe')
ON_DEVICE = os.path.isdir('/data/data/com.termux')  # запуск в Termux на самом телефоне
APP = 'com.programmisty.emiasapp'
ACTIVITY = 'ru.solitclouds.android.emiasinfo.SplashScreenActivity'
RISH_OUTPUT = '/sdcard/.emias_rish.out'
SCREEN = '1256x2760'
SAVE_AS = (719, 2360)  # кнопка «Сохранить как»: лист «Поделиться» не читается uiautomator'ом
DEST = '/sdcard/vkshare/EMIAS'
DL = '/sdcard/Download'
SCAN_DIR = '/sdcard/Pictures/Downloads'  # «Сохранить» в листе «Поделиться» для картинки молча кладёт файл сюда
# on a PC: where Resilio Sync delivers the files; in Termux: the export folder itself
DATA_DIR = os.environ.get('EMIAS_DATA_DIR', '/sdcard/vkshare/EMIAS' if ON_DEVICE else r'H:\vkshare\EMIAS')
# раздел: заголовок в приложении, файл-список, подпапка для PDF
SECTIONS = {
    'visits': ('Приёмы', 'visits.json', 'Приёмы'),
    'analyses': ('Анализы', 'results.json', 'Анализы'),
    'studies': ('Исследования', 'studies.json', 'Исследования'),
}
SKIP = {'Вернуться назад', 'Приёмы', 'Анализы', 'Исследования', 'Название', 'Врач, медорганизация', 'Наименование, медорганизация', 'Онлайн'}
DOCTOR = re.compile(r'[А-ЯЁ][а-яё-]+ [А-ЯЁ]\.(?: ?[А-ЯЁ]\.)?$')
MONTHS = 'января|февраля|марта|апреля|мая|июня|июля|августа|сентября|октября|ноября|декабря'
NUM = {m: i + 1 for i, m in enumerate(MONTHS.split('|'))}
DATE = re.compile(rf'^(?:(?:Вчера|Сегодня), )?(\d{{1,2}}) ({MONTHS})(?: (\d{{4}}))?(?:(?: в |[ ,]+)(\d{{1,2}}:\d{{2}}))?$')
HEADER = re.compile(r'^(янв|фев|мар|апр|май|июн|июл|авг|сен|окт|ноя|дек)[а-я]* (20\d\d)$')
MONTH_HEADERS = ('янв', 'фев', 'мар', 'апр', 'май', 'июн', 'июл', 'авг', 'сен', 'окт', 'ноя', 'дек')
# строка «организация / врач» под названием приёма: сама по себе названием не является
WHO_LINE = re.compile(r'^(ГБУЗ|ГАУЗ|ФГБ|Государственное|АО |ООО )')
year = time.localtime().tm_year
DOC_TIMEOUT = 150  # секунд на один документ: зависший экран должен стать записью об ошибке, а не многоминутной паузой
doc_deadline = None
EXPORT_EXT = ('.pdf', '.jpg', '.jpeg', '.png')  # сканы приходят картинкой, а не PDF
# обычный запуск смотрит список только до уже выгруженного; результат может появиться позже своей даты,
# поэтому с запасом: столько дней назад от самого нового выгруженного
LOOKBACK_DAYS = 45
# отладка без кабеля: снимки экранов первых сбоев запуска ложатся в logs
DIAG_LIMIT = 3
diag_left = 0
last_xml = ''
last_nodes = []


class Log:
    """Поток вывода, который дублируется в файл с отметками времени (папка logs синхронизируется на ПК)."""

    def __init__(self, stream, file):
        self.stream, self.file, self.line_start = stream, file, True

    def write(self, text):
        self.stream.write(text)
        for part in text.splitlines(keepends=True):
            if self.line_start:
                self.file.write(time.strftime('%H:%M:%S '))
            self.file.write(part)
            self.line_start = part.endswith('\n')
        self.file.flush()

    def flush(self):
        self.stream.flush()
        self.file.flush()


def start_log():
    folder = os.path.join(DATA_DIR, 'logs')
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, time.strftime('emias-%Y-%m-%d_%H%M%S') + ('-phone' if ON_DEVICE else '-pc') + '.log')
    file = open(path, 'w', encoding='utf-8')  # живёт до конца процесса: туда же пишется сообщение о выходе
    sys.stdout, sys.stderr = Log(sys.stdout, file), Log(sys.stderr, file)
    print(f'запуск: {" ".join(sys.argv[1:])}')


class DocumentTimeout(Exception):
    """Документ не удалось выгрузить за DOC_TIMEOUT секунд."""


class RishSession:
    """Один rish на весь запуск: новый процесс на каждую команду стоит лишние треть секунды.

    Вывод идёт через файл: rish обрывает длинный stdout на случайной длине. cat нужен, потому что
    системные службы (wm, settings) сами писать в файл на /sdcard не могут.
    """

    def __init__(self):
        self.process = None
        self.count = 0

    def run(self, command, timeout=60):
        if self.process is None:  # своя группа: Ctrl+C не должен убить сессию до восстановления настроек
            self.process = subprocess.Popen(['rish'], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                            stderr=subprocess.DEVNULL, start_new_session=True,
                                            env={**os.environ, 'RISH_APPLICATION_ID': 'com.termux'})
        self.count += 1
        token = f'{os.getpid()}-{self.count}'
        self.process.stdin.write(f'{{ {command}\n}} 2>/dev/null | cat > {RISH_OUTPUT}; '
                                 f'echo {token} > {RISH_OUTPUT}.done\n'.encode())
        self.process.stdin.flush()
        deadline = time.time() + timeout
        while time.time() < deadline and self.process.poll() is None:
            if os.path.exists(f'{RISH_OUTPUT}.done'):
                with open(f'{RISH_OUTPUT}.done', 'rb') as f:
                    if f.read().strip() == token.encode():
                        with open(RISH_OUTPUT, 'rb') as out:
                            return out.read()
            time.sleep(0.02)
        sys.exit('СТОП: Shizuku не отвечает. Запустите службу в приложении Shizuku и дайте доступ Termux')


rish = RishSession()


def wait_for_phone():
    """USB-связь иногда пропадает на несколько секунд: ждать переподключения, а не останавливаться."""
    if ON_DEVICE:
        return
    try:
        subprocess.run([ADB, 'wait-for-device'], timeout=60)
    except subprocess.TimeoutExpired:
        sys.exit('СТОП: телефон отключился')


def sh(command):
    """adb shell с компьютера, rish (Shizuku) на самом телефоне: права и команды одинаковые."""
    if ON_DEVICE:
        try:
            return rish.run(command).decode('utf-8', 'replace')
        except FileNotFoundError:
            sys.exit('СТОП: не найден rish, см. README.md, раздел про Termux')
    for _ in range(3):
        try:
            r = subprocess.run([ADB, 'shell', command], capture_output=True, timeout=60)
        except FileNotFoundError:
            sys.exit('СТОП: не найден adb')
        if not (r.returncode and b'device' in r.stderr):
            return r.stdout.decode('utf-8', 'replace')
        print('связь с телефоном пропала, жду', flush=True)
        wait_for_phone()
        time.sleep(3)
    sys.exit('СТОП: телефон отключается раз за разом, проверьте кабель')


def q(s):
    return "'" + s.replace("'", "'\\''") + "'"


def nodes():
    """Тексты на экране: [(текст, (x1, y1, x2, y2))]."""
    global last_xml, last_nodes
    deadline = time.time() + 60  # пока крутится загрузка, uiautomator не может снять экран
    reason = ''
    while time.time() < deadline:
        if doc_deadline and time.time() > doc_deadline:
            raise DocumentTimeout
        xml = sh('rm -f /sdcard/ui_tmp.xml; uiautomator dump /sdcard/ui_tmp.xml 2>&1; '
                 'cat /sdcard/ui_tmp.xml 2>/dev/null')
        reason, start, xml = xml.partition('<?xml')  # до XML - сообщение самого uiautomator
        xml = start + xml
        if xml.startswith('<?xml'):
            out = []
            for n in ET.fromstring(xml.encode('utf-8')).iter('node'):
                t = (n.get('text') or n.get('content-desc') or '').replace('\n', ' ').strip()
                if t:
                    out.append((t, tuple(map(int, re.findall(r'\d+', n.get('bounds'))))))
            last_xml, last_nodes = xml, out
            return out
        time.sleep(1.5)
    sys.exit(f'СТОП: не удаётся прочитать экран: {reason.strip()[:200]}')


def diag(label):
    """Последний прочитанный экран: тексты в журнал, полный XML рядом с ним."""
    global diag_left
    if diag_left <= 0:
        return
    diag_left -= 1
    print(f'--- экран «{label}», окно: {current_window().strip()}')
    for t, b in last_nodes:
        print(f'    {b} {t}')
    name = f'ui-{time.strftime("%Y-%m-%d_%H%M%S")}-{label}.xml'
    with open(os.path.join(DATA_DIR, 'logs', name), 'w', encoding='utf-8') as f:
        f.write(last_xml)


def tap(b):
    sh(f'input tap {(b[0] + b[2]) // 2} {(b[1] + b[3]) // 2}')


def back():
    sh('input keyevent 4')
    time.sleep(0.7)


def wait(pred, tries=10):
    ns = []
    for _ in range(tries):
        ns = nodes()
        r = pred(ns)
        if r:
            return r, ns
        time.sleep(0.3)
    return None, ns


def find(label):
    return lambda ns: next((b for t, b in ns if t == label), None)


def current_window():
    return sh('dumpsys window | grep mCurrentFocus')


def appears(name, seconds):
    """Дождаться окна, не дольше seconds."""
    deadline = time.time() + seconds
    while time.time() < deadline:
        if name in current_window():
            return True
        time.sleep(0.2)
    return False


def focus(name):
    if appears(name, 10):
        return
    sys.exit(f'СТОП: не открылось окно {name}')


def loading(ns):
    return any(t == 'Идёт загрузка' for t, _ in ns)


def loaded_list():
    """Экран списка после окончания загрузки (ждать не дольше минуты)."""
    deadline = time.time() + 60
    ns = nodes()
    while loading(ns) and time.time() < deadline:
        time.sleep(1)
        ns = nodes()
    return ns


def on_list(ns):
    return any(t == TITLE and b[1] < 300 for t, b in ns)


def launch():
    """То же, что нажатие на значок. monkey на телефоне без кабеля не всегда выводил приложение на экран."""
    return sh(f'am start -a android.intent.action.MAIN -c android.intent.category.LAUNCHER '
              f'-f 0x10200000 -n {APP}/{ACTIVITY} 2>&1')


def page(ns):
    """Что сейчас открыто в ЕМИАС и как оттуда идти к списку: (название, действие, цель)."""
    if on_list(ns):
        return f'список «{TITLE}»', None, None
    entry = next((b for t, b in ns if t == TITLE and b[1] > 320), None)
    if entry:
        return f'есть пункт «{TITLE}»', 'tap', entry
    if find('Вернуться назад')(ns):  # другой раздел или открытый документ
        return 'внутренняя страница', 'back', None
    tab = next((b for t, b in ns if t == 'Медкарта' and b[1] > 2300), None)
    medcard = [t for t, _ in ns if t in ('Документы', 'Приёмы', 'Исследования', 'Выписки из стационаров', 'Справки')]
    if medcard or any(t.startswith('Паспорт здоровья') for t, _ in ns):
        # пункт не виден: выше или ниже экрана; сначала вверх к началу, потом вниз
        page.scrolls += 1
        return 'Медкарта, ищу раздел', 'scroll', (900, 2000) if page.scrolls % 6 < 3 else (2000, 900)
    if tab:
        return 'другая вкладка', 'tap', tab
    return 'окно поверх приложения или неизвестная страница', 'back', None


page.scrolls = 0


def open_list():
    """Открыть приложение и дойти до Медкарта -> нужный раздел."""
    for _ in range(3):  # закрыть брошенный лист «Поделиться» или диалог сохранения
        if any(w in current_window() for w in ('HwChooserActivity', 'PickPathActivity')):
            back()
    print('открываю ЕМИАС', flush=True)
    output = launch()
    time.sleep(5)
    seen = None
    for _ in range(15):
        window = current_window()
        if APP not in window:  # не нажимать «назад» в чужом приложении
            print(f'ЕМИАС не на экране: {window.strip()} | {output.strip()}', flush=True)
            output = launch()
            time.sleep(5)
            continue
        ns = nodes()
        name, action, target = page(ns)
        if name != seen:
            print('страница:', name, flush=True)
            seen = name
        if action is None:
            return
        if action == 'tap':
            tap(target)
        elif action == 'scroll':  # на Медкарте список разделов прокручивается
            sh(f'input swipe 628 {target[0]} 628 {target[1]} 600')
        else:
            sh('input keyevent 4')
        time.sleep(3)
    diag('не нашёл раздел')
    sys.exit(f'СТОП: не нашёл раздел. Откройте Медкарта -> {TITLE} вручную и запустите снова')


def items(ns):
    """Карточки списка на экране. Анализы: название, дата. Приёмы: врач (должность), организация и ФИО, дата."""
    global year
    res, seen, above = [], {}, []
    # список идёт от новых к старым: карточки над первым заголовком месяца новее его
    first = next((m for m in (HEADER.match(t) for t, _ in ns) if m), None)
    newer_than = (MONTH_HEADERS.index(first[1]) + 1, int(first[2])) if first else None
    for t, b in ns:
        h = HEADER.match(t)
        if h:
            year, above, newer_than = int(h.group(2)), [], None
            continue
        if t in SKIP or b[1] >= 2433:
            continue
        m = DATE.match(t)
        if not m:
            above.append(t)
            continue
        card, above = above, []
        if not card or b[3] - b[1] <= 30 or b[3] >= 2425:
            continue
        if TITLE == 'Анализы':
            title, who = card[-1], ''
        elif len(card) > 1:
            title, who = card[-2], card[-1]
        elif not DOCTOR.search(card[-1]) and not WHO_LINE.match(card[-1]):
            title, who = card[-1], ''
        else:
            continue  # название уехало за верх экрана: карточка уже обработана выше
        d, mon, y, hm = m.groups()
        card_year = year
        if newer_than:
            card_year = newer_than[1] + (NUM[mon] <= newer_than[0])
        iso = f'{int(y) if y else card_year}-{NUM[mon]:02d}-{int(d):02d}'
        key = f'{iso}|{hm or ""}|{title}' + (f'|{who}' if who else '')
        seen[key] = seen.get(key, 0) + 1
        if seen[key] > 1:
            key += f'|{seen[key]}'
        res.append({'key': key, 'title': title, 'who': who, 'date': iso, 'time': hm or '', 'bounds': b})
    return res


def pdfs(scan=False):
    """Новые файлы выгрузки: PDF в Download, для скана - картинка в галерее (Pictures/Downloads)."""
    ext = EXPORT_EXT if scan else ('.pdf',)
    return set(line for line in sh(f'ls -1 {SCAN_DIR if scan else DL}').splitlines() if line.lower().endswith(ext))


def exists(path):
    return bool(sh(f'ls {q(path)} 2>/dev/null').strip())


def to_list():
    for _ in range(4):
        ns = nodes()
        if on_list(ns):
            to_list.screen = ns  # чтобы не читать экран второй раз
            return
        if APP in current_window():
            back()
        else:  # после сохранения может остаться файловый менеджер
            launch()
            time.sleep(3)


to_list.screen = None


def open_share_sheet(share):
    """Нажать «Поделиться». False, если приложение не смогло преобразовать документ."""
    for _ in range(4):  # кнопку может закрыть всплывшее уведомление
        if 'HwChooserActivity' in current_window():  # лист мог открыться с задержкой
            return True
        if APP not in current_window():
            sys.exit('СТОП: на экране другое приложение')
        tap(share)
        if appears('HwChooserActivity', 3):
            return True
        ns = nodes()
        if any('Не удалось преобразовать' in t for t, _ in ns):
            retry, cancel = find('Попробовать ещё раз')(ns), find('Отменить')(ns)
            if retry:
                tap(retry)
                time.sleep(5)
                if 'HwChooserActivity' in current_window():
                    return True
                cancel = find('Отменить')(nodes())
            if cancel:
                tap(cancel)
                time.sleep(2)
            return False
        time.sleep(5)
    focus('HwChooserActivity')
    return True


def save_shared(before):
    """«Сохранить» в листе «Поделиться», не зная заранее, PDF там или картинка: (папка, новые файлы)."""
    folder, new = DL, set()
    for _ in range(3):
        time.sleep(0.6)
        sh(f'input tap {SAVE_AS[0]} {SAVE_AS[1]}')
        for _ in range(16):
            time.sleep(0.25)
            if 'PickPathActivity' in current_window():  # PDF: ещё диалог выбора папки
                done, ns = wait(find('Done'), 6)
                if not done or not any('"Download"' in t for t, _ in ns):
                    sys.exit('СТОП: неожиданный диалог сохранения')
                tap(done)
                for _ in range(40):
                    time.sleep(0.25)
                    new = pdfs() - before[DL]
                    if new:
                        break
                return DL, new
            for folder, scan in ((SCAN_DIR, True), (DL, False)):
                new = pdfs(scan) - before[folder]
                if new:
                    break
            if new:
                break
        if new or 'HwChooserActivity' not in current_window():
            break
    for _ in range(3):  # лист «Поделиться» uiautomator не читает: закрыть его до чтения экрана
        if 'HwChooserActivity' in current_window():
            back()
    return folder, new


def export(it):
    """Открыть результат, сохранить PDF через «Поделиться» и перенести в DEST."""
    tap(it['bounds'])
    card = []
    for _ in range(2):
        _, ns = wait(lambda ns: find('Попробовать ещё раз')(ns) or find('Посмотреть документ')(ns)
                     or find('Поделиться')(ns))
        view = find('Посмотреть документ')(ns)
        if view:  # онлайн-приём, скан или исследование: перед документом карточка
            card = [t for t, b in ns if b[1] >= 320]
            tap(view)
            if TITLE == 'Исследования':
                time.sleep(2)  # кнопка «Поделиться» может появиться раньше самого документа
            _, ns = wait(lambda ns: find('Попробовать ещё раз')(ns) or find('Поделиться')(ns))
        retry = find('Попробовать ещё раз')(ns)
        if not retry:
            break
        tap(retry)
        time.sleep(2)
    def loaded(ns):
        if TITLE == 'Анализы':
            # просмотрщик скана: только «Закрыть» и «Поделиться», текста результата на экране нет
            ok = any(t.startswith('Дата') or 'Результат' in t for t, _ in ns) or find('Закрыть')(ns)
        elif TITLE == 'Исследования':  # в просмотрщике может не быть ни одной строки текста
            ok = True
        else:
            ok = any(b[1] >= 320 for t, b in ns)
        return find('Поделиться')(ns) if ok else None

    share, ns = wait(loaded, 12)
    if not share:
        texts = [t for t, _ in ns]
        to_list()
        return {'error': 'документ не загрузился', 'text': texts}
    scan = bool(view and find('Закрыть')(ns))
    rec = {'text': card if scan else [t for t, b in ns if b[1] >= 320]}
    if scan:
        rec['scan'] = True
    study = TITLE == 'Исследования'
    if study:  # описание есть только на карточке; разбор PDF потом заменит text, поэтому храним отдельно
        rec.update(card=card, text=card or rec['text'])
    before = {SCAN_DIR: pdfs(True), DL: pdfs(False)} if study else pdfs(scan)
    if not open_share_sheet(share):
        to_list()
        return {**rec, 'error': 'приложение не смогло сделать PDF'}
    new = set()
    folder = SCAN_DIR if scan else DL
    if study:
        folder, new = save_shared(before)
        if not new:
            diag('не сохранилось')
            to_list()
            return {**rec, 'error': 'файл не сохранился'}
    elif scan:
        # у листа для картинки нет диалога: «Сохранить» молча пишет файл. Нажимать повторно только
        # если файла так и нет, иначе в галерее остаются копии «(2)», «(3)»
        for _ in range(3):
            time.sleep(0.6)
            sh(f'input tap {SAVE_AS[0]} {SAVE_AS[1]}')
            for _ in range(20):
                time.sleep(0.25)
                new = pdfs(scan) - before
                if new:
                    break
            if new:
                break
        for _ in range(3):  # лист «Поделиться» uiautomator не читает: закрыть его до чтения экрана
            if 'HwChooserActivity' in current_window():
                back()
        if not new:
            to_list()
            return {**rec, 'error': 'скан: файл не появился в Pictures/Downloads'}
    else:
        for _ in range(3):  # лист выезжает с анимацией, первое нажатие может не попасть
            time.sleep(0.6)
            sh(f'input tap {SAVE_AS[0]} {SAVE_AS[1]}')
            if appears('PickPathActivity', 3) or 'HwChooserActivity' not in current_window():
                break
        focus('PickPathActivity')
        done, ns = wait(find('Done'), 6)
        if not done or not any('"Download"' in t for t, _ in ns):
            sys.exit('СТОП: неожиданный диалог сохранения')
        tap(done)
        for _ in range(40):
            time.sleep(0.25)
            new = pdfs(scan) - before  # имя задаёт приложение: «ГГГГ-ММ-ДД ...pdf» или meddoc.pdf
            if new:
                break
    if len(new) != 1:
        sys.exit(f'СТОП: ждал один новый файл, получил {new or "ни одного"}')
    src = new.pop()
    size = None
    for _ in range(40):  # переносить только дописанный файл
        previous, size = size, sh(f'stat -c %s {q(folder + "/" + src)}').strip()
        if size == previous and size != '0':
            break
        time.sleep(0.3)
    doctor = DOCTOR.search(it['who'])
    title = it['title'] + (f' - {doctor.group()}' if doctor else '')
    title = re.sub(r'[\\/:*?"<>|]', '_', title)[:80].strip(' .')
    base = f"{it['date']} {it['time'].replace(':', '')} {title}".replace('  ', ' ')
    ext = os.path.splitext(src)[1].lower() or '.pdf'
    name, i = base + ext, 2
    while exists(f'{DEST}/{name}'):
        name, i = f'{base} ({i}){ext}', i + 1
    sh(f'mv {q(folder + "/" + src)} {q(DEST + "/" + name)}')
    if not exists(f'{DEST}/{name}'):
        sys.exit(f'СТОП: не удалось перенести {src}')
    rec['file'] = name
    return rec


def use(name):
    global TITLE, STORE, DEST
    TITLE, store, sub = SECTIONS[name]
    STORE = os.path.join(DATA_DIR, store)
    DEST = '/sdcard/vkshare/EMIAS' + (f'/{sub}' if sub else '')


def run(limit, full=False):
    global year, doc_deadline, diag_left
    diag_left = DIAG_LIMIT
    year = time.localtime().tm_year
    print(f'=== {TITLE}')
    sh(f'mkdir -p {q(DEST)}')
    done = {}
    if os.path.exists(STORE):
        with open(STORE, encoding='utf-8') as f:
            done = json.load(f)
    have = {k for k, v in done.items() if 'file' in v}  # ошибки остаются в списке, но пробуем их заново
    since = ''  # пустая строка - весь список
    partial = f'{STORE}.partial'  # есть, пока весь список ни разу не пройден (прервали или запуск с limit)
    if full or not have:
        open(partial, 'w').close()
    if have and not full and not os.path.exists(partial):
        newest = max(done[k]['date'] for k in have)
        since = (date.fromisoformat(newest) - timedelta(days=LOOKBACK_DAYS)).isoformat()
        print(f'выгружено раньше: {len(have)}, самый новый от {newest}; ищу новые с {since}')
    open_list()
    ns = loaded_list()
    for _ in range(60):  # в начало списка
        sh('input swipe 628 800 628 2200 150')
        time.sleep(0.2)
        new = loaded_list()
        if new == ns:
            break
        ns = new
    count, still, last, skipping = 0, 0, None, False
    to_list.screen = None
    failures = 0
    recognised, waited = False, 0
    while count < limit:
        try:
            ns, to_list.screen = to_list.screen or nodes(), None
            if not on_list(ns):
                sys.exit('СТОП: приложение ушло со списка')
            cards = items(ns)
            recognised = recognised or bool(cards)
            todo = [i for i in cards if i['key'] not in have and i['date'] >= since]
            if todo:
                it = todo[0]
                info = {k: it[k] for k in ('title', 'who', 'date', 'time') if it[k]}
                doc_deadline = time.time() + DOC_TIMEOUT
                try:
                    result = export(it)
                except DocumentTimeout:
                    doc_deadline = None
                    result = {'error': f'таймаут {DOC_TIMEOUT} с на документ'}
                    open_list()  # закрывает брошенные диалоги и возвращает к списку
                finally:
                    doc_deadline = None
                done[it['key']] = {**info, **result}
                have.add(it['key'])  # не повторять в этом запуске, даже если не вышло
                with open(STORE, 'w', encoding='utf-8') as f:
                    json.dump(done, f, ensure_ascii=False, indent=1)
                rec = done[it['key']]
                count += 1
                if 'error' in rec:
                    diag('после ошибки')
                print(count, it['date'], it['time'], it['title'], '->', rec.get('file') or rec['error'], flush=True)
                if 'file' in rec:  # после ошибки export сам вернулся к списку
                    to_list()
                continue
            if cards and max(c['date'] for c in cards) < since:
                print('Дошли до уже выгруженного.')
                break
            if loading(ns) and waited < 60:  # подгружается продолжение: это ещё не конец списка
                waited += 1
                time.sleep(1)
                continue
            waited = 0
            if not skipping:
                print('листаю список, ищу ещё не выгруженные', flush=True)
                skipping = True
            still = still + 1 if ns == last else 0
            last = ns
            if still >= 4:
                print('Конец списка.')
                if not recognised:
                    diag('карточки не распознаны')
                    print('ни одной карточки не распознано - скрипт не понял этот список')
                elif os.path.exists(partial):
                    os.remove(partial)
                break
            sh('input swipe 628 2000 628 900 1200')
            time.sleep(0.3)
        except SystemExit as stop:  # разовый сбой экрана: вернуться к списку и продолжить
            failures += 1
            if failures > 5:
                raise
            diag('сбой')
            print(f'{stop.code}; пробую ещё раз ({failures} из 5)', flush=True)
            to_list.screen = None
            time.sleep(3)
            back()
            open_list()
    failed = [v for v in done.values() if 'error' in v]
    print(f'Новых: {count}, всего в {os.path.basename(STORE)}: {len(done)}, с ошибкой: {len(failed)}')


def is_complete_pdf(path):
    """Синхронизация может показать файл раньше, чем довезёт содержимое."""
    with open(path, 'rb') as f:
        if f.read(5) != b'%PDF-':
            return False
        f.seek(max(0, os.path.getsize(path) - 1024))
        return b'%%EOF' in f.read()


def parse_pdfs():
    """Дописать в json данные из PDF: показатели анализов (экран их обрезает), текст протоколов и исследований."""
    if ON_DEVICE:  # телефон только скачивает PDF, разбор - на компьютере
        return
    try:
        import pdfplumber
    except ImportError:
        print('pdfplumber не установлен, PDF не разобраны')
        return
    if not os.path.exists(STORE):
        return
    import report  # на телефон копируется один export.py, разбор там не нужен
    with open(STORE, encoding='utf-8') as f:
        done = json.load(f)
    as_text = TITLE != 'Анализы'
    mark = 'from_pdf' if as_text else 'tests'
    folder = os.path.join(DATA_DIR, DEST.partition('/EMIAS')[2].lstrip('/'))
    fields = ('test', 'result', 'norm', 'deviation', 'criticality', 'unit')
    waiting = 0
    for v in done.values():
        if 'file' not in v or mark in v or not v['file'].lower().endswith('.pdf'):  # сканы - картинки, разбирать нечего
            continue
        path = os.path.join(folder, v['file'])
        if not os.path.exists(path) or not is_complete_pdf(path):  # ещё не приехал синхронизацией
            waiting += 1
            continue
        with pdfplumber.open(path) as pdf:
            if as_text:
                v['text'] = [line for page in pdf.pages for line in (page.extract_text() or '').splitlines()]
                v['from_pdf'] = True
                continue
            rows = []
            for page in pdf.pages:
                for table in page.extract_tables():
                    for row in table:
                        cells = [' '.join((c or '').split()) for c in row]
                        if len(cells) == len(fields) and cells[0] != 'Тест':
                            rows.append(dict(zip(fields, cells)))
            texts = [page.extract_text() or '' for page in pdf.pages]
        if not as_text:
            rows = rows or report.rows_from_text([line for page in texts for line in page.splitlines()])
        if rows:
            v['tests'] = rows
    with open(STORE, 'w', encoding='utf-8') as f:
        json.dump(done, f, ensure_ascii=False, indent=1)
    print(f"{os.path.basename(STORE)}: разобрано PDF {sum(mark in v for v in done.values())} из {len(done)}, "
          f"ждут синхронизации: {waiting}")
    if not as_text:
        report.write(done, os.path.join(DATA_DIR, 'analyses.md'))
    elif TITLE == 'Исследования':
        report.write_studies(done, os.path.join(DATA_DIR, 'studies.md'))


def merge_lists():
    """Объединить списки выгруженного на компьютере и телефоне: синхронизация папки в обе стороны не гарантирована."""
    if ON_DEVICE:
        return
    for _, store, _ in SECTIONS.values():
        local, remote = os.path.join(DATA_DIR, store), f'/sdcard/vkshare/EMIAS/{store}'
        lists = []
        if exists(remote):
            lists.append(json.loads(sh(f'cat {q(remote)}')))
        if os.path.exists(local):
            with open(local, encoding='utf-8') as f:
                lists.append(json.load(f))
        merged = {}
        for entries in lists:
            for key, value in entries.items():
                # запись с файлом и разобранным PDF полнее записи без них
                if len({'file', 'tests', 'from_pdf'} & value.keys()) >= len({'file', 'tests', 'from_pdf'} & merged.get(key, {}).keys()):
                    merged[key] = value
        if merged:
            with open(local, 'w', encoding='utf-8') as f:
                json.dump(merged, f, ensure_ascii=False, indent=1)
            subprocess.run([ADB, 'push', local, remote], capture_output=True, check=True, timeout=60)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description='Выгрузка из ЕМИАС.ИНФО в PDF через adb.')
    parser.add_argument('section', nargs='?', choices=['all', 'parse', 'sync', *SECTIONS],
                        help='что выгружать; parse - только разобрать уже выгруженные PDF, телефон не нужен; '
                             'sync - только объединить списки на компьютере и телефоне')
    parser.add_argument('limit', nargs='?', type=int, default=10 ** 6, help='не больше стольких новых на раздел')
    parser.add_argument('--full', action='store_true',
                        help='пройти весь список, а не только новое (пропуски и не выгрузившиеся раньше)')
    args = parser.parse_args()
    if not args.section:
        parser.print_help()
        sys.exit(0)
    return args


def main():
    args = parse_args()
    names = list(SECTIONS) if args.section == 'all' else [args.section]
    limit = args.limit
    os.makedirs(DATA_DIR, exist_ok=True)
    if args.section == 'parse':
        for name in SECTIONS:
            use(name)
            parse_pdfs()
        return
    start_log()
    wait_for_phone()
    if not ON_DEVICE:
        devices = subprocess.run([ADB, 'devices'], capture_output=True, text=True).stdout.split('\n')[1:]
        if sum(line.endswith('\tdevice') for line in devices) != 1:
            sys.exit('СТОП: нужен ровно один телефон с разрешённой отладкой по USB (adb devices)')
    if args.section == 'sync':
        merge_lists()
        return
    if 'isKeyguardShowing=true' in sh('dumpsys window | grep isKeyguardShowing'):
        sys.exit('СТОП: разблокируйте телефон')
    if SCREEN not in sh('wm size'):
        sys.exit(f'СТОП: скрипт настроен на экран {SCREEN}, проверьте координаты')
    stay_on = sh('settings get global stay_on_while_plugged_in').strip()
    heads_up = sh('settings get global heads_up_notifications_enabled').strip()
    screen_off = sh('settings get system screen_off_timeout').strip()
    sh('svc power stayon usb')
    sh('settings put system screen_off_timeout 1800000')  # без кабеля stayon не действует
    sh('settings put global heads_up_notifications_enabled 0')  # баннеры перекрывают кнопки
    try:
        merge_lists()
        for name in names:
            use(name)
            run(limit, args.full)
    finally:
        sh(f'settings put global stay_on_while_plugged_in {stay_on if stay_on.isdigit() else 0}')
        sh(f'settings put global heads_up_notifications_enabled {heads_up}' if heads_up.isdigit()
           else 'settings delete global heads_up_notifications_enabled')
        if screen_off.isdigit():
            sh(f'settings put system screen_off_timeout {screen_off}')
        sh('rm -f /sdcard/ui_tmp.xml')
        if ON_DEVICE:  # вернуться в Termux, чтобы увидеть итог
            sh('am start -f 0x10200000 -n com.termux/.app.TermuxActivity')
        for name in names:
            use(name)
            parse_pdfs()
        merge_lists()


if __name__ == '__main__':
    main()
