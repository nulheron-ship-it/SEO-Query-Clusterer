# -*- coding: utf-8 -*-
"""
=====================================================================
  ИНДЕКСАЦИЯ ПО БАЗЕ ЯНДЕКС.ВЕБМАСТЕРА (webmaster_index.py)

  Работает НАПРЯМУЮ со скачанной базой «Все страницы сайта, известные
  Вебмастеру» — тем самым файлом на десятки гигабайт. Ничего готовить
  руками не нужно: указали файл в программе, она сама его прочитала.

  Файл читается ПОТОКОВО (построчно, не загружаясь в память целиком) —
  иначе 37 ГБ в оперативную память не поместятся ни на одной машине.
  Из каждой строки берутся только три поля: адрес, статус в поиске и
  дата последнего визита робота. Результат складывается в компактный
  кэш рядом с программой (папка wm_cache), чтобы второй и последующие
  запуски занимали секунды вместо минут. Кэш обновляется сам, если
  скачали свежую базу.

  Зависимостей нет — только стандартная библиотека.

  Разработчик: Pavel Rylou
=====================================================================
"""

import os
import csv
import sys
import json
import time
import datetime

# Стандартный лимит csv.reader на размер ОДНОГО поля — 128 КБ. В дампах
# Вебмастера изредка попадаются неэкранированные кавычки/огромные поля
# (title, metaDescription) — без явного increase разбор 37-гигабайтной базы
# падал бы под конец с "_csv.Error: field larger than field limit",
# и всё уже прочитанное время уходило впустую.
csv.field_size_limit(min(sys.maxsize, 2_147_483_647))

BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def _writable_dir():
    """Папка, куда можно писать. В собранном .exe __file__ указывает во временную
    распаковку, которая стирается при выходе, — пишем рядом с самим .exe.
    Тот же приём, что в search_console.py и ai_engine.py: никаких скрытых
    папок на диске C, всё лежит рядом с программой."""
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return BASE_DIR


CACHE_DIR = os.path.join(_writable_dir(), "wm_cache")
CACHE_FILE = os.path.join(CACHE_DIR, "webmaster_index.csv")
CACHE_META = os.path.join(CACHE_DIR, "webmaster_index.meta.json")

# Названия колонок в выгрузке Вебмастера. Ищем ПО ИМЕНИ в заголовке, а не по
# номеру: если Яндекс поменяет порядок колонок, программа честно скажет, что
# не нашла нужную, вместо того чтобы молча перепутать данные местами.
COL_URL = "url"
COL_STATUS = "status"
COL_LAST_ACCESS = "lastAccess"
COL_HTTP_CODE = "httpCode"

# Колонки нашего компактного кэша
CACHE_COLS = ["url_norm", "status", "last_access", "http_code"]

# Статус Вебмастера, означающий «страница в поиске». Всё остальное (дубль,
# закрыт в robots.txt, низкое качество и т.д.) — робот страницу видел, но в
# поиске её нет, и это разные вещи.
STATUS_SEARCHABLE = "SEARCHABLE"

PROGRESS_EVERY_ROWS = 50_000


def normalize_url(u):
    """Единый вид адреса для сопоставления базы Вебмастера с ссылками из выгрузки.

    ЕДИНСТВЕННОЕ место, где это правило описано, — на него ссылается и
    программа, и консольный режим, чтобы правила не разъехались.

    Правила: обрезать query-string и fragment (в выгрузке видео попадаются
    адреса с ?sort_by=..., в базе тот же адрес лежит без параметров),
    привести к нижнему регистру, обеспечить ровно один завершающий слэш.
    """
    if not u or not isinstance(u, str):
        return None
    u = u.strip()
    if not u or u.lower() in ("nan", "none", "null", "-"):
        # v1.17.3: пустая ячейка после .astype(str) приходит строкой «nan» и
        # раньше превращалась в «адрес» nan/ — все пустые ссылки склеивались
        # в один фантомный URL «Не найдено в Базе Я»
        return None
    u = u.split("?", 1)[0].split("#", 1)[0]
    u = u.lower()
    if not u.endswith("/"):
        u += "/"
    return u


def _iso_date(raw):
    try:
        return datetime.date.fromisoformat(raw)
    except ValueError:
        return None


def parse_last_access(raw):
    """ДД.ММ.ГГГГ (формат базы) -> datetime.date. Пустая или битая дата даёт
    None, а не роняет проход по многомиллионному файлу."""
    if not raw:
        return None
    raw = raw.strip()
    if not raw:
        return None
    try:
        d, m, y = raw.split(".")
        return datetime.date(int(y), int(m), int(d))
    except (ValueError, AttributeError):
        return None


# ---------------------------------------------------------------------
#  Компактная запись индекса (v1.17.3)
# ---------------------------------------------------------------------
# Раньше на каждый URL заводился вложенный dict из трёх полей (~230 байт),
# и строки статуса/кода ответа и даты создавались заново для каждой строки
# файла. На базе в 35 млн адресов это давало ~16 ГБ в памяти (замер: 464 байта
# на URL) — для машины с 16 ГБ это своп и многоминутные зависания.
# Rec — tuple из трёх значений с доступом по ключам, как у словаря
# (rec["status"], rec.get("last_access")), поэтому остальной код не менялся;
# при этом одинаковые строки и даты хранятся в одном экземпляре на всех.
_REC_POS = {"status": 0, "last_access": 1, "http_code": 2}


class Rec(tuple):
    __slots__ = ()

    def __new__(cls, status="", last_access=None, http_code=""):
        return tuple.__new__(cls, (status, last_access, http_code))

    def __getitem__(self, key):
        if isinstance(key, str):
            try:
                return tuple.__getitem__(self, _REC_POS[key])
            except KeyError:
                raise KeyError(key) from None
        return tuple.__getitem__(self, key)

    def get(self, key, default=None):
        pos = _REC_POS.get(key)
        return default if pos is None else tuple.__getitem__(self, pos)


_DATE_CACHE_MAX = 100000


def _cached(cache, raw, make):
    """Значение для сырой строки из кэша: одинаковые даты живут одним объектом."""
    v = cache.get(raw)
    if v is None and raw not in cache:
        v = make(raw)
        if len(cache) < _DATE_CACHE_MAX:
            cache[raw] = v
    return v


class CancelledError(Exception):
    """Пользователь нажал «Отмена» во время чтения базы."""


def detect_file_kind(path):
    """Что именно нам подсунули: сырую базу Вебмастера или уже готовый
    компактный кэш. Пользователю про это думать не нужно — программа
    разбирается сама по заголовку файла."""
    try:
        with open(path, "r", encoding="utf-8", errors="ignore", newline="") as f:
            head = f.readline()
    except Exception:
        return "unknown"
    if not head:
        return "unknown"
    low = head.lower()
    if "url_norm" in low and "last_access" in low:
        return "index"
    if COL_URL.lower() in low and COL_STATUS.lower() in low:
        return "archive"
    return "unknown"


def _byte_counting_lines(fh, counter):
    """Отдаёт csv.reader'у строки и попутно считает прочитанные байты.

    Зачем так, а не f.tell(): при переборе файла как итератора Python
    запрещает tell() («telling position disabled by next() call»), а без
    счётчика байтов честный процент выполнения на файле в 37 ГБ показать
    нечем. Читаем в бинарном режиме, декодируем сами — заодно один битый
    байт в описании видео не рушит весь проход.

    csv.reader сам дочитывает следующие строки, если поле взято в кавычки и
    внутри перенос строки (в описаниях роликов это обычное дело), так что
    разбор остаётся корректным.
    """
    for raw in fh:
        counter[0] += len(raw)
        yield raw.decode("utf-8", errors="ignore")


def build_index_from_archive(archive_path, progress_cb=None, cancel_event=None):
    """Потоково читает скачанную базу Вебмастера и собирает словарь
    url_norm -> {"status", "last_access", "http_code"}.

    progress_cb(done_bytes, total_bytes, rows, elapsed_sec) вызывается
    примерно раз в PROGRESS_EVERY_ROWS строк — в программе по нему рисуется
    прогресс-бар и оценка оставшегося времени.

    cancel_event — threading.Event; если выставлен, проход прерывается
    CancelledError, и программа не остаётся висеть на многоминутной операции.

    Память расходуется не на файл (он читается построчно), а на сам словарь:
    примерно по числу УНИКАЛЬНЫХ адресов в базе, а не по её объёму.
    """
    total_bytes = os.path.getsize(archive_path)
    counter = [0]
    t0 = time.time()

    index = {}
    date_cache = {}
    rows = 0
    skipped_no_url = 0

    with open(archive_path, "rb") as fh:
        reader = csv.reader(_byte_counting_lines(fh, counter), delimiter=",")
        header = next(reader, None)
        if not header:
            raise ValueError("Файл пустой — не удалось прочитать даже строку заголовка.")
        # v1.17.3: BOM в начале файла (его добавляет Excel при пересохранении)
        # приклеивался к имени первой колонки, и «url» не находился
        header = [h.lstrip("\ufeff").strip() for h in header]

        idx = {}
        for name in (COL_URL, COL_STATUS, COL_LAST_ACCESS, COL_HTTP_CODE):
            if name in header:
                idx[name] = header.index(name)
        if COL_URL not in idx or COL_STATUS not in idx:
            raise ValueError(
                "Это не похоже на выгрузку «Все страницы сайта, известные Вебмастеру»: "
                f"в заголовке нет колонок {COL_URL!r} и/или {COL_STATUS!r}.\n"
                f"Найденные колонки: {', '.join(str(c) for c in header[:12])}"
            )

        i_url = idx[COL_URL]
        i_status = idx[COL_STATUS]
        i_last = idx.get(COL_LAST_ACCESS)
        i_http = idx.get(COL_HTTP_CODE)
        need_cols = max(i for i in (i_url, i_status, i_last, i_http) if i is not None) + 1

        for row in reader:
            rows += 1
            if rows % PROGRESS_EVERY_ROWS == 0:
                if cancel_event is not None and cancel_event.is_set():
                    raise CancelledError()
                if progress_cb:
                    progress_cb(counter[0], total_bytes, rows, time.time() - t0)

            if len(row) < need_cols:
                continue
            url_norm = normalize_url(row[i_url])
            if not url_norm:
                skipped_no_url += 1
                continue

            status = sys.intern(row[i_status].strip())
            last_date = (_cached(date_cache, row[i_last], parse_last_access)
                         if i_last is not None else None)
            http_code = sys.intern(row[i_http].strip()) if i_http is not None else ""

            # Один и тот же адрес может встретиться дважды (с параметрами и без —
            # после нормализации это один URL). Оставляем запись с более поздним
            # визитом робота: она свежее и информативнее.
            prev = index.get(url_norm)
            if prev is None:
                index[url_norm] = Rec(status, last_date, http_code)
            else:
                prev_date = prev.get("last_access")
                if last_date and (prev_date is None or last_date > prev_date):
                    index[url_norm] = Rec(status, last_date, http_code)

    if progress_cb:
        progress_cb(total_bytes, total_bytes, rows, time.time() - t0)

    stats = {
        "rows": rows,
        "urls": len(index),
        "skipped_no_url": skipped_no_url,
        "searchable": sum(1 for v in index.values() if v["status"] == STATUS_SEARCHABLE),
        "elapsed": time.time() - t0,
    }
    return index, stats


def save_cache(index, archive_path, cache_file=CACHE_FILE, meta_file=CACHE_META,
              progress_cb=None, cancel_event=None):
    """Складывает разобранную базу в компактный CSV рядом с программой, чтобы
    в следующий раз не перечитывать десятки гигабайт. Пишем во временный файл
    и переименовываем: если программу закроют посреди записи, рядом не
    останется обрезанного кэша, который потом молча прочитается как полный.

    На базе в 35+ млн адресов сама запись — это тоже не мгновенно (минуты, а
    не секунды, особенно если машина уже на пределе по памяти и подкачивает).
    Раньше здесь не было progress_cb вообще: пока читалась база — прогресс
    рисовался, а на этом шаге экран молча замирал на «100%», и это было не
    отличить от настоящего зависания. Отчитываемся так же, как при чтении."""
    os.makedirs(os.path.dirname(cache_file), exist_ok=True)
    tmp = cache_file + ".tmp"
    total = len(index)
    t0 = time.time()
    written = 0
    try:
        with open(tmp, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f, delimiter=";")
            w.writerow(CACHE_COLS)
            # Порядок строк в кэше никому не важен (load_cache читает их в дикт),
            # а sorted() по многомиллионному словарю — это лишний список ключей
            # в памяти и лишняя O(N log N) сортировка на пустом месте.
            for url_norm, rec in index.items():
                written += 1
                if written % PROGRESS_EVERY_ROWS == 0:
                    if cancel_event is not None and cancel_event.is_set():
                        raise CancelledError()
                    if progress_cb:
                        progress_cb(written, total, written, time.time() - t0)
                la = rec.get("last_access")
                w.writerow([url_norm, rec.get("status", ""),
                            la.isoformat() if la else "", rec.get("http_code", "")])
        if progress_cb:
            progress_cb(total, total, total, time.time() - t0)
        os.replace(tmp, cache_file)
    except BaseException:
        # v1.17.3: недописанный .tmp раньше оставался на диске (на 35 млн адресов
        # это гигабайты) и при отмене, и при любой ошибке записи
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise

    try:
        st = os.stat(archive_path)
        with open(meta_file, "w", encoding="utf-8") as f:
            json.dump({
                "archive_path": os.path.abspath(archive_path),
                "archive_mtime": st.st_mtime,
                "archive_size": st.st_size,
                "built_at": datetime.datetime.now().isoformat(timespec="seconds"),
                "urls": len(index),
            }, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def cache_is_fresh(archive_path, cache_file=CACHE_FILE, meta_file=CACHE_META):
    """Годится ли готовый кэш для этой базы. Если базу перекачали (изменились
    дата или размер файла) — кэш устарел и программа молча пересоберёт его,
    спрашивать пользователя не о чем."""
    if not (os.path.exists(cache_file) and os.path.exists(meta_file)):
        return False
    try:
        with open(meta_file, "r", encoding="utf-8") as f:
            meta = json.load(f) or {}
        st = os.stat(archive_path)
        return (os.path.abspath(meta.get("archive_path", "")) == os.path.abspath(archive_path)
                and abs(float(meta.get("archive_mtime", -1)) - st.st_mtime) < 1.0
                and int(meta.get("archive_size", -1)) == st.st_size)
    except Exception:
        return False


def load_cache(cache_file=CACHE_FILE, progress_cb=None, cancel_event=None):
    """Читает компактный кэш (или любой файл в его формате) в словарь.
    Это секунды даже на нескольких миллионах адресов."""
    total_bytes = os.path.getsize(cache_file)
    counter = [0]
    t0 = time.time()
    index = {}
    date_cache = {}
    rows = 0

    with open(cache_file, "rb") as fh:
        reader = csv.reader(_byte_counting_lines(fh, counter), delimiter=";")
        header = next(reader, None)
        if not header:
            raise ValueError("Файл индекса пустой.")
        header = [h.lstrip("﻿").strip() for h in header]
        if "url_norm" not in header or "status" not in header:
            raise ValueError("Это не файл индекса: нет колонок url_norm/status.")
        i_url = header.index("url_norm")
        i_status = header.index("status")
        i_last = header.index("last_access") if "last_access" in header else None
        i_http = header.index("http_code") if "http_code" in header else None
        need = max(i for i in (i_url, i_status, i_last, i_http) if i is not None) + 1

        for row in reader:
            rows += 1
            if rows % PROGRESS_EVERY_ROWS == 0:
                if cancel_event is not None and cancel_event.is_set():
                    raise CancelledError()
                if progress_cb:
                    progress_cb(counter[0], total_bytes, rows, time.time() - t0)
            if len(row) < need:
                continue
            url_norm = row[i_url].strip()
            if not url_norm:
                continue
            last_date = None
            if i_last is not None and row[i_last].strip():
                last_date = _cached(date_cache, row[i_last].strip(), _iso_date)
            index[url_norm] = Rec(
                sys.intern(row[i_status].strip()),
                last_date,
                sys.intern(row[i_http].strip()) if i_http is not None else "",
            )

    stats = {
        "rows": rows,
        "urls": len(index),
        "skipped_no_url": 0,
        "searchable": sum(1 for v in index.values() if v["status"] == STATUS_SEARCHABLE),
        "elapsed": time.time() - t0,
    }
    return index, stats


def get_index(path, progress_cb=None, cancel_event=None, force_rebuild=False,
              cache_file=CACHE_FILE, meta_file=CACHE_META):
    """Главная точка входа для программы: дали путь к файлу — получили индекс.

    Сама разбирается, что за файл (сырая база или готовый индекс), сама
    решает, можно ли взять готовый кэш, сама его пересобирает, если базу
    обновили. Возвращает (index, stats, source), где source — что
    фактически прочитали: "cache", "archive" или "index".
    """
    def _tag(phase):
        """Помечает колбэк фазой, чтобы интерфейс мог отличить «читаю базу»
        от «сохраняю кэш» — раньше на второй фазе прогресса не было вообще,
        и экран после 100% чтения молча замирал на много минут, пока
        писался кэш на 35+ млн строк (не отличить от настоящего зависания)."""
        if progress_cb is None:
            return None
        return lambda done, total, rows, elapsed: progress_cb(done, total, rows, elapsed, phase=phase)

    kind = detect_file_kind(path)

    if kind == "index":
        index, stats = load_cache(path, progress_cb=_tag("read"), cancel_event=cancel_event)
        return index, stats, "index"

    if kind != "archive":
        raise ValueError(
            "Не удалось распознать файл. Ожидается выгрузка Яндекс.Вебмастера "
            "«Все страницы сайта, известные Вебмастеру» (колонки url, status, "
            "lastAccess) либо ранее собранный индекс."
        )

    if not force_rebuild and cache_is_fresh(path, cache_file, meta_file):
        index, stats = load_cache(cache_file, progress_cb=_tag("read"),
                                  cancel_event=cancel_event)
        return index, stats, "cache"

    index, stats = build_index_from_archive(path, progress_cb=_tag("read"),
                                            cancel_event=cancel_event)
    stats["cache_saved"] = True
    stats["cache_error"] = ""
    try:
        save_cache(index, path, cache_file, meta_file,
                  progress_cb=_tag("save"), cancel_event=cancel_event)
    except CancelledError:
        # Пользователь нажал «Отмена» на записи кэша. Разобранную базу не
        # выбрасываем (читалась она много минут) — работаем с тем, что в
        # памяти, но честно сообщаем, что кэша на диске нет. Раньше исключение
        # гасилось общим except, и программа рапортовала «кэш сохранён».
        stats["cache_saved"] = False
        stats["cache_error"] = "запись кэша отменена"
    except Exception as e:
        # Не смогли сохранить кэш (нет места, файл занят) — не повод терять уже
        # разобранную базу, но причину показываем.
        stats["cache_saved"] = False
        stats["cache_error"] = str(e)[:150] or type(e).__name__
    return index, stats, "archive"


# =====================================================================
#  Консольный режим (необязательный)
# =====================================================================
# Программе он больше не нужен — она читает базу сама. Оставлен на случай,
# если захочется прогнать разбор заранее, в фоне, до открытия программы:
#     python webmaster_index.py "webmaster_export.csv"
def _cli():
    path = sys.argv[1] if len(sys.argv) > 1 else "webmaster_export.csv"
    if not os.path.exists(path):
        print(f"Файл не найден: {path}")
        return

    def progress(done, total, rows, elapsed, phase="read"):
        pct = (100.0 * done / total) if total else 0.0
        label = "Сохраняю кэш" if phase == "save" else "Читаю"
        print(f"  [{label}] {pct:5.1f}%  строк: {rows:,}  прошло: {elapsed:.0f} c".replace(",", " "))

    print(f"Читаю: {path}")
    index, stats, source = get_index(path, progress_cb=progress)
    print(f"\nИсточник: {source}")
    print(f"Строк прочитано: {stats['rows']:,}".replace(",", " "))
    print(f"Уникальных URL: {stats['urls']:,}".replace(",", " "))
    print(f"Проиндексировано ({STATUS_SEARCHABLE}): {stats['searchable']:,}".replace(",", " "))
    print(f"Кэш: {CACHE_FILE}")


if __name__ == "__main__":
    _cli()
